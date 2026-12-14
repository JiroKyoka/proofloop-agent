# S4 离线回放与逐事件核对

这是对已暴露的同一输入进行复现检查，不是新的盲测成绩，也不用于技能选择。首次正式报告仍是 `results/offline_s3_final/`；S4 回放独立保存在 `results/offline_s4_replay/`，没有覆盖正式档案。全部数字来自命令输出和各自 manifest / metrics。

## 运行范围与命令

只使用 A 版当前项目、Python 3 标准库与现有合成输入；没有调用 API，没有读取 B 版目录。启动前检查回放目录不存在。实际运行：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_s4_replay
PYTHONDONTWRITEBYTECODE=1 python3 -m src.audit_results --results results/offline_s3_final --input examples/cases_s3_final_1200.jsonl
PYTHONDONTWRITEBYTECODE=1 python3 -m src.audit_results --results results/offline_s4_replay --input examples/cases_s3_final_1200.jsonl --out results/offline_s4_replay/audit.json
PYTHONDONTWRITEBYTECODE=1 python3 -m src.verify_replay --reference results/offline_s3_final --replay results/offline_s4_replay --input examples/cases_s3_final_1200.jsonl --out results/s4_replay_verification.json
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_verify_replay -v
```

输入 SHA-256：`2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b`。两次运行均为 1200 规范实例 / 3600 表述，development / validation / holdout 为 400 / 200 / 600；901 `OPTIMAL`、299 `PROVEN_INFEASIBLE`、0 `UNKNOWN_BUDGET`。

## 全量结果与成本

| 项目 | S3 首次正式档案 | S4 同输入回放 |
|---|---:|---:|
| 主事件 | 25200 | 25200 |
| 候选 validation 事件 | 7200 | 7200 |
| 最终失败 | 1242 | 1242 |
| 冻结启用 skill | 0 | 0 |
| 实际 API 调用 | 0 | 0 |
| 完整 evaluator 耗时 / 秒 | 176.097428558 | 236.280898871 |
| 峰值 RSS / KiB | 141080 | 135616 |

回放与其它 S4 工作并行，运行成本受当时负载影响；这些成本不作为独立性能提升或退化实验。每个结果目录中的 `comparison.md` 由同一 reporter 生成，标题沿用 `Offline S3 comparison`，目录身份由 manifest 和本报告区分。

## 稳定字段检查

`src.verify_replay` 逐条读取完整 gzip 事件，不只比较最终成功率或汇总。比较保留顺序、类型、完整每轮 payload、计划、violations、节点数、模板、seed、证明预算、skill 版本及证据。各产物的规范化摘要和原文件摘要见 `results/s4_replay_verification.json`。

| 产物 | 比较记录数 | 有差异记录 |
|---|---:|---:|
| events.jsonl.gz | 25200 | 0 |
| candidate_events.jsonl.gz | 7200 | 0 |
| events.csv | 25200 | 0 |
| metrics.csv | 21 | 0 |
| parsing_fields.csv | 189 | 0 |
| denominators.csv | 84 | 0 |
| paired_seed_differences.csv | 1600 | 0 |
| error_categories.csv | 39 | 0 |
| failures.jsonl | 1242 | 0 |
| selected_examples.json | 1 | 0 |
| skills.json | 1 | 0 |
| skill_validation.json | 1 | 0 |
| manifest.json | 1 | 0 |
| 合计（不同格式重复记录同一事件） | 60779 | 0 |

仅排除六个精确字段名：`adapter_seconds`、`elapsed_seconds`、`latency_seconds`、`p50_latency_ms`、`p95_latency_ms`、`peak_rss_kib`。`time_limit_seconds`、`due_time`、`runtime_valid` 等语义字段仍比较。`skills.json` 根层整文件摘要覆盖 validation 延迟，故不把其不同摘要当语义差异；两份文件完整性由 `SkillStore.load` 分别校验。冻结 snapshot 摘要与全部源约束 / 证据摘要保留比较。

生成的 Markdown 比较表与 audit 元报告不直接比较；前者对应的 `metrics.csv` 已比较，后者包括本次耗时与原文件摘要。当前源码 SHA-256 记在验证 JSON 中；S3 原 manifest 未保存源码摘要，因此不能追溯声称 S3 源码与本次逐字相同。

## 独立原始约束复验与局限

两份档案分别通过 `src.audit_results`：25200 主事件、7200 候选、1242 失败身份一致；28447 轮轨迹、20204 次保存计划从原始约束重新检查；汇总与档案一致，冻结快照完整。只读审计调用 solver / API 均为 0。S3 审计耗时 81.994961762 秒；S4 审计耗时 79.384364657 秒，两者均在并行负载下运行。

历史轨迹保存 final evaluator 重算目标，未保存 solver 原 claimed objective，故 1417 次 `OBJECTIVE_MISMATCH` 声称的原值不能独立重放。审计逐项重算计划约束与目标并明确单列这一限制；稳定档案一致不能补回缺失的历史证据。回放没有制造新的语言模型能力证据，API 全量指标和三轮失败迭代结果均待全量实测回填。

比较器 6 项 unittest 全部通过（0.005 秒），覆盖仅成本变化、嵌套计划变化、额外记录、类型改变、事件顺序变化，以及冻结 snapshot 摘要不得随文件摘要一起被忽略。
