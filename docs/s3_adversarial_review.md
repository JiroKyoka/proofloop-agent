# S3 独立对抗审查记录

日期：2026-12-13。范围：A 版的 adapter、controller、skill store、evaluator 和 reporter。
未读取另一个实现目录。以下数字来自所列命令的实际输出；不构成真实模型评测。

## 第一轮发现及修复

| 发现 | 影响 | 修复与复审证据 |
|---|---|---|
| reporter 原先对逐例 F1 求平均 | macro-F1 被误标为设计要求的 micro-F1 | 改为汇总 TP/FP/FN；两例 F1 为 1、0 的不等规模探针得到 micro-F1=0.16666666666666666，而非 0.5 |
| 正确无解识别与已提交计划 checker 成功混在同一命名 | 无计划的成功可能被误读为计划有效 | 分列 first_pass_rate、first_checker_pass_rate、plan_final_valid_rate；Markdown 明示 pass 包括正确无解识别 |
| 最优差距分母未列缺失 | 解析失败与无计划可能被均值隐藏 | denominators.csv 补 eligible/missing 和三态 oracle 数量 |
| skill 证据只相信 split 字符串 | holdout seed 可误标 development 进入记忆 | derive 再校验 split_for_seed(seed)，误标探针已拒绝 |
| 重复同一 run_seed 可冒充三次验证；空验证集、缺标识、负 gap 也可通过 | 晋级门槛无有效证据约束 | 要求至少三次不同 run_seed、正 n、相同非空 manifest、非负 gap；空 gap 不晋级 |
| SSE completed 后仍等待 EOF | 服务器保持连接时已完成响应可能被记为网络失败 | completed 为终止事件；测试拒绝完成后继续读取 |
| 仅匹配原始响应文本中的 key | JSON Unicode 转义的认证回显可能穿过过滤 | 同时检查解码后的 JSON 字符串；测试使用合成 marker，不读取真实 key |
| mock 未检查 skill 适用模板 | 可能在未验证模板应用规则 | 检查 applicable_conditions 的 schema_version/template_ids |

OpenMinds 路径还覆盖拒绝重定向，避免 Bearer 头被转发；网络异常不保存异常消息、响应 body 或认证头；可选 metrics 回调仅包含 model、elapsed_seconds、input_tokens、output_tokens。

## 实际运行命令及结果

`python3 -m unittest tests.test_agent_adapter -v`：18 项测试通过（复审运行 0.408 秒）。覆盖三模板真实文本提取、可复现故障、三类错误、成功与失败修复、启停与适用条件、delta/done/completed 去重、多 part 顺序、截断流、终止事件、缺 key、请求头/请求体和认证信息过滤。

`python3 -m unittest tests.test_repair_controller tests.test_skill_store tests.test_evaluator tests.test_reporter -v`：29 项测试通过，0.874 秒。覆盖源约束复验、schema 两轮停止、无解声明不反馈 oracle、UNKNOWN 不当无解、冻结后禁改、验证门槛、完整微型流程和指标分母。

额外交互式 `python3 -` 探针在修复后输出：

```text
holdout seed mislabel: REJECTED
development seed: ACCEPTED
duplicate run seed: REJECTED
empty validation: REJECTED
no run identity: REJECTED
negative gap: REJECTED
```

该探针使用 development seed=0、holdout seed=3；伪造事件 split='development'。验证门槛探针传入同 run_seed 三次、n=0、缺身份字段或负 gap，并检查 evaluate 拒绝。最初执行时 n=0 与缺身份字段仍晋级；修复后重跑如上，已增加持久回归测试。

另用 Spy adapter 回传伪造 oracle_status、optimal_value、feasibility、original_constraints 和身份，controller 的 initial_payload 输出不含 oracle 或快照，case_id/seed/split 均保留可信来源。请求字段仅为 case_id、feedback、previous_output、round_index、seed、skills、split、template_id、text。

AlwaysBad adapter 的 schema 错误探针输出 calls=3、repair_rounds=2、failure='schema_error'；反馈仅含 code/path/source，未发现 oracle 字段。

## 边界与后续复审

- 无解声明对真无解与假无解同样停止；真值仅事后评分。这使 false infeasibility 可能保留为失败，但不通过 oracle 答案决定修复方向。
- skill 晋级只看开发候选与三次验证，冻结后 holdout 不产生 derive/evaluate/withdraw 调用。测试验证了这一顺序。
- mock 技能效果是显式的按错误类别字段重读模拟，不能据此声称真实模型语言理解或记忆收益；真实 API 全量评测属于后续段。
- 本审查仅运行本地夹具与离线探针，没有发起真实 API 请求。真实冒烟次数与服务 token 计数由根执行者另记。

## 中断续跑复审（2026-12-13）

恢复时 79 项 unittest 全部通过，旧全量没有重做。另行审查 adapter/controller 发现并修复三处边界：

| 发现 | 修复与证据 |
|---|---|
| 非法 JSON 的 API 输出原先被放入 payload，无法解码的 Unicode 转义回显可能随 trace 保存 | 非法响应只返回 OUTPUT_JSON_INVALID，payload=None；用合成 marker 测试，不读取真实凭证 |
| 多轮 usage 累计忽略 None，部分总量可能被误报为完整成本 | 任一轮缺该字段则累计为 None；完整含零、缺输入、缺输出均覆盖 |
| completed 显式空 output 或 refusal 未清除先前 delta 草稿 | 最终 output 列表总是替换草稿；空文本报 MISSING_OUTPUT_TEXT；缺 output 字段仍兼容 delta-only 流 |

`python3 -m unittest tests.test_agent_adapter tests.test_repair_controller -v`：34 项通过，0.643 秒。SkillStore 独立复核 `python3 -m unittest tests.test_skill_store -v`：9 项通过，无需改动；逐行 split 可由 evaluate 的 validation 参数提供，当前 evaluator 仅从 validation 构造该指标，不宣称摘要 hash 能证明外部调用者诚实。

新增 `src/audit_results.py` 不调用 solver 或 adapter，核对 gzip / CSV、字段事实与聚合表、失败身份、冻结版本、固定条件覆盖，并从原始约束检查已存计划。开发中首次用顶层身份读取 B0 事件触发 KeyError，改为所有条件统一读内嵌 row；微型集成回归还篡改指标表并要求审计拒绝。修正后 evaluator 六项测试通过（1.204 秒）。

首次完整复审命令 `python3 -m unittest discover -s tests -v`：82 项通过，4.727 秒。新全量独立产物审查还复算了 189 行字段表、核对全部 7200 候选事件与 B2/B3 4800 对行为；记录见 `docs/s3_resume_artifact_review.md`。没有对新 holdout 的失败进行策略调整或再次求解。

最后一次独立审查构造了“只有目标声称错误，计划约束满足”的存档反例，发现审计未获得原 claimed objective，不能直接拿无 claimed objective 的 checker.valid 比对原 verdict。已改成精确重放约束违反项并重算目标，单列无法重放的目标声称计数；有 OBJECTIVE_MISMATCH 的有效约束计划与新增真实区间错误均有回归覆盖。最终全套 82 项通过（6.709 秒）；最终档案审计通过（22.564 秒），其中 1417 次目标不匹配声称缺原值，不能宣称独立复核这些原声称。未改变任何评测输出或重跑 holdout。
