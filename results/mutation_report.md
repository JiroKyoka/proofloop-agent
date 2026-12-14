# S4 变异测试抽查（真实本地运行）

范围：solver / checker / constraint_normalizer 的有限手工变异抽样。新增用例为手写 smoke 夹具，原核心套件包含自行生成 1001 例的生成器回归，其中 split 标签仍按 seed 生成；没有读取或重评正式封存的 holdout 输入、执行 API 或改变技能。生成器回归不是新的盲测。未改动生产模块。

## 复现与隔离

```bash
python3 -B -m src.mutation_check --phase before
python3 -B -m src.mutation_check --phase after
```

before 固定只运行原有 tests.test_solver、tests.test_checker、tests.test_data_contract；after 先运行新增 tests.test_mutation_regressions，再运行同一原有套件。即使新增测试已在仓库里，before 也不会发现它，故两个阶段均可复跑。

每个变异只替换一个唯一匹配片段，先编译，再在仓库内 TemporaryDirectory 的 src/tests 副本运行；每次恢复副本源码，结束清理临时目录并检查原生产文件未变。子进程使用 -B，固定 PYTHONHASHSEED，只传非密钥变量；TMPDIR 也指向仓库内隔离目录。不会复制/读取进程环境或调用外部服务。

每个子进程 failfast；只有 unittest AssertionError 记 KILLED。语法错误、导入/运行时 TEST_ERROR、进程错误、超时都不算杀死。单变异上限 30 秒。时间/节点边界用固定时钟及节点断言，不依赖机器性能。

## 结果与口径

| 阶段 | 无变异测试数 | 变异总数 | 断言杀死 | 存活（含等价） | 异常/超时 | 原始杀死率 | 排除已证明等价后的杀死率 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 补测前 | 30 | 41 | 21 | 17 | 3 | 21/41 = 51.22% | 21/39 = 53.85% |
| 补测后 | 44 | 41 | 39 | 2 | 0 | 39/41 = 95.12% | 39/39 = 100.00% |

原始杀死率分母包含全部变异，异常/超时保守计为未杀死；调整后只排除附证明的等价存活变异，异常仍保留在分母。该样本是手选的关键契约故障，百分比不代表完整变异空间或项目覆盖率。

Python 3.12.3；before 总耗时 85.560 秒，after 28.797 秒；无变异套件分别耗时 5.142 / 3.579 秒。两阶段生产文件 SHA-256、runner、原有核心测试 hash 一致，production_sources_unchanged 均为 true。

## 全部变异明细

| ID | 模块 | 变异 | 补测前 | 补测后 | 最终首个杀死测试（若有） |
|---|---|---|---|---|---|
| S01 | solver | 迟到惩罚倍率 2 改为 1 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=0) |
| S02 | solver | 节点预算到达边界后仍多访问一个节点 | SURVIVED | KILLED | test_one_node_retains_checked_greedy_incumbent_without_claiming_optimality |
| S03 | solver | 时间预算恰等于边界时继续搜索 | SURVIVED | KILLED | test_exact_wall_clock_boundary_stops_before_greedy |
| S04 | solver | 前置传播错误拒绝首尾相接 | KILLED | KILLED | test_one_node_retains_checked_greedy_incumbent_without_claiming_optimality |
| S05 | solver | 逆向传播错误拒绝首尾相接 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=1) |
| S06 | solver | 资源过滤错误拒绝首尾相接 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=1) |
| S07 | solver | 搜索域忽略硬截止 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=6) |
| S08 | solver | 预算耗尽被误写为已证明无解 | KILLED | KILLED | test_exact_wall_clock_boundary_stops_before_greedy |
| S09 | solver | 遗漏恰在硬边界完工的最后开始时刻 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=1) |
| S10 | solver | 取消贪心可行 incumbent | SURVIVED | KILLED | test_one_node_retains_checked_greedy_incumbent_without_claiming_optimality |
| S11 | solver | 硬截止为零时被当成未设置 | KILLED | KILLED | test_oracle_matches_solver_and_checker_on_random_small_instances (seed=2) |
| S12 | solver | 资源冲突过滤恒放行 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=0) |
| S13 | solver | 整数下界剪枝的等价写法 | SURVIVED | SURVIVED | — |
| C01 | checker | 迟到惩罚倍率 2 改为 1 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=0) |
| C02 | checker | 恰在 H 完工误判为时域违反 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=2) |
| C03 | checker | 恰在硬截止完工误判违反 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=0) |
| C04 | checker | 前后任务相接误判前置违反 | KILLED | KILLED | test_constructive_feasible_random_instances_match_oracle (seed=0) |
| C05 | checker | 区间预筛少一次提前终止（等价） | SURVIVED | SURVIVED | — |
| C06 | checker | 信任提交的 end 而非独立重算 | KILLED | KILLED | test_checker_recomputes_end_and_objective |
| C07 | checker | 把 bool 当成合法整数 | SURVIVED | KILLED | test_boolean_start_end_and_claimed_objective_are_rejected (field='start') |
| C08 | checker | 不校验声称目标的整数类型 | SURVIVED | KILLED | test_boolean_start_end_and_claimed_objective_are_rejected (claimed=True) |
| C09 | checker | 跳过资源资格检查 | KILLED | KILLED | test_duplicate_missing_and_ineligible_assignments_are_reported |
| C10 | checker | 跳过重复任务反例 | KILLED | KILLED | test_duplicate_missing_and_ineligible_assignments_are_reported |
| C11 | checker | 跳过缺失任务反例 | KILLED | KILLED | test_duplicate_missing_and_ineligible_assignments_are_reported |
| C12 | checker | 允许负开始时刻 | TEST_ERROR | KILLED | test_negative_start_is_reported_without_crashing_witness_selection |
| C13 | checker | 重叠反例左界错误取 min | SURVIVED | KILLED | test_overlap_witness_uses_intersection_of_staggered_intervals |
| C14 | checker | 把 mapping 中不存在的字段当成存在 | SURVIVED | KILLED | test_each_missing_mapping_field_has_missing_field_violation (field='task_id') |
| N01 | constraint_normalizer | bool 被当成整数 | KILLED | KILLED | test_schema_rejects_type_and_unknown_predecessor |
| N02 | constraint_normalizer | 错误拒绝整数下界 | TEST_ERROR | KILLED | test_accepts_integer_contract_both_endpoints |
| N03 | constraint_normalizer | 错误拒绝整数上界 | TEST_ERROR | KILLED | test_accepts_integer_contract_both_endpoints |
| N04 | constraint_normalizer | 不拒绝重复资源 ID | SURVIVED | KILLED | test_duplicate_resources_are_rejected_before_reference_resolution |
| N05 | constraint_normalizer | 不拒绝重复资源资格 | SURVIVED | KILLED | test_duplicate_resource_eligibility_is_rejected |
| N06 | constraint_normalizer | 不拒绝重复前置 ID | SURVIVED | KILLED | test_duplicate_predecessors_are_rejected |
| N07 | constraint_normalizer | 自前置失去专用拒绝码 | SURVIVED | KILLED | test_self_predecessor_keeps_specific_rejection_code |
| N08 | constraint_normalizer | 不拒绝未知资源引用 | KILLED | KILLED | test_schema_rejects_unknown_resource_with_reason |
| N09 | constraint_normalizer | OPTIMAL 可缺少最优值 | SURVIVED | KILLED | test_oracle_status_and_optimum_must_agree (changes={'oracle_status': 'OPTIMAL', 'optimal_value': None}) |
| N10 | constraint_normalizer | UNKNOWN_BUDGET 可冒充已知最优值 | SURVIVED | KILLED | test_oracle_status_and_optimum_must_agree (changes={'oracle_status': 'UNKNOWN_BUDGET', 'optimal_value': 1}) |
| N11 | constraint_normalizer | 已证明无解可配 FEASIBLE 标签 | SURVIVED | KILLED | test_oracle_status_and_optimum_must_agree (changes={'oracle_status': 'PROVEN_INFEASIBLE', 'feasibility': 'FEASIBLE'}) |
| N12 | constraint_normalizer | 未知前置引用失去专用拒绝码 | KILLED | KILLED | test_schema_rejects_type_and_unknown_predecessor |
| N13 | constraint_normalizer | 允许 task 额外未知字段 | SURVIVED | KILLED | test_unknown_task_fields_are_rejected |
| N14 | constraint_normalizer | 无 soft due 被改为 due=0 | KILLED | KILLED | test_checker_recomputes_end_and_objective |

## 存活变异与补测依据

原测试的随机/穷举交叉校验已经能发现大部分目标、前置、硬截止、资源冲突及解空间边界故障；初轮存活暴露了精确预算边界、预算中断的可行 incumbent、输入 bool 与缺字段、反例交集端点、重复引用及 oracle 元数据等断言缺口。

新增 14 项测试使用公开行为和手写 smoke 约束：

- S02/S03/S10：零节点不访问、恰等于时间上限不调用贪心、单节点预算耗尽仍返回已独立检查的可行 incumbent 且状态 UNKNOWN_BUDGET。
- C07/C08/C14：开始/结束与目标的 bool/浮点/字符串拒绝；四种必需字段逐项删除后保留 ASSIGNMENT_FIELDS_MISSING。
- C13：错开开始的 [1,3) 与 [2,3) 必须给出交集 [2,3)，覆盖原测试只验证反例码/任务而未验证左端点的缺口。
- N04/N05/N06/N07/N09/N10/N11/N13：重复资源/资格/前置、自前置专用错误码、OPTIMAL 缺最优值、UNKNOWN_BUDGET 冒充最优值、FEASIBLE 与已证明无解矛盾、额外任务字段。
- 初轮 C12/N02/N03 是 TEST_ERROR，未计杀死；新增负时刻断言及合法整数上下端点用例，将错误拒绝或漏报转成明确契约断言。首次 after 曾因 failfast 顺序使 N02/N03 先触发 fixture 运行时异常；将边界合法输入测试排到前面后，重新执行两阶段，以下 JSON 为最终结果。没有将异常改名为 KILLED。

- **S13**：规范输入的时长、权重、完工时刻与成本均为整数；对整数 b,v，b>=v 等价于 b>v-1，剪枝与节点行为相同。
- **C05**：right.start==left.end 时继续进入严格重叠条件，但 right.start<left.end 为假；后续区间有序，其开始时刻不会更早，返回的反例和目标不变。

## 证据与局限

results/mutation_before.json 与 mutation_after.json 保存单点替换内容、首个失败/异常 traceback、各子进程耗时、测试计数和源码/测试/runner SHA-256。after 的非等价故障均由断言检测；两个等价存活保留，不人为改写断言追求原始 100%。

本抽查使用核心三套测试与新增回归；没有声称把整个项目测试当成 before。failfast 只保存每个变异的首个检测点，不代表只有该测试能检测。等价性依据输入域和区间逻辑进行人工证明，不是通用等价判定器。计时是本次子进程总开销，不能当作生产求解延迟。
