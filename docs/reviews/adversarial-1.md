# R1 对抗审查（A 版）

日期：2026-12-13。审查依据为《三项目设计.md》项目一第 24–166 行及项目开发任务书。审查对象是当前 A 版仓库；未读取 B 版。只新增 `docs/reviews/adversarial-1.md`、`results/review-repro/` 中的复现材料，并在根目录执行日志追加本段记录；没有改实现、测试、设计稿或任务书。

## 已复现的问题

### 1. 存档审计会接受与轨迹矛盾的最终成绩（中）

证据：[`src/audit_results.py:56–86,99–109`](../../src/audit_results.py)。审计会重验已保存计划、检查 gzip 行与 CSV 一致、重算聚合，但不从首末 trace 独立重推导 `row.first_pass`、`row.final_pass` 等汇总字段。

复现命令：

```sh
python3 -B results/review-repro/metrics_audit_contradiction.py
```

六例临时评测的基线审计通过。脚本选取一个 `B1_mock_solver` schema 失败事件，把 row 与事件顶层的 `final_pass` 从 false 改成 true，保持最后一轮 `success=false`、`submitted_plan=false`、`recognized_infeasible=false`，同步重写 CSV、指标和失败清单。篡改后的审计仍返回 `passed`。证据摘要在 `results/review-repro/metrics_audit_contradiction.json`；正式档案没有被改动。

建议：审计时由 trace、原始约束和保存计划重算所有首轮/最终状态、提交状态、修复轮数、解析指标和目标差距，再与 row 比较；同时检查失败记录的字段与对应事件。当前正式档案逐事件抽查未发现此类不一致，但审计器无法阻止上述自相矛盾的成绩进入“通过”结果。

### 2. 解析 micro-F1 会把单元素列表和标量算成完全相同（中）

证据：[`src/evaluator.py:39–88`](../../src/evaluator.py)。`eligible_resources` 和 `predecessors` 的列表按元素加入事实；若输入是单个字符串，通用分支生成的事实恰好与长度为 1 的列表相同。

复现命令：

```sh
python3 -B results/review-repro/metrics_typed_fields.py
```

真实输出：`parse_f1=1.0`、`eligible_resources_exact=1`、`predecessors_exact=1`；同一 payload 交给 normalizer 却被拒绝为 `TYPE_LIST`。摘要见 `results/review-repro/metrics_typed_fields.json`。这会在解析成绩里把 schema 错误算成字段完全匹配；当前正式 mock 轨迹使用列表，独立逐事件核对也未发现主表受影响。

建议：先按 schema 验证容器类型，再生成字段事实；类型不符必须令字段 exact 为 false，并计入解析错误，不能将标量按列表项编码。

### 3. 加载器允许同一约束内容跨 validation / holdout 重复（低）

证据：[`src/evaluator.py:91–132`](../../src/evaluator.py) 检查 seed、case_id、拆分标签和约束快照哈希，但没有检查去掉身份字段后的规范约束内容是否已出现。

复现命令：

```sh
python3 -B results/review-repro/metrics_duplicate_constraint_guard.py
```

脚本将 seed 2（validation）与 seed 3（holdout）的 `horizon/resources/tasks` 设为同一内容，分别更新各自合法的 seed、split、case_id 和约束 SHA-256。`load_cases` 仍接受两个案例；证据见 `results/review-repro/metrics_duplicate_constraint_guard.json`。对正式 1200 集、历史 1200 集和 30 例 smoke 按身份无关的规范约束检查，实际重复数均为 0，所以没有证据表明已交付成绩发生跨拆分泄漏。此缺口影响自定义或将来发生碰撞的数据集。

建议：按忽略 `case_id/seed/split` 的规范约束指纹拒绝跨样本重复，或要求评测输入带可信的预注册 manifest，并在生成阶段登记重复关系。

### 4. 验证集没有可计算 gap 时，整次评测异常退出（中）

证据：[`src/evaluator.py:283–295`](../../src/evaluator.py) 把 `gap_count=0` 传给 [`src/skill_store.py:127–134`](../../src/skill_store.py)，后者无条件将其作为错误。

复现命令：

```sh
python3 -B results/review-repro/metrics_zero_gap_run.py
```

该脚本生成并由 `load_cases` 接受 seeds 0–5 的合法集合；唯一 validation 样本 seed 2 的 oracle 为 `PROVEN_INFEASIBLE`，没有 OPTIMAL gap。`run(..., error_rate=1.0)` 随后抛出 `validation gap denominator must be positive`，不能生成矩阵结果。证据见 `results/review-repro/metrics_zero_gap_run.json`。主 1200 集 validation 有 gap，当前正式评测未受影响。

建议：允许 gap 分母为零，把该候选标成“无法比较/不晋级”，继续完成无解识别等可计算指标和冻结；不要因目标 gap 不适用而中止整组评测。

### 5. API timeout 不是整次流请求的墙钟上限（中）

证据：[`src/agent_adapter.py:298–340,358–398`](../../src/agent_adapter.py)。`timeout` 传给 `urllib` socket，SSE 读取循环没有总时限；服务端只要在每次 socket 超时前发送 keepalive，就能持续占用调用。响应字节上限不保证一个时间上限。

复现命令：

```sh
python3 -B results/review-repro/adapter_timeout_repro.py
```

loopback 测试将配置 timeout 设为 0.1 秒，服务器定期发 SSE keepalive，适配器约 0.87 秒后正常成功（超过配置值 8 倍）；输出见 `results/review-repro/adapter_timeout_output.json`。请求只到本机；使用内存合成认证标记，未读取真实环境变量，也未发真实 API。

建议：给打开连接和逐行流消费设置同一个 monotonic 总截止时间，并在耗尽时安全失败；若产品只想限制 socket 空闲时间，则把参数名和文档明确写成 idle timeout，并另设调用总预算。

### 6. 独立穷举 oracle 的乘积保护可被空候选域绕过（低）

证据：[`src/exhaustive_oracle.py:76–97`](../../src/exhaustive_oracle.py) 用所有任务候选数的乘积作规模上限。只要一个任务候选为空，乘积就是 0，前面的巨大搜索前缀不会被保护。

复现命令：

```sh
python3 -B results/review-repro/solver_exhaustive_guard.py
```

人工实例前七个任务各有 24 个资源/时刻选择，末任务 `duration=1, hard_deadline=0` 因空域证明无解。生产 solver 用 1 节点、约 0.00056 秒返回 `PROVEN_INFEASIBLE`；穷举 worker 在 2 秒 watchdog 内未返回。简短记录在 `results/review-repro/solver_exhaustive_guard.jsonl`。这是测试 oracle 的运行保护缺口，不是主 solver 的无解误判。

建议：发现空域即返回无解，并另加累计递归节点或候选访问数上限；静态组合乘积不能作为唯一预算保护。

## 已核实而未发现问题的部分

- `python3 -B -m unittest discover -s tests -v`：105 项通过，14.679 秒。Solver、checker、数据契约相关 30 项与 adapter/controller/security 相关 37 项也分别通过。
- 对正式最终集执行独立实现的逐时隙动态规划 oracle：500 个固定随机四任务小例和从正式 1200 集预先抽取的 120 例，其可行/无解状态及最优值全部匹配；命令 `python3 -B results/review-repro/solver_independent_crosscheck.py --random-count 500 --formal-count 120`，耗时 8.193 秒。此项只审计 oracle 标签，不运行 Agent、不比较条件、不调 skill；结果见同名 JSON。
- 实际回放完整离线矩阵：`python3 -B -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/review-repro/offline_replay`，1200 案例、25,200 主事件、7,200 validation 候选事件、1,242 最终失败，235.398 秒、峰值 140,860 KiB、API 调用 0。它是已公开数据的复现，不是新盲测。
- 回放存档审计通过：原始正式档案与本次回放各有 20,204 个计划经原始约束重验，指标与归档一致；审计命令和结果分别在 `original_audit_stdout.json`、`replay_audit_stdout.json`。`src.verify_replay` 对比 13 类产物、差异记录数为 0。
- 独立算术脚本 `python3 -B results/review-repro/metrics_archive_check.py` 通过：S3 与 S4 各 546 个聚合值、376,800 个事件/轨迹字段和 189 个字段级统计行均无差异；每份 7,200 个候选事件均属 validation，四个 skill 的来源证据均属 development；中英文 README 各 56 个表格数字、docs/04 主表 70 个数值、TEACHING 主表数字和变异报告比例均匹配。1000 行 solver benchmark 的 p50/p95/max 也从原 CSV 独立重算一致；其 oracle 标签由同一 B&B 生成，这不是独立算法证据。
- `python3 -B -m src.security_scan --out results/review-repro/security_scan.json`：扫描 174 个文本文件及 6 个 gzip，0 个形态命中、0 个不可读项、0 个 bytecode cache。扫描只覆盖已知凭据形态，不能证明任意字符串都不是凭据。未运行 `env` / `printenv`，未读取真实 key。
- development → validation → 冻结 → holdout 的执行顺序、已存 validation 候选拆分和当前正式结果未发现回流；正式、历史与 smoke 数据的规范约束去身份重复数为 0。文档清楚标出历史旧集六个 holdout seed 曾被 smoke 暴露、API 全量和三轮迭代未执行、全量结果是 mock 机制测试。

## 后续交付限制

本审查没有发起真实 API 请求。任务书要求的 API 每组十次重复、失败迭代及双实现对比仍是待办；现有文档已明确标注。上面的六项是审查阶段新增的、可复现实现问题，不代表正式主评测数据已有造假或泄漏。

## F1 处理结果（2026-12-13）

六项均采纳并修复。第 3 项在原正式、历史及 smoke 数据中均无实际碰撞，但设计要求按 seed 隔离以防跨 split 近重复，因此作为加载边界缺口修复。

1. **审计汇总与 trace 矛盾：已修复。** `src/audit_results.py` 现在从 trace 重核首末状态、计划提交 / 有效性、无解识别、修复轮次、目标值、节点、API / token 汇总及失败类别；计划同时由原始约束和运行时输入复核，失败清单逐项对应事件与精简轨迹。回归构造了同步篡改事件顶层字段和 CSV、但保留失败末轮 trace 的归档，审计按 `event summary differs from trace: final_pass` 拒绝。
2. **列表字段被标量冒充：已修复。** `src/evaluator.py` 对 `eligible_resources`、`predecessors` 先检查列表和字符串元素类型；标量会形成错误事实并令 exact 为 false。新增单元素列表改成同值标量的回归，字段 exact 均为 0，且同时产生 FP / FN。
3. **跨拆分重复约束未拒绝：已修复。** `load_cases` 增加忽略身份字段的规范约束指纹，重复内容在进入评测前拒绝。新增 seed 2 validation 与 seed 3 holdout 的同约束反例；现有正式数据原检查的重复数为 0，本次全量加载与回放也通过。
4. **validation 无 gap 导致异常：已修复。** `SkillStore.evaluate` 接受 `gap_count=0`；无可比较 gap 会写出 `objective_gap_comparable=false` 并保守地不晋级。新增 6 例、唯一 validation 为已证明无解的完整 evaluator 回归，评测完成、冻结成功且候选未晋级。
5. **SSE keepalive 绕过 timeout：已修复。** `OpenMindsAdapter` 以 monotonic deadline 覆盖连接及流读取，并在每次读取前把 socket 等待时间收紧到剩余预算；耗尽时返回安全错误 `TOTAL_TIMEOUT`。loopback 回归使用内存合成凭据和持续 keepalive，确认请求在总时限附近失败，不触网、不读取环境中的真实凭据。
6. **空候选域绕过穷举规模保护：已修复。** `exhaustive_oracle` 在计算域乘积前发现任一空域即返回 `PROVEN_INFEASIBLE`、0 个完整排程。新增前七个任务各有 24 个候选、第八个任务空域的回归；结果立即无解，原正乘积超限测试仍通过。

验证命令及全量离线评测数字记录在仓库根目录 `EXECUTION_LOG.md` 与 `results/offline_f1_replay/`；稳定字段与首次正式结果的逐项比较保存在 F1 回放验证产物中。

## F1 中断后续跑复核（2026-12-13）

恢复盘点确认六项修复及回归测试已存在于当前 A 版；本次没有发现需要再改实现的未完成项。全量测试重新运行 110 项全部通过。逐项复核结果如下：

| 审查项 | 当前处理结果 | 本次验证证据 |
|---|---|---|
| 1. 存档汇总与 trace 矛盾 | 已修复 | 同步篡改事件和 CSV、保留失败末轮 trace 的归档被审计拒绝；全量归档审计通过。 |
| 2. 标量冒充单元素列表 | 已修复 | 标量关系字段 exact 为 false 并产生 FP/FN；全量回归通过。 |
| 3. 跨拆分重复约束 | 已修复 | 身份无关的重复约束 fixture 在 load_cases 阶段被拒绝；1200 例正式输入成功加载和评测。 |
| 4. validation gap 分母为零 | 已修复 | 零 gap 的六例评测完整结束，候选不晋级；全量回归通过。 |
| 5. SSE keepalive 绕过 timeout | 已修复 | loopback 持续 keepalive 在 monotonic 总时限耗尽后返回 `TOTAL_TIMEOUT`；全量回归通过。 |
| 6. 空候选域绕过穷举保护 | 已修复 | 前置大域加末尾空域立即返回 `PROVEN_INFEASIBLE`；全量回归通过。 |

续跑产物 `results/offline_f1_resume/` 的独立审计状态为 passed：25,200 事件、7,200 个候选事件、1,242 个失败、28,447 次 trace 尝试和 20,204 个保存计划复验；solver / API 调用均为 0。它与此前 `results/offline_f1_final/` 的 13 类产物稳定字段差异为 0。对 S3 旧档仍保留原核对报告中的 12 个 `objective_gap_comparable` schema 字段差异，不将其解释为成绩变化。续跑全量测试、评测、审计和回放核对的命令与实际数字见 `EXECUTION_LOG.md`。
