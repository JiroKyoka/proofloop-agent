# 从一段排程文字走到可复验结果

这篇上手教程带你运行一例离线 Agent 闭环，再按数据流阅读代码。完整问题边界见[01 源头与问题](01_source_and_problem.md)，可重跑全量评测的命令见[02 复现方法](02_reproduction.md)。

## 1. 准备本地环境

在仓库根目录执行：

```sh
python3 --version
python3 -B examples/run_agent_loop.py
```

项目只依赖 Python 标准库。正式记录使用 Python 3.12.3；`-B` 不生成 `.pyc` 或 `__pycache__`。第一条之后的输出是 JSON。固定 seed 为 900000，落在专用 smoke 拆分，绝不会混入正式 development、validation 或 holdout。

常见输出字段：

```text
mode            offline_mock_not_model_performance
case_id         case-00900000
oracle_status   OPTIMAL
first_pass      false
final_pass      true
repair_rounds   1
violation_ids   END_MISMATCH; OBJECTIVE_MISMATCH
objective       27
nodes           245
```

字段和节点数来自该固定输入的一次实际运行。`elapsed_seconds` 是计时测量，会受电脑负载影响。`mode` 明确说明这是 mock 注入的机制演示：它展示 checker/修复怎么工作，不能证明真实模型会正确读懂排程语言。

## 2. 跟一条真实轨迹走

这条例子中，四个任务运行于 R1/R2/R3，可占用的整数时隙是 `[0,12)`，允许在时刻 12 完工。每项任务的文字带时长、合格资源、前置任务、软 due、可选 hard deadline 和权重；目标语句要求最小化完工成本与迟到惩罚。

`casegen.generate_case(900000)` 从 seed 产生约束和三个语义相同的文本模板，同时保存 JSON 序列化后深拷贝的 `original_constraints` 及其 SHA-256。数据生成时还调用 solver 填入 oracle 三态和最优值。Agent 可见解析输入不会收到 oracle 解；它也不能改变 final evaluator 保留的原始快照。

Mock 第 0 轮将 T2 的解析时长从 1 改成 2。求解器按这份错误输入计算结束时刻，runtime checker 也只看到解析后的时长，因此它们都可以接受同一份错误计划。final evaluator 从原始快照读到时长 1，重算 `start + duration` 后给出 `END_MISMATCH`；它又比较重算的 J 与求解器声称值，得到 `OBJECTIVE_MISMATCH`。注错对象由固定 seed 哈希决定；这次是 T2。

`repair_controller.run()` 将稳定代码和必要反例交回 adapter，最多重试两次。此例 mock 在第 1 轮撤销错误后，求解器重新运行，runtime checker 和原始约束 final evaluator 都接受新计划，于是闭环以一轮修复成功。它没有把 oracle 答案作为反馈；隐藏 oracle 只用于评分，不能影响下一轮请求或是否继续修复的决定。

目标值 27 可以按 cost breakdown 手算：

| 任务 | 完工时刻 C | weight | due | 基础成本 `weight×C` | 迟到成本 `2×weight×max(0,C−due)` | 总计 |
|---|---:|---:|---:|---:|---:|---:|
| T1 | 2 | 5 | 11 | 10 | 0 | 10 |
| T2 | 2 | 2 | 2 | 4 | 0 | 4 |
| T3 | 1 | 3 | 2 | 3 | 0 | 3 |
| T4 | 2 | 5 | 10 | 10 | 0 | 10 |
| **合计** |  |  |  |  |  | **27** |

同资源区间按半开区间检查，`[0,2)` 和 `[2,4)` 相邻但不冲突。Soft due 只增加目标罚项；hard deadline 和时域会使计划不可行。checker 的 pass 不证明最优；要证明最优还须 solver 完成搜索、返回 `OPTIMAL`。搜索超预算则是 `UNKNOWN_BUDGET`，有可行 incumbent 也不等于已证明最优。

## 3. 按执行顺序读核心代码

| 顺序 | 文件与关键入口 | 读代码时观察什么 |
|---:|---|---|
| 1 | `src/casegen.py:generate_case`、`_text_forms` | 固定 seed、按 seed 的拆分、原始约束快照和三种文本如何生成；隐藏 witness 用来保证可行例内部一致，并不作为答案输出 |
| 2 | `src/agent_adapter.py:parse_template_text`、`MockAdapter.parse` | mock 怎样稳定地产生结构化值与受控错误；错误抽样基于 seed 内容，不调用模型 |
| 3 | `src/constraint_normalizer.py:normalize_instance` | 结构类型、范围、前置关系引用、自环和环怎样转为稳定拒绝码 |
| 4 | `src/solver.py:solve` | 合法 `(资源, 开始时刻)` 域、传播、MRV 任务选择、目标下界、节点/时间预算怎样作用 |
| 5 | `src/checker.py:check_schedule` | 不读取 solver status；重新计算 end、资源冲突、前置顺序、hard deadline、时域与目标 |
| 6 | `src/final_evaluator.py:evaluate_manifest` | 校验快照字段及摘要后，针对原始约束独立检查 Agent 计划 |
| 7 | `src/repair_controller.py:run` | 单个回合的 adapter → normalizer → solver → 双重检查，及最多两次修复循环 |
| 8 | `src/skill_store.py:derive/evaluate/freeze/retrieve` | development 证据、validation 3 次配对及 +5pp 门槛、冻结和读取 |
| 9 | `src/evaluator.py`、`src/reporter.py`、`src/audit_results.py` | seed 配对、清楚的指标分母、逐例产物、聚合和存档独立复验 |

实际测试从这里开始：

```sh
python3 -B -m unittest tests.test_solver tests.test_checker tests.test_repair_controller tests.test_skill_store -v
```

checker 当前会报告稳定的 violation code、task ID、资源 ID 和有用时的半开冲突区间，避免反馈巨大隐藏状态或整份 oracle 解。runtime/final checker 仍共享 checker 模块；source-independent 主要指 final evaluator 的约束从单独保存的原始快照读取。

## 4. 再跑贪心与精确解对照

运行：

```sh
python3 -B -m src.run_smoke
python3 -B examples/solve_case.py --seed 900000
```

第一条跑固定的 30 个 smoke 案例，EDF 按 soft due 的启发式顺序构造计划；能否构造出计划不等于是否真实可行。正式已存的 B0 smoke 实测是 19 个成功、11 个未排出，其中 9 个已知不可行，2 个可行案例被贪心漏排。第二条输出单例求解状态和 final evaluator 结果；`OPTIMAL` 必须由求解搜索证明，不是 checker 判断的。

求解方法选型已在[solver_method_comparison.md](solver_method_comparison.md)比较 B&B、CP/CP-SAT、启发式/局部搜索和 MIP：本范围 B&B 可用标准库作精确搜索，EDF 是低成本基线；不声称 B&B 对大规模通用排程有多项式可扩展性。

## 5. 读正式离线评测时要问什么

在执行 `python3 -B -m src.audit_results` 后查看 `results/offline_s3_final/comparison.md`、`metrics.csv`、`denominators.csv` 和 `skill_validation.json`。正式集有 1200 实例，每例三个表述；seed split 为 400/200/600。首次正式 holdout 的 B2 mock 条件有 1800 表述，final pass 1768/1800=98.22%。这代表有效排程或正确识别已证实不可行的总成功，不是“提交计划 checker 通过”的比例；后者为 1384/1398=99.00%。首轮总成功 1467/1800=81.50%，首次确实失败的 333 例中 301 修复成功，301/333=90.39%。

B2 对 1413 个 OPTIMAL 表述提交并通过了 1384 个计划，29 个 gap 缺失。已提交有效计划的平均 gap 为 0；不能把这个 0% 写成覆盖所有可行样例。另有 387 个已证明无解表述，正确识别 384 个（99.22%）；6 个错误无解判断不会被拿来修复，因为不能用隐藏 oracle 答案教 Agent。没有 UNKNOWN_BUDGET。

所有这些 B1/B2/B3 数据由 mock 驱动。API 全量成绩与三轮 API 失败迭代数字是**待全量实测回填**；已存在的一次 connectivity smoke 不是 API 对比成绩。S4 离线矩阵回放重复读取已公布 seed，只负责确认复现数字，不是新盲测，不用于改变 skill。完整分母、validation 的负结果与 holdout 首次运行约束见[04 评测解读](04_evaluation.md)。

## 6. 用变异检查自己的测试能否抓错

```sh
python3 -B -m src.mutation_check --phase before
python3 -B -m src.mutation_check --phase after
```

这两个命令分别使用原有测试与加入 S4 回归后的测试，针对同一批 solver/checker/normalizer 变异逐个运行。例如把硬截止比较从 `>` 改成 `>=`，测试应抓到“恰在截止时刻完工本应合法”的反例；把 bool 当合法整数，测试应抓到 `start=true`。runner 在仓库内临时副本中注入，每次还原，结束清理，不改变正式实现。详细的初始/最终杀死率、存活变异理由和新增测试见[mutation_report.md](../results/mutation_report.md)。

杀死率须依报告分母解释：真正的断言失败才是杀死；语法错误、import error 或超时单列。等价变异例如把整数条件写成数学上等价的形式，不应为了得到 100% 而刻意加偏离合同的断言。

## 7. 自己动手

1. 在 `examples/run_agent_loop.py` 调整 `--error-rate`，分别跑 0 和 1，观察 injection、feedback 以及修复轮数的区别；这仍是模拟，不等于模型准确率。
2. 在自己的 Python REPL 里拿生成案例副本，改变某任务 `hard_deadline`，重算 `constraints_sha256` 前后比较 final evaluator：旧摘要应产生 `CONSTRAINTS_HASH_MISMATCH`。再用 `check_schedule()` 直接检查新快照计划。
3. 把一个 assignment 的 end 改成 `start + duration + 1`，确认 checker 同时重算 objective 并给出 `END_MISMATCH`。
4. 设置 `max_nodes=0` 观察 `UNKNOWN_BUDGET`；保留 incumbent 不代表已证明 optimal。
5. 读 `results/offline_s3_final/skill_validation.json`，算出 candidate 与 B2 的百分点差，核实 +5pp 门槛为何使集合冻结为空。

建议完成[LEARNING_CHECK.md](../LEARNING_CHECK.md)的六个问题后，再自己复述这次运行：哪条证据检查可行、哪条证据检查最优、mock 的测量不覆盖哪些能力？
