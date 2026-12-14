# Agent 闭环与隔离边界（S3）

系统仍然是单 Agent 的固定工具循环：文本解析、规范校验、精确求解、运行时 checker、原始约束 final evaluator，然后在反例存在时最多修复两次。两次修复意味着最多三次解析调用。每轮保存解析状态、求解证明状态、checker violation ID、预算、模型与 token 计数。超限失败保留轨迹。

## 两种适配器

`src/agent_adapter.py` 定义 `AdapterRequest`、`AdapterResponse` 和 `AgentAdapter.parse`。适配器只接收公开文本、可信实例身份、前次输出、最小反例和启用的 skill 数据；它不接收原始约束快照、可行性标签、最优目标或 oracle 答案。返回值中的实例身份由本地代码补齐，可行性写为 UNKNOWN，最优值为空。

MockAdapter 从三种合成模板的可见文本用规则提取约束。每个表述用独立 SHA-256 派生抽签决定是否注错，以及选择漏项、错值或 JSON 格式错误。seed、case、模板和运行 seed 相同，注错与修复选择相同；耗时自然随机器负载变化。注错概率以表述为单位，不能把配置的 25% 等同于实际失败率：漏掉的约束可能恰好不影响计划，也可能由后续工具捕获。

默认注错率为 25%，反馈后的单轮重读成功概率为 75%。修复从公开文本重读，而非从答案拷贝。冻结的 `reread_fields` skill 在模拟器里阻止相应类别的注错，作用是显式设定的机制模拟。因此即使 mock 指标很好，也不能推断真实模型的语言理解或 skill 学习效果。

OpenMindsAdapter 用标准库 urllib 调用 `https://openminds.one/v1/responses`，模型 `gpt-6.1-sol`，`stream=true`，请求含 `User-Agent: codex_cli_rs/0.164.0` 和 `originator: codex_cli_rs`。密钥仅从进程环境变量 OPENMINDS_API_KEY 读取，不加载 .env，不缓存。禁止 HTTP 重定向，避免认证信息转发至其它来源。配置的 timeout 是连接与完整 SSE 流共享的 monotonic 总时限；每次读流都会收紧 socket 的剩余等待时间，超限返回 `TOTAL_TIMEOUT`。

SSE 处理 delta、done 与 completed 的重复文本，按 output/content 索引合并，并提取 completed.usage。显式 completed.output 是权威输出；空列表或 refusal 会清除先前 delta，并返回缺少文本的错误。EOF 截断、failed/incomplete、非法 JSON、超时或超出响应大小上限均明确失败。非法 JSON 的响应原文不进入 payload 或日志，避免无法解码的转义凭证回显被持久化。服务端错误正文、异常文本和认证头均不写日志；调用统计仅白名单保存模型标识、耗时和输入/输出 token 计数。任一轮缺失 usage 时，对应累计 token 记为缺失，逐轮已知计数仍保留。模板版本在适配器中固定；未发送接口兼容性未知的温度参数。

## 两个 checker 的职责

运行时 checker 重新检查 Agent 的解析约束，可定位资源冲突、前置、硬截止、时域、时长和目标值。final evaluator 从 manifest 的原始约束快照读取真值并先校验 SHA-256；它能够发现 Agent 与 solver 共同漏掉的约束。反例只传违反项与涉及任务，不传完整真值或最优值。

正确识别已证明无解属于可行性识别成功，没有可供 checker 通过的排程。源 oracle 仅用于评测评分，不用于决定是否向 Agent 反馈无解标签。对 parsed solver 的 PROVEN_INFEASIBLE 统一停止；错误无解被记为失败，当前不会用隐藏答案触发修复。这是闭环的一项明确边界。

## Skill 生命周期

候选只从 development 的失败类别与 seed 证据提炼，是建议字段重读的数据记录，不执行代码。validation 对同一组 seed 的 B2 与候选 B3 做三次配对运行；平均最终成功率至少提高 0.05，且共同有效 OPTIMAL 样本的平均目标差距不增加，才启用候选。每次运行提交全部验证事件的 `(case_id, seed, template_id, objective_gap)`，无 gap 也保留 null；先核对所有样本身份，再仅在两组均有 gap 的身份交集上计算配对均值。缺少逐例数据或任一次共有分母为空时标记不可比较并禁止晋级。候选及组合集合统一调用 `compare_validation_runs`，保存 `paired_gap_counts` 和逐次配对均值。证据和版本随记录保存；未通过门槛仍是候选，不默认启用。

晋级或撤回后冻结版本与集合 hash，holdout 仅使用该快照。holdout 的失败日志用于报告，不能回流候选或改变冻结版本。没有 skill 晋级时，B3 使用空启用集合也是有效实验结果。

运行命令、真实产物及指标分母见 `docs/02_reproduction.md`、`docs/04_evaluation.md` 与 `results/offline_s3_final/`。完整压缩事件档案包含成功和失败的各轮解析，独立的候选档案只含 validation；`python3 -m src.audit_results` 可复核已有结果。已固定完整摘要的正式输入无需重新求解；自定义输入会额外重验 oracle 标签并记录调用次数，不调用 adapter。历史 `results/offline_s3/` 保留六个先行烟测重叠 seed 的处置记录。
