# 数据契约 v1

JSON Schema 文件为 src/schema_v1.json，语义校验入口为 src.constraint_normalizer.normalize_instance。生成器输出 JSONL，每行一条规范实例并附三条模板表述。

直接构造的 `Instance` 也必须重新通过同一规范校验。solver、穷举 oracle、EDF 和 checker 均执行此检查；dataclass 类型不构成已验证凭证，循环前置同样返回 `PRECEDENCE_CYCLE`。

## 调度定义

- 时域：整数时隙 [0, H)，1 ≤ H ≤ 12。任务占用半开区间 [start, end)，end = start + duration，允许 end = H。
- 资源：每例 2–3 个唯一资源 ID。每项任务须从非空的 eligible_resources 中选择一个资源；资源 ID 必须存在。
- 任务：每例 4–8 个唯一任务 ID；duration 是 [1,H] 内正整数；predecessors 是不可重复的任务 ID 列表，不能自指或形成环；每个前置任务必须不晚于后继任务开始时完成。
- 截止时间：due_time 是可省略的 [0,H] 内整数软截止，省略或为 null 均表示不计逾期罚项；逾期不会让排程本身变成不可行。可选 hard_deadline 是 [0,H] 内整数硬截止，要求完工时间不晚于该值。
- 权重：weight 是 [1,10] 内正整数，同一个任务权重用于完工时间项和逾期惩罚项。
- 标签：feasibility 保留生成时的构造标签。solver 另写 oracle_status：OPTIMAL、PROVEN_INFEASIBLE 或 UNKNOWN_BUDGET；只有 OPTIMAL 写有限 optimal_value。
- 原始约束：casegen 在 original_constraints 保存与顶层任务列表分离的约束快照，并以按键排序的紧凑 UTF-8 JSON 计算 constraints_sha256（SHA-256，不含末尾换行），供 final evaluator 独立读取和校验。oracle_proof 保存证明方法、节点 / 时间预算、实际节点数和预算中断原因；不写易变耗时，保证未触及时间预算的同 seed 数据可字节级复现。

固定目标（整数）为：

    min Σ_i [weight_i × C_i + 2 × weight_i × max(0, C_i − due_time_i)]
    C_i = start_i + duration_i

due_time 为 null 时第二项为 0。逾期系数 2 属于数据集规范，不允许实验运行时修改；硬截止只约束可行性，不进入目标。优化值由独立 checker 从最终排程重算。

## 拆分与表述

同一个 seed 永远对应同一规范实例和 split。保留 seed 900000–900029 为 smoke；其他 seed 按 seed % 6 分配：余数 0、1 为 development，2 为 validation，3、4、5 为 holdout。连续生成 1200 个非 smoke seed 时拆分数分别为 400、200、600，对应设计稿中的 80/40/120 比例。每例含 nl_v1_a、nl_v1_b、nl_v1_c 三个字段完整、语义等价的模板表述，均继承实例 split。

## 生成标签方式

可行实例由生成器先构造不超过 H 的资源分配 witness，再只加入与 witness 顺序相容的前置边；可选硬截止不早于 witness 完工时刻。witness 不写入公开实例。不可行实例让至少 4 个任务都只能使用同一资源，且每项时长为 4，因此单资源必需工作量至少 16，大于 H=12。标签是生成构造的性质，S2 的 solver 在生成时独立求证并回填 oracle_status、optimal_value 和 oracle_proof。

F2 起，评测加载器同时认证 oracle 元数据：`src/oracle_integrity.py` 固定两份已发布数据完整文件的可信 SHA-256，覆盖所有标签和 proof。加载器对同一份 bytes 计算摘要并解析，`limit` 也不能跳过完整文件摘要；约束 hash 或输入旁自行重算的摘要不能提供标签认证。匹配已固定摘要时不重新求解。

自定义文件逐例从中性原始约束重新求解，核对状态、最优值、可行性及 proof 的方法、预算、节点数和中断原因；proof 须使用生成契约的 500000 节点 / 2 秒。重验独立使用 500000 节点 / 60 秒上限，不信任输入自报预算；重验自身超时会拒绝输入。自定义 `UNKNOWN_BUDGET` 仅接受可复现的节点耗尽结论及有证据的可行性，单纯 wall timeout 的 UNKNOWN 须重新生成标签或经审查后固定完整数据摘要。`oracle_integrity` 元数据如实记录认证方法、实例数和重验 solver 调用数。

## 稳定拒绝码

| 拒绝码 | 含义 |
|---|---|
| TYPE_OBJECT, TYPE_LIST, TYPE_INTEGER, TYPE_IDENTIFIER | 对象、列表、整数或 ID 类型不符（布尔值不接受为整数） |
| RANGE_INTEGER, RANGE_TASKS, RANGE_RESOURCES | 数值或任务 / 资源规模超出契约 |
| DUPLICATE_TASK, DUPLICATE_RESOURCE, DUPLICATE_ELIGIBILITY, DUPLICATE_PREDECESSOR | ID 或列表项重复 |
| EMPTY_ELIGIBILITY, UNKNOWN_RESOURCE, UNKNOWN_TASK | 资源资格为空或引用不存在 |
| SELF_PREDECESSOR, PRECEDENCE_CYCLE | 前置关系自指或成环 |
| ENUM_SPLIT, ENUM_FEASIBILITY, CONTRADICTORY_OPTIMUM | 标签不在枚举内，或不可行标签与有限最优值冲突 |
| TASK_FIELDS, UNKNOWN_FIELD | 任务字段缺失 / 多余，或资源对象出现未定义字段 |
| MISSING_FIELD | 规范实例缺少必填的顶层字段 |
| ENUM_ORACLE_STATUS, MISSING_OPTIMUM, CONTRADICTORY_ORACLE | oracle 三态非法、最优值缺失或证明状态与标签矛盾 |

错误带 JSON 风格字段路径和稳定 code，供调用方定位修正。
