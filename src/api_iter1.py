"""Resumable real-API evaluation for iteration 1 hard utterances."""
from __future__ import annotations

import argparse
import json
import os
import statistics
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from src.api_evaluator import CONDITIONS, REPEATS, _append, _execute, _load_completed, _mean_std
from src.agent_adapter import PROMPT_VERSION
from src.evaluator import parsing_metrics

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "api_iter1"
PLANNED_PER_CONDITION = 36 * len(REPEATS)


def _execute_iter1(case: dict[str, Any], condition: str, repeat: int,
                   phase: str, retry_limit: int) -> dict[str, Any]:
    event = _execute(case, condition, repeat, phase, retry_limit)
    event["prompt_version"] = PROMPT_VERSION
    return event


def _read_cases(path: Path) -> list[dict[str, Any]]:
    cases = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                cases.append(json.loads(line))
    if len(cases) != 36 or len({case.get("case_id") for case in cases}) != 36:
        raise ValueError("hard input must contain 36 unique cases")
    if any(case.get("split") != "holdout" or not case.get("utterances")
           or case["utterances"][0].get("template_id") != "api_iter1_hard_v1"
           for case in cases):
        raise ValueError("hard input is missing the registered holdout utterance")
    return cases


def _repeat_value(subset: list[dict[str, Any]], metric: str) -> tuple[float | None, int]:
    if metric == "parse_f1":
        tp = sum(event.get("parse_tp", 0) for event in subset)
        fp = sum(event.get("parse_fp", 0) for event in subset)
        fn = sum(event.get("parse_fn", 0) for event in subset)
        denom = 2 * tp + fp + fn
        return (2 * tp / denom if denom else None), len(subset)
    if metric == "repair_success":
        eligible = [event for event in subset if not event.get("first_pass")
                    and event.get("repair_rounds", 0) > 0]
        if not eligible:
            return None, 0
        return sum(bool(event.get("repair_success")) for event in eligible) / len(eligible), len(eligible)
    if metric in {"input_tokens", "output_tokens"}:
        eligible = [event for event in subset if event.get("usage_complete")
                    and isinstance(event.get(metric), int)]
        return (statistics.fmean(event[metric] for event in eligible) if eligible else None), len(eligible)
    if metric == "tokens_per_success":
        eligible = [event for event in subset if event.get("final_pass")
                    and event.get("usage_complete") and isinstance(event.get("input_tokens"), int)
                    and isinstance(event.get("output_tokens"), int)]
        return (statistics.fmean(event["input_tokens"] + event["output_tokens"]
                                 for event in eligible) if eligible else None), len(eligible)
    if metric == "objective_gap":
        eligible = [event[metric] for event in subset if event.get(metric) is not None]
        return (statistics.fmean(eligible) if eligible else None), len(eligible)
    eligible = [float(event[metric]) for event in subset
                if isinstance(event.get(metric), (bool, int, float))]
    return (statistics.fmean(eligible) if eligible else None), len(eligible)


def _summarize(events_path: Path, phase: str) -> dict[str, Any]:
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    cases = {case["case_id"]: case for case in _read_cases(OUT / "hard_cases.jsonl")}
    latest: dict[tuple[str, str, int], dict[str, Any]] = {}
    for event in events:
        if event.get("event_status") == "completed":
            latest[(event["case_id"], event["condition"], event["repeat"])] = event
    metrics = ("parse_f1", "first_pass", "final_pass", "objective_gap", "repair_success",
               "latency_seconds", "api_calls", "input_tokens", "output_tokens", "tokens_per_success")
    result: dict[str, Any] = {"phase": phase, "events": len(latest),
                              "prompt_versions": sorted({event.get("prompt_version", "unknown") for event in latest.values()}),
                              "conditions": {}}
    for condition in CONDITIONS:
        subset = [event for (_, cond, _), event in latest.items() if cond == condition]
        by_repeat: dict[str, Any] = {}
        for metric in metrics:
            values, denominators = [], []
            for repeat in REPEATS:
                repeat_events = [event for event in subset if event["repeat"] == repeat]
                value, denominator = _repeat_value(repeat_events, metric)
                if value is not None:
                    values.append(float(value))
                    denominators.append(denominator)
            mean, std = _mean_std(values)
            by_repeat[metric] = {"mean": mean, "std": std,
                                 "mean_denominator_per_repeat": statistics.fmean(denominators) if denominators else 0}
        initial = [event for event in subset if not event.get("first_pass")]
        failed = [event for event in subset if not event.get("final_pass")]
        first_categories: dict[str, int] = {}
        final_categories: dict[str, int] = {}
        for event in initial:
            category = event.get("first_failure_category") or "unknown"
            first_categories[category] = first_categories.get(category, 0) + 1
        for event in failed:
            category = event.get("final_failure_category") or "unknown"
            final_categories[category] = final_categories.get(category, 0) + 1
        parse_field_errors: dict[str, dict[str, int]] = {}
        parse_mismatch_example = None
        parse_mismatch_runs = 0
        for event in subset:
            trace = event.get("trace", [])
            payload = trace[0].get("payload") if trace else None
            parse = parsing_metrics(cases[event["case_id"]]["original_constraints"], payload)
            event_has_parse_mismatch = False
            for field, counts in parse["fields"].items():
                aggregate = parse_field_errors.setdefault(field, {"fp": 0, "fn": 0, "mismatch_runs": 0})
                aggregate["fp"] += counts["fp"]
                aggregate["fn"] += counts["fn"]
                if counts["fp"] or counts["fn"]:
                    event_has_parse_mismatch = True
                    aggregate["mismatch_runs"] += 1
                    if parse_mismatch_example is None:
                        source_tasks = {task["id"]: task for task in cases[event["case_id"]]["original_constraints"]["tasks"]}
                        parsed_tasks = {task.get("id"): task for task in payload.get("tasks", [])
                                        if isinstance(task, dict)} if isinstance(payload, dict) else {}
                        for task_id, source_task in source_tasks.items():
                            parsed_task = parsed_tasks.get(task_id, {})
                            for attr in ("duration", "eligible_resources", "predecessors", "due_time", "hard_deadline", "weight"):
                                expected = source_task.get(attr)
                                observed = parsed_task.get(attr)
                                if attr in {"eligible_resources", "predecessors"}:
                                    expected = sorted(expected or [])
                                    observed = sorted(observed or []) if isinstance(observed, list) else observed
                                if expected != observed:
                                    parse_mismatch_example = {"case_id": event["case_id"],
                                        "condition": condition, "repeat": event["repeat"],
                                        "task_id": task_id, "field": attr,
                                        "expected": expected, "observed": observed,
                                        "other_deadline_field": source_task.get("hard_deadline") if attr == "due_time" else source_task.get("due_time")}
                                    break
                            if parse_mismatch_example:
                                break
            parse_mismatch_runs += int(event_has_parse_mismatch)
        result["conditions"][condition] = {
            "completed": len(subset), "planned": PLANNED_PER_CONDITION,
            "first_pass_count": sum(bool(e.get("first_pass")) for e in subset),
            "final_pass_count": sum(bool(e.get("final_pass")) for e in subset),
            "first_failure_count": len(initial), "final_failure_count": len(failed),
            "parse_mismatch_runs": parse_mismatch_runs,
            "first_failure_categories": first_categories, "final_failure_categories": final_categories,
            "parse_field_errors": parse_field_errors,
            "parse_mismatch_example": parse_mismatch_example,
            "metrics_repeat_level": by_repeat,
            "http_attempts": sum(int(e.get("http_attempts", 0)) for e in subset),
            "usage_complete_runs": sum(bool(e.get("usage_complete")) for e in subset),
            "input_tokens_observed": sum(e["input_tokens"] for e in subset if isinstance(e.get("input_tokens"), int)),
            "output_tokens_observed": sum(e["output_tokens"] for e in subset if isinstance(e.get("output_tokens"), int)),
            "retry_api_errors": {error: sum(event.get("api_errors", []).count(error) for event in subset)
                                 for error in sorted({error for event in subset for error in event.get("api_errors", [])})},
        }
    status_file = OUT / f"run_status_{phase}.json"
    if status_file.exists():
        result["run_status"] = json.loads(status_file.read_text(encoding="utf-8"))
    (OUT / f"metrics_{phase}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def _pct(metric: dict[str, Any] | None) -> str:
    if not metric or metric.get("mean") is None:
        return "NA"
    sd = metric.get("std")
    return f"{metric['mean'] * 100:.2f}%" + (f" ± {sd * 100:.2f}pp" if sd is not None else "")


def write_reports() -> None:
    before_path, after_path = OUT / "events_before.jsonl", OUT / "events_after.jsonl"
    if not before_path.exists():
        return
    before = _summarize(before_path, "before")
    after = _summarize(after_path, "after") if after_path.exists() else None
    lines = ["# API 迭代 1 硬表述集结果", "",
        "固定 36 例 holdout 子集（28 可行、8 无解），每条件 10 次重复。成功率以计划运行数 360 为分母；repeat 均值与样本标准差按基线口径计算。", "",
        "| 条件 | 阶段 | 完成/计划 | 解析 F1 | 首轮字段错值运行 | 首轮通过率 | 最终通过率 | 目标差距 | 修复成功率 | API 调用尝试 | 完整 usage | input tokens | output tokens |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    phases = [("改进前", before)] + ([("改进后", after)] if after else [])
    for label, data in phases:
        for condition, item in data["conditions"].items():
            m = item["metrics_repeat_level"]
            def fmt(name: str, percent: bool = False) -> str:
                metric = m.get(name)
                if not metric or metric.get("mean") is None:
                    return "NA"
                if percent:
                    return _pct(metric)
                mean, sd = metric["mean"], metric.get("std")
                return f"{mean:.4f}" + (f" ± {sd:.4f}" if sd is not None else "")
            values = (condition, label, f"{item['completed']}/{item['planned']}", fmt("parse_f1"),
                str(item["parse_mismatch_runs"]),
                fmt("first_pass", True), fmt("final_pass", True), fmt("objective_gap", True),
                "NA" if condition == "B1" else fmt("repair_success", True), str(item["http_attempts"]),
                f"{item['usage_complete_runs']}/{item['completed']}", str(item["input_tokens_observed"]),
                str(item["output_tokens_observed"]))
            lines.append("| " + " | ".join(values) + " |")
    lines.extend(["", "token 合计是具有观测 usage 的值；若部分响应缺失 usage，完整案例均值只使用 usage 完整的运行。目标差距仅统计最终有效排程且 oracle 为 OPTIMAL 的运行。", "", "## 改进前后差值", ""])
    if after:
        lines.extend(["| 条件 | 首轮通过率变化 | 最终通过率变化 | 解析 F1 变化 | 首轮失败数变化 | 最终失败数变化 |",
                      "|---|---:|---:|---:|---:|---:|"])
        for condition in CONDITIONS:
            b, a = before["conditions"][condition], after["conditions"][condition]
            bm, am = b["metrics_repeat_level"], a["metrics_repeat_level"]
            def delta(metric: str) -> str:
                bv, av = bm[metric]["mean"], am[metric]["mean"]
                return "NA" if bv is None or av is None else f"{(av - bv) * 100:+.2f}pp"
            lines.append(f"| {condition} | {delta('first_pass')} | {delta('final_pass')} | {delta('parse_f1')} | {a['first_failure_count'] - b['first_failure_count']:+d} | {a['final_failure_count'] - b['final_failure_count']:+d} |")
    else:
        lines.append("改进后阶段尚未完成。")
    if after:
        before_parse_errors = sum(item["parse_mismatch_runs"] for item in before["conditions"].values())
        after_parse_errors = sum(item["parse_mismatch_runs"] for item in after["conditions"].values())
        delta_input = sum(item["input_tokens_observed"] for item in after["conditions"].values()) - sum(item["input_tokens_observed"] for item in before["conditions"].values())
        delta_output = sum(item["output_tokens_observed"] for item in after["conditions"].values()) - sum(item["output_tokens_observed"] for item in before["conditions"].values())
        lines.extend(["", "## 改进内容与假设", "",
            "只修改系统提示词：明确软截止单独映射到 due_time、硬性最迟完工单独映射到 hard_deadline；两者同时出现时分别输出，不互相替代。改进前唯一字段错值是 T5.due_time 被写成同任务 hard_deadline 的值。", "",
            f"假设未获支持：首轮字段错值运行总数为 {before_parse_errors} → {after_parse_errors}；改进后同类 due_time/硬截止串位在 B3 又出现一次（T3 期望 6、输出 12，hard_deadline=12）。错误从 B1 转移到 B3，未减少。最终通过率保持不变；B3 首轮通过率下降 0.28pp。", "",
            f"改进后 input usage 比改进前多 {delta_input} tokens，output usage 变化 {delta_output:+d} tokens；改进前后 HTTP 尝试分别为 1080 和 1083。", ""])
        lines.extend(["", "真实 HTTP 请求尝试数（含有限重试）与 SSE usage 汇总：", ""])
        for phase_name, data in (("改进前", before), ("改进后", after)):
            calls = sum(item["http_attempts"] for item in data["conditions"].values())
            inputs = sum(item["input_tokens_observed"] for item in data["conditions"].values())
            outputs = sum(item["output_tokens_observed"] for item in data["conditions"].values())
            completed = sum(item["completed"] for item in data["conditions"].values())
            usage = sum(item["usage_complete_runs"] for item in data["conditions"].values())
            lines.append(f"- {phase_name}：{calls} 次 HTTP 尝试；input/output usage 合计 {inputs}/{outputs}；完整 usage {usage}/{completed} 个案例运行。")
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    failure_lines = ["# API 迭代 1 硬表述集失败分析", "",
        "只按已完成终态事件计数。首轮失败包括后续修复成功的运行；最终失败按终态分类。安全 API 错误只记录稳定类别。", ""]
    for label, data in phases:
        failure_lines.extend([f"## {label}", ""])
        for condition, item in data["conditions"].items():
            failure_lines.extend([f"### {condition}", "",
                f"完成 {item['completed']}/{item['planned']}；首轮未通过 {item['first_failure_count']}；最终失败 {item['final_failure_count']}；首轮解析字段错值运行 {item['parse_mismatch_runs']}。",
                "首轮失败类别：" + (", ".join(f"{k}={v}" for k, v in sorted(item["first_failure_categories"].items())) or "无"),
                "最终失败类别：" + (", ".join(f"{k}={v}" for k, v in sorted(item["final_failure_categories"].items())) or "无"),
                "首轮解析字段错值：" + (", ".join(f"{field}(FP={counts['fp']},FN={counts['fn']},运行={counts['mismatch_runs']})"
                                                for field, counts in item["parse_field_errors"].items()
                                                if counts["fp"] or counts["fn"]) or "无"),
                "安全 API 错误：" + (", ".join(f"{k}={v}" for k, v in sorted(item["retry_api_errors"].items())) or "无"), ""])
            if item["parse_mismatch_example"]:
                example = item["parse_mismatch_example"]
                failure_lines.append(f"首个解析差异：{example['case_id']} repeat={example['repeat']} {example['task_id']}.{example['field']}，期望 {example['expected']}，模型输出 {example['observed']}；另一截止字段为 {example['other_deadline_field']}。")
                failure_lines.append("")
    if after:
        failure_lines.extend(["## 改进依据与结果", "",
            "改进前所有最终运行均通过，没有终态失败类别。首轮解析的唯一字段差异是 B1 的 T5.due_time：期望 4、输出 3，与同一任务 hard_deadline=3 相同。只增加一项系统提示词字段映射规则，要求 due_time 与 hard_deadline 分开填写。", "",
            "假设未获支持：改进后同一类截止字段串位在 B3 再现，T3.due_time 期望 6、输出 12，且 hard_deadline=12。before 与 after 各有 1 个字段错值运行，错值从 B1 移到 B3；最终通过率仍均为 100%，但 B3 首轮通过率下降 0.28pp。", ""])
        failure_lines.extend(["## 改进前后类别迁移", ""])
        for condition in CONDITIONS:
            b, a = before["conditions"][condition], after["conditions"][condition]
            failure_lines.append(f"- {condition}：首轮失败 {b['first_failure_count']} → {a['first_failure_count']}；最终失败 {b['final_failure_count']} → {a['final_failure_count']}。改进后类别：" + (", ".join(f"{k}={v}" for k, v in sorted(a["final_failure_categories"].items())) or "无最终失败") + "。")
    (OUT / "failure_analysis.md").write_text("\n".join(failure_lines) + "\n", encoding="utf-8")


def run(phase: str, *, workers: int = 8, retry_limit: int = 2) -> dict[str, int]:
    if phase not in {"before", "after"}:
        raise ValueError("phase must be before or after")
    if not 1 <= workers <= 8 or not 0 <= retry_limit <= 2:
        raise ValueError("workers must be 1..8 and retry_limit must be 0..2")
    if not os.environ.get("OPENMINDS_API_KEY"):
        raise RuntimeError("OPENMINDS_API_KEY is not set")
    cases = _read_cases(OUT / "hard_cases.jsonl")
    events_path = OUT / f"events_{phase}.jsonl"
    completed = _load_completed(events_path)
    jobs = [(case, condition, repeat) for case in cases for condition in CONDITIONS for repeat in REPEATS
            if (case["case_id"], condition, repeat) not in completed]
    print(f"phase={phase} pending={len(jobs)} completed={len(completed)} workers={workers}", flush=True)
    newly_completed, systemic_streak, blocked_reason = 0, 0, None
    iterator = iter(jobs)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        active = {}
        for _ in range(min(workers, len(jobs))):
            case, condition, repeat = next(iterator)
            active[pool.submit(_execute_iter1, case, condition, repeat, f"api_iter1_{phase}", retry_limit)] = (case, condition, repeat)
        while active:
            done, _ = wait(active, return_when=FIRST_COMPLETED)
            for future in done:
                active.pop(future)
                event = future.result()
                _append(event, events_path)
                newly_completed += 1
                errors = event.get("api_errors", [])
                systemic = (not event.get("final_pass") and any(
                    error in {"NETWORK_ERROR", "TOTAL_TIMEOUT", "HTTP_429"}
                    or (error.startswith("HTTP_") and error[5:].isdigit() and 500 <= int(error[5:]) <= 599)
                    for error in errors))
                systemic_streak = systemic_streak + 1 if systemic else 0
                if systemic_streak >= 8:
                    blocked_reason = "8 consecutive terminal case runs failed after transient API errors"
            if newly_completed % 36 == 0 or (newly_completed and newly_completed == len(jobs)):
                print(f"phase={phase} newly_completed={newly_completed}/{len(jobs)}", flush=True)
            while not blocked_reason and len(active) < workers:
                try:
                    case, condition, repeat = next(iterator)
                except StopIteration:
                    break
                active[pool.submit(_execute_iter1, case, condition, repeat, f"api_iter1_{phase}", retry_limit)] = (case, condition, repeat)
    completed_total = len(_load_completed(events_path))
    status = {"phase": phase, "blocked": bool(blocked_reason), "reason": blocked_reason,
              "prompt_version": PROMPT_VERSION,
              "newly_completed": newly_completed, "total_completed": completed_total,
              "pending_at_stop": len(jobs) - newly_completed if blocked_reason else 0,
              "planned": len(cases) * len(CONDITIONS) * len(REPEATS), "workers": workers,
              "retry_limit": retry_limit}
    (OUT / f"run_status_{phase}.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metrics = _summarize(events_path, phase)
    write_reports()
    return {"newly_completed": newly_completed, "total_completed": completed_total,
            "http_attempts": sum(item["http_attempts"] for item in metrics["conditions"].values())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("before", "after"), required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--retry-limit", type=int, default=2)
    args = parser.parse_args()
    print(json.dumps(run(args.phase, workers=args.workers, retry_limit=args.retry_limit), sort_keys=True))


if __name__ == "__main__":
    main()
