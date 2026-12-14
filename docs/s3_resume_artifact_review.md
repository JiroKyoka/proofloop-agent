# S3 恢复续跑产物盘点

日期：2026-12-13。只读核对现有数据、结果和评测代码；没有运行 evaluator、没有再次访问已用 holdout、没有发起 API 请求，也没有读取 B 版目录。

## 已有全量评测

results/offline_s3/manifest.json 记录输入 examples/cases_1200.jsonl，SHA-256 为 b92be7517b7a7a6d3748d14f6d30a5fa9e672c32a752f2f9daf7bac36fc89f3c。对输入文件重算得到相同 hash；src.evaluator.load_cases 实际读取并接受 1200 例，拆分为 development 400、validation 200、holdout 600，oracle 为 900 OPTIMAL、300 PROVEN_INFEASIBLE。所有约束快照 hash 均匹配。

全量 events.csv 有 25,200 条数据行，七个条件行数为：B0 1,200；B1 3,600；B2 4,800；B3 4,800；B4 各注错率档 3,600。B2/B3 的额外 1,200 行来自 validation 三次配对运行。failures.jsonl 有 1,241 条失败记录；指标表有 21 行（七条件 × 三 split）。现存 metrics.csv、comparison.md、字段指标、分母、技能验证和失败记录构成完整旧数据集评测产物；manifest 标注 mock_driven_not_real_model、real_api_calls=0、25,200 行及 178.510 秒。B1/B2/B3 不能解读为真实模型成绩。

只用现有 CSV 重算聚合指标：21 × 28 = 588 个单元全部匹配 metrics.csv；敏感性表的 7 × 28 = 196 个单元也全部匹配。25,200 个事件身份（condition/split/seed/template/repeat）无重复；1,241 个失败身份与事件表 final_pass=false 子集完全相等。1,600 行 B2/B3 seed 配对的通过率与目标差距差值均为零。holdout_exclusion.json 的源事件 hash 与实际 events.csv 相等。旧 B0 的 361 条失败记录没有逐轮 trace（其余条件均有），当前代码已经为 B0 构建 trace；这属于旧产物可追溯性边界，不影响现存指标复算。

该旧全量集并非完全未暴露的 holdout：results/s3_integration_smoke/ 先用了前 12 个 seed，和旧数据 holdout 重叠 6 个。正式全量输出保留全部 600 个 holdout seed。holdout_exclusion.json 以 seed 为准排除了这 6 个 seed，从已有事件行生成 594 seed / 11,286 行敏感性表；记录表明没有重跑 solver、API 或案例。敏感性表适合作为旧结果的 post-hoc 更正，不能标为预注册或全新 holdout。

## 尚未纳入结果的新数据

examples/cases_s3_final_1200.jsonl 是另一份完整且可加载的 1200 例数据，seed 200000–201199，拆分为 400 / 200 / 600，oracle 为 901 OPTIMAL、299 PROVEN_INFEASIBLE。文件 SHA-256 为 2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b，所有约束快照 hash 均匹配；src.evaluator.load_cases 验证通过。对每例的三个文本表述与当前生成器的纯格式化函数逐字核对，3,600 / 3,600 一致；oracle_proof 的必需字段和状态/最优值/可行性字段关系完整，未重新求解这些 holdout。它与旧数据 seed 不相交，实例内容不同。

在本次盘点范围内没有找到引用此新数据 hash 的结果 manifest；它尚无 results/ 全量评测产物，README、评测文档和 EXECUTION_LOG.md 仍以旧数据及其污染敏感性结果为准。因此不能将这个命名为 final 的数据误称已评测的最终结果。当前 evaluator 源文件修改时间晚于旧 manifest 和旧 events.csv；旧结果目录没有当前代码路径会生成的 events.jsonl.gz 与 candidate_events.jsonl.gz。旧 manifest 未记录代码版本/hash，复现时应明确记录实际运行代码版本。

## 续跑建议

若要完成一次未先行暴露的离线留出评测，应将 cases_s3_final_1200.jsonl 作为新输入，在全新的结果目录完整运行 B0、B4 多档及 mock 驱动的 B1/B2/B3；不覆盖 results/offline_s3/。随后以新 manifest 的输入 hash 更新主评测表和执行日志，并将旧集 594 seed 结果保留为污染处置的历史敏感性分析。无需重新运行旧 holdout。

## 新全量完成后的独立只读复验

恢复执行者完成 results/offline_s3_final/ 后，审查者另用 Python 读取新输入、两个 gzip 档案、逐例 CSV、指标表和 skill 文件；没有调用 evaluator 或 solver，没有重新执行任何 holdout。以下结果来自该独立读取与聚合脚本的真实输出：

- 输入文件 SHA-256 与新 manifest 一致；新旧两个 1200 集合的 seed 交集为 0。新 manifest 记录 176.097428558 秒、峰值 RSS 141080 KiB，以及 901 OPTIMAL / 299 PROVEN_INFEASIBLE。
- events.jsonl.gz 可完整解压并解析 25,200 条记录，purpose 全为 evaluation，事件身份无重复，与 manifest 行数相同；归档每条内嵌 row 的全部字段与 events.csv 逐一对比，差异为 0。对 CSV 再独立聚合，21 行 × 28 列的 588 个指标单元全部匹配 metrics.csv。
- candidate_events.jsonl.gz 可完整解压并解析 7,200 条记录，只包含 validation，不含 holdout。四个候选各 1,800 条，即每个 repeat 的 600 条验证表述；repeat 为 0/1/2。把 skill_id/version 加入记录身份后，重复数为 0。四个候选决策已保存，combined_accepted=false。
- 七个固定条件的 holdout 都覆盖恰好 600 个源 seed。B0 每 seed 恰一条 canonical 输入，其余六条件每 seed 恰好 nl_v1_a/b/c 各一条，repeat 全为 0；没有缺 seed、额外 seed 或重复表述。
- failures.jsonl 的 1,242 个失败身份与归档 final_pass=false 的身份集合完全相等；全部失败都有 trace。正式事件和候选事件均无空 trace，修复轮数均不超过 2，轨迹长度均不超过 3。旧产物 B0 缺 trace 的问题已被新全量补齐。
- 从完整事件中的 parsing_fields.fields 独立累加，189 行字段级指标的 TP/FP/FN/N、exact match 和 micro-F1 全部匹配 parsing_fields.csv。
- SkillStore.load 的文件完整性验证成功；冻结 snapshot 与 manifest 完全相同，manifest_version 等于新输入文件 hash，启用集合为空，四个候选的提炼证据均来自 development。B2/B3 共有 4,800 对同 seed、模板、repeat 的事件，首轮/最终通过、计划有效性、无解识别、目标、差距、修复轮数、violation、失败类别、解析 TP/FP/FN 与节点数全部一致。

归档读取注意：B0 原始事件顶层不含 case_id/seed/split 等身份，其完整身份与条件指标保存在内嵌 row 中；按 e['row'] 读取即可统一处理。这不影响最终 CSV、失败记录和归档的可审计性。
