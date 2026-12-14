# proofloop-agent · A 版

用 Python 标准库把小规模排程要求转成计划，再从原始约束复验；测量 solver、反例修复与冻结 skill 的收益。[English](README.en.md)

## 1. 问题

Agent 输出的 JSON 即使合法，仍可能漏掉前置关系、资源资格或硬截止。求解器只能解决它收到的问题，因此需要从独立保存的原始约束复验计划，并同时报告可行性、优化质量和成本。

项目来源是本地《三项目设计.md》的项目一，由 Agent 算法、记忆策略与测试开发四条岗位信号整合；[来源和信号表](docs/01_source_and_problem.md)保留出处。它是原创合成实验台，没有声称复现外部论文的公开成绩。范围限定 4–8 任务、2–3 资源、离散时域不超过 12；无训练、无 GPU、零第三方依赖。

## 2. 复现

在仓库根目录用 Python 3.10+（本次运行 3.12.3）执行。一条命令回放全部离线条件并生成对比表：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_reproduction
```

输出目录必须全新；产物含 comparison.md、metrics.csv、分母、失败、逐轮压缩轨迹和冻结 skill。默认运行 B0、mock 驱动 B1/B2/B3、B4 0% / 10% / 25% 注错；不需要网络或密钥。再次执行使用不同输出目录；这是同输入回放，不是新的盲测，不用于调整 skill。

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 python3 examples/run_agent_loop.py
PYTHONDONTWRITEBYTECODE=1 python3 -m src.audit_results
```

三条命令分别运行测试、单例修复演示、正式存档审计。完整入门见 [tutorial](docs/tutorial.md)，环境、生成、预算与 API 的后续运行边界见 [复现方法](docs/02_reproduction.md)。.env.example 只有变量名空占位；程序不加载 .env，真实密钥仅从进程环境 OPENMINDS_API_KEY 读取。本段未调用 API。

## 3. 我的改动

| 改动 | 为什么改 | 已有证据 |
|---|---|---|
| 类型与范围校验、seed 生成器、原始约束快照 | 固定问题定义，避免表述跨 split 泄漏 | 1200 实例 / 3600 表述；原始约束 SHA-256 随 manifest 保存 |
| 确定性分支定界、MRV、双向前置传播、乐观下界 | 精确搜索小问题，同时限制资源成本 | 三态证明；小例独立穷举交叉校验；[三种方案比较](docs/solver_method_comparison.md) |
| 独立 checker 与原始约束 final evaluator | 防止求解器或 Agent 解析结果自证正确 | 演示先报 END_MISMATCH / OBJECTIVE_MISMATCH，一轮修复后目标为 27 |
| 最多两轮反例修复 | 测量有预算的工具反馈收益 | mock 留出总体成功率 B1 81.50% → B2 98.22%，+16.72pp |
| development 提炼、validation 三次配对、冻结 skill | 让经验启用取决于证据 | 四候选均未过 +5pp 门槛；B3 冻结空启用集合，未优于 B2 |
| S4 变异抽查与边界回归 | 用实际注错寻找原有测试缺口 | [变异报告](results/mutation_report.md)含初始/最终杀死率、存活原因与回归 |
| 存档审计、同输入回放比较 | 校验报告与真实输出一致 | [S4 回放核对](results/s4_replay_verification.json)逐记录比较稳定字段；延迟和 RSS 单独保留 |

机制、代码导读和取舍见 [我的改动](docs/03_my_changes.md)与 [TEACHING](TEACHING.md)。[LEARNING_CHECK](LEARNING_CHECK.md)保留模板六问并由 Codex 作答初稿，供 Yuki 本人修订。

## 4. 评测对比表

以下主表取自 results/offline_s3_final/metrics.csv 的首次正式留出结果。**B1–B4 全为 mock 驱动，不代表真实模型语言理解能力。** B0 使用规范输入，是解析上界对照。

| 系统 | 留出 N | 解析 micro-F1 | 首轮 checker 通过率 | 最终成功率 | 平均目标差距 | 修复成功率 | p95 ms | token / 成功例 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B0 贪心（规范输入） | 600 | 1.0000 | 100.00% | 73.33% | 16.41% | — | 0.50 | — |
| B1 mock + solver | 1800 | 0.9535 | 86.04% | 81.50% | 0.00% | — | 10.18 | — |
| B2 mock 反例修复 | 1800 | 0.9535 | 86.04% | 98.22% | 0.00% | 90.39% | 11.83 | — |
| B3 mock + 冻结 skill | 1800 | 0.9535 | 86.04% | 98.22% | 0.00% | 90.39% | 12.26 | — |
| B4 mock，0% 注错 | 1800 | 1.0000 | 100.00% | 100.00% | 0.00% | — | 9.34 | — |
| B4 mock，10% 注错 | 1800 | 0.9813 | 94.55% | 99.33% | 0.00% | 91.24% | 10.47 | — |
| B4 mock，25% 注错 | 1800 | 0.9535 | 86.04% | 98.22% | 0.00% | 90.39% | 12.51 | — |

分母与解释：

- seed 200000–201199，development / validation / holdout = 400 / 200 / 600 实例；每例三表述始终同 split。oracle 全集为 901 OPTIMAL、299 PROVEN_INFEASIBLE、0 UNKNOWN_BUDGET；留出为 471 / 129 / 0。
- B0 的 N 是实例，其余为表述。首轮 checker 通过率只对首轮提交的计划计算；最终成功率分母为全部输入，包含有效计划和正确无解识别。B1/B2/B3 首轮总体成功率都是 81.50%，不能与 86.04% 的 checker 条件通过率混为一谈。
- 平均 gap 只对有效计划且 oracle=OPTIMAL 计算。B0 有效 440 / 471，缺 31；B1 为 1109 / 1413，缺 304；B2/B3 为 1384 / 1413，缺 29。0% gap 不表示全部可行输入都已解出。UNKNOWN_BUDGET 排除于最优差距和已知无解分母，并单列。
- 目标为 Σ weight_i*C_i + 2*weight_i*max(0,C_i-due_i)；没有 soft due 则迟到项为 0。hard deadline 与时域是硬约束，可在 H 完工。mock 的 token / 成功例为不适用。
- 首次 S3 正式运行共 25200 主事件，耗时 176.097 秒、峰值 RSS 141080 KiB、API 调用 0。S4 全矩阵复跑只作一致性核对，另存 results/offline_s4_replay/；其耗时与 RSS 见回放报告，主表保留首次正式计时。
- F1 中断续跑后的全量复跑覆盖 1200 例、25200 主事件、1242 个最终失败；实测 202.270 秒、峰值 RSS 140952 KiB、API 调用 0。档案审计通过，重验 20204 个保存计划、28447 次 trace 尝试和 7200 个 validation 候选事件，见 [续跑审计](results/offline_f1_resume/audit.json)。新跑与续跑前的 F1 档案有 13 类产物、0 个稳定字段差异，见 [续跑回放核对](results/f1_resume_replay_verification.json)。与 S3 旧档比较时的 12 个字段差异仅来自新增的 `objective_gap_comparable` 标记，旧比较记录在 [F1 旧档核对](results/f1_replay_verification.json)。这些是同输入复现成本，不替换首次正式成绩，也不是新的盲测。
- 四个候选 validation 增益为 +0.222、+0.000、+0.500、+0.667pp，均未过 +5pp。冻结后才评首次 holdout；S4 没有按回放结果晋级或撤回。历史 results/offline_s3/ 六个 holdout seed 曾在集成冒烟暴露，原报告和事后排除表保留，不能当新盲测。
- F2 已修复 oracle 标签篡改、循环 `Instance` 校验绕过和 skill gap 分母不一致，[逐项处理](docs/reviews/adversarial-2.md)附回归。全量 130 项测试通过；[离线复跑](results/offline_f2_replay/comparison.md)仍为 1200 例、25200 主事件、1242 个最终失败、0 启用 skill，耗时 200.554 秒、峰值 RSS 151964 KiB、API 0。单候选与组合门槛均按共同样本计算 gap，三次分母为 425 / 421 / 427，配对 gap 均为 0；首次主表成绩保留。
- F2 [档案审计](results/offline_f2_replay/audit.json)通过，重验 20204 个计划；[独立产物核查](results/f2_artifact_check.json)确认事件、成绩、分母及冻结快照不变。[原始对比](results/f2_replay_verification.json)保留 `failed`：仅 3 条元数据记录 / 117 个新增字段差异，均经独立核对，非预期差异 0。
- 合并复跑 `results/offline_merge_replay_final/`：1200 例、25200 主事件、9000 候选事件、1242 最终失败、0 启用 skill；191.781 秒、峰值 RSS 152188 KiB、API 0。全量 135 项测试通过。它增加逐 seed gap eligible / denominator / missing，并在轨迹中保留 solver `claimed_objective`；新档案 audit 通过并核验这些声称。细节见 [F4 修复记录](docs/reviews/adversarial-4.md) 和 [A/B 对比报告](docs/dual_implementation_comparison.md)。该回放是固定数据复核，不是新盲测。
- 评测加载器固定两份已发布输入完整文件的可信摘要；自定义输入须独立重验 oracle 标签和 proof，约束 hash 或自行更新的旁文件摘要不能提供认证。自定义 proof 限默认 500000 节点 / 2 秒；重验使用固定 500000 节点 / 60 秒上限，自身超时拒绝加载，wall-time-only UNKNOWN 不予认证。细节见[数据契约](docs/data_contract.md)。

### 真实 API 基线（迭代前）

下表是固定 holdout 子集上的 OpenMinds API 实测，和上面的 mock 表分开统计。36 个规范实例（28 可行、8 无解）各跑 10 次，共 1080 个案例运行；显示每个 repeat 先汇总 36 例、再跨 10 次 repeat 计算的均值 ± 样本标准差。它只描述这个 36 例子集，不代表完整 600 例 holdout。B3 使用空冻结 skill 集，因此配置等同 B2。

| API 条件 | 解析 F1 | 首轮通过率 | 最终通过率 | 目标差距 | 修复成功率 | 延迟秒 | HTTP 调用/例 | input token/例 | output token/例 | token/成功例 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B1，无修复反馈 | 1.0000 ± 0.0000 | 100.00% ± 0.00pp | 100.00% ± 0.00pp | 0.00% ± 0.00pp | — | 10.7766 ± 1.4632 | 1.0083 ± 0.0187 | 3988.79 ± 0.66 | 286.56 ± 4.20 | 4275.35 ± 4.46 |
| B2，checker 反馈最多 2 轮 | 0.9999 ± 0.0002 | 100.00% ± 0.00pp | 100.00% ± 0.00pp | 0.00% ± 0.00pp | — | 10.9074 ± 0.8938 | 1.0000 ± 0.0000 | 3989.00 ± 0.00 | 283.56 ± 2.51 | 4272.56 ± 2.51 |
| B3，B2 + 空冻结 skill 集 | 1.0000 ± 0.0000 | 100.00% ± 0.00pp | 100.00% ± 0.00pp | 0.00% ± 0.00pp | — | 10.7749 ± 0.5950 | 1.0000 ± 0.0000 | 3989.00 ± 0.00 | 284.33 ± 2.85 | 4273.33 ± 2.85 |

修复成功率为不适用：没有首轮失败并进入修复的案例。1080 个运行共发起 1083 次 HTTP 请求；1077 个运行 usage 完整，已观察到 4,308,120 input / 307,731 output tokens。3 个可恢复 `TOTAL_TIMEOUT` 均经重试后完成；没有终态解析或修复失败。token 均值只含 usage 完整运行，token/成功例也只含 usage 完整的成功运行。逐项分母与失败分类见 [API 摘要](results/api_baseline/summary.md)、[CSV](results/api_baseline/summary.csv) 和 [失败分析](results/api_baseline/failure_analysis.md)；抽样与指标在 [预登记协议](docs/api_evaluation_protocol.md)。历史连通冒烟不并入基线。[评测解读](docs/04_evaluation.md)说明离线 mock 成绩的边界；[执行日志](EXECUTION_LOG.md)记录运行过程。结构沿用 docs/01–04、src/、tests/、examples/、results/ 模板。

### 真实 API 失败迭代汇总

以下三轮均为真实流式 Responses 评测，B1/B2/B3 各 360 次运行。迭代 1 使用 36 例 hard 表述子集；迭代 2、3 在同一固定 36 例压力集（27 可行、9 无解）上分阶段独立运行。两类数据均不计入 holdout。F1 和最终通过率均按 B1/B2/B3 顺序列出；token 为全阶段观测 usage 合计。

| 迭代 | 唯一改动 / 范围 | 解析 F1（B1 / B2 / B3） | 最终通过率（B1 / B2 / B3） | HTTP 尝试 | input / output tokens | 结果 |
|---|---|---|---|---:|---:|---|
| 1 | hard 表述；prompt v1→v2 | 1.0000 / 1.0000 / 0.9999 | 100% / 100% / 100% | 1083（改进后） | 4,640,792 / 379,398（改进后） | 假设未获支持：软/硬截止串位错误未减少，B3 修复后通过。 |
| 2 | 压力集；prompt v2→v3，对照改进前→后 | 1.0000→0.9877 / 1.0000→1.0000 / 0.9982→1.0000 | 100%→98.06% / 100%→100% / 100%→100% | 1081→1081 | 4,560,229 / 529,410 → 3,737,105 / 542,049 | B1 最终通过率下降 1.94pp；7 个终态错误为 `SSE_NOT_COMPLETED`，不是 JSON 语法错误。 |
| 3 | 同一压力集；prompt v3 + 确定性 JSON 打捞 | 0.9895 / 0.9973 / 1.0000 | 98.33% / 100% / 100% | 1111 | 4,256,659 / 545,687 | 打捞触发并成功 6/6（HTTP 尝试触发率 0.54%）；延迟比迭代 2 改进后增加 2.64–5.94 秒，input token 观测量增加，整体存在成本回退。 |

迭代 3 的 B1/B2/B3 平均延迟分别为 19.3022 / 18.7066 / 16.5444 秒；迭代 2 改进后为 13.3612 / 14.6374 / 13.9039 秒。迭代 3 usage 完整 1048/1080，故 token 合计是观测值；与迭代 2 改进后的 1072/1080 覆盖不同，不能把合计差额解释为完整口径成本变化。6 次打捞均是完整 SSE 后的安全 JSON 变换；未完成 SSE 不触发打捞，无法恢复迭代 2 的传输错误。逐条件指标、失败类别和迭代 2→3 差值见 [迭代 3 摘要](results/api_iter3/summary.md) 与 [失败分析](results/api_iter3/failure_analysis.md)。
