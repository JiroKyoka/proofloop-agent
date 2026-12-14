# F3 对抗复审（独立复核）

日期：2026-12-13。范围仅限当前 `proofloop-agent/`。未访问 `../proofloop-agent-b/`，未读取环境变量或真实密钥，未发起真实 API 请求。未修改实现代码；新增两个只用合成数据的复现脚本。当前 `.git/` 目录为空，`git status` / `git rev-parse` 无法使用，因此本报告按文件检查记录改动范围。

## 复核结论

| 项目 | 结论 |
|---|---|
| #10 请求 skill 投影 | 普通顶层 `validation` 数据确实被过滤；发现嵌套字段绕过，修复尚未覆盖所有输入形态。 |
| #11 晋级证据通用审计 | 删除候选 trace、遗漏候选事件和篡改门槛样本均被拒绝；发现 `OBJECTIVE_MISMATCH` 的真实性无法从存档重验，是一条额外边界。 |
| 全量测试 | 132 项通过。 |

### #10：白名单字段内部仍可带出逐例 validation 数据（中）

`_project_prompt_skill()` 只复制 `strategy`、`prevent_errors`、`advice` 和 `applicable_conditions`，因此常规 skill 的顶层 `validation`、ID、状态和晋级证据不会进入请求（`src/agent_adapter.py:76-85, 414-417`）。已有 poison 回归验证了顶层字段的隔离（`tests/test_agent_adapter.py:279-310`）。

但 `applicable_conditions` 被整体深拷贝，没有按子字段投影。如果传入的 skill 把 `objective_gap_samples` 和 `case_id` 放进 `applicable_conditions.validation`，这些逐例数据会进入 OpenMinds 请求正文。正常 `SkillStore.derive()` 只生成 `schema_version`、`template_ids`（`src/skill_store.py:194-200`），所以普通生成路径不会产生该结构；不过 adapter 接受的请求对象没有验证这个嵌套 schema，且 SkillStore 文件摘要只能发现未同步改摘要的损坏，不能认证摘要由可信来源生成。

复现：

```text
python3 -B results/review-repro/r4_skill_projection_nested_condition.py
=> top_level_validation_excluded=true
=> nested_validation_sample_in_request=true
=> transport_mocked=true, real_api_calls=0
```

该脚本拦截并读取序列化后的请求体，仅使用合成案例标记。建议将 `applicable_conditions` 限定为固定 schema 的新对象，只允许 `schema_version` 与 `template_ids`，不要透传任意嵌套字段。

### #11：已验证的损坏会拒绝；不可重验的 objective mismatch 仍可影响晋级（中）

先复跑已有合成档案复现：干净档案审计通过；删除 candidate trace、遗漏一个候选事件、修改逐例 gap 样本后，三种档案都被通用审计拒绝。此次生成 12 案例、180 条主事件、54 条候选事件和 2 个候选决定，API 调用为 0：

```text
python3 -B results/review-repro/r3_skill_evidence_audit.py
=> baseline_audit=passed
=> candidate_trace_removed=rejected
=> one_candidate_event_omitted=rejected
=> paired_gap_and_promotion_tampered=rejected
=> audit_rejects_each_tamper=true
```

不过，`src.audit_results._recheck_plan()` 会排除 `OBJECTIVE_MISMATCH` 后复验计划约束（`src/audit_results.py:30-41`）。历史 trace 未保存 solver 声称的 objective，所以该标记本身无法复核；已有测试也明确断言给有效计划添加这个标记后，底层检查仍接受（`tests/test_evaluator.py:188-197`）。审计据此重建 validation run 和晋级门槛（`src/audit_results.py:48-76, 240-350`）。

新增窄复现直接调用审计使用的 trace 检查器与晋级门槛：对有效计划追加伪造的 `OBJECTIVE_MISMATCH` 并更新依赖字段，检查器接受该 claim；在 20 个合成 validation 身份上，baseline 每轮少记一例通过，candidate 保持相同的 19 个配对 gap 样本，门槛仍判 `promoted=true`（差值正好 5pp）。

```text
python3 -B results/review-repro/r4_objective_mismatch_gate.py
=> valid_plan_with_forged_mismatch_claim_accepted=true
=> synthetic_gate_promoted_at_5pp=true
=> paired_gap_count_per_repeat=19, real_api_calls=0
```

这是 trace 检查器和门槛组件级复现，没有同步重写一整套 archive 并调用最外层 `audit()`；完整归档利用是根据其调用链推断。攻击需要一致更新事件及其派生报告，单文件篡改仍会被交叉核对拒绝。若要让 `skill_validation_verified=true` 证明晋级依据，还需保存可独立验证的 solver claimed objective，或让审计能够重建该 claim；否则应将此验证状态的保证范围限定为可重验的约束和存档一致性。

## 测试与安全范围

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`：132 项通过，12.582 秒。包括顶层 validation poison 隔离，以及候选 trace、覆盖和门槛损坏拒绝。
- `r3_skill_evidence_audit.py` 和两个新增 `r4_*.py` 复现均使用合成输入；请求投影复现使用 mock opener，未访问网络。
- 未运行新 holdout 或模型评测。没有读取、输出或保存真实密钥；未运行环境变量转储或密钥形态扫描。
- 本次新增：`docs/reviews/adversarial-4.md`、`results/review-repro/r4_skill_projection_nested_condition.py`、`results/review-repro/r4_objective_mismatch_gate.py`。R3 复现按脚本设计重写其合成结果 JSON `results/review-repro/r3_skill_evidence_audit.json`；实现文件未改。

## F4：#12–#13 修复结果（2026-12-13）

- **#12 已修复：适用条件改为固定 schema 投影。** `src/agent_adapter.py::_project_prompt_skill()` 只输出 `schema_version=1` 和字符串列表 `template_ids`；任意未知键、validation 样本和嵌套对象都不进入请求。schema version 用严格整数校验，`true` 不会作为版本 1 接受；非法条件整体省略。新增回归在 `applicable_conditions` 内放入合成 `case_id`、`objective_gap_samples` 和未知嵌套标记，并覆盖 bool 版本和非法列表项。
- **#13 已修复：审计可重验目标声称。** 每轮 controller trace 与 B0 trace 保存 `claimed_objective`，与 final evaluator 重算的 `objective` 分开。`_recheck_plan()` 用原始约束重新计算目标并传入存档声称，比较完整 source violation 集；trace 审计也在解析输入上重跑 checker 并核对完整 runtime violation 集。缺失或非整数声称、伪造 mismatch 标记都会被拒绝；真实不匹配只有在保存的声称确实与重算值不同且 violation 一致时才通过。`skill_validation_verified=true` 因而建立在可重验的目标声称上。
- 对抗复现脚本已转为修复断言：`r4_skill_projection_nested_condition.py` 报告 nested sample / 任意嵌套字段均排除且允许字段保留；`r4_objective_mismatch_gate.py` 报告伪 mismatch 被拒绝、保存的真实 mismatch 可重验。两份均为合成输入、API 调用 0。
- B 长处移植另有回归：controller poison 差分测试分别从原始和只毒化评分元数据的记录运行；paired B2/B3 报告逐 seed gap eligible / denominator / missing，并测试无解样本和缺失 gap 的处理。由于 A 明确把 source violation ID 用于有限修复反馈，poison 用例只断言评分元数据不会改变公开请求、反馈和 trace，不声称更改原始约束时反馈必须不变。
- 合并后全量 `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`：135 项通过；完整结果见 `results/unittest_merge_final.txt`。最终离线档案和审计数字见 `results/offline_merge_replay_final/` 与 `EXECUTION_LOG.md`。
- 过去 F1–F3 存档没有 `claimed_objective`，其历史 audit 结果仍按原报告解释；本次复跑在 25,200 主事件、9,000 候选事件中分别保存 28,447 次主 trace 和 10,420 次候选 trace 的 solver 声称。
