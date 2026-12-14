# F2 对抗复审（A 版）

日期：2026-12-13。审查范围仅为当前 `proofloop-agent/`。未访问 `../proofloop-agent-b/`，未读取环境变量或真实密钥，未发起真实 API 请求；未修改实现代码。复现脚本只使用合成数据。

## R2 新发现 #7–#9 修复复核

| # | 结论 | 复现结果 |
|---:|---|---|
| 7. Oracle 标签认证 | 修复有效。正式输入按源码固定的完整文件摘要认证；自定义输入从中性原始约束重验标签和 proof。 | `oracle_label_tamper.py` 返回 `fix_verified=true`；约束摘要不变的标签、最优值及 proof 篡改均被拒绝。 |
| 8. 手工构造的循环 `Instance` | 修复有效。typed 输入经过规范校验，拓扑排序也有无法推进时的拒绝路径。 | `solver_instance_cycle.py` 返回 `fix_verified=true`；循环输入返回 `PRECEDENCE_CYCLE`，未触发 watchdog。 |
| 9. 晋级时的目标 gap 分母 | 修复有效。门槛在共同的逐例有效 gap 子集上配对比较；缺逐例数据或任一 repeat 的共同子集为空时不晋级。 | `skill_gap_denominator.py` 返回 `fix_verified=true`；伪造的总体均值改善不能掩盖共同样本恶化。 |

## 新发现

### 10. 已晋级 skill 把逐例 validation 成绩带进模型请求（中）

`SkillStore.evaluate()` 把完整门槛决定写入记录的 `validation`，其中包含 baseline/candidate 各 repeat 的逐例 `objective_gap_samples`。`freeze()` 将整条记录复制进快照，`retrieve()` 又原样返回；controller 把完整 skill 对象放入 `AdapterRequest.skills`，OpenMinds adapter 随后将它序列化进模型请求。相关路径见 `src/skill_store.py:226-231, 251-273`、`src/repair_controller.py:144-147` 和 `src/agent_adapter.py:401-409`。

纯合成复现成功晋级一个候选后，检索到的 skill 仍含 validation `case_id`、逐例 gap 和 `objective_gap_samples`；没有 API 调用。若 API 评测启用该 skill，处理 holdout 时模型会看到 validation 的逐例表现，造成验证数据泄漏。已发布 F2 回放的冻结 skill 集为空，因此没有证据表明已发布成绩受此影响。建议给模型请求构造只含规则和适用条件的投影，将 validation 证据留在审计存储中。

### 11. 通用归档审计接受损坏的 skill 晋级证据（中）

`src.audit_results.audit()` 对主事件做了 trace、汇总和覆盖核验，但对候选档案只检查 split 与 purpose，未重验候选 trace、候选事件覆盖数量或 `skill_validation.json` 中的门槛决定（`src/audit_results.py:202-208`）。随后返回的 `skill_snapshot_verified` 只说明自带摘要与 manifest 中的快照相等，不能证明晋级证据真实。

复现脚本 `python3 -B results/review-repro/r3_skill_evidence_audit.py` 用 12 个合成案例生成 180 条主事件、36 条候选事件和 2 个候选决定。干净档案审计通过；分别删除候选 trace、遗漏候选事件、篡改逐例 gap 与晋级决定后，通用审计仍全部返回 `passed`。复现没有 API 调用，临时目录自动清理。

范围限于通用 `audit_results.audit()` 的校验能力；这不证明正式 F2 档案已被篡改。固定发布档案的专用检查 `results/f2_artifact_check.py` 会从事件重新计算 validation gap 和晋级决定，本轮复核该检查通过。建议把这类校验纳入通用审计，或明确将其 `passed` 状态限定为事件与计划审计，不代表 skill 门槛证据已验证。

## 回归与口径核对

- F2 三个复现脚本均通过；R1 的六个复现脚本均退出 0，`metrics_archive_check.py` 为 `passed=true`、`issues=[]`。
- 完整测试：`python3 -B -m unittest discover -s tests -v`，130 项通过，6.847 秒。
- solver 独立对照：500 个固定随机案例和 50 个正式输入抽样全部匹配。
- F2 正式回放的通用档案审计通过：1200 案例、25200 主事件、7200 候选事件、1242 失败、20204 个计划重验；solver/API 调用均为 0。
- F2 专用产物检查通过，7200 条候选事件、新增逐例统计及晋级决定均通过核对，`unexpected_differences=0`。原始 F1→F2 比较仍如实报告 3 条元数据记录、117 个字段差异；这些是新增 schema 字段，不应表述为原始全匹配。
- 仓库密钥形态扫描的本轮重跑未完成，不据此声称本轮全仓扫描通过。没有读取、输出或保存真实密钥；loopback timeout 复现中的伪造凭证只在内存中构造。

本轮没有运行新的 holdout 评测或真实模型评测。除运行复现脚本生成其 JSON 报告及新增 `r3_skill_evidence_audit.py` / 对应合成报告外，没有改动实现代码。

## F3：新发现 #10、#11 处理结果（2026-12-13）

- **#10 已修复。** OpenMinds 请求构造时只投影 skill 的 `strategy`、`prevent_errors`、`advice` 和 `applicable_conditions`。逐例 `case_id`、gap samples、晋级决定、内部 ID 和状态仍保存在 SkillStore / `skills.json` 审计记录内。新增 poison 回归向已晋级 skill 注入 validation 成绩和标记，检查请求正文保留规则与适用条件且不包含证据；另验证冻结和检索后逐例证据仍留在存储中。
- **#11 已修复。** 通用 audit 从 development trace 重建候选定义和来源证据，再从主事件重建 baseline validation runs；逐个验证候选事件的来源、实际 skill ID、trace、摘要和完整 validation 身份覆盖；也验证合并候选的 trace（无论合并是否晋级）。它从归档事件重算每次 run 的指标、逐例 gap 和个体/合并门槛，并与 `skill_validation.json`、SkillStore 记录及冻结集合交叉核对。返回 `passed` 同时要求 `skill_validation_verified=true`。
- `python3 -B results/review-repro/r3_skill_evidence_audit.py`：12 案例、180 条主事件、54 条候选事件、2 个个体候选决定；干净归档通过。删除候选 trace、遗漏候选事件、篡改逐例 gap 后，三种损坏都被拒绝；报告 `audit_rejects_each_tamper=true`，API 0。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`：132 项通过，15.714 秒。新增请求 poison / 投影与候选 trace、覆盖、门槛篡改回归。
- 全量离线复评 `results/offline_f3_replay/`：1200 案例、25,200 主事件、1,242 失败、9,000 候选事件（4 个个体候选 × 1,800 条，加合并候选 1,800 条），耗时 186.331 秒、峰值 RSS 151,664 KiB、API 0。4 个个体候选均未达到 +5pp，合并未晋级，冻结启用 skill 数 0。输入摘要仍为 `2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b`。
- Holdout 主结果与 F2 一致：B0 最终通过率 73.33%、平均 gap 16.41%；B1 81.50%；B2/B3 98.22%、修复成功率 90.39%；B4 注错率 0% / 10% / 25% 分别为 100% / 99.33% / 98.22%。
- 新通用审计 `results/offline_f3_replay/audit.json`：`passed` 且 `skill_validation_verified=true`；重建开发候选定义并核验验证组 skill ID；25,200 主事件、9,000 候选事件、10,420 候选 trace attempts、27,380 个计划重验；运行 63.220 秒，solver / API 调用均为 0。
- 本段只使用当前 A 版目录与合成/固定公开输入；没有访问 `../proofloop-agent-b/`，没有运行 `env` / `printenv`，没有读取、输出或保存真实密钥，也没有发起真实 API 请求。本次是公开固定输入的回归复评，不是新盲测，未据 holdout 调整技能。
