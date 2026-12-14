"""Resumable API evaluation of deterministic JSON salvage on the stress set."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from src import api_iter1 as _shared
from src.api_evaluator import CONDITIONS, REPEATS, _append, _execute, _load_completed
from src.agent_adapter import PROMPT_VERSION
from src.oracle_integrity import verify_case_oracle

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "api_iter3"
INPUT = ROOT / "results" / "api_iter2" / "stress_cases.jsonl"
INPUT_SHA256 = "0573c0b4545d45eee25ce275ff409184f6379973ff43ec7b60949643e9f85a53"
PLANNED_PER_CONDITION = 36 * len(REPEATS)


def _read_cases(path: Path | None = None) -> list[dict[str, Any]]:
    # Iteration 3 reads the registered iteration-2 stress set without copying
    # or changing any existing artifact.
    source = INPUT
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != INPUT_SHA256:
        raise ValueError("registered stress input digest mismatch")
    cases = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    if len(cases) != 36 or len({case.get("case_id") for case in cases}) != 36:
        raise ValueError("stress input must contain exactly 36 unique cases")
    if any(case.get("split") != "stress" or len(case.get("utterances", [])) != 1
           or case["utterances"][0].get("template_id") != "api_iter2_stress_v1"
           or case["utterances"][0].get("split") != "stress" for case in cases):
        raise ValueError("input must be explicitly labeled stress, outside holdout")
    feasible = sum(case.get("oracle_status") == "OPTIMAL" for case in cases)
    infeasible = sum(case.get("oracle_status") == "PROVEN_INFEASIBLE" for case in cases)
    if (feasible, infeasible) != (27, 9):
        raise ValueError("stress oracle strata differ from the registered 27/9 profile")
    for case in cases:
        verify_case_oracle(case)
    return cases


def _execute_stress(case: dict[str, Any], condition: str, repeat: int,
                    phase: str, retry_limit: int) -> dict[str, Any]:
    event = _execute(case, condition, repeat, f"api_iter3_{phase}", retry_limit)
    event["prompt_version"] = PROMPT_VERSION
    return event


def _summarize(events_path: Path, phase: str) -> dict[str, Any]:
    # Reuse the established repeat-level aggregation, scoped to iter3 outputs.
    old_out, old_loader = _shared.OUT, _shared._read_cases
    try:
        _shared.OUT = OUT
        _shared._read_cases = _read_cases
        return _shared._summarize(events_path, phase)
    finally:
        _shared.OUT, _shared._read_cases = old_out, old_loader


def _load_metrics(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt(metric: dict[str, Any], name: str, percent: bool = False) -> str:
    value = metric["metrics_repeat_level"].get(name, {})
    mean = value.get("mean")
    if mean is None:
        return "NA"
    sd = value.get("std")
    if percent:
        return f"{mean * 100:.2f}%" + (f" ± {sd * 100:.2f}pp" if sd is not None else "")
    return f"{mean:.4f}" + (f" ± {sd:.4f}" if sd is not None else "")


def _salvage_totals() -> tuple[int, int, int]:
    events_path = OUT / "events_after.jsonl"
    triggered = succeeded = attempts = 0
    if events_path.exists():
        for line in events_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            attempts += int(event.get("http_attempts", 0))
            triggered += int(event.get("json_salvage_triggered", 0))
            succeeded += int(event.get("json_salvage_succeeded", 0))
    return triggered, succeeded, attempts


def _salvage_by_condition() -> dict[str, tuple[int, int]]:
    counts = {condition: [0, 0] for condition in CONDITIONS}
    events_path = OUT / "events_after.jsonl"
    if events_path.exists():
        for line in events_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            condition = event.get("condition")
            if condition in counts:
                counts[condition][0] += int(event.get("json_salvage_triggered", 0))
                counts[condition][1] += int(event.get("json_salvage_succeeded", 0))
    return {condition: (values[0], values[1]) for condition, values in counts.items()}


def write_reports(after: dict[str, Any]) -> None:
    iter2_before = _load_metrics(ROOT / "results/api_iter2/metrics_before.json")
    iter2_after = _load_metrics(ROOT / "results/api_iter2/metrics_after.json")
    phases = [("迭代2 改进前（prompt v2）", iter2_before),
              ("迭代2 改进后（prompt v3，无打捞）", iter2_after),
              ("迭代3（prompt v3 + 确定性 JSON 打捞）", after)]
    lines = ["# API 迭代 3：确定性 JSON 打捞压力集结果", "",
             "固定 seed 的 36 例 stress 集（27 例 OPTIMAL、9 例 PROVEN_INFEASIBLE），独立于 holdout；每条件 10 次重复、计划 360 次。迭代3复用迭代2的 prompt v3，只增加完整 SSE 后的安全 JSON 打捞。", "",
             "| 条件 | 阶段 | 完成/计划 | 解析 F1 | 首轮通过率 | 最终通过率 | 平均延迟秒 | HTTP 尝试 | 完整 usage | input tokens | output tokens |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for label, data in phases:
        for condition, item in data["conditions"].items():
            lines.append("| " + " | ".join((condition, label, f"{item['completed']}/{item['planned']}",
                _fmt(item, "parse_f1"), _fmt(item, "first_pass", True), _fmt(item, "final_pass", True),
                _fmt(item, "latency_seconds"), str(item["http_attempts"]),
                f"{item['usage_complete_runs']}/{item['completed']}", str(item["input_tokens_observed"]),
                str(item["output_tokens_observed"]))) + " |")
    triggered, succeeded, attempts = _salvage_totals()
    salvage_by_condition = _salvage_by_condition()
    lines.extend(["", "## 迭代2 → 迭代3 变化", "",
                  "| 条件 | 解析 F1 | 首轮通过率 | 最终通过率 | 延迟 | input tokens | output tokens |",
                  "|---|---:|---:|---:|---:|---:|---:|"])
    for condition in CONDITIONS:
        old = iter2_after["conditions"][condition]
        new = after["conditions"][condition]
        def delta(name: str, scale: float = 100.0) -> str:
            a = old["metrics_repeat_level"][name]["mean"]
            b = new["metrics_repeat_level"][name]["mean"]
            return "NA" if a is None or b is None else f"{(b-a)*scale:+.2f}" + ("pp" if scale == 100.0 and name != "latency_seconds" else "")
        lines.append(f"| {condition} | {delta('parse_f1')} | {delta('first_pass')} | {delta('final_pass')} | {delta('latency_seconds', 1)}s | {delta('input_tokens', 1)} | {delta('output_tokens', 1)} |")
    success_rate = f"{succeeded / triggered * 100:.2f}%" if triggered else "NA（无触发）"
    lines.extend(["", "## 打捞触发", "",
                  f"迭代3 共 {attempts} 次 HTTP 尝试；打捞触发 {triggered} 次，成功 {succeeded} 次，触发率 {triggered / attempts * 100:.2f}%（按 HTTP 尝试计），成功率 {success_rate}（按触发计）" if attempts else "迭代3没有 HTTP 尝试。",
                  "按条件触发/成功：" + "；".join(f"{condition} {counts[0]}/{counts[1]}" for condition, counts in salvage_by_condition.items()),
                  "打捞只在 Responses 流收到 response.completed 后执行。迭代2改进后 B1 的 7 次失败是 SSE_NOT_COMPLETED，未保存完整响应正文，因此不属于可打捞的 JSON 语法错误。", "",
                  "## 假设与结论", "",
                  "假设：从完整响应中提取首个平衡 JSON 对象、剥离围栏与前后缀，并仅删除对象或数组闭合符前的尾逗号，可以修复语法瑕疵而不改变语义字段值；无法打捞时仍返回 OUTPUT_JSON_INVALID。迭代3的 F1、通过率、延迟和 token 结果用于检验该假设；任何负收益保留报告。", ""])
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    failures = ["# API 迭代 3：压力集失败分析", "",
                "迭代3只在完整 SSE 后尝试 JSON 打捞；SSE_NOT_COMPLETED、超时和其他传输错误不会进入打捞。响应正文不落盘。", ""]
    for label, data in phases:
        failures.extend([f"## {label}", ""])
        for condition, item in data["conditions"].items():
            field_errors = item.get("parse_field_errors", {})
            mismatches = [f"{field}(FP={counts['fp']},FN={counts['fn']},运行={counts['mismatch_runs']})"
                          for field, counts in field_errors.items()
                          if counts.get("fp") or counts.get("fn")]
            failures.extend([f"### {condition}", "",
                f"完成 {item['completed']}/{item['planned']}；首轮未通过 {item['first_failure_count']}；最终失败 {item['final_failure_count']}；解析字段错值运行 {item['parse_mismatch_runs']}。",
                "首轮失败类别：" + (", ".join(f"{k}={v}" for k, v in sorted(item["first_failure_categories"].items())) or "无"),
                "最终失败类别：" + (", ".join(f"{k}={v}" for k, v in sorted(item["final_failure_categories"].items())) or "无"),
                "解析字段差异：" + (", ".join(mismatches) or "无"),
                "安全 API 错误：" + (", ".join(f"{k}={v}" for k, v in sorted(item["retry_api_errors"].items())) or "无"), ""])
    failures.extend(["## 打捞观察", "",
                     f"迭代3打捞触发 {triggered} 次、成功 {succeeded} 次；按 HTTP 尝试计触发率 {triggered / attempts * 100:.2f}%" if attempts else "迭代3没有 HTTP 尝试。",
                     "按条件触发/成功：" + "；".join(f"{condition} {counts[0]}/{counts[1]}" for condition, counts in salvage_by_condition.items()),
                     "若触发或成功计数为零，表示真实 stress 请求未产生可打捞的完整 JSON 格式错误；这不证明实现对未观察到的畸形输出无效。迭代2 after 的 7 次 SSE_NOT_COMPLETED 不能由本逻辑恢复。", ""])
    (OUT / "failure_analysis.md").write_text("\n".join(failures) + "\n", encoding="utf-8")


def run(phase: str, *, workers: int = 8, retry_limit: int = 2) -> dict[str, int]:
    if phase != "after":
        raise ValueError("iteration 3 runs the after phase only")
    if not 1 <= workers <= 8 or not 0 <= retry_limit <= 2:
        raise ValueError("workers must be 1..8 and retry_limit must be 0..2")
    if not os.environ.get("OPENMINDS_API_KEY"):
        raise RuntimeError("OPENMINDS_API_KEY is not set")
    OUT.mkdir(parents=True, exist_ok=True)
    cases = _read_cases()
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
            active[pool.submit(_execute_stress, case, condition, repeat, phase, retry_limit)] = (case, condition, repeat)
        while active:
            done, _ = wait(active, return_when=FIRST_COMPLETED)
            for future in done:
                active.pop(future)
                event = future.result()
                _append(event, events_path)
                newly_completed += 1
                errors = event.get("api_errors", [])
                systemic = not event.get("final_pass") and any(
                    error in {"NETWORK_ERROR", "TOTAL_TIMEOUT", "HTTP_429"}
                    or (error.startswith("HTTP_") and error[5:].isdigit() and 500 <= int(error[5:]) <= 599)
                    for error in errors)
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
                active[pool.submit(_execute_stress, case, condition, repeat, phase, retry_limit)] = (case, condition, repeat)
    completed_total = len(_load_completed(events_path))
    status = {"phase": phase, "blocked": bool(blocked_reason), "reason": blocked_reason,
              "prompt_version": PROMPT_VERSION, "newly_completed": newly_completed,
              "total_completed": completed_total,
              "pending_at_stop": len(jobs) - newly_completed if blocked_reason else 0,
              "planned": len(cases) * len(CONDITIONS) * len(REPEATS),
              "workers": workers, "retry_limit": retry_limit, "split": "stress", "holdout": False}
    (OUT / f"run_status_{phase}.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metrics = _summarize(events_path, phase)
    write_reports(metrics)
    return {"newly_completed": newly_completed, "total_completed": completed_total,
            "http_attempts": sum(item["http_attempts"] for item in metrics["conditions"].values())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("after",), default="after")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--retry-limit", type=int, default=2)
    args = parser.parse_args()
    if args.report_only:
        write_reports(_summarize(OUT / "events_after.jsonl", "after"))
        return
    print(json.dumps(run(args.phase, workers=args.workers, retry_limit=args.retry_limit), sort_keys=True))


if __name__ == "__main__":
    main()
