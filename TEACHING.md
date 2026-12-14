# proofloop-agent 教学文档

本文对应当前主线源码和已归档的真实运行。离线 mock、固定子集的真实 API、stress 集和双实现对比各自使用不同样本与反馈协议，下面分别解释；指标数字均链接到运行产物。本文所称条件 B0–B4 是实验条件；双实现对比中的 A/B 是两份代码，二者不要混读。开始前可先跑 [教程](docs/tutorial.md)，指标契约见 [评测说明](docs/04_evaluation.md)，最终数据字段见 [数据契约](docs/data_contract.md)。

## 一、问题与动机

自然语言排程最危险的错误，往往不是句子不通，而是结构关系被悄悄改了：任务少了一条前置、时长写错、资源冲突，或者把软截止抄成硬截止。solver 若只看到错误解析，可能给出内部自洽、实际违反原要求的计划；“JSON 合法”与“任务完成”之间还缺独立验证和有限修复闭环。

项目把问题固定成离散资源排程：常规实例有 4–8 个任务、2–3 个资源、时域 H≤12；任务须满足资格资源、同资源不重叠、前置完工关系和硬截止，之后最小化固定目标。这样可以分别测解析、可行性、最优性、修复成本和错误边界，而不把语言流畅度当正确性。[问题定义与岗位依据](docs/01_source_and_problem.md)；[数据契约](docs/data_contract.md)。

设计依据里的岗位信号有四类。百度 J107845 提到 Agent 与 MIP/CP/SAT/启发式、solver/checker 和自动评测，对应解析适配器、有限域搜索、独立复验和 B0–B4；同一岗位提到将失败与有效策略沉淀为 skill，对应 development 归因、validation 门槛和冻结快照；百度大模型算法条目的“算法自进化、记忆增强”对应可检索的版本化策略；测试开发/质量效能强调自动化框架、压测、质量分析，对应回放审计、错误分类和变异检查。具体出处来自仓库内设计依据整理，项目是小规模合成实验台，不是通用 MIP/CP/SAT 平台、外部论文复现或模型训练。[docs/01_source_and_problem.md](docs/01_source_and_problem.md)。

值得做的原因是它把“Agent 计划看起来合理”转成可证伪问题：原始规则有没有被漏掉？有效率提高时目标差距是否恶化？反馈是否真的救回错误？记忆是否比不使用记忆多带来收益？本项目也保留了答案为“没有”的结果，例如 skill 未通过门槛、提示词迭代造成负收益。

## 二、核心概念逐个讲透

| 概念 | 一句话定义 | 机制 | 带数字的小例子 |
|---|---|---|---|
| 约束规范化 | 把外部 JSON 或 typed 对象统一校验为同一份可信内部实例。 | normalize_instance 检查必需字段、类型、范围、重复 ID、资源/任务引用和前置环；bool 不可冒充整数。常规上限 8 任务、3 资源、H=12；stress 才放宽到 12/4/48。 | 直接传 horizon=true 会以 TYPE_INTEGER / RANGE_INTEGER 路径拒绝；正常输入 5 个任务、2 个资源、H=12 可继续进入求解。见 src/constraint_normalizer.py 与 docs/data_contract.md。 |
| 软截止与硬截止 | due_time 只增加逾期成本，hard_deadline 才会让计划不可行。 | 完工 C=s+p；单任务成本 weight×C + 2×weight×max(0,C−due_time)。缺 due 时逾期项为 0；hard_deadline 作为可行域上界。 | weight=3、C=5、due=4 时成本 21；due=3 时成本 27；若 hard_deadline=4，则 C=5 直接无效。例子依据 docs/01_source_and_problem.md 的目标契约。 |
| 独立 checker | checker 不相信提交的 end 或 objective，而从约束和任务时长重新计算。 | check_schedule 检查任务恰好一次、资源资格、区间冲突、前置、时域和硬截止，重算结束时间与目标；runtime checker 看解析实例，final evaluator 对原始快照再看一次。两者共用 checker 代码，独立性来自约束来源和控制边界，不是两套无共同错误的实现。 | 离线 case-00200514 中，解析后的 runtime 检查通过，但原始约束复验给出 PRECEDENCE_ORDER(T1,T3)。见 results/offline_merge_replay_final/selected_examples.json。 |
| 求解器与最优性证明 | 求解器只有穷尽或安全剪枝完毕才能声称最优或无解。 | solve 为每个任务枚举合法的资源与整数开始时刻，传播前后置边界、过滤资源冲突，以 MRV 选择变量，并用乐观成本下界 branch-and-bound；预算耗尽返回 UNKNOWN_BUDGET，即便已有可行 incumbent 也不声称最优。 | case-00200000 在 66 个搜索节点后标为 OPTIMAL、J=38；同一输入记录 oracle 预算 500,000 节点/2 秒。证明数字见 examples/cases_s3_final_1200.jsonl 与 results/offline_s3_final/events.jsonl.gz。 |
| 修复闭环 | 有界闭环把最小反例交回解析器，并重新解析、求解和检查。 | run 最多 max_repairs=2，即初次解析加两次修复；反馈只带 violation code、涉及任务/资源和必要区间，不给最优标签或完整约束。当前 A 主线 final evaluator 的 source violation 会参与反馈，这是其 mock 协议的重要边界。 | case-00200514 共 3 次尝试，3 次都漏掉 T3←T1，最终失败；全量 holdout B2 首轮失败 333 次中修好 301 次，90.39%。前者见 selected_examples.json，后者见 results/offline_s3_final/comparison.md。 |
| Skill 晋级门槛 | skill 是有证据、可审查的 JSON 策略，只有验证增益达标且 gap 不恶化才冻结启用。 | derive 只读 development；验证至少 3 次配对 run，要求平均 final-pass 提升至少 5 个百分点、共同可比较 gap 不恶化；freeze 后不可变，策略不执行任意代码。 | 四候选提升分别 +0.2222、0、+0.5000、+0.6667pp，均小于 +5pp；最终 frozen skills=[]。见 results/offline_s3_final/skill_validation.json 与 manifest.json。 |
| Holdout 与防泄漏 | 同一实例的所有表述必须同 split，冻结后 holdout 只用于最终报告。 | seed 决定拆分，三种模板共享实例 seed/split；validation 用于选策略，holdout 不得用于 derive/evaluate/withdraw。审计核对身份、运行证据和冻结快照。 | 1,200 个实例按 400/200/600 分 development/validation/holdout，每例 3 条表述；holdout 有 1,800 条。见 results/offline_merge_replay_final/manifest.json。 |
| Mock 注错 | mock 是稳定、可控地注入解析故障以测控制流，不是模型语言能力。 | MockAdapter 从 seed、case、模板、运行条件等稳定信息抽取故障；A 离线主评测每条表述最多一种错误，注错概率 25%，修复轮清除概率 75%。 | B4 在 0%、10%、25% 注错下最终成功率分别为 100%、99.33%、98.22%；这些是 mock 机制实验，不是 API 成绩。见 results/offline_s3_final/comparison.md。 |
| 目标差距与分母 | 目标差距衡量有效计划比已证明最优值高多少，缺失不能当作零。 | gap=(J−J*)/max(1,|J*|)，只在 oracle=OPTIMAL 且最终计划经原始约束检查有效时计算；无解、无计划、无效计划分别报告。 | B2/B3 gap=0 的有效分母为 1,384/1,413 个可行表述，仍缺 29；B1 为 1,109/1,413，缺 304。见 denominators.csv。 |
| 运行协议与 API 错误 | API 结果只有完整响应结束后才可解析，传输错误与 JSON 语法错误是不同失败。 | Responses SSE 必须收到 response.completed；迭代3仅对完整响应做确定性 JSON 对象打捞，不猜测缺失字节，不修字段值。 | iter2 after 的 7 次 B1 SSE_NOT_COMPLETED 都没有完整正文，不能被 JSON 打捞恢复；iter3 六次打捞成功只占 1,111 次 HTTP 尝试中的 6 次。见 results/api_iter2/failure_analysis.md、results/api_iter3/summary.md。 |

## 三、系统全景与真实数据流

| 模块 | 职责 | 最值得先看的入口 |
|---|---|---|
| 生成与契约 | 按 seed 生成规范实例、原始约束快照、文本表述及证明元数据。 | src/casegen.py::generate_case、src/oracle_integrity.py::verify_case_oracle |
| Adapter | mock 读公开模板并可控注错；API adapter 处理请求、SSE 与 JSON 打捞。 | src/agent_adapter.py::parse_template_text、MockAdapter.parse、parse_responses_sse、OpenMindsAdapter.parse |
| Normalizer | 统一校验解析输出及直接构造的 Instance。 | src/constraint_normalizer.py::normalize_instance |
| Solver | 有预算的精确有限域搜索。 | src/solver.py::solve |
| 检查与原始评分 | 对解析约束做运行时检查，再对哈希保护的原始约束复验。 | src/checker.py::check_schedule、src/final_evaluator.py::evaluate_manifest |
| 闭环与技能 | 有上限地反馈 violation；从 development 建候选、在 validation 决定是否启用。 | src/repair_controller.py::run、src/skill_store.py::derive/evaluate/freeze/retrieve |
| 实验与审计 | 固定条件执行、保存事件、重算报告和校验归档。 | src/evaluator.py::run、src/reporter.py::write_reports、src/audit_results.py::audit |

**成功轨迹：case-00200000。** 这是实际 validation 实例，H=12、资源 R1/R2；T1 时长2只能 R1，T2 时长2可用 R1/R2，T3 时长1且 hard deadline=6，T4 在 T2 后，T5 在 T3 后。公开表述 nl_v1_a 来自 examples/cases_s3_final_1200.jsonl。原始 oracle 为 OPTIMAL，J*=38、证明搜索 66 节点。离线 B2_mock_loop、repeat=1 的 trace 显示：解析无误 → solve 返回 OPTIMAL/J=38、66 节点 → checker/final evaluator 均通过 → 零修复轮。计划是 T1 R1[2,4)、T2 R1[0,2)、T3 R2[0,1)、T4 R2[2,3)、T5 R2[1,2)；每个任务时间、资源与前置均合法，成本为 3×4+2×2+3×1+3×3+5×2=38。完整逐轮输入、输出和计划在 results/offline_s3_final/events.jsonl.gz，按 case_id、condition、repeat、template_id 定位；结果指标见同目录 metrics.csv。

## 四、代码导读：先读核心，再读脚手架

建议按这条路径读，不必一开始从评测 CLI 钻进去：

| 顺序 | 文件与函数 | 阅读时回答的问题 |
|---:|---|---|
| 1 | src/constraint_normalizer.py::normalize_instance | 哪些错误是输入结构错误？due_time 和 hard_deadline 如何分开？stress 范围在哪些字段放宽？ |
| 2 | src/agent_adapter.py::parse_template_text、MockAdapter.parse、_project_prompt_skill | 模型只拿到哪些数据？mock 如何做可复现注错？skill 怎样投影到 API 请求？ |
| 3 | src/solver.py::solve | 域如何生成？双向传播、MRV、成本下界分别负责什么？何时返回 UNKNOWN_BUDGET？ |
| 4 | src/checker.py::check_schedule | 如何从 duration 重建 end？有哪些 violation？目标如何重算？ |
| 5 | src/final_evaluator.py::evaluate_manifest | 原始约束如何哈希并校验？为什么不能只看解析后的实例？ |
| 6 | src/repair_controller.py::run | 最多几轮？发给 adapter 的反例字段是什么？无解如何停止？ |
| 7 | src/skill_store.py::derive/evaluate/freeze/retrieve | 证据 split、三次配对验证、共同 gap 分母和冻结不可变怎样保证？ |
| 8 | src/evaluator.py、src/reporter.py、src/audit_results.py | 事件、分母、指标和存档审计如何连接？ |
| 9 | src/api_evaluator.py、src/api_iter1.py、src/api_iter2.py、src/api_iter3.py | API 请求怎样续跑、比较 prompt 和打捞？注意它们是实验运行器，不是核心算法。 |

核心算法与边界主要在 normalizer、solver、checker、final_evaluator、repair_controller、agent_adapter、skill_store。casegen、evaluator、reporter、API runner、audit/replay 是使实验可复现和可检查的脚手架；src/exhaustive_oracle.py 是小实例交叉校验器，src/mutation_check.py 是测试质量工具，examples/ 是演示入口。src/schema_v1.json 给结构层 schema，不能替代语义校验。

## 五、评测怎么读

先认条件。B0 是规范输入上的 EDF，提供启发式基线和解析上界，不证明无解；B1 是 mock 解析加 solver、无修复；B2 在 B1 上加最多两轮反馈修复；B3 再加验证后冻结的 skill；B4 单独改变注错率检查机制敏感性。B0 的 600 个规范实例与其余条件的 1,800 个文本表述不是同样解析任务；B1–B3 的离线结果是 mock_driven_not_real_model。B0–B4 与双实现 A/B 命名无关。主表取 results/offline_s3_final/ 的首次正式留出产物；最终合并复跑 results/offline_merge_replay_final/ 用于审计确认，不是新增盲测。

| 条件 | 留出分母 | 首轮解析 micro-F1 | 首轮总成功 | 最终总成功 | 有效计划/已提交计划 | 正确无解/无解输入 | gap 有效/OPTIMAL（缺失） | 修复成功 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B0 EDF | 600 实例 | 1.0000 | 73.33% | 73.33% | 440/440 | 0/129 | 440/471（31） | 0% |
| B1 mock+solver | 1,800 表述 | 0.9535 | 81.50% | 81.50% | 1,109/1,289 | 358/387 | 1,109/1,413（304） | 0% |
| B2 mock 闭环 | 1,800 表述 | 0.9535 | 81.50% | 98.22% | 1,384/1,398 | 384/387 | 1,384/1,413（29） | 90.39% |
| B3 mock+冻结 skill | 1,800 表述 | 0.9535 | 81.50% | 98.22% | 1,384/1,398 | 384/387 | 1,384/1,413（29） | 90.39% |
| B4 注错 0% | 1,800 表述 | 1.0000 | 100.00% | 100.00% | 1,413/1,413 | 387/387 | 1,413/1,413（0） | 不适用 |
| B4 注错 10% | 1,800 表述 | 0.9813 | 92.39% | 99.33% | 1,402/1,407 | 386/387 | 1,402/1,413（11） | 91.24% |
| B4 注错 25% | 1,800 表述 | 0.9535 | 81.50% | 98.22% | 1,384/1,398 | 384/387 | 1,384/1,413（29） | 90.39% |

表中数字取 results/offline_s3_final/comparison.md、metrics.csv、denominators.csv；最终复跑 manifest 与审计在 results/offline_merge_replay_final/。每列这样读：parse micro-F1 汇总字段事实的 TP/FP/FN；总成功分母是所有输入，正确计划或正确无解判断都算；有效计划/提交只看交了计划的比例；无解识别只看 387 个已证明无解表述；gap 只看 OPTIMAL 且计划有效的子集，必须同时报缺失；修复成功率分母是首轮失败。0% 注错没有修复分母，应读“不适用”，不能写 100%。B1→B2 最终成功率增加 16.72pp，首轮失败 333 个中修好 301 个；这是当前 mock 和 source-feedback 契约下的闭环结果，不是模型恢复率。

验证和 holdout 的角色也不同：1,200 例中的 200 个 validation 实例有 3 次配对 run，用于技能选择；600 个 holdout 实例各有 3 个表述，共 1,800 输入，仅报告冻结系统结果。初次主评测为 25,200 主事件，skill 候选事件另存；正式输入 hash、条件、预算和冻结快照见 results/offline_s3_final/manifest.json。重复回放和最终合并重跑只检验产物一致性，不增加样本量。

**真实 API 基线与三轮迭代。** API 数字单列，不能混进 mock 表。基线来自固定 holdout 子集 36 例（28 可行、8 无解），每个 B 条件 10 次、360 次，1080/1080 完成，HTTP 尝试 1083；B1/B2/B3 最终通过率均 100%，解析 F1 为 1.0000/0.9999/1.0000，平均延迟为 10.7766/10.9074/10.7749 秒。来源 results/api_baseline/summary.md。它只描述这 36 例，不代表完整 600 例 holdout。

| 轮次 | 改动与原假设 | 实际观察与负收益 | 来源 |
|---|---|---|---|
| 基线 | 固定 36 例，建立真实 API B1/B2/B3 参照。 | 三组最终 100%，但小样本上限效应明显，修复率无分母；不能外推。 | results/api_baseline/summary.md |
| 迭代1 | 同一 36 例更换为硬表述，prompt 加 due_time 与 hard_deadline 分开映射规则。 | 串位没有减少：首轮错值仍为 1 次；错误由 B1 的 T5 转到 B3 的 T3。after 仍最终 100%，但 B3 首轮通过率下降 0.28pp。 | results/api_iter1/summary.md、failure_analysis.md |
| 迭代2 | 新 stress 集 36 例、每例 9–12 任务；prompt v2→v3 加 JSON 对象骨架和完整性自检。 | B1 最终率从 100% 降至 98.06%（−1.94pp），出现 7 次 SSE_NOT_COMPLETED；B2/B3 最终率仍 100%。之前唯一 OUTPUT_JSON_INVALID 出现在 B3，一次修复后成功。 | results/api_iter2/summary.md、failure_analysis.md |
| 迭代3 | 在 v3 后加完整 SSE 响应中的确定性 JSON 打捞。 | 1,111 次 HTTP 尝试里打捞 6 次、成功 6 次；B1 最终率只从 98.06%回到 98.33%，仍比 prompt v2 低 1.67pp，且平均延迟增加 5.94 秒。B2 首轮降为 99.44%但修复后100%，延迟增加4.07秒；B3 最终仍100%，延迟增加2.64秒。 | results/api_iter3/summary.md、failure_analysis.md |

迭代2和3使用同一 stress 集，不属于 holdout；该集为 36 例、27 OPTIMAL/9 PROVEN_INFEASIBLE。迭代3 JSON 打捞只可修复完整响应里的围栏、JSON 外包装或安全的尾逗号，不能修复未完成的 SSE 流。B1 的 7 次 SSE_NOT_COMPLETED 因没有完整响应正文而不在打捞范围；迭代3仍有 6 次 B1 终态失败。数字和条件定义见各轮 summary、failure_analysis 与 metrics_after.json。

**双实现对比如何读。** docs/dual_implementation_comparison.md 中 A 的留出 B1/B2/B3 是 81.50%/98.22%/98.22%，参考 B 是 9.15%/44.36%/44.36%；绝不能按这些百分比排名。A 是 1,200 例/3,600 表述、每条最多一种注错、单轮修复成功概率 0.75，并把原始约束 final evaluator 的 violation ID 用作闭环反馈；B 是 1,000 例/3,000 表述、可同时注错多个字段、每轮最多改一项，controller 只收解析实例 runtime checker，原始约束 checker 留在闭环外。错误负荷、数据集和反馈信号都不相同。两边离线 API 调用均为 0。完整边界和分母在 docs/dual_implementation_comparison.md。

## 六、失败案例复盘

**先澄清“B 版反馈泄漏”。** 现有双实现对比证据并未显示参考 B 把原始约束评分反馈给 controller；报告记载的正相反：B 使用运行时 checker，source checker 留到闭环外。被复审记录的 validation 证据泄漏发生在 A 的早期 skill 请求路径：合成晋级 skill 检索后曾可能携带 validation case_id、逐例 gap 和 objective_gap_samples 进入模型 prompt。F3 修复后，A 的 _project_prompt_skill 只投影策略、适用条件等白名单字段；证据留在本地审计档案。B 另有一项测试缺陷：旧 poison 差分单测未真正使用 poison 记录，不能把它说成运行时反馈泄漏。出处：docs/dual_implementation_comparison.md、docs/reviews/adversarial-3.md、docs/reviews/adversarial-4.md、src/agent_adapter.py。A 当前把 source violation ID 用于修复，因此和 B 不是相同反馈协议；其 mock 收益不能等同于 source-blind 恢复能力。

| 失败 | 发生了什么 | 为什么 | 已做修复或应有解释 | 修不了的边界 |
|---|---|---|---|---|
| A 的 skill validation 证据泄漏审查 | 早期合成晋级 skill 的 validation case_id / gap 样本可能进入 API prompt。 | 顶层白名单曾把 applicable_conditions 深拷贝，嵌套数据可绕过过滤；这是信息边界缺口。 | src/agent_adapter.py::_project_prompt_skill 固定投影 schema_version/template_ids；增加 poison 回归。正式发布的冻结启用集为空，没有证据表明既有正式成绩受影响。 | 新策略仍需重新验证投影 schema；holdout 不能拿来选策略。来源 docs/reviews/adversarial-3.md、adversarial-4.md。 |
| A 的审计目标声称缺失 | 早期 trace 有复算目标但没有保存 solver claimed_objective，审计无法重验部分 OBJECTIVE_MISMATCH。 | 只看最终 checker 结果不能确认当时 solver 声称了什么。 | controller trace 现在分别保存 claimed_objective 与重算 objective；audit 同时核 runtime/source violation。最终 merge audit 重验 1,925 个目标 mismatch 声称。见 docs/reviews/adversarial-4.md、results/offline_merge_replay_final/audit.json。 | F1–F3 旧档仍缺原声称，不能补做历史逐项证明。 |
| due_time 与 hard_deadline 串位 | API iter1 before 的 case-00200439/repeat7 中，T5 due 应为4，模型给3（同任务 hard=3）；prompt v2 后错误出现在 case-00201105/repeat8，T3 due 应为6，模型给12（hard=12）。 | 任务句中两个数值语义相近，泛化提示未阻止值复制；仅有一例变化不能说明收益。 | 迭代1结果为串位仍1次；最终代码有窄碰撞检查：仅 canonical 文本明确“硬截止无”而 due/hard 值碰撞时触发修复。 | 不覆盖所有自由语言、语义相近但不同的映射错误。来源 results/api_iter1/summary.md、src/repair_controller.py::_deadline_field_collisions。 |
| OUTPUT_JSON_INVALID | iter2 before B3 有一例无效 JSON，修复轮重试后通过；after 不再记录此错误。 | 格式错误在完整响应正文中，无法直接 JSON 解码。 | iter3 仅从完整 SSE 中提取首个平衡对象并清理安全尾逗号；结果是6次触发全部成功。 | 单个 before 样本不证明 prompt v3 稳定有效；打捞不改字段缺失、类型错误或数值，也不处理截断流。来源 results/api_iter2/failure_analysis.md、results/api_iter3/summary.md。 |
| SSE_NOT_COMPLETED / 传输失败 | iter2 after B1 有7次 SSE_NOT_COMPLETED、最终率98.06%；iter3 有6次 B1 终态失败。 | 服务流没有发完成事件，客户端没有可信的完整输出体；不能判断它只是 JSON 包装问题。 | 保留传输错误标签和终态失败；JSON 打捞只在 response.completed 后启用。 | 客户端不能从缺失的字节重建模型回答；有限重试仍可能失败。来源 results/api_iter2/failure_analysis.md、results/api_iter3/failure_analysis.md。 |
| 冻结 skill 集为空 | 四个候选未达 +5pp，最终 B3 与 B2 行为相同。 | 验证平均提升最高仅 +0.6667pp，离门槛仍远；不是冻结代码坏了。 | 保留失败和空快照，B3 照常跑；不降低门槛。 | 当前数据不能证明记忆有收益；需要新的开发/验证证据，不能回头用 holdout 选候选。来源 results/offline_s3_final/skill_validation.json、manifest.json。 |
| 真实离线漏前置：case-00200514 | T3 在原始输入中依赖 T1；注错 payload 移掉这条边。解析 checker 接受它，但原始检查连续三轮报 PRECEDENCE_ORDER(T1,T3)，最后失败。 | 求解器精确解决的是“缺边后的错误问题”；两轮修复预算不保证模型改对。 | 让反馈指明必要 violation ID 与任务；保留失败轨迹，纳入错误迁移。 | 最多两次修复是成本上限，不承诺恢复；来源 results/offline_merge_replay_final/selected_examples.json。 |
| 真实解析假无解：case-00200143 | 原问题 OPTIMAL、J*=36；T3 时长从2错读成3后，解析问题被 solver 判 PROVEN_INFEASIBLE，controller 停止。 | 对解析问题证明无解，不代表原始任务无解。 | 不把 oracle 真值送回模型指导修复；事后标记 FALSE_INFEASIBILITY。 | 错误无解无法仅靠计划 checker 发现；新增信号会改变反馈协议。来源 docs/04_evaluation.md 的失败表与 results/offline_merge_replay_final/selected_examples.json。 |

## 七、面试深挖题库

| 追问 | 参考答法要点 |
|---|---|
| 1. 为什么合法 JSON 仍可能排错计划？ | JSON 只保证结构可读；语义漏边/错值须由原始约束复验，case-00200514 即为例子。 |
| 2. 规范化与 schema 校验分别做什么？ | schema 检查形状；normalize_instance 再检查范围、引用、重复和环，且 typed Instance 也重验。 |
| 3. 为什么 checker 与 solver 分开？ | solver 搜索候选；checker 不依赖搜索状态，从 duration 重建 end、目标与违反项。 |
| 4. checker 通过是否表示最优？ | 否，只表示计划可行且目标重算；最优要证明搜索完成，预算中断为 UNKNOWN_BUDGET。 |
| 5. 为什么 EDF 未排出来不能判无解？ | EDF 只试一套顺序；case 之外的其它次序可能可行，只有穷尽 solver 才能证明。 |
| 6. branch-and-bound 下界为什么安全？ | 下界分别取未排任务独立最早成本，忽略资源争用只会低估，不会高估真正剩余最优值。 |
| 7. MRV 会不会漏掉某种排程？ | 不会；前提是每个变量域完整、传播只移除不可能值，MRV只改变分支顺序。 |
| 8. UNKNOWN_BUDGET 能当无解吗？ | 不能；预算停止不是穷尽证明，可同时带 incumbent，但不进最优/无解的已证分母。 |
| 9. 为什么 due_time 迟到还可能有效？ | due 是目标罚项；只有 hard_deadline 约束可行性。weight=3、C=5、due=4成本21。 |
| 10. 为什么修复最多两次？ | 控制 API/时延成本并固定实验预算；实际每例最多三次 adapter 调用，但不保证修好。 |
| 11. A/B 两版闭环反馈有什么差别？ | A 把 source final evaluator violation 用作反馈；参考 B 只用 runtime checker、source 检查留在 loop 外，所以结果不可横比。 |
| 12. mock 注错能证明什么？ | 只能测已定义错误负荷和闭环控制流；不能证明自由语言理解、真实模型恢复或真实 token 成本。 |
| 13. 为什么 skill 要 validation 才能启用？ | development 可提出候选；三次配对 validation 要求+5pp且gap不恶化，冻结后 holdout 不回流。 |
| 14. 空 skill 集是失败吗？ | 它是门槛检验结果；四候选最大+0.6667pp，故 B3=B2，不能宣称记忆提升。 |
| 15. 为什么 gap 要单列 eligible 和 missing？ | 只对 OPTIMAL 且有效计划可算；拒绝难例会缩小分母，零缺失和 gap=0 是不同信息。 |
| 16. iter1 提示词为什么算负结果？ | due/hard 串位仍从1次到1次，位置从B1迁到B3，B3 first-pass下降0.28pp，终态没变。 |
| 17. iter2 的 F1 下降能代表解析能力退化吗？ | B1七条是 SSE 未完成，整份响应缺失导致 FN；不能归因字段抽取，且终态确实少1.94pp。 |
| 18. iter3 为什么没救回所有失败？ | 只对完整 response.completed 正文打捞；6/6触发成功，但 SSE_NOT_COMPLETED 等没有正文可修。 |
| 19. skill evidence leak 与 B 反馈泄漏是不是一回事？ | 不是：validation 样本曾进入 A skill prompt 是数据泄漏；source-feedback 是 A 的闭环信号边界；参考 B 隔离 source checker。 |
| 20. API 三轮数据能否代表全量 holdout？ | 不能；基线和iter1各用固定36例，iter2/3用36例 stress；十次重复不扩大样本身份范围。 |

## 八、动手练习与自查

| 档位 | 练习 | 验证办法 |
|---|---|---|
| 入门 | 在 examples/solve_case.py 或小脚本里改变 solver 的 max_nodes、time_limit_seconds；分别制造节点耗尽和充分预算。 | 检查状态分别为 UNKNOWN_BUDGET 与 OPTIMAL/PROVEN_INFEASIBLE；确认 UNKNOWN 不被记成无解。用既有 tests/test_solver.py 中预算用例核对。 |
| 入门 | 在任务中把 due_time 改早，保持 hard_deadline 不变；再单独收紧 hard_deadline。 | check_schedule 应先只增加目标成本；第二种可能给出 DEADLINE 违反。复算成本分项。 |
| 中级 | 给实例增加一条前置边，或把一任务 eligible_resources 缩小；检查规范化、搜索和 checker。 | 至少验证一个可行例的状态/计划以及一个故意冲突例的 violation；用 exhaustive_oracle 对小域交叉核验。 |
| 中级 | 改 solver 的搜索顺序，例如由 MRV 改为固定拓扑顺序，但保留完整 domain 和安全剪枝。 | 在固定的小实例集合与 src/exhaustive_oracle.py 比较 OPTIMAL/无解状态和目标；不能只比较是否跑通。 |
| 高级 | 改 mock 注错率 0/0.1/0.25，或改单轮修复成功率，再跑小规模离线评测。 | 比较首轮/最终成功、修复分母和失败类别；每次保留固定 seed，并明确 mock 不等于 API。 |
| 高级 | 构造一个候选 skill，让 validation 平均成功率增加但共同 gap 恶化，或 gap 样本身份缺失。 | SkillStore.evaluate 应拒绝晋级；检查 skill_validation 记录保留共同身份和原因。 |
| 高级 | 对完整 SSE 响应加 JSON 围栏/尾逗号，再构造一个缺 response.completed 的流。 | 前者可在语义值不变时打捞；后者必须返回传输失败。运行 tests.test_json_salvage。 |

自查清单：是否区分计划可行与最优证明；是否把 UNKNOWN 与无解分开；是否为每个百分比保留分母与 missing；是否仅用 development 造候选、validation 做选择、holdout 做冻结后报告；是否把 API 错误尝试数与终态失败数分开；是否把 SSE 错误和 JSON 语法错误分开；是否将空 skill 和负收益原样报告；是否在 A/B 对比中说明故障负荷、source-feedback 边界和样本差异；是否所有数字都能回到 results/ 的运行文件。

## 九、术语表

| 术语 | 一句话定义 |
|---|---|
| 规范化（normalization） | 把外部约束校验并转换成 solver/checker 共用的 typed 实例。 |
| 半开区间 | [start,end) 包含 start、不包含 end，因此相邻作业可以首尾相接。 |
| precedence | 前置关系，要求前置任务完工时间不晚于后继开始时间。 |
| incumbent | 搜索过程中已找到的最好可行解，未必已证明最优。 |
| branch-and-bound | 用可行上界与乐观下界剪掉不可能改进当前最优值的搜索分支。 |
| MRV | 优先选择当前合法取值最少的变量来分支。 |
| checker | 独立重验计划的任务完整性、资源、时间关系和目标值的程序。 |
| final evaluator | 用带 hash 的原始约束对最终提交再评分的边界。 |
| violation ID | 机器可读且稳定的反例代码，例如 PRECEDENCE_ORDER。 |
| repair loop | 根据有限反例重新解析和求解的有界循环。 |
| skill | 由失败证据提出、验证和冻结的 JSON 策略数据，不是可执行插件。 |
| holdout | 冻结版本后才用于最终报告、不能参与版本选择的数据拆分。 |
| 注错率 | mock 运行中按预设分布注入解析错误的概率。 |
| micro-F1 | 先汇总 TP/FP/FN 再计算的全局字段 F1。 |
| pp | 百分点；例如 90% 到 95% 是提升 5pp。 |
| objective gap | 有效计划相对已知最优目标值的归一化超额成本。 |
| SSE | 服务端事件流；须见 response.completed 才表示该响应完整。 |
| manifest | 固定案例身份、原始约束、摘要及证明元数据的清单。 |
| poison test | 在元数据中加入标记以验证敏感字段不会越过请求边界的隔离回归。 |

