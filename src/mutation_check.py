"""Dependency-free, isolated mutation spot checks for scheduling contracts.

Each mutant changes exactly one source fragment in a disposable repository
copy. The original implementation is never edited. Only assertion failures
count as kills; compilation, import/runtime errors and timeouts are separate.
Run `python3 -B -m src.mutation_check --phase before` and then `--phase after`.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
CORE_TESTS = ["tests.test_solver", "tests.test_checker", "tests.test_data_contract"]


@dataclass(frozen=True)
class Mutation:
    id: str
    module: str
    description: str
    original: str
    replacement: str
    equivalent_reason: str = ""


MUTATIONS = [
    Mutation("S01", "solver", "迟到惩罚倍率 2 改为 1",
             "2 * task.weight * max(0, end - task.due_time)", "1 * task.weight * max(0, end - task.due_time)"),
    Mutation("S02", "solver", "节点预算到达边界后仍多访问一个节点", "if nodes >= max_nodes:", "if nodes > max_nodes:"),
    Mutation("S03", "solver", "时间预算恰等于边界时继续搜索",
             "if perf_counter() - started >= time_limit_seconds:", "if perf_counter() - started > time_limit_seconds:"),
    Mutation("S04", "solver", "前置传播错误拒绝首尾相接", "if a.start >= lower", "if a.start > lower"),
    Mutation("S05", "solver", "逆向传播错误拒绝首尾相接", "if a.end <= upper", "if a.end < upper"),
    Mutation("S06", "solver", "资源过滤错误拒绝首尾相接",
             "or a.end <= assignment.start or a.start >= assignment.end",
             "or a.end < assignment.start or a.start > assignment.end"),
    Mutation("S07", "solver", "搜索域忽略硬截止",
             "limit = min(instance.horizon, task.hard_deadline if task.hard_deadline is not None else instance.horizon)",
             "limit = instance.horizon"),
    Mutation("S08", "solver", "预算耗尽被误写为已证明无解",
             '"UNKNOWN_BUDGET" if budget_reason else', '"PROVEN_INFEASIBLE" if budget_reason else'),
    Mutation("S09", "solver", "遗漏恰在硬边界完工的最后开始时刻",
             "range(limit - task.duration + 1)", "range(limit - task.duration)"),
    Mutation("S10", "solver", "取消贪心可行 incumbent",
             'if greedy.status == "SCHEDULED":', 'if False and greedy.status == "SCHEDULED":'),
    Mutation("S11", "solver", "硬截止为零时被当成未设置",
             "task.hard_deadline if task.hard_deadline is not None else instance.horizon",
             "task.hard_deadline if task.hard_deadline else instance.horizon"),
    Mutation("S12", "solver", "资源冲突过滤恒放行",
             "a.resource_id != assignment.resource_id", "True"),
    Mutation("S13", "solver", "整数下界剪枝的等价写法", "bound >= best_value", "bound > best_value - 1",
             "规范输入的时长、权重、完工时刻与成本均为整数；对整数 b,v，b>=v 等价于 b>v-1，剪枝与节点行为相同。"),
    Mutation("C01", "checker", "迟到惩罚倍率 2 改为 1", "TARDINESS_MULTIPLIER = 2", "TARDINESS_MULTIPLIER = 1"),
    Mutation("C02", "checker", "恰在 H 完工误判为时域违反", "actual_end > instance.horizon", "actual_end >= instance.horizon"),
    Mutation("C03", "checker", "恰在硬截止完工误判违反", "actual_end > hard_deadline", "actual_end >= hard_deadline"),
    Mutation("C04", "checker", "前后任务相接误判前置违反", "if predecessor.end > successor.start:", "if predecessor.end >= successor.start:"),
    Mutation("C05", "checker", "区间预筛少一次提前终止（等价）", "if right.start >= left.end:", "if right.start > left.end:",
             "right.start==left.end 时继续进入严格重叠条件，但 right.start<left.end 为假；后续区间有序，其开始时刻不会更早，返回的反例和目标不变。"),
    Mutation("C06", "checker", "信任提交的 end 而非独立重算",
             "actual_end = start + task.duration", "actual_end = supplied_end if _is_integer(supplied_end) else start + task.duration"),
    Mutation("C07", "checker", "把 bool 当成合法整数",
             "return isinstance(value, int) and not isinstance(value, bool)", "return isinstance(value, int)"),
    Mutation("C08", "checker", "不校验声称目标的整数类型",
             "if not _is_integer(claimed_objective):", "if False and not _is_integer(claimed_objective):"),
    Mutation("C09", "checker", "跳过资源资格检查",
             "elif resource_id not in task_by_id[task_id].eligible_resources:",
             "elif False and resource_id not in task_by_id[task_id].eligible_resources:"),
    Mutation("C10", "checker", "跳过重复任务反例", "if task_id in seen:", "if False and task_id in seen:"),
    Mutation("C11", "checker", "跳过缺失任务反例", "if task_id not in seen:", "if False and task_id not in seen:"),
    Mutation("C12", "checker", "允许负开始时刻",
             "if start < 0 or actual_end > instance.horizon:", "if actual_end > instance.horizon:"),
    Mutation("C13", "checker", "重叠反例左界错误取 min",
             "{max(left.start, right.start)}, {min(left.end, right.end)}",
             "{min(left.start, right.start)}, {min(left.end, right.end)}"),
    Mutation("C14", "checker", "把 mapping 中不存在的字段当成存在",
             "return name in record, record.get(name)", "return True, record.get(name)"),
    Mutation("N01", "constraint_normalizer", "bool 被当成整数",
             "if isinstance(value, bool) or not isinstance(value, int):", "if not isinstance(value, int):"),
    Mutation("N02", "constraint_normalizer", "错误拒绝整数下界", "if value < low or value > high:", "if value <= low or value > high:"),
    Mutation("N03", "constraint_normalizer", "错误拒绝整数上界", "if value < low or value > high:", "if value < low or value >= high:"),
    Mutation("N04", "constraint_normalizer", "不拒绝重复资源 ID", "if rid in resource_ids:", "if False and rid in resource_ids:"),
    Mutation("N05", "constraint_normalizer", "不拒绝重复资源资格",
             "if len(set(eligible)) != len(eligible):", "if False and len(set(eligible)) != len(eligible):"),
    Mutation("N06", "constraint_normalizer", "不拒绝重复前置 ID",
             "if len(set(predecessors)) != len(predecessors):", "if False and len(set(predecessors)) != len(predecessors):"),
    Mutation("N07", "constraint_normalizer", "自前置失去专用拒绝码", "if tid in predecessors:", "if False and tid in predecessors:"),
    Mutation("N08", "constraint_normalizer", "不拒绝未知资源引用", "if unknown_resources:", "if False and unknown_resources:"),
    Mutation("N09", "constraint_normalizer", "OPTIMAL 可缺少最优值",
             'if oracle_status == "OPTIMAL" and optimal_value is None:',
             'if False and oracle_status == "OPTIMAL" and optimal_value is None:'),
    Mutation("N10", "constraint_normalizer", "UNKNOWN_BUDGET 可冒充已知最优值",
             'if oracle_status == "UNKNOWN_BUDGET" and optimal_value is not None:',
             'if False and oracle_status == "UNKNOWN_BUDGET" and optimal_value is not None:'),
    Mutation("N11", "constraint_normalizer", "已证明无解可配 FEASIBLE 标签",
             'if oracle_status == "PROVEN_INFEASIBLE" and feasibility == "FEASIBLE":',
             'if False and oracle_status == "PROVEN_INFEASIBLE" and feasibility == "FEASIBLE":'),
    Mutation("N12", "constraint_normalizer", "未知前置引用失去专用拒绝码",
             "if unknown_tasks:", "if False and unknown_tasks:"),
    Mutation("N13", "constraint_normalizer", "允许 task 额外未知字段",
             "if not required_task_fields <= set(item) or set(item) - required_task_fields - optional_task_fields:",
             "if not required_task_fields <= set(item):"),
    Mutation("N14", "constraint_normalizer", "无 soft due 被改为 due=0",
             'due_time=None if item.get("due_time") is None else',
             'due_time=0 if item.get("due_time") is None else'),
]

CHILD_RUNNER = '''
import io, json, sys, unittest
suite = unittest.TestLoader().loadTestsFromNames(sys.argv[1:])
result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0, failfast=True).run(suite)
print(json.dumps({"tests_run": result.testsRun, "success": result.wasSuccessful(),
                  "failures": [{"test": t.id(), "detail": s[-2500:]} for t, s in result.failures],
                  "errors": [{"test": t.id(), "detail": s[-2500:]} for t, s in result.errors]}))
'''


def _run_tests(directory: Path, modules: list[str], timeout: float) -> dict:
    started = perf_counter()
    try:
        run = subprocess.run([sys.executable, "-B", "-c", CHILD_RUNNER, *modules],
                             cwd=directory, capture_output=True, text=True,
                             env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0",
                                  "TMPDIR": str(directory)},
                             timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {"status": "TIMEOUT", "elapsed_seconds": perf_counter() - started}
    if run.returncode != 0:
        return {"status": "PROCESS_ERROR", "returncode": run.returncode,
                "stderr": run.stderr[-2500:], "elapsed_seconds": perf_counter() - started}
    try:
        result = json.loads(run.stdout)
    except ValueError:
        return {"status": "PROCESS_ERROR", "stdout": run.stdout[-2500:]}
    if result["errors"]:
        result["status"] = "TEST_ERROR"
    elif result["failures"]:
        result["status"] = "KILLED"
    else:
        result["status"] = "SURVIVED"
    result["elapsed_seconds"] = perf_counter() - started
    return result


def run_phase(phase: str, timeout: float) -> dict:
    modules = (["tests.test_mutation_regressions"] if phase == "after" else []) + CORE_TESTS
    sources = {m.module: (ROOT / "src" / f"{m.module}.py").read_text(encoding="utf-8") for m in MUTATIONS}
    hashes = {key: hashlib.sha256(value.encode()).hexdigest() for key, value in sources.items()}
    test_hashes = {module: hashlib.sha256((ROOT / (module.replace(".", "/") + ".py")).read_bytes()).hexdigest()
                   for module in modules}
    started = perf_counter()
    with tempfile.TemporaryDirectory(prefix=".mutation-work-", dir=ROOT) as temporary:
        directory = Path(temporary)
        for folder in ("src", "tests"):
            shutil.copytree(ROOT / folder, directory / folder,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        baseline = _run_tests(directory, modules, timeout)
        if baseline["status"] != "SURVIVED":
            raise RuntimeError(f"Unmodified baseline must pass: {baseline}")
        outcomes = []
        for mutation in MUTATIONS:
            source = sources[mutation.module]
            if source.count(mutation.original) != 1:
                raise RuntimeError(f"{mutation.id}: source fragment must match exactly once")
            mutant = source.replace(mutation.original, mutation.replacement, 1)
            outcome = asdict(mutation)
            try:
                compile(mutant, f"{mutation.module}.py", "exec")
            except SyntaxError as error:
                outcome.update(status="COMPILE_ERROR", detail=str(error))
            else:
                path = directory / "src" / f"{mutation.module}.py"
                path.write_text(mutant, encoding="utf-8")
                try:
                    outcome.update(_run_tests(directory, modules, timeout))
                finally:
                    path.write_text(source, encoding="utf-8")
            outcomes.append(outcome)
            print(f"{phase} {mutation.id}: {outcome['status']}", flush=True)
    unchanged = all((ROOT / "src" / f"{key}.py").read_text(encoding="utf-8") == value
                    for key, value in sources.items())
    if not unchanged:
        raise RuntimeError("Production source changed during mutation run")
    killed = sum(o["status"] == "KILLED" for o in outcomes)
    survived = sum(o["status"] == "SURVIVED" for o in outcomes)
    equivalent = sum(o["status"] == "SURVIVED" and bool(o["equivalent_reason"]) for o in outcomes)
    return {"phase": phase, "python": sys.version.split()[0], "test_modules": modules,
            "source_sha256": hashes, "test_source_sha256": test_hashes,
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "baseline": baseline, "mutants": outcomes,
            "total": len(outcomes), "killed": killed, "survived": survived,
            "equivalent_survivors": equivalent,
            "errors_or_timeouts": len(outcomes) - killed - survived,
            "raw_kill_rate": killed / len(outcomes),
            "adjusted_kill_rate": killed / (len(outcomes) - equivalent),
            "elapsed_seconds": perf_counter() - started, "production_sources_unchanged": unchanged}


def write_report() -> None:
    before = json.loads((ROOT / "results/mutation_before.json").read_text(encoding="utf-8"))
    after = json.loads((ROOT / "results/mutation_after.json").read_text(encoding="utf-8"))
    if before["source_sha256"] != after["source_sha256"]:
        raise RuntimeError("Cannot compare phases with different production source")
    if before["runner_sha256"] != after["runner_sha256"]:
        raise RuntimeError("Cannot compare phases with different mutation runners")
    if any(before["test_source_sha256"][m] != after["test_source_sha256"][m] for m in CORE_TESTS):
        raise RuntimeError("Existing core test files changed between phases")
    bmap = {m["id"]: m for m in before["mutants"]}
    if set(bmap) != {m["id"] for m in after["mutants"]}:
        raise RuntimeError("Mutation sets differ")
    lines = [
        "# S4 变异测试抽查（真实本地运行）", "",
        "范围：solver / checker / constraint_normalizer 的有限手工变异抽样。新增用例为手写 smoke 夹具，原核心套件包含自行生成 1001 例的生成器回归，其中 split 标签仍按 seed 生成；没有读取或重评正式封存的 holdout 输入、执行 API 或改变技能。生成器回归不是新的盲测。未改动生产模块。", "",
        "## 复现与隔离", "",
        "```bash",
        "python3 -B -m src.mutation_check --phase before",
        "python3 -B -m src.mutation_check --phase after",
        "```", "",
        "before 固定只运行原有 tests.test_solver、tests.test_checker、tests.test_data_contract；after 先运行新增 tests.test_mutation_regressions，再运行同一原有套件。即使新增测试已在仓库里，before 也不会发现它，故两个阶段均可复跑。", "",
        "每个变异只替换一个唯一匹配片段，先编译，再在仓库内 TemporaryDirectory 的 src/tests 副本运行；每次恢复副本源码，结束清理临时目录并检查原生产文件未变。子进程使用 -B，固定 PYTHONHASHSEED，只传非密钥变量；TMPDIR 也指向仓库内隔离目录。不会复制/读取进程环境或调用外部服务。", "",
        "每个子进程 failfast；只有 unittest AssertionError 记 KILLED。语法错误、导入/运行时 TEST_ERROR、进程错误、超时都不算杀死。单变异上限 30 秒。时间/节点边界用固定时钟及节点断言，不依赖机器性能。", "",
        "## 结果与口径", "",
        "| 阶段 | 无变异测试数 | 变异总数 | 断言杀死 | 存活（含等价） | 异常/超时 | 原始杀死率 | 排除已证明等价后的杀死率 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, result in (("补测前", before), ("补测后", after)):
        lines.append(f"| {name} | {result['baseline']['tests_run']} | {result['total']} | {result['killed']} | {result['survived']} | {result['errors_or_timeouts']} | {result['killed']}/{result['total']} = {result['raw_kill_rate']:.2%} | {result['killed']}/{result['total'] - result['equivalent_survivors']} = {result['adjusted_kill_rate']:.2%} |")
    lines += ["",
              "原始杀死率分母包含全部变异，异常/超时保守计为未杀死；调整后只排除附证明的等价存活变异，异常仍保留在分母。该样本是手选的关键契约故障，百分比不代表完整变异空间或项目覆盖率。", "",
              f"Python {after['python']}；before 总耗时 {before['elapsed_seconds']:.3f} 秒，after {after['elapsed_seconds']:.3f} 秒；无变异套件分别耗时 {before['baseline']['elapsed_seconds']:.3f} / {after['baseline']['elapsed_seconds']:.3f} 秒。两阶段生产文件 SHA-256、runner、原有核心测试 hash 一致，production_sources_unchanged 均为 true。", "",
              "## 全部变异明细", "",
              "| ID | 模块 | 变异 | 补测前 | 补测后 | 最终首个杀死测试（若有） |",
              "|---|---|---|---|---|---|"]
    for mutation in after["mutants"]:
        failure = mutation.get("failures", [])
        test = failure[0]["test"].split(".")[-1] if failure else "—"
        lines.append(f"| {mutation['id']} | {mutation['module']} | {mutation['description']} | {bmap[mutation['id']]['status']} | {mutation['status']} | {test} |")
    lines += ["", "## 存活变异与补测依据", "",
              "原测试的随机/穷举交叉校验已经能发现大部分目标、前置、硬截止、资源冲突及解空间边界故障；初轮存活暴露了精确预算边界、预算中断的可行 incumbent、输入 bool 与缺字段、反例交集端点、重复引用及 oracle 元数据等断言缺口。", "",
              "新增 14 项测试使用公开行为和手写 smoke 约束：", "",
              "- S02/S03/S10：零节点不访问、恰等于时间上限不调用贪心、单节点预算耗尽仍返回已独立检查的可行 incumbent 且状态 UNKNOWN_BUDGET。",
              "- C07/C08/C14：开始/结束与目标的 bool/浮点/字符串拒绝；四种必需字段逐项删除后保留 ASSIGNMENT_FIELDS_MISSING。",
              "- C13：错开开始的 [1,3) 与 [2,3) 必须给出交集 [2,3)，覆盖原测试只验证反例码/任务而未验证左端点的缺口。",
              "- N04/N05/N06/N07/N09/N10/N11/N13：重复资源/资格/前置、自前置专用错误码、OPTIMAL 缺最优值、UNKNOWN_BUDGET 冒充最优值、FEASIBLE 与已证明无解矛盾、额外任务字段。",
              "- 初轮 C12/N02/N03 是 TEST_ERROR，未计杀死；新增负时刻断言及合法整数上下端点用例，将错误拒绝或漏报转成明确契约断言。首次 after 曾因 failfast 顺序使 N02/N03 先触发 fixture 运行时异常；将边界合法输入测试排到前面后，重新执行两阶段，以下 JSON 为最终结果。没有将异常改名为 KILLED。", ""]
    for mutation in after["mutants"]:
        if mutation["status"] == "SURVIVED":
            lines.append(f"- **{mutation['id']}**：{mutation['equivalent_reason'] or '未证明等价，需继续分析。'}")
    lines += ["", "## 证据与局限", "",
              "results/mutation_before.json 与 mutation_after.json 保存单点替换内容、首个失败/异常 traceback、各子进程耗时、测试计数和源码/测试/runner SHA-256。after 的非等价故障均由断言检测；两个等价存活保留，不人为改写断言追求原始 100%。", "",
              "本抽查使用核心三套测试与新增回归；没有声称把整个项目测试当成 before。failfast 只保存每个变异的首个检测点，不代表只有该测试能检测。等价性依据输入域和区间逻辑进行人工证明，不是通用等价判定器。计时是本次子进程总开销，不能当作生产求解延迟。", ""]
    (ROOT / "results/mutation_report.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True, choices=("before", "after"))
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("timeout must be positive")
    result = run_phase(args.phase, args.timeout)
    path = ROOT / "results" / f"mutation_{args.phase}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.phase == "after":
        write_report()
    print(json.dumps({k: result[k] for k in ("phase", "total", "killed", "survived",
                                           "equivalent_survivors", "errors_or_timeouts",
                                           "raw_kill_rate", "adjusted_kill_rate")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
