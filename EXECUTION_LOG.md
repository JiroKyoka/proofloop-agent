# 执行日志

## S1：方案对比调研、数据契约与可复现基线（2026-12-13）

### 交付物

- docs/solver_method_comparison.md：比较 B&B、CP/SAT、EDF / 局部搜索、MIP，并按 4–8 个任务、2–3 个资源、最多 12 个时隙的范围论证选择确定性 B&B。
- src/schema_v1.json、src/constraint_normalizer.py、docs/data_contract.md：明确字段、范围、时间区间、软截止、目标式和稳定拒绝码。
- src/casegen.py：固定 seed 生成规范实例、三种同语义表述、构造性可行性标签及待 S2 回填的空最优值；seed 拆分比例为 development / validation / holdout = 400 / 200 / 600（1200 例）。
- examples/cases_1200.jsonl：实际生成 1200 条实例；完整重新规范化通过，split 违规 0，标签为 FEASIBLE 900 / INFEASIBLE 300。
- src/greedy_baseline.py、src/run_smoke.py：EDF 基线与固定 30 例运行器；results/smoke_baseline.csv、results/smoke_failures.jsonl、results/smoke_cases.jsonl 是实际产物。
- README 中文四段式、README.en.md、docs/01–04、LEARNING_CHECK.md、.env.example、.gitignore 和 tests/ 已建立。

### 运行命令与结果

- python -m unittest discover -s tests -v：未运行，环境中不存在 python 命令；改用下列 python3 命令。
- python3 -m unittest discover -s tests -v：通过，9 个测试通过。
- python3 -m src.casegen --count 1200 --start-seed 100000 --out examples/cases_1200.jsonl：成功，生成 1200 例；split 400 / 200 / 600。
- python3 -m src.run_smoke：成功，30 例中 21 例产生排程、9 例未产生排程；记录文件写入 results/。
- python3 examples/run_smoke.py：首次直接调用时出现 src 导入路径错误；修正示例启动路径后复跑成功，仍为 21 / 30 排程、9 / 30 未排程。
- 对生成数据逐行 JSON 读取并调用 normalize_instance：1200 / 1200 通过；三表述 split 违规 0；基线 CSV 30 行、失败记录 9 条。烟测中 21 条为 FEASIBLE / SCHEDULED，9 条为 INFEASIBLE / FAILED。启发式未排出不作为不可行证明。

### 遗留问题

- 精确 optimal_value 暂为 null，需由 S2 solver 回填并独立核验。
- 当前不可行例以单资源工作量超过时域构造；尚未覆盖更多种类的不可行核心。
- 本段不实现自然语言解析、solver 或 checker；贪心结果仅用于 B0 低成本基线。

## S2：Solver 与独立 checker（2026-12-13）

### 交付物

- `src/solver.py`：确定性 branch-and-bound；按剩余合法位置数 MRV 扩展任务，传播前置、资源重叠、时域及 hard deadline；用已排成本加剩余完工成本下界剪枝。返回 `OPTIMAL` / `PROVEN_INFEASIBLE` / `UNKNOWN_BUDGET`，记录节点、单例耗时与预算原因。最后传播阶段若跨越时间上限也会返回 UNKNOWN。
- `src/checker.py`：独立于 solver 搜索状态，重算任务结束时刻、资源资格、半开区间冲突、前置、时域、硬截止与目标值；稳定 violation code 带最小任务反例和资源冲突交集时段。逐任务输出 soft due 成本拆分，软逾期不作为违规。
- `src/final_evaluator.py`：只从独立 `original_constraints` 快照验证排程，先校验 canonical JSON SHA-256，再做最终 checker；篡改快照返回 `CONSTRAINTS_HASH_MISMATCH`。
- `src/exhaustive_oracle.py` 与 `tests/test_solver.py`：固定拓扑顺序的独立穷举对照。40 个混合随机例和 60 个构造可行例均与 solver 状态 / 最优值一致；预算和 tie-break 均有回归覆盖。
- `tests/test_checker.py`：80 组随机输入分别注入资源重叠、前置、硬截止、错误目标和时域违规；另覆盖 soft due、省略 due、资源资格、稳定 violation 顺序及 manifest hash。
- `src/casegen.py`、`src/schema_v1.json`、`src/constraint_normalizer.py`：支持可省略 soft due、可选 hard deadline，生成并回填 oracle 状态 / 最优值 / 证明方法和节点预算；原始约束快照深拷贝并保存 SHA-256。
- `examples/cases_1200.jsonl`：实际生成 1200 例，400 / 200 / 600 拆分，oracle 状态为 900 `OPTIMAL`、300 `PROVEN_INFEASIBLE`、0 `UNKNOWN_BUDGET`。1200 个实例均重新规范化，hash 与 proof 记录全部通过审计。
- `src/run_solver_benchmark.py`、`results/solver_benchmark_1000.csv`、`results/solver_benchmark_1000_summary.json`：真实运行 1000 例；stored oracle 状态和最优值匹配 1000 / 1000；751 个可行 incumbent 全部通过 checker。单进程 Python 3.12.3 的 p50 / p95 / max：solver 0.838 / 13.221 / 252.269 ms，checker 0.133 / 0.215 / 0.319 ms，合计 0.954 / 13.388 / 252.548 ms。
- `examples/solve_case.py`：打印一例 solver 输出与原始约束 final evaluator 结果。README 中英版、docs/01–04、数据契约和 LEARNING_CHECK 已补充 S2 说明及真实评测值。

### 运行命令与结果

- `python3 -m unittest discover -s tests -v`：通过，30 项测试，3.487 秒。
- `python3 -m src.casegen --count 1200 --start-seed 100000 --out examples/cases_1200.jsonl`：成功；900 `OPTIMAL`、300 `PROVEN_INFEASIBLE`、0 `UNKNOWN_BUDGET`；split 400 / 200 / 600。
- `python3 -m src.run_smoke`：30 例中 19 个贪心排程成功、11 个失败；失败中 9 个已知不可行，2 个可行例被贪心漏排。
- `python3 -m src.run_solver_benchmark --count 1000`：成功；751 `OPTIMAL`、249 `PROVEN_INFEASIBLE`、0 `UNKNOWN_BUDGET`，存储标签匹配 1000 / 1000。计时统计如上，原始逐例数据和汇总 JSON 已落盘。
- `python3 examples/solve_case.py --seed 100001`：solver 返回 `OPTIMAL`、目标值 48、148 节点；final evaluator 独立返回 valid=true、重算目标 48。
- 对 1200 JSONL 逐条 `normalize_instance` 并重算 `constraints_sha256`：1200 / 1200 通过，1200 / 1200 含完整 `oracle_proof` 记录。
- 独立随机对抗审查另跑 1500 个 4-task 小例：solver / exhaustive oracle 全部一致，1008 可行、492 无解；822 个成功贪心计划目标均不优于 solver，所有 solver 计划通过 checker。
- `python -m unittest ...`：环境无 `python` 命令；统一使用可用的 `python3`。

### 遗留问题与边界

- 搜索范围仍限定 4–8 个任务、2–3 个资源、时域不超过 12；单例默认节点上限 500,000、时间上限 2 秒。超过预算会保留已找到的 incumbent（若有）并返回 `UNKNOWN_BUDGET`。
- 本段没有测峰值 RSS；性能数据是单进程顺序运行的单例延迟。
- 固定 B0 smoke 有 2 个可行案例未被启发式排出；这是基线漏排记录，不影响 solver 的穷举交叉校验结论。

## S3：Agent 闭环、离线 mock、skill 记忆与评测器（2026-12-13）

### 交付物

- `src/agent_adapter.py`：统一 `AdapterRequest` / `AdapterResponse` / `AgentAdapter`。MockAdapter 从可见文本读取约束，按配置、seed、case 和表述稳定注入约束漏项、错值或 schema 格式错误；OpenMindsAdapter 使用标准库 urllib 调 Responses 流接口，解析 SSE 文本和 usage，禁止认证请求重定向。API key 仅读取 `OPENMINDS_API_KEY` 环境变量；错误不记录响应 body、认证头或异常详情，调用指标只含模型、耗时和 token 数。
- `src/repair_controller.py`：文本解析、规范化、solver、runtime checker 与原始约束 final evaluator 闭环。反馈含稳定 violation ID 和必要反例（资源冲突只暴露冲突区间）；最多两轮修复，保留完整失败轨迹。Oracle 只用于事后评分，`UNKNOWN_BUDGET` 下不把无解判断标为假无解。
- `src/skill_store.py`：失败归类与 development 候选；seed 与 split 交叉校验；validation 至少三次不同 seed 的配对数据、最终通过率 +5pp 且 gap 不恶化才能晋级；支持撤回、冻结、检索和 SHA-256 完整性检查。holdout 不进入技能提炼或晋级。
- `src/evaluator.py`、`src/reporter.py`：输入 manifest 校验，执行 B0–B4，输出解析字段 exact/micro-F1、通过率、目标差距、修复成功率、延迟、节点、token 缺失、失败分类、配对差值和各自 oracle 分母。
- `examples/run_agent_loop.py`：单命令离线演示。seed 900000 首轮错值触发 `END_MISMATCH` 与 `OBJECTIVE_MISMATCH`，一轮修复后通过，目标 27、共 245 搜索节点。
- `examples/api_smoke.py` 与 `results/api_smoke_s3.json`：独立连通冒烟程序与一次真实输出；用 gpt-6.1-sol 成功解析并通过 schema，用时 15.068 秒，输入 3984、输出 269 tokens。仅 1 次调用，不是 API 全量模型评测。结果文件仅保存 purpose/status/模型/耗时/token 元数据，不含密钥。
- `results/offline_s3/`：1200 规范实例、3600 表述的离线矩阵；B0 按实例，Agent/mock 条件按表述。运行产生 25,200 条事件行、1241 条失败记录，覆盖 B0、B1/B2/B3 及 B4 的 0% / 10% / 25% 注错率。包含 comparison Markdown、事件与聚合 CSV、解析字段、分母、错误迁移、配对 seed、失败轨迹与选例、冻结 skill、validation 决策和 manifest。
- `docs/agent_loop.md`、`docs/s3_adversarial_review.md`、README 中英文、`docs/02_reproduction.md`、`docs/03_my_changes.md`、`docs/04_evaluation.md`、`LEARNING_CHECK.md` 与 `TEACHING.md`：补充闭环、安全、复现、真实 S3 数据和教学记录。生成模板 C 歧义修为“同一资源上的任务不能重叠”，重新生成并验证 1200 例。

### 运行命令与结果

- `python3 -m src.casegen --count 1200 --start-seed 100000 --out examples/cases_1200.jsonl`：成功；oracle 900 `OPTIMAL`、300 `PROVEN_INFEASIBLE`、0 `UNKNOWN_BUDGET`；split 400 / 200 / 600。
- `python3 -m unittest tests.test_agent_adapter -v`：适配器 SSE、错误注入和密钥过滤测试通过；后续增加 completed terminal 与 Unicode 转义回显过滤回归。
- `python3 -m src.evaluator --limit 12 --out results/s3_integration_smoke`：成功；12 例、252 条集成事件、10 条失败记录、耗时 2.025 秒；此小集只验证联通，不并入正式全量。
- `python3 examples/run_agent_loop.py`：成功；首次错值由原始约束复验捕获，修复一轮后得到有效排程，输出 violation ID、计划和节点轨迹。
- `python3 examples/api_smoke.py`：成功；仅一次 HTTP 请求，模型 `gpt-6.1-sol`，15.068 秒，3984 输入 / 269 输出 tokens，schema 有效。没有输出、保存或记录 API key / Authorization。未执行完整 API 评测。
- `python3 -m unittest discover -s tests -v`：通过，79 项测试，4.463 秒。覆盖 adapter、SSE、controller、修复上限、checker / final evaluator、解析 micro-F1、分母、skill 晋级/撤回/冻结、数据隔离和 S1/S2 回归。
- `python3 -m src.evaluator --input examples/cases_1200.jsonl --out results/offline_s3`：成功；25,200 条事件，1241 个失败记录，耗时 178.510 秒，峰值 RSS 124,888 KiB；单进程、Python 3.12.3。输出 manifest 的输入 hash 为 `b92be7517b7a7a6d3748d14f6d30a5fa9e672c32a752f2f9daf7bac36fc89f3c`。
- 全量 holdout 审计：正式矩阵中 B0 每个 seed 1 条，共 600；每个 Agent/mock 条件 600 seed × 3 表述 = 1800 行；各条件 seed 唯一，B2/B3 配对行为差异 0。复核发现全量前的 12 案例集成烟测用了首 12 个输入 seed，其中 `100000, 100001, 100005, 100006, 100007, 100011` 六个为 holdout；因此这六个 seed 在正式矩阵前已经执行过。完整全量结果保留，但不能声称所有 600 个 holdout seed 只评一次。
- Holdout 重叠处置：未重跑 solver、API 或 holdout。仅从既有 `events.csv` 按 seed/split 排除已知重叠的六例，生成 `holdout_unexposed_metrics.csv`、`holdout_unexposed_comparison.md` 和 `holdout_exclusion.json`。594 seed / 11,286 条事件敏感性汇总：B0 有效计划 419 / 594，成功率 70.54%，gap 18.39%；B1 mock 最终成功率 81.14%；B2 闭环 98.15%，首轮失败修复成功率 90.18%，gap 0%（有效计划 1339 / 1368 OPTIMAL）；B3 同为 98.15%。B4 0% / 10% / 25% 最终成功率 100% / 99.27% / 98.15%。这是根据暴露 seed 做的 post-hoc 敏感性汇总，不是预注册的新 holdout。B1/B2/B3 都明确是 mock 机制成绩。
- Validation 的三次配对平均通过率：B2 98.444%、组合 B3 98.444%，增益 +0.00pp；4 个 skill 候选增益均未达到 +5pp，冻结启用集合为空。B2/B3 的完整与未重叠 holdout 配对均一致；没有据 holdout 结果调节系统。
- `docs/s3_adversarial_review.md` 记录独立审查 18 项 adapter 测试、29 项跨模块审查测试、micro-F1 探针和已修边界。之后 79 项全套测试再次通过。

### 遗留问题与边界

- B1/B2/B3 全量实测使用模板化 deterministic mock，不代表 OpenMinds 真实模型的自然语言解析效果；API 全量实测留给后续协调阶段。
- Mock 的 skill 是按失败类别抑制注错的显式机制模型；当前验证没有达到晋级门槛，因此 B3 使用空技能集合。
- 评测集中的不可行例主要由单资源工作量超时域构造；自然语言模板和调度规模仍受 S1/S2 合同限制。
- 全量 `events.csv` 保存每个条件的字段指标、通过、violations、轮数、延迟、节点与成本；`failures.jsonl` 保存失败轨迹。成功案例不保存每轮完整 parsed payload，避免把所有重复排程轨迹复制到全量日志。
- 未更改任务书、设计稿或仓库外进度文件；未读取 B 版目录；本段未运行 Git 操作。

## S3 中断续跑完成（2026-12-13）

### 恢复盘点与范围

- 本次为平台重启后的中断续跑。先读取设计文件项目一第 24–166 行、任务书及模板 README，盘点文件、测试、results 和本执行日志。既有 S1/S2 与已验证 S3 代码/结果保留，没有推倒重做。
- 恢复基线 `python3 -m unittest discover -s tests -v`：79 项通过，4.940 秒。旧 `results/offline_s3/` 的 25200 条事件、1241 个失败及六个 holdout seed 重叠处置均完整；21 × 28 个指标单元与敏感性表 7 × 28 个单元独立复算一致。
- 找到中断前已生成但尚无结果的 `examples/cases_s3_final_1200.jsonl`，seed 200000–201199；与历史 100000–101199 和固定 smoke seed 不相交。输入 SHA-256 为 `2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b`。1200 个实例全部通过 load_cases/hash 检查，3600 个文本与生成器纯格式化结果一致，split 400 / 200 / 600；oracle 901 OPTIMAL、299 PROVEN_INFEASIBLE、0 UNKNOWN_BUDGET。该检查未重新求解实例。
- 三个并行子任务独立检查 adapter/controller、SkillStore、产物；均只读 A 版及明确授权的依据，没有读取、搜索或参考 B 版目录。所有项目写入在当前目录内；未修改设计、任务书或仓库外进度文件。初始 `git status --short` 发现这里不是 Git 仓库（exit 128），未继续执行 Git 操作。

### 本次交付与修复

- 完成最终离线全量 `results/offline_s3_final/`：B0、mock 驱动 B1/B2/B3、B4 注错率 0% / 10% / 25%，完整 CSV、Markdown、字段表、分母、错误分类、seed 配对、失败 JSONL、选例、validation 决策与冻结 skill。
- 确认当前 evaluator 中断前已加入的完整归档路径可用：`events.jsonl.gz` 保存全部成功与失败的每轮解析/计划/反例；`candidate_events.jsonl.gz` 保存验证候选事件。旧结果缺少这些档案与部分 B0 trace，原样保留为历史，新结果补齐。
- `src/agent_adapter.py`：非法 API JSON 不返回远端原文到 payload；显式 completed.output（包括空列表/refusal）清除旧 delta，缺文本明确失败。新增合成凭证 marker、空最终输出回归，不读取真实 key。
- `src/repair_controller.py`：任何一轮缺某类 usage 时，对应累计 token 保持 None，避免把部分成本误当完整成本；逐轮已知 usage 仍保留。
- `src/audit_results.py`：新增不调用 solver/adapter 的存档审计，逐行比对 gzip 与 CSV、重算解析与汇总、校验失败身份/覆盖/冻结快照、从不可变原始约束检查保存计划并输出产物 hash。`tests/test_evaluator.py` 增加篡改汇总拒绝及目标声称/区间反例覆盖。
- README 中英四段式、docs/02–04、agent_loop、对抗复审记录、TEACHING 与 LEARNING_CHECK 均更新；新增 `docs/s3_resume_artifact_review.md`。主表使用新最终集，保留旧集六 seed 暴露的历史敏感性说明。

### 运行命令与真实结果

- `sha256sum examples/cases_1200.jsonl examples/cases_s3_final_1200.jsonl`：旧输入 `b92be7517b7a7a6d3748d14f6d30a5fa9e672c32a752f2f9daf7bac36fc89f3c`，新输入摘要如上。
- `python3 -m unittest tests.test_agent_adapter tests.test_repair_controller -v`：第一次修复后 32 项通过，追加 usage/SSE 边界回归后 34 项通过（0.643 秒）。`python3 -m unittest tests.test_skill_store -v`：9 项通过，无需改动晋级实现。
- `python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_s3_final`：成功；1200 例 / 3600 表述，25200 主事件、1242 最终失败、7200 候选验证事件，176.097428558 秒，RSS 141080 KiB，启用 skill 数 0，API 调用数 0。本次最终集各固定条件/表述仅一次 holdout 运行，没有按其结果调整注错配置、修复或技能。
- 最终 holdout：B0 成功 440 / 600（73.33%），平均 gap 16.41%（440 / 471 OPTIMAL 有效计划）；B1 mock 81.50%；B2/B3 mock 98.22%，初始 81.50%，修复成功率 90.39%，有效计划 gap=0（1384 / 1413 OPTIMAL 表述，29 缺失）。B4 0% / 10% / 25% 最终成功率为 100% / 99.33% / 98.22%。这里“成功”含有效计划或正确无解识别，checker-only 另列分母。
- Validation B2 三次通过率 98.8333% / 98.0000% / 99.0000%，平均 98.6111%；四候选增益 +0.2222 / +0.0000 / +0.5000 / +0.6667pp，均未过 +5pp。冻结空启用集合，快照 hash `ed66c3ea0d1c81b549f9cf075fa0bff6937703a97b112e62a7216668633904ef`；B2/B3 全部 4800 对行为一致。没有回流 holdout 失败。
- `python3 examples/run_agent_loop.py`：成功；smoke seed 900000 首次 wrong_value 被 END_MISMATCH / OBJECTIVE_MISMATCH 捕获，一轮修复后通过，目标 27、总节点 245。
- `python3 -m unittest tests.test_evaluator -v`：最初审计读取 B0 顶层 case_id 导致 KeyError；修为统一读取 row 后六项通过（1.204 秒），并覆盖指标被篡改的拒绝路径。
- `python3 -m src.audit_results --out results/offline_s3_final/audit.json`：最终通过，22.564 秒；25200 事件、7200 候选、1242 失败身份匹配，28447 轮轨迹、20204 次保存计划重新原始约束检查通过，0 solver / 0 API 调用。首次审计只读 B0 身份时的错误已修；独立复审又构造只有 OBJECTIVE_MISMATCH 的反例，修正为分别重放约束与记录不可重放的声称数后复跑通过，未改变评测结果。
- 最终 `python3 -m unittest discover -s tests -v`：82 项通过，6.709 秒（前一次完整复审也是 82 项通过，4.727 秒；最后复跑由审计反例修复触发）。
- 独立只读产物复核：gzip/CSV 每字段差异 0、588 汇总指标单元和 189 行字段表全部一致；七条件各 600 个 holdout seed 覆盖与表述数精确匹配，候选仅含 validation，开发证据仅含 development。未为审计重跑 solver 或模型。
- 本次未追加真实 API 调用。既有 `results/api_smoke_s3.json` 保留一次成功连通记录：gpt-6.1-sol，15.068 秒，3984 输入 / 269 输出 tokens、schema_valid=true；S3 累计冒烟为 1 次，未超过 3 次上限。没有运行 env/printenv、没有输出或写入真实密钥/认证头。

### 遗留问题与下一段边界

- B1/B2/B3/B4 是模板 mock 的机制验证；真实模型全量成绩、后续 API 失败迭代及双实现对比由协调者后续安排。本段无阻塞项，不需要重做旧留出集。
- 最终存档保留 final evaluator 重算的目标，但未保存原 solver claimed objective；其中 1417 次 OBJECTIVE_MISMATCH 的原声称不可独立重放。审计明确单列该数量，重放约束反例与重算目标，不宣称复核全部原目标声称。
- 新目录保护只防覆盖，不是跨目录 seed 使用登记器；复现同一输入是回放，不能算新的盲测。旧数据暴露偏差保留，不删除历史。
- 模板、4–8 任务/2–3 资源/时域 ≤12 的边界及单资源过载式不可行样例限制沿用既有设计。无解判断统一停止，错误无解不通过隐藏 oracle 标签反馈修复。
# S4：深度加码与文档定稿（2026-12-13）

### 交付物

- `src/mutation_check.py`、`tests/test_mutation_regressions.py`：在仓库内隔离副本对 solver / checker / constraint_normalizer 做 41 个单点变异；新增 14 项边界回归，覆盖预算边界、可行 incumbent、bool 类型、区间交集、重复引用和 oracle 元数据。
- `results/mutation_before.json`、`results/mutation_after.json`、`results/mutation_report.md`：保存替换片段、源码与 runner 哈希、首个失败/异常、等价存活分析和复跑口径。
- `src/verify_replay.py`、`tests/test_verify_replay.py`、`results/s4_replay_verification.{json,md}`：对 S3 正式档案和 S4 同输入回放逐记录核对。
- `src/security_scan.py`、`tests/test_security_scan.py`、`results/security_scan.json`：扫描普通文本与解压 gzip 的常见密钥形态，只输出规则、路径和行号，不读取环境值或保存匹配文本；测试中的形态均为明确标注的样本伪造值。
- README 中英文四段式、`docs/01–04`、`docs/tutorial.md`、`TEACHING.md`、`LEARNING_CHECK.md` 已定稿；API 全量数字、十次重复和三轮迭代均保留“待全量实测回填”占位。
- 清理 `__pycache__` / `.pyc` / 临时变异与扫描目录；`.env.example` 仅保留 `OPENMINDS_API_KEY=`，`.gitignore` 覆盖凭据、缓存、构建和临时文件。

### 运行命令与真实结果

- `python3 -B -m src.mutation_check --phase before` 与 `--phase after`：before 30 项核心测试，41 个变异中 21 killed、17 survived（含 2 个等价）、3 个异常；after 44 项测试，39 killed、2 个等价存活、0 个异常。原始杀死率由 51.22% 提升到 95.12%；排除已证明等价变异后为 39/39 = 100%。before / after 总耗时分别为 85.560 / 28.797 秒，`production_sources_unchanged=true`，两阶段生产源码与 runner / 核心测试哈希一致。
- 变异补测后新增边界断言，未修改生产 solver、checker 或 normalizer；两项存活变异是整数下界的等价写法和严格重叠预筛的等价写法，报告保留其证明，不把调整后 100% 宣称为全代码覆盖。
- 通过隔离临时目录运行 `python3 -B -m unittest discover -s tests -v`：105 项通过，6.635 秒；结果保存于 `results/unittest_s4.txt`。
- `PYTHONDONTWRITEBYTECODE=1 python3 examples/run_agent_loop.py`：固定 smoke 真实轨迹首次错误目标被 `END_MISMATCH` / `OBJECTIVE_MISMATCH` 捕获，一轮修复成功，目标 27、245 个搜索节点。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_s4_replay`：同输入回放 1200 例 / 3600 表述，25200 主事件、7200 候选、1242 最终失败，耗时 236.280898871 秒、峰值 RSS 135616 KiB、API 0、启用 skill 0。
- 两份档案分别运行 `src.audit_results`：各有 25200 主事件、7200 候选、1242 失败，28447 轮轨迹、20204 次保存计划复验通过，solver / API 调用均为 0；S3 与 S4 稳定字段合计 60779 条比较，差异 0。审计保留 1417 次历史 `OBJECTIVE_MISMATCH` 原 claimed objective 未存档的限制。
- `python3 -B -m src.security_scan --out results/security_scan.json`：最终扫描通过；没有未标注密钥形态、不可读文件或二进制审查项。扫描只记录规则和位置，不输出匹配值。

### 遗留问题与边界

- 评测表仍是 mock 驱动的离线证据；真实 API 全量实测、每组至少十次重复、三轮失败迭代及双实现比较由协调者后续统一执行，文档没有预填数字。
- 正式 1200 实例的 10% 独立穷举抽检尚未完成；现有 100 个独立小夹具与 1000 例 benchmark 已在教程和学习检查中明确不能冒充该抽检。
- 输入、模板、规模与不可行样例范围沿用 S1–S3 设计；历史 `results/offline_s3/` 的六个 smoke 暴露 holdout seed 与 post-hoc 敏感性表继续保留并标明限制。
- 本段没有读取 B 版目录，没有修改设计稿、任务书或仓库外进度文件，也没有执行真实 API 请求。

## R1：A 版对抗审查（2026-12-13）

### 交付物与结论

- 新增 docs/reviews/adversarial-1.md：逐项写明严重度、证据、复现命令、影响边界和建议修法；包括已证实问题与没有发现问题的审查项。
- 新增 results/review-repro/ 反例脚本、结构化输出、105 项 unittest 输出、全量离线矩阵复跑、存档审计与 13 类回放比较。评测结果只用于确认可复现性，不替换首次正式成绩，也没有据 holdout 调整 skill。
- 发现 6 项实现边界问题：parse micro-F1 把单元素 list 与 scalar 混为一谈；存档 audit 可接受与 trace 矛盾的 final_pass；合法的零-gap validation 集会令 evaluator 异常退出；加载器允许不同拆分重复约束内容（当前公开数据实际去身份重复数为 0）；SSE 的 socket timeout 不限总请求时长；穷举 oracle 的候选乘积保护在空域时失效。没有证据表明这些问题改变了当前正式主表结果。
- 运行时发现这不是 Git 仓库（git status --short exit 128），没有执行 Git 操作。没有读取 B 版目录；没有修改实现、测试、数据、任务书或设计依据。

### 本段命令与真实结果

- TMPDIR 指向 results/review-repro/tmp 后执行 python3 -B -m unittest discover -s tests -v，标准输出与错误写入 results/review-repro/unittest.txt：105 项通过，14.679 秒。
- python3 -B -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/review-repro/offline_replay：1200 案例，25,200 事件、7,200 validation 候选、1,242 最终失败；235.398 秒、峰值 140,860 KiB、API 0。全量同输入回放，不是新盲测。
- python3 -B -m src.audit_results --out results/review-repro/original_audit.json：原始档案审计通过，20,204 个保存计划重验通过；28,447 trace attempts；0 solver / API 调用。
- python3 -B -m src.audit_results --results results/review-repro/offline_replay --input examples/cases_s3_final_1200.jsonl --out results/review-repro/replay_audit.json：回放档案审计通过，20,204 个保存计划重验通过；28,447 trace attempts；0 solver / API 调用。
- python3 -B -m src.verify_replay --reference results/offline_s3_final --replay results/review-repro/offline_replay --input examples/cases_s3_final_1200.jsonl --out results/review-repro/replay_verification.json：13 类归档差异记录共 0；计时成本分别保留，不用于成绩比较。
- python3 -B results/review-repro/metrics_archive_check.py：通过、issues=[]；独立重算正式档案和回放各 546 个聚合值、376,800 个事件/轨迹字段及 189 行字段级汇总，无不一致；中英文 README 各 56 个主表数字、docs/04 主表 70 个数字及 TEACHING / mutation / benchmark 报告核对通过。
- python3 -B results/review-repro/solver_independent_crosscheck.py --random-count 500 --formal-count 120：500 随机小例与正式集抽样 120 例的状态、目标值全匹配，8.193 秒。
- python3 -B results/review-repro/metrics_audit_contradiction.py：临时基线和篡改后 audit 都 passed，但最后 trace success=false、无计划且无解识别，事件 row 却是 final_pass=true。
- python3 -B results/review-repro/metrics_typed_fields.py：scalar 资源资格和 predecessor payload 得到 parse F1 / exact 1.0；normalizer 对资源字段返回 TYPE_LIST。
- python3 -B results/review-repro/metrics_zero_gap_run.py：合法六例数据加载成功，评测抛出 validation gap denominator must be positive。
- python3 -B results/review-repro/metrics_duplicate_constraint_guard.py：validation seed 2 与 holdout seed 3 的同约束 fixture 被 load_cases 接受；现有三份生成数据集实际 semantic duplicate 为 0。
- python3 -B results/review-repro/adapter_timeout_repro.py：loopback SSE 配置 timeout=0.1 秒，keepalive 条件下约 0.87 秒后完成，超时无错误；未读真实 key，API 0。
- python3 -B results/review-repro/solver_exhaustive_guard.py：solver 用 1 节点、约 0.00056 秒证明无解；独立穷举子进程超过 2 秒被 watchdog 停止。
- python3 -B -m src.security_scan --out results/review-repro/security_scan.json：174 文本文件及 6 gzip，0 个凭据形态命中、0 不可读文件、0 Python cache 文件；扫描不读取环境值，规则覆盖边界见报告。
- 以上临时反例命令均退出成功并将预期观察写入各自 JSON；正式 S3 输入、正式结果目录和实现代码均未改动。

### 遗留问题

- 六项发现待实现方按优先级修复后复审；本 R1 只记录问题，不直接改实现。
- 真实 API 全量、每组至少十次重复、三轮 API 失败迭代和双实现对比仍待协调任务；本段没有读取或打印密钥。
- 本次独立 120 例 oracle 检查用于审查标签，不是 Agent 性能评测、不做 skill 选择；其他新拆分的最终性能盲测仍须单独预注册。

## F1：修复 R1 对抗审查发现（2026-12-13）

### 交付物

- 修复 `src/audit_results.py`：从 trace 和原始约束核对事件汇总、首末计划状态、修复轮次、token / 节点 / API 汇总、失败分类与失败清单；保留对旧 B0 部分排程轨迹格式的兼容。
- 修复 `src/evaluator.py`：解析 micro-F1 保留列表字段类型；`load_cases` 按不含身份字段的规范约束指纹拒绝重复案例。
- 修复 `src/skill_store.py`：接受零 gap validation，明确记录 `objective_gap_comparable=false`，并让不可比较的候选不晋级但继续冻结。
- 修复 `src/agent_adapter.py`：为 OpenMinds SSE 请求设 monotonic 总截止时间，并按剩余时间设置 socket 读取上限。
- 修复 `src/exhaustive_oracle.py`：任一任务候选域为空时立即证明无解。
- 在 `tests/test_evaluator.py`、`tests/test_agent_adapter.py`、`tests/test_solver.py` 增加六类回归；在 `docs/reviews/adversarial-1.md` 逐条记录处理与理由。README 中英文、`docs/02_reproduction.md` 同步修订。
- 新增完整实跑目录 `results/offline_f1_replay/`、审计输出 `results/offline_f1_replay/audit.json`、回放比较 `results/f1_replay_verification.json` 和全量测试输出 `results/unittest_f1.txt`。

### 命令与真实结果

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v > results/unittest_f1.txt 2>&1`：最终全量复跑 110 项通过，5.963 秒。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_f1_replay > results/offline_f1_stdout.json 2> results/offline_f1_stderr.txt`：1200 案例、25200 主事件、1242 最终失败、启用 skill 0；172.532790508 秒、峰值 RSS 140988 KiB、API 0。分数 / 分母与首次正式档案一致；逐条件新 p95 见 `results/offline_f1_replay/comparison.md`。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.audit_results --results results/offline_f1_replay --input examples/cases_s3_final_1200.jsonl --out results/offline_f1_replay/audit.json > results/offline_f1_audit_stdout.json 2> results/offline_f1_audit_stderr.txt`：passed；25200 事件、7200 validation 候选、1242 失败、28447 trace attempts、20204 保存计划重验；solver / API 0。另记录 1417 个历史目标不匹配声称没有保存原声称值，无法逐项复演该声称。审计实耗 44.967874546 秒。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.verify_replay --reference results/offline_s3_final --replay results/offline_f1_replay --input examples/cases_s3_final_1200.jsonl --out results/f1_replay_verification.json > results/f1_replay_verification_stdout.json 2> results/f1_replay_verification_stderr.txt`：13 类产物比较报告 2 条不同记录、12 个字段差异；全部来自新加的 `objective_gap_comparable` validation / skill 元数据字段（4 个候选各在决策与存档两处出现），事件分数、指标分母和其他稳定字段一致。命令因这些有意的 schema 差异返回状态 failed；报告中没有隐藏该结果。比较报告把计时字段作为易变值排除。
- 对抗回归专门验证：row 与 CSV 同步伪造 `final_pass=true` 但 trace 末轮仍失败时，审计拒绝；标量冒充单元素列表时 exact=0 且出现 FP/FN；seed 2 validation / seed 3 holdout 重复约束被拒绝；零 gap 完整小评测完成且不晋级；loopback 持续 keepalive 在总 deadline 到期后返回 `TOTAL_TIMEOUT`；七个 24 项候选域加一个空域立即得到 `PROVEN_INFEASIBLE`、完整排程数 0。

### 遗留边界

- 真实 API 全量、每组十次重复、三轮 API 失败迭代、双实现对比仍待协调执行；本段只测本机 loopback 与离线 mock，没有读取真实 key 或调用 API。
- 存档历史没有保存 solver 原始 claimed objective；1417 个 `OBJECTIVE_MISMATCH` 仍只能核对独立目标与反例记录，不能重演原始声称。
- README 主表保留首次正式评测计时；F1 同输入复跑的运行时间、内存和逐组 p95 单独留档，不把复跑误称为新盲测。
- 本段未读取 B 版目录，未修改仓库外设计稿、任务书或进度文件。

## F1：平台中断后续跑收尾（2026-12-13）

### 续跑盘点

- 按恢复说明复查 `docs/reviews/adversarial-1.md`、源码、回归测试和已有 `results/offline_f1_final/` 产物。六项修复及针对性回归均已在当前工作区；前一轮留下了 110 项测试记录、F1 评测/审计/回放产物及逐条处理说明。本次保留旧产物，使用新目录执行最终复跑。
- 阅读 `/home/hatch/workspace/x-to-github/三项目设计.md` 第 24–166 行和 `/home/hatch/workspace/x-to-github/proofloop-agent-开发任务书.md`；范围以设计文件为准。本次没有访问 `../proofloop-agent-b/`。
- `git status --short`：失败，当前目录不是 Git 仓库；没有执行 Git 操作。

### 命令与真实结果

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v > results/unittest_f1_resume.txt 2>&1`：110 项通过，6.398 秒。包含审计汇总篡改、typed-list、跨 split 重复、zero-gap validation、SSE 总时限和空候选穷举六类回归。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_f1_resume > results/offline_f1_resume_stdout.json 2> results/offline_f1_resume_stderr.txt`：成功；1200 案例、25,200 主事件、1,242 最终失败、7,200 validation 候选事件、启用 skill 0；耗时 202.270270661 秒、峰值 RSS 140,952 KiB、真实 API 调用 0。输入 SHA-256 为 `2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b`。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.audit_results --results results/offline_f1_resume --input examples/cases_s3_final_1200.jsonl --out results/offline_f1_resume/audit.json > results/offline_f1_resume_audit_stdout.json 2> results/offline_f1_resume_audit_stderr.txt`：passed；25,200 事件、7,200 候选、1,242 失败、28,447 trace attempts、20,204 保存计划重验；指标与档案相符，solver / API 调用均为 0。审计耗时 57.50962128 秒。另记录 1,417 个历史 `OBJECTIVE_MISMATCH` 原声称未保存、不可逐项复演的限制。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.verify_replay --reference results/offline_f1_final --replay results/offline_f1_resume --input examples/cases_s3_final_1200.jsonl --out results/f1_resume_replay_verification.json > results/f1_resume_replay_verification_stdout.json 2> results/f1_resume_replay_verification_stderr.txt`：passed；13 类产物、稳定字段差异 0。新跑与已存在的 F1 档案一致。与更早 S3 旧档比较的 2 条记录 / 12 个字段差异仍仅为新增 `objective_gap_comparable` 标记，记录在 `results/f1_replay_verification.json`。
- 双语 README 的 F1 续跑说明已更新为本次实际耗时、RSS、审计和稳定字段比较结果；首次正式留出主表仍保留其原始数字，并将续跑标为同输入复现而非新盲测。`docs/reviews/adversarial-1.md` 末尾追加六项逐条复核状态。

### 遗留问题

- 六项审查发现均已修复并有回归；当前没有待补实现或待跑验证。API 全量、每组至少十次重复、三轮 API 失败迭代及双实现比较仍属于后续协调范围。
- 没有运行 `env` / `printenv`，没有读取、输出或写入真实密钥；没有调用真实 API。

## R2：对抗复审续跑完成（2026-12-13）

### 交付物与范围

- 重写 `docs/reviews/adversarial-2.md`，逐项复核 R1 六项修复，并记录新发现：oracle 标签可改写、循环 typed `Instance` 绕过规范化，以及 skill 晋级对比不同 gap 分母。
- 新增纯合成门槛复现 `results/review-repro/skill_gap_denominator.py` 及其运行输出 JSON。复现脚本不调用 API、不读凭据；没有修改实现或测试代码。
- 复审开始前读取设计文件项目一第 24–166 行和开发任务书；本段仅检查当前项目，未读取或参考 B 版。未修改设计文件、任务书或仓库外进度文件。

### 运行命令与结果

- `python3 -B results/review-repro/metrics_audit_contradiction.py`：exit 0；篡改汇总被 audit 以 `event summary differs from trace: final_pass` 拒绝。
- `python3 -B results/review-repro/metrics_typed_fields.py`：exit 0；标量资源 / 前置字段 exact=0，parse F1=0.9354838709677419，normalizer 返回 `TYPE_LIST`。
- `python3 -B results/review-repro/metrics_duplicate_constraint_guard.py`：exit 0；跨 split 同规范约束被 loader 拒绝。
- `python3 -B results/review-repro/metrics_zero_gap_run.py`：exit 0；6 案例 / 90 事件完整完成，零 gap validation 不晋级且冻结成功。
- `python3 -B results/review-repro/adapter_timeout_repro.py`：exit 0；loopback keepalive 请求配置 0.1 秒总时限，实测 0.101146 秒后以 `TOTAL_TIMEOUT` 返回；真实 key 读取与 API 调用均为 0。
- `python3 -B results/review-repro/solver_exhaustive_guard.py`：exit 0；七个大域加末尾空域立即证明无解，0 个完整排程，主 solver 1 节点。
- `python3 -B results/review-repro/oracle_label_tamper.py`：exit 0；保留约束 SHA-256 更换 seed 3 oracle 标签后，loader 接受 fixture，13 条事件全部记为 `UNKNOWN_BUDGET`。
- `python3 -B results/review-repro/solver_instance_cycle.py`：exit 0；dict 输入被 `PRECEDENCE_CYCLE` 拒绝，循环 `Instance` 在 0.01 秒 solver 预算下超过 1 秒 watchdog。
- `python3 -B results/review-repro/skill_gap_denominator.py`：exit 0；合成同 manifest / n / run seeds 下，baseline 通过率 / gap / gap_count 为 0.80 / 0.50 / 80，候选为 0.85 / 0.4235294117647059 / 85，门槛晋级；共同成功的 60 例平均 gap 从 0.3333333333333333 恶化到 0.6。此为门槛复现，不是正式指标。
- `python3 -B -m unittest discover -s tests -v`：110 项通过，8.306 秒。
- `python3 -B results/review-repro/metrics_archive_check.py`：通过、`issues=[]`；核对正式和回放产物、README 各 56 个数字、`docs/04_evaluation.md` 70 个数字、文档声明、benchmark 与变异报告；正式 / 回放每份核对 546 个聚合单元、376,800 个 trace / row 字段、189 行解析字段统计。三份案例集合身份无关的规范约束重复数为 0。
- `git status --short`：exit 128，当前路径未被 Git 识别为仓库；未进行 Git 操作。

### 遗留问题

- R2 新发现的三项均未修复，留待后续实现段处理。复现使用自定义合成边界数据；没有证据表明正式数据或已发布主表已因此改变。
- 本段没有运行正式 holdout 或真实 API；全程没有执行 `env` / `printenv`，没有读取、输出或保存真实密钥。

## F2：修复 R2 三项中严重度发现（2026-12-13）

### 范围与交付

- 项目读写限定当前 `proofloop-agent/`；未访问 `../proofloop-agent-b/`，未读取仓库外依据。初始 `git status --short` 返回 exit 128（当前目录不是 Git 仓库），未再执行 Git 命令。未运行 `env` / `printenv`、真实 API 或读取真实密钥。测试临时目录统一设为当前目录的 `results/f2_tmp/`，使用 `-B` / `PYTHONDONTWRITEBYTECODE=1` 避免字节码写入。
- #7：新增 `src/oracle_integrity.py`，源码固定两份已发布输入的完整可信 SHA-256。`load_cases` 读取同一份 bytes 计算摘要并解析；自定义数据从中性原始约束独立求解，核对状态、最优值、可行性和 proof。旁文件自行重算的 hash 不能认证标签，篡改 oracle 不会再悄悄更换分母。新增 `tests/test_oracle_integrity.py` 12 项回归。
- #8：`normalize_instance` 统一重新校验直接构造的 `Instance`，solver / oracle / EDF / checker 均调用；solver 拓扑无法推进时立即抛 `PRECEDENCE_CYCLE`。新增 3 项回归覆盖子进程 watchdog、9 类非法 typed 输入 × 5 入口、有效 typed/dict 结果一致。
- #9：`SkillStore.evaluate` 与 evaluator 组合门槛统一调用 `compare_validation_runs`。所有 run 附完整身份全集（含 null gap）；共同非 null 身份才进入配对 gap。缺逐例证据、任一次共有集为空则不可比较、不晋级，伪计数/均值/身份直接拒绝。新增 5 项 skill 回归，并补 evaluator 集成断言。
- 三个 `results/review-repro/` 原复现脚本已改为验证修复，输出 `fix_verified=true`。#9 新 fixture 采用一致的 100 身份（65 共同 + 15 仅基线 + 20 仅候选），修正原 60+20+25 需要 105 身份的计数矛盾。
- 新增全量 `results/offline_f2_replay/`、原始比较 `results/f2_replay_verification.json`、独立验证脚本及结果 `results/f2_artifact_check.py/.json`，并将两种检查结果说明写入 `results/f2_replay_verification.md`。双语 README、docs/02–04、data_contract、agent_loop 已同步；`docs/reviews/adversarial-2.md` 末尾逐条追加处理结果。

### 命令与真实结果

下列测试命令均设置 `TMPDIR=/home/hatch/workspace/x-to-github/proofloop-agent/results/f2_tmp`，并使用 `python3 -B` 或 `PYTHONDONTWRITEBYTECODE=1`。

- `python3 -m unittest discover -s tests -v > results/unittest_f2.txt 2>&1`：130 项通过，9.200 秒（F1 为 110 项）。oracle、typed input、skill 的新增测试共 20 项，原有回归均通过。evaluator 集成另跑 9 项通过，1.910 秒，输出 `results/unittest_f2_integration.txt`。
- `python3 results/review-repro/oracle_label_tamper.py > results/f2_oracle_repro_stdout.json`：exit 0；6 个原始 custom 通过，缺 proof UNKNOWN / 完整伪 proof UNKNOWN / 错 optimum / 伪 feasibility 全部拒绝，保持同约束摘要，评测在创建产物前失败，`fix_verified=true`。
- `python3 results/review-repro/solver_instance_cycle.py > results/f2_cycle_repro_stdout.json`：exit 0；dict 和 typed 同为 `PRECEDENCE_CYCLE` / `$.tasks`，1 秒 watchdog 未触发，`fix_verified=true`。
- `python3 results/review-repro/skill_gap_denominator.py > results/f2_skill_repro_stdout.json`：exit 0；80%→85% 成功率、aggregate gap 0.458333→0.382353，但共同 65 例 gap 1/3→0.5，晋级被拒绝；等计数不相交、缺证据均不晋级，良性改善可晋级，七项检查全部为真，`fix_verified=true`。
- `python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_f2_replay > results/offline_f2_stdout.json 2> results/offline_f2_stderr.txt`：exit 0；1200 例 / 3600 表述、25200 主事件、7200 候选事件、1242 最终失败、启用 skill 0；200.554029183 秒、峰值 RSS 151964 KiB、API 0。输入验证另记 0.460562577 秒；完整输入摘要仍为 `2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b`，认证方法 `pinned_dataset_sha256`，1200 例 oracle 重验 solver 0。
- 本次 holdout 成绩、gap 分母与 F1/首次正式一致：B0 最终 73.33%、gap 16.41%；B1 81.50%；B2/B3 98.22%、repair 90.39%、有效计划 gap 0%；B4 0% / 10% / 25% 为 100% / 99.33% / 98.22%。B2/B3 有效 gap 仍为 1384 / 1413（missing 29）。候选成功率增益 +0.2222 / +0.0000 / +0.5000 / +0.6667pp；每候选和空组合的共同分母 425 / 421 / 427、双方配对 gap 0。空冻结 snapshot hash 仍为 `ed66c3ea0d1c81b549f9cf075fa0bff6937703a97b112e62a7216668633904ef`。新逐组 p95 保存在本次 comparison；README 首次主表保留。
- `python3 -m src.audit_results --results results/offline_f2_replay --input examples/cases_s3_final_1200.jsonl --out results/offline_f2_replay/audit.json > results/offline_f2_audit_stdout.json 2> results/offline_f2_audit_stderr.txt`：exit 0 / passed；25200 事件、7200 候选、1242 失败、28447 次 trace、20204 个保存计划重验，65.784188961 秒，solver / API 0；保留 1417 个历史目标声称未存档的限制。
- `python3 -m src.verify_replay --reference results/offline_f1_resume --replay results/offline_f2_replay --input examples/cases_s3_final_1200.jsonl --out results/f2_replay_verification.json > results/f2_replay_verification_stdout.json 2> results/f2_replay_verification_stderr.txt`：exit 1 / failed，如实留档。13 类产物仅 3 个元数据记录有差异，共 117 字段：skills 72、skill_validation 43、manifest 2，来自新增逐例 gap、配对分母与均值、组合决定、oracle 认证与方法字段；另外 10 类事件、指标、分母、失败等稳定字段全部相同。新增输入验证耗时列入易变成本排除；其他原比较字段未隐藏。
- `python3 results/f2_artifact_check.py`：exit 0 / passed，6.179378963 秒；先核对 raw 报告 26 个原始产物 hash 未过期，再确认 10 类产物 / 60776 条稳定记录差异 0；独立读取新档 25200 主事件和 7200 候选，核对 5 个决定、30 份 run / 18000 条 samples 的身份、gap、共有分母、均值与门槛。显式验证新增元数据后，既有字段及冻结快照完全一致，非预期差异 0；原始 failed=3 条 / 117 字段仍保留在报告。
- `python3 -B results/review-repro/metrics_archive_check.py > results/f2_metrics_archive_stdout.json 2> results/f2_metrics_archive_stderr.txt`：exit 0 / passed、`issues=[]`；正式与 S4 每份 546 个聚合单元、376800 个 trace/row 字段、189 行解析统计均一致，双语 README 各 56 个主表数字通过，跨文件规范约束重复为 0。
- `python3 -m src.security_scan --out results/f2_security_scan.json > results/f2_security_scan_stdout.json`：exit 0 / passed；扫描 277 个文件、14 个解压归档，findings / unreadable / binary 均为空；未读取环境变量值，未记录匹配正文。

### 边界

- 自定义 proof 使用生成契约默认 500000 节点 / 2 秒；独立重验使用自身固定 500000 节点 / 60 秒，重验 wall timeout 拒绝加载，不能降级成可信 UNKNOWN。wall-time-only 的 custom UNKNOWN 须重新生成标签或经审查固定完整数据摘要。两份已固定输入审计仍为 solver 0，自定义审计将如实记录 oracle 重验次数。
- `paired_seed_differences.csv` 是报告用各自成功子集的 gap 差；skill 门槛证据以 `skill_validation.json` 中共同身份的配对统计为准。
- 本次为已公开同输入回归复跑，不是新盲测，也未据 holdout 调 skill；API 全量与双实现比较仍属后续协调范围。

## F3：修复 skill 请求投影与晋级证据审计（2026-12-13）

### 实现与回归

- `src/agent_adapter.py`：OpenMinds 请求只序列化 skill 的 `strategy`、`prevent_errors`、`advice` 和 `applicable_conditions`。validation 成绩、逐例身份、门槛决定和内部记录字段继续留在本地 SkillStore / `skills.json`。新增 poison skill 请求正文回归；`tests/test_skill_store.py` 也断言冻结、检索仍保留逐例 validation 审计证据。
- `src/evaluator.py`：候选验证事件增加 `validation_group` 与 `validation_skill_ids` 标识；逐候选决定写入稳定 `skill_id`；无论合并候选是否通过，均保存它的三次完整验证 trace。
- `src/audit_results.py`：从 development trace 重建候选定义；重验主档案中的 baseline validation runs、个体及合并候选的 source / trace / row、实际携带的 skill ID、完整身份覆盖和 repeat；从归档行重建逐例样本、运行指标和晋级门槛，并与 `skill_validation.json`、skill records、冻结集合交叉核对。`status=passed` 现在同时要求 `skill_validation_verified=true`。
- 更新 `results/review-repro/r3_skill_evidence_audit.py` 与输出 JSON：12 案例、180 主事件、54 候选事件、2 个个体决定；干净档案通过，删 trace、缺候选事件、篡改逐例 gap 三种归档均被拒绝，`audit_rejects_each_tamper=true`，API 0。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v > results/unittest_f3.txt 2>&1`：132 项通过，15.714 秒。包含请求 poison / 投影、证据仍在审计存储、个体及合并候选 trace/覆盖/门槛破坏回归。

### 全量离线复评与审计

- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_f3_replay > results/offline_f3_stdout.json 2> results/offline_f3_stderr.txt`：exit 0；1200 案例 / 3600 表述，25,200 主事件、1,242 失败、9,000 候选事件（7,200 个体候选 + 1,800 合并候选），0 个启用技能；耗时 186.331 秒、峰值 RSS 151,664 KiB、API 0。输入摘要 `2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b`，solver 0。
- Validation 四个候选增益均未达 +5pp，合并门槛也未通过；冻结启用集合仍为空。Holdout 指标与 F2 一致：B0 最终通过率 73.33%、平均 gap 16.41%；B1 81.50%；B2/B3 98.22%、修复成功率 90.39%；B4 错误率 0% / 10% / 25% 为 100% / 99.33% / 98.22%。这是同一公开输入复评，不是新盲测。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.audit_results --results results/offline_f3_replay --input examples/cases_s3_final_1200.jsonl --out results/offline_f3_replay/audit.json > results/offline_f3_audit_stdout.json 2> results/offline_f3_audit_stderr.txt`：exit 0 / `passed`，`skill_validation_verified=true`；重建开发候选定义并核验验证组 skill ID；25,200 主事件、9,000 候选、28,447 主 trace attempts、10,420 候选 trace attempts、27,380 个计划重验；耗时 63.220 秒，solver / API 均 0。审计保留 1,925 个目标不匹配声称未保存原声称值、不可逐项复演的计数。
- 只访问当前 `proofloop-agent/`；未读取 `../proofloop-agent-b/`，未运行 `env` / `printenv`，没有读取、输出或落盘真实密钥，也没有发起真实 API 请求。

## F4：双实现合并与 R4 两项修复（2026-12-13）

### 范围与实现

- A 是协调者确定的主线；只读检查 `../proofloop-agent-b/`，只写当前 A 目录。未运行 `env` / `printenv`，未读取或落盘真实密钥，没有发起真实 API 请求。API 调用仅从环境变量 `OPENMINDS_API_KEY` 读取的约束未改；本次离线评测调用数为 0。
- 新增 `docs/dual_implementation_comparison.md`：引用两版归档比较设计、样本与事件规模、mock 故障和修复语义、指标分母、测试 / 对抗审查轮次、离线成本和质量边界。明确 A/B 成功率不可直接横比，并记录 A 被选为主线的依据及 B 的长处。
- 修复 adversarial-4 #12：`_project_prompt_skill()` 将 `applicable_conditions` 重建为固定 schema，只保留整数版本 1 和非空字符串 `template_ids` 列表；嵌套 validation / 任意未知键不会进入请求，非法 schema 整体省略。
- 修复 adversarial-4 #13：controller 和 B0 trace 分开保存 `claimed_objective` 与 final evaluator 的重算 `objective`。audit 以存档 claim 重验原始约束和 runtime checker 的完整 violation 集；缺失 / 非整数 claim、伪造 `OBJECTIVE_MISMATCH` 被拒绝。真实 claim mismatch 可被逐条重验，`skill_validation_verified=true` 仍要求全部技能 validation trace 通过该检查。
- 移植 B 的两项长处并新增回归：① 依据 B `results/review-repro/reproduce_findings.py::verify_hidden_constraint_poison_invariance` 的分别派生 raw / poison context、对比 feedback 和 trace 方法，在 A 对 oracle 评分元数据做独立 poison 差分；因 A 的 source violation ID 是修复反馈的一部分，测试不声称改动 source constraints 后 feedback 仍应相同。② 依据 B `tests/test_f1_pairing.py` 与 `src/reporter.py::_seed_pairs` 的分母报告方式，A 的 `paired_seed_differences.csv` 为 B2/B3 每 seed 列出 gap eligible、实际分母、missing；新增无解与 null gap 边界测试。B 旧 poison 单测已在 B 的 R3 报告标注变量未接入循环，因此没有复制该缺陷。
- 更新 `results/review-repro/r4_skill_projection_nested_condition_fixed.json` 与 `r4_objective_mismatch_gate_fixed.json`，均只用合成数据，脚本报告 `real_api_calls=0`。

### 全量验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v > results/unittest_merge_final.txt 2>&1`：135 项通过，15.784 秒。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_merge_replay_final > results/offline_merge_final_stdout.json 2> results/offline_merge_final_stderr.txt`：exit 0；1200 案例 / 3600 表述，25200 主事件，9000 候选事件（7200 个体 + 1800 合并），1242 最终失败，0 启用技能；191.781090115 秒、峰值 RSS 152188 KiB、API 0。输入摘要为 `2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b`。B2/B3 holdout 最终成功率仍为 98.22%；gap 有效 / OPTIMAL / missing 为 1384 / 1413 / 29，B1 为 1109 / 1413 / 304。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m src.audit_results --results results/offline_merge_replay_final --input examples/cases_s3_final_1200.jsonl --out results/offline_merge_replay_final/audit.json > results/offline_merge_audit_stdout.json 2> results/offline_merge_audit_stderr.txt`：exit 0 / passed，`skill_validation_verified=true`；28447 主 trace attempts、10420 candidate trace attempts、27380 个计划重验，1925 个 `OBJECTIVE_MISMATCH` 声称已重验；耗时 57.957607257 秒，solver / API 均 0。
- 一次早期 merge replay 留在 `results/offline_merge_replay/`，它在 compact failure trace 加入目标值字段之前生成；最终数字与审计结论以 schema 完整的 `results/offline_merge_replay_final/` 为准。
- 双语 README 与 `docs/04_evaluation.md` 已同步测试、复跑和审计结果；`docs/02_reproduction.md` 的默认审计命令现指向最终归档。与首次正式 holdout 相同，本次是公开固定输入回归复跑，不是新盲测，也未用 holdout 调整 skill。

## API 迭代前基线续跑（2026-12-13）

- 运行前检查已有 `docs/api_evaluation_protocol.md`，其中已固定 36 例 holdout 分层样本、seed、B1/B2/B3、10 次重复、指标、缺失 usage 规则和连续 8 个系统错误停止阈值。已有 pilot 6 个事件；`python3 -m src.api_evaluator --phase pilot --workers 3 --retry-limit 2` 检查后 pending=0，没有重发 pilot 请求。
- 恢复 `python3 -m src.api_evaluator --phase full --workers 8 --retry-limit 2`：读取既有 562 个唯一终态键，运行其余 518 项；最终 1080 / 1080 个键完成（B1/B2/B3 各 360，每个 repeat 各 36），事件重复 0，`run_status.json` 为 `blocked=false`。并发上限 8；每请求最多两次重试。
- 真实 API 共 1083 次 HTTP 尝试，累计收到 SSE 完成 usage 的 input 4,308,120、output 307,731 tokens；usage 完整 1077 / 1080 个案例运行。观察到 3 个 `TOTAL_TIMEOUT` 瞬时错误并经重试完成，最终解析/修复失败均为 0。B1 / B2 / B3 最终通过率均为 100%；解析 F1 分别为 1.0000 / 0.9999 / 1.0000，平均延迟 10.7766 / 10.9074 / 10.7749 秒。无首轮失败案例进入修复，故 B2/B3 修复成功率无适用分母。完整 repeat 均值、样本标准差、token 与失败类别见 `results/api_baseline/summary.md`、`summary.csv`、`failure_analysis.md`。统计只描述预登记的 36 例 holdout 子集，不外推到完整 holdout。
- 修正 `src/api_evaluator.py` 的 token 均值分母，只纳入 usage 完整的运行；从已有事件日志离线重生成 summary，无新增 API 请求。README 现将真实 API 表与 mock 表分开，并链接协议与报告。全程未运行 `env` / `printenv`；密钥只由 adapter 从 `OPENMINDS_API_KEY` 读取，未写入产物或输出。

## API 迭代 1：硬表述集与提示词改动（2026-12-14）

### 样本和硬表述

- 首先读取 `results/api_baseline/failure_analysis.md` 与 `summary.md`：基线 36 例 holdout 子集、28 可行 / 8 无解；B1/B2/B3 各 360/360，最终失败 0、最终通过率均 100%；解析 F1 为 1.0000 / 0.9999 / 1.0000。基线共 1083 次 HTTP 尝试，完整 usage 1077/1080，input/output usage 为 4,308,120 / 307,731。该统计只描述固定子集。
- 新增 `results/api_iter1/generate_hard_set.py`、`transformations.md`、`transformation_manifest.json` 与 `hard_cases.jsonl`。使用固定变换 seed 20261213，复用同一 36 个 case ID 和原始约束摘要，只替换模型可见 utterance。每条表述包含同义开场、按 seed 重排任务和信息、明确标为干扰且声明不产生任务或约束的句子、以“前项完工后才能开始”呈现的隐式前置关系、每时隙 5 分钟的精确单位换算，以及阿拉伯 / 全角 / 中文数字混排。
- 36/36 例通过生成器自检：原始 canonical constraints 与 SHA-256 未变、所有时隙与分钟映射可逆、渲染出的依赖边集合与原始前置边完全相同、schema 校验通过。`transformation_manifest.json` 逐例记录源 hash、文本 hash、任务顺序和数值映射。

### 运行和结果

- 新增 `src/api_iter1.py`，沿用固定样本、B1/B2/B3 参数、controller、Responses SSE 适配器、安全错误处理、每调用最多两次重试及 8 并发上限；before / after 使用独立的逐事件 JSONL 文件并按 `(case_id, condition, repeat)` 续跑。每阶段计划 1080 次运行，结果均 1080/1080 完成；每个条件 360 次，每个 repeat 36 例，事件键无重复，before / after 键集合一致。未改动 `results/api_baseline/`。
- 改进前（prompt v1）：B1/B2/B3 最终通过率均为 100.00%；解析 F1 为 0.9999 / 1.0000 / 1.0000；每条件目标差距均为 0%。没有最终失败。唯一首轮字段差异在 B1、case `case-00200439`、repeat 7：T5 软截止 `due_time` 应为 4 槽，模型输出 3，恰与同任务 `hard_deadline` 值相同。该字段误差未影响 checker 最终通过。
- 唯一改动为 `src/agent_adapter.py` 系统提示词新增截止字段映射规则：软截止单独写入 `due_time`，硬性最迟完工单独写入 `hard_deadline`，两者同时出现时分别保留；prompt version 更新到 v2。假设是减少软 / 硬截止值串位。
- 改进后（prompt v2）：B1/B2/B3 最终通过率仍均为 100.00%；解析 F1 为 1.0000 / 1.0000 / 0.9999；B3 首轮通过率为 99.72% ± 0.88pp，首轮一个 `wrong_value` 错误经一次修复后通过。相同类别字段误差在 B3、case `case-00201105`、repeat 8 再现：T3 `due_time` 应为 6 槽，输出为 12，恰与该任务 `hard_deadline` 相同。因此假设未获支持：两轮全条件各有 1 次首轮字段错值，错误由 B1 移至 B3，未减少；B3 首轮通过率下降 0.28pp，最终通过率无变化。完整分类和逐条件数字见 `results/api_iter1/failure_analysis.md` 与 `summary.md`。
- 真实 API 尝试数：改进前 1080，改进后 1083（两次 `TOTAL_TIMEOUT` 重试及一次 B3 修复调用）；两次 timeout 均恢复，未触发停止阈值。前后 SSE input/output usage 分别为 4,578,810 / 380,323 与 4,640,792 / 379,398；usage 完整覆盖为 1080/1080 与 1078/1080。改进后 input usage 多 61,982 tokens，output usage 少 925 tokens；不把缺失 usage 补为零。
- 运行完成后按隔离 phase 标注 event prompt version（before=v1、after=v2）；不改动事件的输出、通过判定、错误或 usage 字段。离线覆盖核验全部通过：36 例变换检查、两阶段各 1080 行及唯一键、30 个 condition/repeat 单元各 36 行、prompt version 分离及 before/after 键配对。
- 密钥仍只由 `OpenMindsAdapter` 从 `OPENMINDS_API_KEY` 读取；没有运行 `env` / `printenv`，没有打印或落盘密钥。请求仍使用既定 `User-Agent: codex_cli_rs/0.164.0` 与 `originator: codex_cli_rs`。本轮生成器、汇总与事件均仅写当前目录。

## API 迭代 2：规模压力集续跑与对比（2026-12-14）

### 压力集与运行恢复

- 使用 `results/api_iter2/generate_stress_set.py` 中确定性 seed 700000–700035 的生成器和已登记清单：36 例、每例 9–12 个任务、3–4 个资源、时域 20–24，前置关系更密（共 876 条边）；27 例由精确 solver 标为 OPTIMAL，9 例标为 PROVEN_INFEASIBLE。全部明确标记 `split=stress`、`holdout=false`，不计入 holdout 指标。既有 `casegen` 已支持此范围，`tests.test_data_contract` 的 12 项通过，原 1200 例摘要由独立 audit 固定核验。
- 恢复时 before 已有 1080/1080 个唯一 `(case_id, condition, repeat)` 事件；after 已有 936/1080 个唯一事件。按键续跑仅执行 after 缺失的 144 项，B1/B2/B3 每项各 360 次，10 repeats，最大并发 8、每调用最多重试 2 次。没有重跑既有 after 事件。
- 恢复后的 after 新增 144 项，最终两阶段各 1080/1080、事件无重复，prompt 标记分别为 `scheduling-constraints-v2` / `scheduling-constraints-v3`；`run_status_after.json` 为 `blocked=false`。事件和 metrics 由 `src/api_iter2.py` 重建，完整前后比较见 `results/api_iter2/summary.md`，分类见 `failure_analysis.md`。

### 指标与观察

- 改进前 B1/B2/B3 的解析 F1 为 1.0000 / 1.0000 / 0.9982；首轮通过率为 100.00% / 100.00% / 99.72%；最终通过率均为 100%；目标差距均为 0%。B3 唯一首轮失败为 `OUTPUT_JSON_INVALID`，修复成功 1/1。
- 改进后 B1/B2/B3 的解析 F1 为 0.9877 / 1.0000 / 1.0000；首轮通过率为 98.06% / 100% / 100%；最终通过率为 98.06% / 100% / 100%；有有效目标差距的运行均值仍为 0%。B1 有 7 个 `SSE_NOT_COMPLETED` 首轮/终态失败；这 7 次没有可解码 payload，F1 的 FN 是整份响应缺失所致，不能解读为逐字段抽取退化。B2 有 1 次可恢复 `TOTAL_TIMEOUT`，最终通过；B3 无首轮失败。改进后没有符合修复成功率分母的运行，故该项为 NA。
- 条件级平均延迟（秒，改进前→后）为 B1 15.1552→13.3612、B2 14.6001→14.6374、B3 14.6376→13.9039。HTTP 尝试分别为 1081→1081；完整 usage 为 1080/1080→1072/1080。观测 input/output tokens 为 4,560,229/529,410→3,737,105/542,049。after 有 8 次缺完整 usage，因此这些合计是观测下限，不能把 input 差值解释成同等口径的节省。
- 唯一提示词改动是加入结构化 JSON 对象骨架和完整性自检（v2→v3），假设更明确的大任务列表 schema 可减少无效 JSON。改进前只有一次 B3 `OUTPUT_JSON_INVALID`，修复后通过；after 未再出现该错误，但 B1 有 7 次 SSE 未完成且最终失败。故全局最终通过率没有改善，B1 下降 1.94pp，B2/B3 不变；对单例 before 错误不能断言结构化提示带来稳定收益。due_time/hard_deadline 的既有确定性校验在两阶段相同，未作为本轮改动。
- `PYTHONDONTWRITEBYTECODE=1 python3 -B results/api_iter2/audit_iter2.py`：`passed`，77,406 项检查、0 项失败；验证 stress 字节与生成器一致、36 例 oracle 重验、两阶段完整且键配对、事件/usage/token 与指标重算一致，并确认原 1200 例认证摘要未变。API 调用计入两阶段合计 2,162 次 HTTP 尝试（before 1081、after 1081）；audit 本身 API 0。
- 未运行 `env` / `printenv`；API key 只由适配器从 `OPENMINDS_API_KEY` 读取，没有读取、打印或落盘密钥。请求头保持 `User-Agent: codex_cli_rs/0.164.0` 与 `originator: codex_cli_rs`。

## API 迭代 3：确定性 JSON 打捞与断点续跑（2026-12-14）

### 改进假设与恢复

- 延续迭代 2 的 prompt v3，仅在完整 `response.completed` 后尝试确定性 JSON 打捞：提取首个平衡 JSON 对象（扫描时尊重字符串与转义），因此可略过围栏和 JSON 外前后缀；仅移除 `]` / `}` 前、且前面已有完整值的尾逗号。打捞失败仍报 `OUTPUT_JSON_INVALID`；不修复缺字段、类型或字段值。假设是可安全处理常见格式包装/尾逗号，同时保持 JSON 语义值不变。
- `AdapterResponse`、trace 和 event 记录打捞触发/成功数。`tests/test_json_salvage.py` 的 7 项测试覆盖前后缀、围栏、首对象、BOM、嵌套尾逗号、空容器及 scalar 类型保持、各种不可恢复语法、完整/截断 SSE 边界、secret filter 和事件计数。
- 恢复时最终版 `results/api_iter3/events_after.jsonl` 有 450/1080 个唯一键（B1=153、B2=150、B3=147）；`pre_hardening/` 的 1080 行单独保留，不混入最终版。按 `(case_id, condition, repeat)` 断点续跑，仅新增缺失 630 项，并发 8、最多两次重试。最终 1080/1080，三条件各 360、十次重复，唯一键无重复；`run_status_after.json` 为 `blocked=false`。使用 `results/api_iter2/stress_cases.jsonl` 的固定摘要与 27/9 oracle 分层校验。

### 结果与验证

- 新增产物 `results/api_iter3/events_after.jsonl`、`summary.md`、`failure_analysis.md`。迭代 3 B1/B2/B3 解析 F1 为 0.9895 / 0.9973 / 1.0000；首轮通过率为 98.33% / 99.44% / 100%，最终通过率为 98.33% / 100% / 100%。平均延迟为 19.3022 / 18.7066 / 16.5444 秒。相比迭代 2 改进后，延迟分别增加 5.9410 / 4.0692 / 2.6405 秒；B2 解析 F1 和首轮通过率回退，B1 仍有 6 个最终传输失败。
- 迭代 3 共 1111 次 HTTP 尝试，usage 完整 1048/1080，观测 input/output tokens 为 4,256,659 / 545,687；API 错误记录包含 28 次 `TOTAL_TIMEOUT`、5 次 `SSE_NOT_COMPLETED`、2 次 `RESPONSE_FAILED` 和 2 次 `HTTP_429`（错误列表按尝试记录，不能等同终态失败数）。打捞触发 6 次、成功 6 次，按 HTTP 尝试计 0.54%；B1/B2/B3 分别触发/成功 0/0、3/3、3/3。B1 仍有 6 个终态失败；迭代 2 改进后的 7 个 B1 失败是 `SSE_NOT_COMPLETED`，不属于打捞范围。延迟和 token 结果如实保留负收益；token 覆盖率低于迭代 2，合计不可视为等覆盖成本比较。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_json_salvage -v`：7 项打捞专项测试通过。`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`：149 项通过。事件核验：1080 行、1080 唯一键、每条件 360、repeat 0–9 均完整，phase 全为 `api_iter3_after`，prompt 全为 `scheduling-constraints-v3`；没有读取或合并 `pre_hardening`。报告由 `python3 -m src.api_iter3 --report-only` 离线重建。
- README 评测段已新增三轮真实 API 迭代汇总表，并记录迭代 2 B1 七次错误的实际类型为 `SSE_NOT_COMPLETED`；原有迭代 1/2 产物未改动。密钥只从 `OPENMINDS_API_KEY` 环境变量由适配器读取；未运行 `env` / `printenv`，未打印或落盘密钥。请求头保持 `User-Agent: codex_cli_rs/0.164.0` 与 `originator: codex_cli_rs`。

## TEACHING.md 教学文档定稿（2026-12-14）

- 按最终 `src/`、真实运行产物及双实现对比重写根目录 `TEACHING.md`，共 9 部分：问题动机、核心概念、系统数据流、代码导读、评测解读、失败复盘、20 道面试题、分档练习与自查、术语表。
- 主表只采用 `results/offline_s3_final/` 的首次正式 holdout 指标，并明确最终合并复跑 `results/offline_merge_replay_final/` 是审计回归而非新增盲测；真实 API 基线与三轮迭代分别引用 `results/api_baseline/`、`results/api_iter1/`、`results/api_iter2/`、`results/api_iter3/`。逐例轨迹与失败取自 JSONL/压缩事件、`selected_examples.json`、API failure analysis 和对应 summary。
- 对照 `docs/dual_implementation_comparison.md` 澄清反馈边界：参考 B 使用 runtime checker 反馈，source checker 留在 loop 外；A 使用 source violation 反馈，二者成绩不可直接排名。把审查记录中的 skill validation 样本投影泄漏与 A/B 闭环反馈分开叙述，并记录已修复范围及历史证据限制。
- 通过标题检查确认九部分齐全；核对文档引用路径均对应仓库产物，且没有遗留“API 待实测”旧状态。本次仅改教学文档和本执行日志；未重跑代码测试，因本次改动为文档。
