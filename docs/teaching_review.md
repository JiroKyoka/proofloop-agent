# TEACHING.md 对抗审查报告

审查对象：根目录 `TEACHING.md`。按要求只读审查教材；未修改教材。对照了 `results/` 运行产物、`src/` 实现、`examples/cases_s3_final_1200.jsonl` 及相关说明文档。

## 结论

九项结构要求全部满足：问题动机、带数字例子的核心概念、系统全景和真实轨迹、代码导读、含三轮迭代的评测、失败复盘、20 道面试题、动手练习与自查、术语表均齐全。离线 B0–B4、API 基线和迭代 1–3 中教材实际列出的指标、分母、样本量、尝试数、时延和打捞数均与引用产物相符。mock token 被标为不可用，教材没有将其描述为真实 API token 用量；教材未列 API token 数值。函数名、模块机制和概念边界与源码一致。检查的轨迹实例均存在于相应数据文件中。

发现 **0 条问题**：高 0、中 0、低 0。未发现实质性问题。

## 发现

本节无条目。

## 分项核查结果

- **结构：通过。** 九个编号部分齐全，面试题共 20 道。
- **离线指标与样本量：通过。** B0–B4 留出值及分母与 `results/offline_s3_final/comparison.md`、`metrics.csv`、`denominators.csv` 一致；1,200 个实例按 400/200/600 划分、每例三个表述、holdout 1,800 输入及 25,200 个主事件与 `manifest.json` 一致。B2/B3 相同及空冻结 skill 集也与 `skill_validation.json` 和 manifest 相符。
- **API 数字与迭代：通过。** 基线、迭代 1、2、3 的样本规模、完成/成功率、延迟、HTTP 尝试、SSE 失败及 JSON 打捞次数，与各轮 `summary.md`、`failure_analysis.md` 和指标文件一致。教材没有把 API 子集结果外推为完整 holdout 结论。
- **token：通过。** `results/offline_s3_final/manifest.json` 明确 mock token 不可用；教材也明确不把 mock 机制成绩说成真实模型能力或真实 token 成本。API token 数值未在教材中声称。
- **源码机制与概念：通过。** 引用的函数和模块均可在 `src/` 找到；mock/真实 API 边界、source-feedback、A/B 不可直接横比、B3 与 B2 的相同结果及 skill 空集含义均表述准确。
- **轨迹真实性：通过。** `case-00200000` 的 `B2_mock_loop`、`repeat=1`、`nl_v1_a` 成功记录及计划存在于离线事件文件；`case-00200514` 漏前置失败和 `case-00200143` 假无解案例均能在案例数据及归档轨迹中核实。API due/hard 串位案例也有对应运行记录。
