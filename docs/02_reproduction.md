# 02｜复现方法：从一例闭环到完整离线矩阵

本文所有命令从仓库根目录执行。Python 3.10+ 可运行当前的类型注解和标准库代码，已有正式产物记录的解释器为 Python 3.12.3。无需安装第三方包，无 GPU、网络或密钥要求。`-B` 用于避免生成 Python 字节码缓存。

## 先运行一例，再运行测试

```sh
python3 -B examples/run_agent_loop.py
python3 -B -m unittest discover -s tests -v
```

第一个命令在固定 smoke seed 900000 上注入错值并展示反例修复。可检查这些稳定字段：`mode=offline_mock_not_model_performance`、`first_pass=false`、`final_pass=true`、`repair_rounds=1`、`objective=27`，反例包含 `END_MISMATCH` 和 `OBJECTIVE_MISMATCH`。节点总数为 245；耗时随机器状态变化。这是一条真实可复跑轨迹，完整解释见[tutorial.md](tutorial.md)。

测试使用 unittest，涵盖数据契约、有限搜索、checker、adapter、控制器、skill 与报告。最近一次完整验收测试总数和运行结果以根目录 `EXECUTION_LOG.md` 的最后验收记录为准。测试失败时先看稳定的 violation ID 或拒绝码；不要通过修改存档成绩消除失败。

## 选择合适的运行层次

| 目的 | 命令 | 输入和输出 | 是否发 API 请求 |
|---|---|---|---|
| 看一次闭环 | `python3 -B examples/run_agent_loop.py` | 固定 smoke；JSON 输出到终端 | 否 |
| 看求解与最终复验 | `python3 -B examples/solve_case.py --seed 900000` | 固定 smoke；solver 与 final_check | 否 |
| 跑 EDF smoke | `python3 -B -m src.run_smoke` | 30 smoke；`results/smoke_*.csv/jsonl` | 否 |
| 复核已存全量结果 | `python3 -B -m src.audit_results` | 读取 `results/offline_merge_replay_final/`，重算报告和计划检查 | 否，也不调用 solver |
| 测 solver/checker 延迟 | `python3 -B -m src.run_solver_benchmark --count 1000` | 生成的前 1000 例；benchmark CSV / JSON | 否 |
| 回放完整 B0–B4 | 见下文单条命令 | 1200 例 / 3600 表述；新结果目录 | 否 |

`run_smoke` 和 benchmark 的默认输出会更新对应结果文件；只想阅读已有证据时使用审计命令。上表中 solver demo 使用独立 smoke seed；不要用正式 holdout 做开发调试。

## 一条命令复现主评测表

```sh
python3 -B -m src.evaluator --input examples/cases_s3_final_1200.jsonl --out results/offline_s4_user_replay
```

输出目录必须尚不存在。已存在时选用另一个新目录；不要删除首次正式运行来复现。这个命令只跑离线 mock，先校验案例与原始快照，再运行 B0、主注错率 25% 的 B1/B2/B3、0% / 10% / 25% 的 B4。它还在 development 提取候选，在 validation 用三次相同 run seed 的配对实验比较候选和组合，然后冻结版本，最后运行固定 holdout 条件。

命令会重新执行已公开的输入，所以属于确定性回放。首次正式留出证据仍是 `results/offline_s3_final/`；S4 验收回放保存在 `results/offline_s4_replay/`。回放用来确认稳定的成绩与分母，不作为新盲测、不追加进首次成绩，也不据此改变 skill。延迟、RSS 和文件级 hash 中包含的计时字段可以变化。

主输入 `examples/cases_s3_final_1200.jsonl` 的身份如下：

| 项目 | 值 |
|---|---|
| seed | 200000–201199 |
| 规范实例 / 文本表述 | 1200 / 3600 |
| development / validation / holdout | 400 / 200 / 600 实例 |
| oracle | 901 OPTIMAL、299 PROVEN_INFEASIBLE、0 UNKNOWN_BUDGET |
| 输入 SHA-256 | `2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b` |
| 默认单例预算 | 500000 nodes / 2 秒；最多两轮修复 |
| 主 mock 错误率 / 单轮模拟修复概率 | 25% / 75% |

可用标准系统命令核对输入摘要：

```sh
sha256sum examples/cases_s3_final_1200.jsonl
```

如果要验证生成器能重建数据，请写到新文件：

```sh
python3 -B -m src.casegen --count 1200 --start-seed 200000 --out examples/cases_s4_rebuilt.jsonl
sha256sum examples/cases_s3_final_1200.jsonl examples/cases_s4_rebuilt.jsonl
```

同 seed、相同代码与未耗尽证明预算时，规范数据和 oracle 字段可复现。生成器会运行 solver 回填 oracle；严重资源竞争导致 `UNKNOWN_BUDGET` 时应保留并分析预算状态，不能为了匹配 hash 伪造标签。正常重建完成后清理自己生成的重复文件即可。

## 拆分与历史数据的区别

`split_for_seed()` 使用 seed 对 6 取模：余数 0/1 属 development，2 属 validation，3/4/5 属 holdout；900000–900029 专用于 smoke。三种模板 `nl_v1_a/b/c` 跟随同一实例拆分，不能把同一实例的同义表述分散到开发与测试。

`examples/cases_1200.jsonl` 和 `results/offline_s3/` 是 seed 100000–101199 的历史数据。历史 12 例集成 smoke 曾提前暴露六个 holdout seed，事后仅从 CSV 排除六例的结果是敏感性分析，详见[评测解读](04_evaluation.md)。新的正式 S3 集不与旧 seed 或固定 smoke 相交。

不要对正式混合拆分 JSONL 使用 `--limit` 当开发 smoke：它截取文件前 N 行，可能先行执行随后准备报告的 holdout。新输出目录保护只能防止覆盖，不能替代跨实验的 seed 暴露登记。

## 产物怎样逐层核对

| 文件 | 阅读时回答的问题 |
|---|---|
| `manifest.json` | 用了哪个输入摘要、预算、错误率、冻结版本和环境？实际耗时/RSS 是多少？ |
| `metrics.csv` / `comparison.md` | 每个条件、每个 split 的聚合成绩是什么？ |
| `denominators.csv` | 哪些案例有提交、哪些为已知最优/无解、gap 缺失多少？ |
| `parsing_fields.csv` | 哪一类字段的 TP/FP/FN 和 exact match 出错？ |
| `events.csv` | 一个 seed、模板、repeat 的指标和失败类别是什么？ |
| `events.jsonl.gz` | 成功和失败每轮的解析、计划、反例、搜索节点是什么？ |
| `candidate_events.jsonl.gz` | 未入默认版本的 validation 候选有何证据？ |
| `failures.jsonl` / `selected_examples.json` | 最终失败、修复耗尽或较大 gap 的实际输入与轨迹是什么？ |
| `skill_validation.json` / `skills.json` | 是否满足门槛、哪些 skill 冻结启用、证据来自哪个 split？ |
| `paired_seed_differences.csv` / `error_categories.csv` | B2/B3 对同 seed 的差值和错误迁移是什么？ |

审计指定回放目录而不再次求解：

```sh
python3 -B -m src.audit_results --results results/offline_s4_user_replay --input examples/cases_s3_final_1200.jsonl --out results/offline_s4_user_replay/audit.json
```

审计会把 row 汇总逐项绑定到 trace，重算解析事实和聚合，核对失败清单与对应事件，并从原始约束和解析输入复核已存计划；同时验证冻结版本、事件身份及跨样本规范约束指纹。合并复跑的每条提交轨迹都保存 solver 原始 `claimed_objective`，审计在 source 和 runtime checker 两侧重算并比对完整 violation 集。F1–F3 历史档案生成时没有该字段，仍受旧报告记录的不可重验限制。

F2 增加 oracle 标签准入：源码固定两份完整正式输入的可信摘要，加载器读取同一份 bytes 计算摘要并解析；自定义数据必须逐例重验状态、最优值、可行性和 proof，不能只更新约束 hash 或旁文件摘要。自定义 proof 限生成契约的 500000 节点 / 2 秒，重验器固定 500000 节点 / 60 秒，自身超时拒绝输入；只有节点耗尽的 UNKNOWN 可独立重验。完整准入条件见 [data_contract.md](data_contract.md)。正式输入审计仍不调用 solver；自定义输入审计会如实记录 oracle 重验调用。

本段三个复现脚本现在断言修复有效，写入对应 JSON 的 `fix_verified=true`：

```sh
python3 -B results/review-repro/oracle_label_tamper.py
python3 -B results/review-repro/solver_instance_cycle.py
python3 -B results/review-repro/skill_gap_denominator.py
```

F2 全量复跑保存在 `results/offline_f2_replay/`。`skill_validation.json` 保存包含 null 的逐例 gap、共同样本分母、配对均值，以及单候选和组合门槛决定；`paired_seed_differences.csv` 沿用报告用的各自成功子集均值差，不能将其当作晋级共同分母统计。

## 变异抽查怎样复跑

```sh
python3 -B -m src.mutation_check --phase before
python3 -B -m src.mutation_check --phase after
```

`before` 只使用原有 solver/checker/data_contract 测试模块，`after` 再加入变异暴露缺口后补的 `tests.test_mutation_regressions`。两次都先运行未变异 baseline，再逐个在当前仓库内的临时副本注入单一源片段变异；正式生产文件不修改，子进程不继承认证环境，结束清理副本。命令分别写 `results/mutation_before.json`、`results/mutation_after.json`，会更新这两份复跑结果；首次报告和测试断言依据见[mutation_report.md](../results/mutation_report.md)。

只有断言失败计作 killed；编译失败、import/runtime error 和超时单列，不能加进杀死数量。解释杀死率时要同时看抽查数、等价变异依据和存活变异。

## 仓库密钥形态扫描

```sh
python3 -B -m src.security_scan --out results/security_scan.json
```

扫描仓库文本与解压后的 gzip 结果，不读取环境变量；命中报告只含相对路径、行号和规则名，不保存匹配内容。`.git` 与 Python bytecode 排除；二进制和不可读文件会标作需复核。当前测试中使用的 marker 是源码临时拼出的伪造样本，测试模块顶部明确注明；形态扫描无法识别所有任意字符串凭证，不能取代密钥来源纪律。

## API 路径与本阶段占位

S4 不执行 API 全量调用。当前 `src.evaluator` CLI 是离线矩阵，不支持把一个 `--api` 开关加上就得到正式模型评测。后续协调阶段负责 B1/B2/B3 的全量 API 实测、每组至少十次重复及三轮失败迭代；均值、离散度、token 和费用均标记为**待全量实测回填**。

`examples/api_smoke.py` 仅用于独立连通测试，当前交付不要求运行。凭证只由进程环境 `OPENMINDS_API_KEY` 提供，`.env` 不自动加载，`.env.example` 只有变量名空占位。不要把密钥写入命令、文件或报告，也不要打印环境来排障。已有一次连通记录在 `results/api_smoke_s3.json`，它不构成全量成绩。

若运行失败：输出目录已存在就换新目录；`API_KEY_MISSING` 是 API 冒烟未获得环境凭证；`UNKNOWN_BUDGET` 反映求解预算耗尽；快照 hash 或 seed/split 不匹配则先核对输入文件，保留原始结果并定位问题。
