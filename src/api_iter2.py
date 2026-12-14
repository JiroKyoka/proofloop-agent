"""Resumable API evaluation for the isolated 36-case stress set."""
from __future__ import annotations

import argparse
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
OUT = ROOT / "results" / "api_iter2"
PLANNED_PER_CONDITION = 36 * len(REPEATS)


def _read_cases(path: Path | None = None) -> list[dict[str, Any]]:
    # The shared aggregator passes its legacy hard_cases.jsonl path here.
    # Ignore that argument so all iteration-2 reads stay on the stress set.
    source = OUT / "stress_cases.jsonl"
    cases = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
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
    event = _execute(case, condition, repeat, f"api_iter2_{phase}", retry_limit)
    event["prompt_version"] = PROMPT_VERSION
    return event


def _summarize(events_path: Path, phase: str) -> dict[str, Any]:
    # Reuse the audited metric aggregation with the stress-only loader.
    _shared.OUT = OUT
    _shared._read_cases = _read_cases
    return _shared._summarize(events_path, phase)


def write_reports() -> None:
    before_path, after_path = OUT / "events_before.jsonl", OUT / "events_after.jsonl"
    if not before_path.exists():
        return
    before = _summarize(before_path, "before")
    after = _summarize(after_path, "after") if after_path.exists() else None
    phases = [("改进前", before)] + ([ ("改进后", after) ] if after else [])
    lines = [
        "# API 迭代 2：规模压力集结果", "",
        "固定 seed 的 36 例 stress 集，非 holdout，独立报告且不计入 holdout 口径；27 例 solver 证明可行并得到最优值，9 例 solver 证明无解。每条件 10 次重复，计划分母每条件 360。比率是 10 个 repeat 级指标的均值 ± 样本标准差。", "",
        "| 条件 | 阶段 | 完成/计划 | 解析 F1 | 首轮通过率 | 最终通过率 | 目标差距 | 修复成功率 | 平均延迟秒 | HTTP 尝试 | 完整 usage | input tokens | output tokens |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, data in phases:
        for condition, item in data["conditions"].items():
            metrics = item["metrics_repeat_level"]
            def fmt(name: str, percent: bool = False) -> str:
                value = metrics.get(name)
                if not value or value.get("mean") is None:
                    return "NA"
                if percent:
                    return _shared._pct(value)
                mean, sd = value["mean"], value.get("std")
                return f"{mean:.4f}" + (f" ± {sd:.4f}" if sd is not None else "")
            row = (condition, label, f"{item['completed']}/{item['planned']}",
                   fmt("parse_f1"), fmt("first_pass", True), fmt("final_pass", True),
                   fmt("objective_gap", True), "NA" if condition == "B1" else fmt("repair_success", True),
                   fmt("latency_seconds"), str(item["http_attempts"]),
                   f"{item['usage_complete_runs']}/{item['completed']}",
                   str(item["input_tokens_observed"]), str(item["output_tokens_observed"]))
            lines.append("| " + " | ".join(row) + " |")
    lines.extend(["", "目标差距只对最终有效计划且 oracle 为 OPTIMAL 的运行计算；修复成功率只对首轮失败且进入过修复的运行计算。token 合计使用流式 Responses usage。", ""])
    if after:
        lines.extend(["## 改进前后变化", "",
                      "| 条件 | 解析 F1 | 首轮通过率 | 最终通过率 | 目标差距 | 首轮失败数 | 最终失败数 |",
                      "|---|---:|---:|---:|---:|---:|---:|"])
        for condition in CONDITIONS:
            b, a = before["conditions"][condition], after["conditions"][condition]
            bm, am = b["metrics_repeat_level"], a["metrics_repeat_level"]
            def delta(name: str) -> str:
                bv, av = bm[name]["mean"], am[name]["mean"]
                return "NA" if bv is None or av is None else f"{(av-bv)*100:+.2f}pp"
            lines.append(f"| {condition} | {delta('parse_f1')} | {delta('first_pass')} | {delta('final_pass')} | {delta('objective_gap')} | {a['first_failure_count']-b['first_failure_count']:+d} | {a['final_failure_count']-b['final_failure_count']:+d} |")
        lines.extend(["", "## 单项改进与假设", "",
                      "after 唯一改动是结构化 JSON 输出提示（prompt v2 → v3）：加入一条任务对象 JSON 骨架，并要求输出与描述任务数一致、每个任务只出现一次、字段类型齐全、JSON 完整可解析，禁止省略号、注释、尾逗号和 JSON 外文本。既有 due_time / hard_deadline 后校验在 before 与 after 均保持启用，不计为本轮改动。",
                      "假设：大规模任务列表的明确对象骨架和返回前自检可减少无效 JSON。依据是 before 中 B3 的 stress-00700031 repeat 9 首轮返回 OUTPUT_JSON_INVALID，修复轮重新解析成功；这是一例观测，不能据此断言稳定因果。新增结构可能增加 prompt token 与延迟。根据 after 的字段 F1、首轮/最终通过率、修复成功率、延迟和 token 实测报告收益或负收益。", ""])
        for phase_name, data in (("改进前", before), ("改进后", after)):
            attempts = sum(item["http_attempts"] for item in data["conditions"].values())
            inputs = sum(item["input_tokens_observed"] for item in data["conditions"].values())
            outputs = sum(item["output_tokens_observed"] for item in data["conditions"].values())
            complete = sum(item["usage_complete_runs"] for item in data["conditions"].values())
            count = sum(item["completed"] for item in data["conditions"].values())
            lines.append(f"{phase_name} API 总计：{attempts} 次 HTTP 尝试，input/output tokens {inputs}/{outputs}，usage 完整 {complete}/{count} 个案例运行。")
    else:
        lines.append("改进后阶段尚未完成。")
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    failures = ["# API 迭代 2：压力集失败分析", "",
                "仅按事件里的首次结果和终态分类统计。stress 集不属于 holdout，也不并入 holdout 指标。若 adapter_error / OUTPUT_JSON_INVALID 导致没有可解码 payload，字段 FN 反映整份 JSON 无法解析，并不表示模型逐项漏掉了这些字段；响应正文不会被保存。", ""]
    for label, data in phases:
        failures.extend([f"## {label}", ""])
        for condition, item in data["conditions"].items():
            first, final = item["first_failure_categories"], item["final_failure_categories"]
            field_errors = item["parse_field_errors"]
            mismatches = [f"{field}(FP={v['fp']},FN={v['fn']},运行={v['mismatch_runs']})"
                          for field, v in field_errors.items() if v["fp"] or v["fn"]]
            failures.extend([f"### {condition}", "",
                f"完成 {item['completed']}/{item['planned']}；首轮未通过 {item['first_failure_count']}；最终失败 {item['final_failure_count']}；解析字段错值运行 {item['parse_mismatch_runs']}。",
                "首轮失败类别：" + (", ".join(f"{k}={v}" for k, v in sorted(first.items())) or "无"),
                "最终失败类别：" + (", ".join(f"{k}={v}" for k, v in sorted(final.items())) or "无"),
                "解析字段差异：" + (", ".join(mismatches) or "无"),
                "安全 API 错误：" + (", ".join(f"{k}={v}" for k, v in sorted(item["retry_api_errors"].items())) or "无"), ""])
            if item["parse_mismatch_example"]:
                e = item["parse_mismatch_example"]
                failures.extend([f"示例 {e['case_id']} repeat={e['repeat']} {e['task_id']}.{e['field']}：期望 {e['expected']}，输出 {e['observed']}。", ""])
    if after:
        failures.extend(["## 假设与观察", "",
                         "本轮只实施一个迭代改动：after 提示词增加结构化 JSON 对象骨架和完整性自检，动机与结果见 summary.md。改进前观察到的唯一首轮失败是 OUTPUT_JSON_INVALID，B3 修复成功；due_time / hard_deadline 确定性后校验两阶段均启用，不将其误记为本轮新改动。未改善或退化的条件保留在对比表中。", ""])
    (OUT / "failure_analysis.md").write_text("\n".join(failures) + "\n", encoding="utf-8")


def run(phase: str, *, workers: int = 8, retry_limit: int = 2) -> dict[str, int]:
    if phase not in {"before", "after"}:
        raise ValueError("phase must be before or after")
    if not 1 <= workers <= 8 or not 0 <= retry_limit <= 2:
        raise ValueError("workers must be 1..8 and retry_limit must be 0..2")
    if not os.environ.get("OPENMINDS_API_KEY"):
        raise RuntimeError("OPENMINDS_API_KEY is not set")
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
