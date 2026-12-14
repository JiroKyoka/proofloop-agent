# A/B 双实现对比与合并记录

日期：2026-12-13。协调者已确定 A（当前 `proofloop-agent/`）为主线。本报告只读比较 `../proofloop-agent-b/`，所有合并实现和结果写入 A。数字取自两版各自归档，不把不同 mock 协议下的成绩当作同口径排名。

## 主线选择

A 作为主线，主要依据是它已形成较完整的端到端可信评估链：发布输入按固定整文件摘要认证，solver、runtime checker 与原始约束 final evaluator 分开，完整 trace 可审计；F3 又把候选 trace、validation 身份覆盖、配对 gap 和冻结 skill 决定纳入通用审计。A 的 R4 复审提出的两个边界也已在本次合并中补齐：skill 的嵌套适用条件按固定 schema 投影，审计保存并重验 solver 声称的目标值。

B 的主要长处是严格隔离 controller 的运行时反馈与原始约束评分、逐 seed 报告 checker / gap 分母，以及经复核增强过的 poison 差分复现。它们作为 A 架构的增量移植列在本报告末尾。选择 A 是项目主线决策，不表示 A 的离线成功率高于或优于 B。

## 设计、数据和产物

| 项目 | A 主线 | B 参考版 | 证据 |
|---|---|---|---|
| 求解与闭环 | 有界 branch-and-bound / MRV；单条表述一次最多注入一种故障，最多修复两轮；原始约束 final evaluator 产生的稳定 violation 参与修复反馈。 | 同样使用有界精确求解；mock 对多个字段分别抽样注错，每轮从公开文本差异中修一个字段，最多两轮；controller 只使用解析输入上的运行时 checker，源约束 checker 留到 loop 外评分。 | A `src/agent_adapter.py`, `src/repair_controller.py`; B `src/agent_adapter.py`, `src/repair_controller.py`, `docs/reviews/adversarial-3.md` |
| 评测样本 | 1,200 cases / 3,600 utterances；development / validation / holdout = 400 / 200 / 600 cases；holdout 1,800 utterances。Oracle 共 901 OPTIMAL、299 PROVEN_INFEASIBLE。 | 1,000 cases / 3,000 utterances；development / validation / heldout = 334 / 167 / 499 cases；heldout 1,497 utterances，其中 780 条来自已知可行实例。 | A `results/offline_f3_replay/manifest.json`, `denominators.csv`; B `results/evaluation.md`, `evaluation_config.json`, `oracle_denominators.csv` |
| 主要事件 / skill 验证 | F3 全量存档有 25,200 主事件和 9,000 候选验证事件（7,200 个体 + 1,800 合并）。四个候选各做三轮配对 validation，均未达到 +5pp，冻结 skill 集为空。 | 离线运行归档 23,004 条事件；一个 field-priority skill 候选 validation 增益 +1.20pp，未晋级，冻结集为空。 | A `results/offline_f3_replay/manifest.json`, `skill_validation.json`; B `results/artifacts_index.json`, `results/evaluation.md` |
| 归档方式 | gzip 完整事件 trace 与 CSV 汇总并存；audit 重建指标、计划检查、候选证据和冻结快照。输入可信度由源码固定摘要或自定义数据 oracle 重验支撑。 | JSONL 分片由 `artifacts_index.json` 和 SHA-256 索引；evaluation 报告列出更多独立 checker 指标和失败迁移。 | A `src/audit_results.py`, `src/oracle_integrity.py`; B `src/reporter.py`, `results/artifacts_index.json` |

## Mock 指标不能直接横比

| 留出结果 | A（N = 1,800 utterances） | B（N = 1,497 utterances） |
|---|---:|---:|
| B1 final success | 81.50% | 9.15% |
| B2 final success | 98.22% | 44.36% |
| B3 final success | 98.22% | 44.36% |
| 主要差异 | 一条 utterance 最多一个故障；有反馈时每轮按 0.75 修复成功概率清除故障。 | 每个可注错字段独立抽样，一条 utterance 可同时多个字段出错；每轮只改一个公开文本差异，最多两轮。 |

这些数值反映不同的错误负荷和修复定义。A 的 final success 分母是全部 1,800 条 holdout 表述，含可行与已证明无解输入；B 的 final success 分母是全部 1,497 条表述。A 的首轮 checker 率以提交首轮计划的表述为条件；B 另报告首轮 / 末轮运行时 checker 通过率 10.13% / 47.56%、独立源约束 checker 通过率 39.10%，这三种 checker 率使用 780 条已知可行表述。B 的 gap 有效分母为 305 / 780，另有 475 条缺失；A B2/B3 有效 gap 分母为 1,384 / 1,413 条 OPTIMAL 表述，缺失 29。A 与 B 的故障生成、source-feedback 边界、数据集和条件分母不同，所以成功率、checker 率、gap 覆盖率都不能用于直接判定实现优劣。

A 在 B2/B3 闭环中使用原始约束 final evaluator 的 violation ID 作为有限反馈；B 已把 source checker 移至 loop 外，避免其结果影响修复和停止。此次按指定范围保留 A 的控制流，同时把 B 对“运行反馈”和“独立评分”分别计数、报告的做法移植到逐 seed gap 分母。A 的 98.22% 应解释为当前 source-feedback mock 契约下的结果，不应解释为与 B 隔离闭环等价的模型恢复率。两边 API 调用均为 0，mock token 成本不代表真实 API。

离线运行成本也不作速度排名：A 本次最终合并复跑的 1,200 cases / 25,200 主事件耗时 191.781 秒、峰值 RSS 152,188 KiB；此前 F3 replay 为 186.331 秒 / 151,664 KiB。B 日志记录的 1,000 cases / 23,004 events 耗时 74.640 秒、峰值 RSS 200,888,320 bytes。两边工作量、每条样本的闭环和归档量不同。solver benchmark 的输入生成与可行 / 无解比例也不同，不据此声称某版 solver 更快。

## 审查、测试与质量证据

| | A | B |
|---|---|---|
| 对抗审查 | R1–R4 共四轮，记录 13 项发现：R1 #1–#6 在 F1 修复，R2 #7–#9 在 F2 修复，R3 #10–#11 在 F3 修复，R4 #12–#13 在本次 F4 修复。 | R1–R3 共三轮，记录 6 项：R1 三项在 F1 修复，R2 两项在 F2 修复；R3 一项为低严重度单测差分缺陷。R3 报告指出旧单测循环没有实际使用 poison 记录，B 当时只增强了复现脚本，未改那条单测。 |
| 全量测试 | 合并前 F3 为 132 项；本次 A 全量为 **135 项通过**。 | B F2 日志记录 88 项通过。测试数量不代表覆盖率或质量排名。 |
| 独立与篡改检查 | A 记录 500 个随机小例及 120 个正式输入抽样的独立 DP oracle 对照；audit 可重建候选 trace、配对 gap 和晋级决定；S4 有变异测试报告。 | B 记录 200 个独立小例穷举对照、10/10 手工变异杀死；validation 和 checker 指标显式拆分。 |

A 当前的优势是可信数据准入、技能晋级的通用归档审计，以及覆盖 1,200 例 / 9,000 个候选事件的全链路复核。B 的优势是更窄的 controller 输入边界、更细的多 checker 指标和可读的分片产物索引。已知风险也要保留在解释中：A 的源约束反馈与 B 的运行时反馈不是同一闭环；B R3 指出的旧 poison 单测差分缺陷不能因复现脚本曾通过而抹去。两版都没有全量真实模型 API 成绩。

## 移植到 A 的 B 长处

1. **Poison 差分回归。** 来源是 B `results/review-repro/reproduce_findings.py::verify_hidden_constraint_poison_invariance` 的“分别从原始 / poison 记录派生公开 context，再比较 feedback 和 trace”方法。B 旧的 `tests/test_s3_adapter_regressions.py` 用例有 R3 已记录缺陷，因此没有照抄该单测。A 的 `test_oracle_metadata_poison_preserves_public_context_feedback_and_trace` 在两份独立 case 上分别运行 controller，毒化只改 oracle 评分元数据，不改公开约束或表述；断言公开请求、修复 feedback 和去除计时抖动后的完整 trace 相同。A 会将源约束 violation ID 用于修复反馈，所以本测试刻意不声称 poison 原始约束也应保持反馈不变。
2. **明确的逐 seed gap 分母。** 来源是 B `tests/test_f1_pairing.py` 对可行、无解、缺失 gap 和零分母边界的断言风格，以及 `src/reporter.py::_seed_pairs` 的 per-seed paired 报告。A 在 `paired_seed_differences.csv` 增加 B2/B3 各自的 `gap_eligible`、`gap_denominator`、`gap_missing` 字段；测试同时放入已知无解、有效 OPTIMAL gap 和缺失 gap，验证无解不进入 gap 分母、missing 明列。A 原有聚合 `denominators.csv` 保留并继续使用。

另有两项 R4 修复及回归：`applicable_conditions` 只投影 `schema_version=1` 和字符串列表 `template_ids`，嵌套 validation / 任意键不再透传；每轮 trace 增加独立的 `claimed_objective`，audit 用原始约束 checker 和运行时 checker 重验声称值，伪造 `OBJECTIVE_MISMATCH` 被拒绝。复现结果保存在 `results/review-repro/r4_skill_projection_nested_condition_fixed.json` 和 `r4_objective_mismatch_gate_fixed.json`；最终全量存档数字以 `results/offline_merge_replay_final/` 和其 audit 为准：135 项测试通过、25,200 主事件、9,000 候选事件、1,242 最终失败、启用技能 0、API 0。Audit 为 `passed` 且 `skill_validation_verified=true`，重验 27,380 个计划、28,447 条主 trace、10,420 条候选 trace 和 1,925 个目标 mismatch 声称。
