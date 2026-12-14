# R2 对抗复审（A 版）

日期：2026-12-13。依据《三项目设计.md》项目一第 24–166 行、开发任务书及 R1 记录。本复审仅检查当前项目；没有读取或参考 B 版。未修改实现或测试代码。R1 六个复现脚本均重新运行；新增一份仅使用合成统计的晋级门槛复现脚本。

## R1 六项发现复审

| # | 结论 | 本次复现证据 |
|---:|---|---|
| 1. 归档汇总与 trace 矛盾 | 修复有效。 | `python3 -B results/review-repro/metrics_audit_contradiction.py`：基线审计通过；同步篡改事件和 CSV 的 `final_pass=true`、保留失败末轮 trace 后，审计以 `event summary differs from trace: final_pass` 拒绝。 |
| 2. 标量冒充单元素列表 | 修复有效。 | `python3 -B results/review-repro/metrics_typed_fields.py`：`eligible_resources` 和 `predecessors` exact 均为 0，parse F1 为 0.9354838709677419；normalizer 返回 `TYPE_LIST`。 |
| 3. 跨 split 重复约束 | 修复有效。 | `python3 -B results/review-repro/metrics_duplicate_constraint_guard.py`：同约束的 validation seed 2 / holdout seed 3 fixture 被 `load_cases` 以 `duplicate canonical constraint content` 拒绝。 |
| 4. 零 gap validation | 修复有效。 | `python3 -B results/review-repro/metrics_zero_gap_run.py`：六个案例、90 条事件完整结束；validation 无 OPTIMAL gap，记录 `objective_gap_comparable=false`、候选未晋级，冻结流程成功。 |
| 5. SSE keepalive 绕过 timeout | 修复有效。 | `python3 -B results/review-repro/adapter_timeout_repro.py`：loopback 请求配置总时限 0.1 秒，实测 0.101146 秒后以 `TOTAL_TIMEOUT` 结束；未读取真实 key，API 调用为 0。 |
| 6. 穷举 oracle 空候选域绕过乘积保护 | 修复有效。 | `python3 -B results/review-repro/solver_exhaustive_guard.py`：七个大候选域后接空域，穷举 oracle 立即返回 `PROVEN_INFEASIBLE`、0 个完整排程；主 solver 1 节点证明无解。 |

全套测试 `python3 -B -m unittest discover -s tests -v`：110 项通过，8.306 秒。

## 新一轮对抗检查

### 7. oracle 标签可在约束哈希不变时被替换（中）

`load_cases` 校验约束快照及其 SHA-256，也限制 `oracle_status` 为三个枚举值，但不校验 `oracle_status`、`optimal_value`、`feasibility` 与 `oracle_proof` 是否由可信 oracle 得出。评测器据这些字段计算 gap 和可行性分母。

复现：`python3 -B results/review-repro/oracle_label_tamper.py`。脚本把 seed 3 的 `OPTIMAL` 改为 `UNKNOWN_BUDGET`、清空最优值并移除证明，保持约束哈希不变。加载器接受篡改数据，评测为该 seed 输出 13 行且全部标为 `UNKNOWN_BUDGET`。数据是临时合成 fixture；这验证自定义输入可改变指标分母，不表示正式数据已被改写。

建议将完整数据集及 oracle 标签纳入可信预注册摘要，或独立重验状态、最优值和证明。当前正式数据未见此篡改证据。

### 8. 直接传入循环 Instance 会绕过校验并卡在预算检查前（中）

`solve()` 对 dict 调用 normalizer，但直接信任已构造的 `Instance`。循环前置关系会令拓扑排序循环没有 ready task 且不减少剩余集合；solver 的预算检查在这个循环之后。

复现：`python3 -B results/review-repro/solver_instance_cycle.py`。相同循环 dict 被 normalizer 以 `PRECEDENCE_CYCLE` 拒绝；手工构造的 `Instance` 在 `time_limit_seconds=0.01` 时仍未在 1 秒 watchdog 内返回，子进程被终止。当前 controller 路径先规范化；正式评测没有证据走到该 typed-input 边界。

建议统一验证 `Instance` 输入，或在拓扑排序无法推进时返回结构化错误，并将预处理纳入预算。

### 9. skill 晋级比较了不同 gap 分母上的均值（中）

`SkillStore.evaluate()` 比较每组聚合后的 `mean_objective_gap`，身份配对校验 `run_seed`、manifest 和样本数，但不要求两组 `gap_count` 相同，也不要求 gap 在相同案例上逐例比较。成功案例构成变化可能降低候选组总体 gap，同时共同成功案例的 gap 已恶化。

复现：`python3 -B results/review-repro/skill_gap_denominator.py`。合成的 100 例 fixture 中，基线成功率 / gap 均值 / gap 数为 0.80 / 0.50 / 80，候选为 0.85 / 0.4235294117647059 / 85。晋级门槛返回 `promoted=true`；但共同成功的 60 例平均 gap 从 0.3333333333333333 上升到 0.6。该脚本只验证合成统计下的门槛行为，不是正式评测结果，也没有修改 SkillStore。

建议在共同可比案例上配对计算 gap；共同分母为空或不一致时应标成不可比较并禁止据此晋级。正式验证数据中四候选均未达到 +5pp 门槛，因此没有证据显示本缺口改变了已发布冻结结果。

### 边界、预算、拆分、指标与文档交叉核对

`python3 -B results/review-repro/metrics_archive_check.py` 返回 `passed=true`、`issues=[]`。独立核对正式档案与 S4 回放各 546 个聚合单元、376,800 个事件 / trace 字段、189 行解析字段统计；候选事件 7,200 条且均属 validation，4 个技能记录的证据均属 development。检查双语 README 各 56 个主表数字、`docs/04_evaluation.md` 70 个主表数字、TEACHING 声明、1000 行 solver benchmark 的汇总和变异报告；合并三份案例文件的身份无关约束重复数为 0。未发现这些已发布数值与产物不一致。

本轮没有运行完整 holdout、真实 API 或新的性能评测。三项新发现均由自定义边界 fixture 复现，不能据此推断正式主表已受影响。API 调用数为 0；没有运行 `env` 或 `printenv`，没有读取、输出或保存密钥。以上问题未在本 R2 修复，留待实现阶段处理。

## F2 处理结果（2026-12-13）

以上为 R2 原始审查记录。本段已逐条修复 #7–#9；三个原复现脚本现在验证修复有效并断言 `fix_verified=true`，不再以漏洞复现成功为通过条件。

| # | 修复与回归 | 本次验证结果 |
|---:|---|---|
| 7 | 新增 `src/oracle_integrity.py`：源码内固定两份已发布输入的完整可信 SHA-256；`load_cases` 对同一份 bytes 计算摘要并解析。自定义输入从中性原始约束独立重验状态、最优值、可行性及 proof；不信任输入自报预算或旁文件摘要。新增 12 项回归。 | `oracle_label_tamper.py`：6 个原始自定义案例通过，缺 proof / 完整伪 proof 的 UNKNOWN、错最优值、伪可行性均被拒绝；约束 hash 保持相同，评测在创建输出前拒绝篡改输入。正式集以固定摘要认证 1200 例，oracle 重验 solver 调用 0。 |
| 8 | `normalize_instance` 重新校验手工构造的 `Instance`，solver、穷举 oracle、EDF、checker 均调用；solver 拓扑无法推进另有立即拒绝防线。新增 3 项回归，覆盖循环 watchdog、9 类非法 typed 输入 × 5 入口及合法 typed/dict 等价。 | `solver_instance_cycle.py`：dict 与 typed 输入均返回 `PRECEDENCE_CYCLE` / `$.tasks`，未触发 1 秒 watchdog。 |
| 9 | 新增统一 `compare_validation_runs`，单候选和组合门槛共同使用。每 run 保存全部 n 个 `(case_id, seed, template_id, objective_gap)`，包括 null；身份全集一致后，只在两组共同非 null 身份上计算 gap。缺少样本或任一次共有分母为空即不可比较、不晋级；伪计数、伪均值、重复或错身份拒绝。新增 5 项回归和 evaluator 集成断言。 | `skill_gap_denominator.py`：整体 gap 下降但共有样本 gap 从 1/3 恶化到 0.5 时拒绝晋级；等计数但无共同样本、缺逐例数据均不晋级，共有 gap 改善的正例仍可晋级。 |

新版 #9 fixture 调整为一致的 100 个身份：65 个共同成功、15 个仅基线成功、20 个仅候选成功，成功率仍为 80%→85%；整体 gap 0.458333→0.382353，配对 gap 1/3→0.5。R2 原 fixture 的 60+20+25 实际需要 105 个身份，新版消除了这处合成计数矛盾，保留同一缺口的回归语义。

全量 `python3 -B -m unittest discover -s tests -v`：130 项通过，9.200 秒，输出 `results/unittest_f2.txt`。全量离线同输入复跑写入 `results/offline_f2_replay/`：1200 案例、25200 主事件、7200 候选、1242 最终失败、启用 skill 0，耗时 200.554029183 秒、峰值 RSS 151964 KiB、API 0。新输入验证耗时另列 0.460562577 秒。四候选成功率增益仍为 +0.2222 / +0.0000 / +0.5000 / +0.6667pp；共同 gap 分母均为 425 / 421 / 427，配对 gap 均为 0。空冻结快照摘要和首次正式成绩不变。

新档案审计 `results/offline_f2_replay/audit.json` 通过：25200 事件、7200 候选、1242 失败、28447 trace attempts、20204 个保存计划重验，65.784188961 秒，solver / API 调用均为 0。历史 1417 次目标不匹配缺少原 claimed objective 的限制仍保留。

与 F1 续跑原档的 13 类原始比较 `results/f2_replay_verification.json` 如实返回 `failed`（exit 1）：仅 3 个元数据记录、117 个字段差异，分别是 `skills.json` 72、`skill_validation.json` 43、`manifest.json` 2，来自新增逐例 gap、共同分母、组合决定及 oracle 认证字段。其余 10 类产物的稳定字段全部相同，事件成绩、分母、失败轨迹和冻结集合未变；计时及 RSS 依规则单列。新增独立检查 `results/f2_artifact_check.json` 核对新字段与 validation 事件及 F1 既有字段，保留原始比较结果，不把 schema 差异隐藏成原始全匹配。双语 README、数据契约、复现方法、实现说明、闭环文档与评测说明已同步。

自定义输入的新准入边界：proof 要求生成契约的 500000 节点 / 2 秒；重验固定 500000 节点 / 60 秒，自身 wall timeout 拒绝输入，不能据此接纳降级 UNKNOWN。仅由 wall timeout 支持的自定义 UNKNOWN 须重新生成标签或经审查固定完整数据摘要。已固定正式输入的审计无需重算 oracle，自定义审计则如实记录重验 solver 次数。

收尾重跑 `metrics_archive_check.py` 通过，`issues=[]`，README 双语主表数字及历史正式档案一致。`results/f2_security_scan.json` 通过：扫描 277 个文件和 14 个解压归档，未发现凭据形状或不可读文件；该检查不读取环境变量值。回放两种检查的说明汇总于 `results/f2_replay_verification.md`。

本段所有项目读写均在当前目录，未访问 B 版；临时测试目录位于 `results/f2_tmp/`，未读取、输出或保存真实密钥，也未执行 `env` / `printenv` 或真实 API 请求。该复跑是已公开输入的回归验证，不是新盲测，也没有据 holdout 选择 skill。
