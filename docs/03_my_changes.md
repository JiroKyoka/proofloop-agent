# 03｜我的改动：让错误可定位、结果可复验

本篇把“做了哪些模块”连接到“防止什么错误、怎样验证”。[问题定义](01_source_and_problem.md)先固定数学目标，[复现方法](02_reproduction.md)给出命令，[评测解读](04_evaluation.md)再判断净收益。

## 1. 从模糊文字到有边界的数据契约

`constraint_normalizer.normalize_instance()` 把输入验证为不可变 dataclass：4–8 任务、2–3 资源、时域 1–12、时长 1–H、权重 1–10，可选 soft due/hard deadline 在 0–H。Python 中 bool 是 int 的子类，预检专门拒绝 `true` 作为时长或时刻。未知资源、未知前置、重复 ID、空资格、自环和环都有稳定拒绝码及 JSON 路径。

F2 将直接传入的 `Instance` 同样还原并校验；solver、oracle、EDF 和 checker 不再信任手工构造的 dataclass。solver 的拓扑预处理也在无法推进时立即拒绝循环，watchdog 回归防止预算检查前卡死。

`due_time` 可以省略或为 null；二者在规范输入中都表示不产生迟到罚项。硬截止比任务时长还小仍是结构合法的排程问题，应让 solver 证明不可行；它与图有环这种输入结构错误分开。根对象包含 oracle 等生成元数据，控制器只抽取 `horizon/resources/tasks`，再补入可信身份和中性标签，模型给出的 optimum、manifest 或身份不会成为求解依据。字段完整说明见[data_contract.md](data_contract.md)。

这样的边界让求解与测试可在 1.5 核 / 6GB、无 GPU 的条件下完成。代价是超出范围的调度场景需要新合同和后端；1000+ 表示许多小实例，不能当作千任务单例的可扩展性证据。

## 2. 可重建的数据与原始真值

`casegen.generate_case()` 从固定 seed 生成任务，先构造隐藏 witness 保证可行例的一致性，再增加不破坏 witness 的前置和硬截止。不可行例用同一必需资源的总工作量大于 H 构造；当前负样本分布因此较窄。生成器输出三种文本模板，但每个规范实例只决定一次 split，所有表述继承该 split。

Agent 面对的任务列表与 `original_constraints` 是深拷贝分离的。后者只保留约束和身份，没有 oracle 标签或最优值；canonical JSON 的 SHA-256 随快照存入 manifest。最终评测读取原始快照，而不把解析结果当作 ground truth。哈希能发现意外修改，不是认证签名。

F2 增加源码内固定的完整数据摘要以认证两份正式输入的 oracle 标签；自定义输入从中性原始约束重新求解并核对标签和 proof。自行更新输入旁摘要不能绕过重验；准入预算及 UNKNOWN 边界见数据契约。

1200 个正式实例使用 seed 200000–201199，拆分 400/200/600；旧集、固定 smoke 与正式集 seed 不相交。旧 S3 曾暴露六个 holdout seed 的历史事实和事后排除汇总保留，没有用重写文件掩盖。

## 3. 为什么选 B&B，怎样保证剪枝不丢最优解

[求解方法比较](solver_method_comparison.md)讨论 B&B、CP/CP-SAT、启发式/局部搜索和 MIP。当前要求零第三方依赖、规模很小，选择自己实现的有限域 B&B；CP-SAT/MIP 后端需要第三方求解器，EDF 用作低成本基线和可行上界。这里的比较是建模与工程取舍，不是四种求解器都实装跑分。

`solver.solve()` 为每个任务建立所有合法 `(resource_id, start)` 候选位置，结束时刻不超过 `min(H, hard_deadline)`。选择一项后，先删除与新占用冲突的候选，再沿拓扑顺序传播前置的最早完工界，反向传播后继的最晚开始界；候选域空则该分支不可行。MRV 挑候选位置最少的任务，平局用 ID，域顺序固定。后继也可以先被选择，因为双向传播会维护与尚未安排前置的关系。

下界为已排任务确切成本，加上各未排任务在各自剩余域中最早完工的成本：

```text
LB = fixed_cost + Σ未排任务 cost(task, min_candidate_completion)
```

成本随完工时刻单调不减；这份下界忽略未排任务相互争用，因而是乐观的，不能超过任何可行补全的成本。`LB≥当前最好值` 才剪枝；把最小完工错写为最大完工会高估下界、可能剪掉更优计划。该变异可作为后续扩展方向；本次 S4 变异集合没有覆盖“min 改 max”。

EDF 找到的可行计划先作 incumbent 上界；在预算未尽时穷尽所有可能改进它的分支，才返回 `OPTIMAL`。无可行叶且证明完成才是 `PROVEN_INFEASIBLE`。节点/时间任一耗尽都是 `UNKNOWN_BUDGET`，可以保留 incumbent；最后一次传播跨过时间边界也会按超预算处理。

## 4. checker 与 final evaluator 防哪两类共错

`checker.check_schedule()` 不引用 solver 的成本或传播函数。它先重算 `end=start+原约束duration`，再检查缺失/重复任务、未知或不合格资源、半开区间重叠、前置顺序、负开始、时域、硬截止和目标值。soft due 只改变 `CostBreakdown` 的迟到成本，不作为违规。

当解析把时长 1 错读为 2 时，solver 与 runtime checker 可能对同一份错误解析达成一致。`final_evaluator.evaluate_manifest()` 从原始快照读取真实时长，先核对 hash，再复验计划，因而能给出 `END_MISMATCH` 和 `OBJECTIVE_MISMATCH`。固定 smoke 900000 的[真实演示](tutorial.md)就覆盖这个路径。

final evaluator 和 runtime checker 共享 checker/normalizer；这里独立的是输入来源和不依赖搜索状态，不宣称所有实现互相完全隔离。为降低公共代码的盲点，另有独立穷举 oracle 与性质/变异检查。checker 只验证一份计划可行及成本一致，不能替代最优性或不可行性证明。

## 5. 修复循环必须有边界，也必须避免答案泄漏

`repair_controller.run()` 固定最多两轮修复，即最多三次解析请求。反馈保留稳定 violation ID、任务、资源和必要冲突区间；不向 adapter 返回整份原始快照或 oracle 最优计划。解析失败在 normalizer 层定位；可以排出的候选分别经过 runtime 和原始约束检查。失败保留轨迹而不无限循环。

若对解析后的输入证明无解，控制器直接停止，真无解与错解析导致的假无解遵循相同停止规则。隐藏 oracle 只用于事后评分；`FALSE_INFEASIBILITY` 是评分标签，不回流给 adapter。development seed 200143 的真实失败显示这一代价：T3 时长被错读为 3（原值 2），与前置和硬截止一起使解析问题无解；原始问题最优值是 36，系统仍保留失败。若因已知真值而强制修复这类案例，就泄漏了测试答案。

mock 按 run seed、案例身份、模板及用途哈希稳定抽样注错；修复时按固定概率撤销，skill 则显式抑制匹配类别注错。这是可以控制的机制模型，不是拟真的语言模型。25% 是初次注错抽样概率，不是期望看到恰好 25% 首轮失败：有限样本波动、错误是否影响计划、错误类别都会改变首轮通过率。

## 6. skill 的证据先于默认启用

`SkillStore.derive()` 仅接受 development 事件，验证声明 split 与实际 seed 规则均属于 development，混入 validation/holdout 时拒绝整批。候选是 JSON 数据，包含失败签名、适用模板、策略、证据 seed、数据版本和启停状态，不能执行任意代码。

`evaluate()` 要求同 manifest、同 n、相同且彼此不同的三个 run seed 配对，并验证包含 null gap 的全部样本身份一致。候选平均最终成功率相对 B2 至少 +5pp，按共同有效 OPTIMAL 身份配对的目标差距均值不恶化，才能晋级；缺少逐例数据或任一次共有分母为空则不晋级。已晋级规则的组合使用同一比较函数再次验证，不达标则在 validation 阶段撤回。最后 `freeze()` 固定版本和 hash，之后的 derive/evaluate/withdraw 都拒绝；holdout 失败不能进入记忆。

实际 validation 中 B2 三次平均 98.6111%，四候选只提升 +0.2222 / +0.0000 / +0.5000 / +0.6667pp，因此默认启用集合为空。B3 的冻结空集合与 B2 配对行为一致。这是验证门槛保留的负结果；不能宣传为记忆提高了成绩。

## 7. 让报告可追溯，而不是手工维护数字

`evaluator` 保存事件，`reporter` 从逐例行计算 micro-F1、成功、计划有效、已证明无解识别、gap、修复和资源指标。CSV 保留分母和缺失数；没有 token usage 的 mock 对应空值。每个成功与失败事件的解析、计划和反例进入 gzip，候选验证另档，不仅保存“精选成功例”。

`audit_results.audit()` 从 gzip 对比 CSV、复算汇总、检查失败身份和 skill 冻结，并从原始约束检查存档计划。已固定完整摘要的正式输入不运行 solver 或 adapter；自定义输入的 oracle 重验单列 solver 调用数。它还确认每个固定条件/表述的 holdout 身份在该目录中恰有一条。目录内身份唯一不等于在所有历史实验中只执行一次；S4 replay 是已公开数据的回放。

API adapter 单独处理 OpenMinds Responses SSE，必须收到完成事件，显式最终空输出/refusal 清掉过时 delta；响应字节有上限，redirect 被拒绝，异常只记录安全标签。密钥只从进程环境 `OPENMINDS_API_KEY` 读取；真实认证数据不进入 payload/轨迹。任何一轮缺某类 usage 时，对应累计 token 为 None，不用部分和冒充完整成本。S4 API 数字均为**待全量实测回填**。

## 8. 测试证据及其边界

| 层 | 已实现的检查 | 可以发现什么 | 不能据此声称什么 |
|---|---|---|---|
| unittest 回归 | 数据边界、稳定码、预算、SSE、修复、skill 冻结、指标/审计篡改 | 已知边界和先前修复的问题复发 | 测试通过不等于没有未知错误 |
| 独立小案例穷举 | 40 个混合随机 + 60 个构造可行小例，与 B&B 逐例对照状态/最优值 | 搜索传播或剪枝丢解 | 这 100 例不是从正式 1200 例抽取的 10% 审计 |
| 随机性质测试 | 80 个权重/due/时移实例逐一注入重叠、前置、硬截止、时域、目标错误 | checker 对一类违规的普遍反应 | 不能替代所有合法/非法输入的证明 |
| 1000 例 benchmark | solver 状态/值与 casegen 存储标签比对；可行计划经 checker | 运行回归、确定性、耗时、返回计划有效性 | casegen 标签本身也来自 B&B，1000/1000 不是 1000 个独立 oracle 证明 |
| S4 变异抽查 | solver/checker/normalizer 的关键逻辑变异和存活分析 | 暴露断言不足，再补反例回归 | 杀死率是所选变异集合的度量，不是全代码缺陷检出率 |

S4 的注入方法、初始/最终杀死率、存活/等价分析与新增测试见[results/mutation_report.md](../results/mutation_report.md)。后续全量 API、至少十次重复和三轮失败迭代由协调者执行；当前不预填其收益。
