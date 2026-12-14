"""Offline audit of the isolated API iteration 2 experiment.

Run from the repository root with:
    python3 results/api_iter2/audit_iter2.py

This script never invokes an adapter or reads credentials. It only writes
audit.json beside itself. A running/missing after phase is reported as partial,
never as a passed full comparison. Events are audited from one byte snapshot.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import re
import statistics
import sys
from typing import Any

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.casegen import canonical_json_bytes, generate_stress_cases
from src.evaluator import parsing_metrics
from src.final_evaluator import constraints_sha256, evaluate_manifest
from src.oracle_integrity import dataset_trust, verify_case_oracle

CONDITIONS = {
    "B1": {"max_repairs": 0, "skill_count": 0},
    "B2": {"max_repairs": 2, "skill_count": 0},
    "B3": {"max_repairs": 2, "skill_count": 0},
}
VERSIONS = {"before": "scheduling-constraints-v2", "after": "scheduling-constraints-v3"}
PINNED_DATASETS = {
    "examples/cases_1200.jsonl": "b92be7517b7a7a6d3748d14f6d30a5fa9e672c32a752f2f9daf7bac36fc89f3c",
    "examples/cases_s3_final_1200.jsonl": "2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b",
}
METRICS = ("parse_f1", "first_pass", "final_pass", "objective_gap", "repair_success",
           "latency_seconds", "api_calls", "input_tokens", "output_tokens", "tokens_per_success")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def equal(left: Any, right: Any) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return set(left) == set(right) and all(equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    if type(left) is float or type(right) is float:
        return (type(left) in (int, float) and type(right) in (int, float)
                and math.isfinite(left) and math.isfinite(right)
                and math.isclose(left, right, rel_tol=1e-12, abs_tol=1e-12))
    return type(left) is type(right) and left == right


class Audit:
    def __init__(self) -> None:
        self.checks = 0
        self.failures: list[dict[str, Any]] = []
        self.pending: list[str] = []

    def check(self, ok: bool, code: str, context: str = "") -> None:
        self.checks += 1
        if not ok:
            self.failures.append({"code": code, "context": context})

    def same(self, left: Any, right: Any, code: str, context: str = "") -> None:
        self.check(equal(left, right), code, context)


def repeat_metric(events: list[dict[str, Any]], metric: str) -> tuple[float | None, int]:
    if metric == "parse_f1":
        tp = sum(e["parse_tp"] for e in events)
        fp = sum(e["parse_fp"] for e in events)
        fn = sum(e["parse_fn"] for e in events)
        denominator = 2 * tp + fp + fn
        return (2 * tp / denominator if denominator else None), len(events)
    if metric == "repair_success":
        eligible = [e for e in events if not e["first_pass"] and e["repair_rounds"] > 0]
        return (statistics.fmean(e["repair_success"] for e in eligible) if eligible else None), len(eligible)
    if metric in {"input_tokens", "output_tokens"}:
        eligible = [e[metric] for e in events if e["usage_complete"] and type(e.get(metric)) is int]
    elif metric == "tokens_per_success":
        eligible = [e["input_tokens"] + e["output_tokens"] for e in events
                    if e["final_pass"] and e["usage_complete"]
                    and type(e.get("input_tokens")) is int and type(e.get("output_tokens")) is int]
    elif metric == "objective_gap":
        eligible = [e[metric] for e in events if e.get(metric) is not None]
    else:
        eligible = [float(e[metric]) for e in events if isinstance(e.get(metric), (bool, int, float))]
    return (statistics.fmean(eligible) if eligible else None), len(eligible)


def aggregate(events: list[dict[str, Any]], cases: dict[str, Any]) -> dict[str, Any]:
    initial = [e for e in events if not e["first_pass"]]
    failed = [e for e in events if not e["final_pass"]]
    field_errors: dict[str, dict[str, int]] = {}
    mismatch_runs = 0
    for event in events:
        trace = event["trace"]
        parsed = parsing_metrics(cases[event["case_id"]]["original_constraints"], trace[0]["payload"] if trace else None)
        mismatch = False
        for field, counts in parsed["fields"].items():
            current = field_errors.setdefault(field, {"fp": 0, "fn": 0, "mismatch_runs": 0})
            current["fp"] += counts["fp"]
            current["fn"] += counts["fn"]
            bad = bool(counts["fp"] or counts["fn"])
            current["mismatch_runs"] += int(bad)
            mismatch |= bad
        mismatch_runs += int(mismatch)
    repeat_level = {}
    for metric in METRICS:
        observed = [repeat_metric([e for e in events if e["repeat"] == repeat], metric) for repeat in range(10)]
        values = [float(value) for value, _ in observed if value is not None]
        denominators = [n for value, n in observed if value is not None]
        repeat_level[metric] = {
            "mean": statistics.fmean(values) if values else None,
            "std": statistics.stdev(values) if len(values) > 1 else None,
            "mean_denominator_per_repeat": statistics.fmean(denominators) if denominators else 0,
        }
    return {
        "completed": len(events), "planned": 360,
        "first_pass_count": sum(bool(e["first_pass"]) for e in events),
        "final_pass_count": sum(bool(e["final_pass"]) for e in events),
        "first_failure_count": len(initial), "final_failure_count": len(failed),
        "parse_mismatch_runs": mismatch_runs,
        "first_failure_categories": dict(Counter(e.get("first_failure_category") or "unknown" for e in initial)),
        "final_failure_categories": dict(Counter(e.get("final_failure_category") or "unknown" for e in failed)),
        "parse_field_errors": field_errors, "metrics_repeat_level": repeat_level,
        "http_attempts": sum(e["http_attempts"] for e in events),
        "usage_complete_runs": sum(bool(e["usage_complete"]) for e in events),
        "input_tokens_observed": sum(e["input_tokens"] for e in events if type(e.get("input_tokens")) is int),
        "output_tokens_observed": sum(e["output_tokens"] for e in events if type(e.get("output_tokens")) is int),
        "retry_api_errors": dict(Counter(error for e in events for error in e.get("api_errors", []))),
    }


def audit_event(audit: Audit, event: dict[str, Any], case: dict[str, Any], phase: str) -> int:
    context = f"{phase}/{event['case_id']}/{event['condition']}/{event['repeat']}"
    config = CONDITIONS[event["condition"]]
    audit.same(event.get("phase"), f"api_iter2_{phase}", "EVENT_PHASE", context)
    audit.same(event.get("prompt_version"), VERSIONS[phase], "PROMPT_VERSION", context)
    audit.same(event.get("template_id"), "api_iter2_stress_v1", "TEMPLATE", context)
    audit.same(event.get("seed"), case["seed"], "CASE_SEED", context)
    audit.same(event.get("feasibility"), case["feasibility"], "CASE_LABEL", context)
    for field, value in config.items():
        audit.same(event.get(field), value, "CONDITION_PARAMETER", context + "/" + field)
    trace = event.get("trace", [])
    audit.check(isinstance(trace, list) and bool(trace), "TRACE_PRESENT", context)
    if not trace:
        return 0
    first, final = trace[0], trace[-1]
    for field, expected in (
        ("first_pass", first.get("success")), ("final_pass", final.get("success")),
        ("first_plan_valid", first.get("plan_valid")), ("final_plan_valid", final.get("plan_valid")),
        ("repair_rounds", len(trace) - 1),
        ("repair_success", not first.get("success") and bool(final.get("success")) and len(trace) > 1),
        ("objective", final.get("objective")), ("oracle_optimal_value", case.get("optimal_value")),
    ):
        audit.same(event.get(field), expected, "TRACE_EVENT_VALUE", context + "/" + field)
    audit.check(len(trace) <= config["max_repairs"] + 1, "REPAIR_LIMIT", context)
    audit.same([row.get("round_index") for row in trace], list(range(len(trace))), "ROUND_INDICES", context)
    for prefix, row in (("first", first), ("final", final)):
        audit.same(event.get(prefix + "_failure_category"), row.get("failure_category"), "TRACE_CATEGORY", context)
        audit.same(event.get(prefix + "_error_codes"),
                   sorted({str(v.get("code")) for v in row.get("violations", [])}), "TRACE_ERROR_CODES", context)
    parsed = parsing_metrics(case["original_constraints"], first.get("payload"))
    for field in ("parse_tp", "parse_fp", "parse_fn", "parse_f1"):
        audit.same(event.get(field), parsed[field], "PARSE_RECOMPUTATION", context + "/" + field)
    objective, optimum = event.get("objective"), case.get("optimal_value")
    gap = ((objective - optimum) / optimum
           if case["oracle_status"] == "OPTIMAL" and event.get("final_plan_valid")
           and type(objective) in (int, float) and type(optimum) in (int, float) and optimum > 0 else None)
    audit.same(event.get("objective_gap"), gap, "GAP_RECOMPUTATION", context)
    attempts = event.get("http_attempts")
    audit.check(type(attempts) is int and attempts >= len(trace), "HTTP_ATTEMPTS", context)
    audit.same(event.get("api_calls"), attempts, "API_CALLS", context)
    audit.same(attempts - len(trace), len(event.get("retry_errors", [])), "RETRY_ACCOUNTING", context)
    token_rows = [row for row in trace if type(row.get("input_tokens")) is int and type(row.get("output_tokens")) is int]
    for field in ("input_tokens", "output_tokens"):
        audit.same(event.get(field), sum(row[field] for row in token_rows) if token_rows else None,
                   "TOKEN_ACCOUNTING", context + "/" + field)
    audit.same(event.get("usage_complete"), len(token_rows) == len(trace) and attempts == len(trace),
               "USAGE_COMPLETENESS", context)
    collisions = 0
    for index, row in enumerate(trace):
        codes = {v.get("code") for v in row.get("violations", [])}
        collisions += int("DEADLINE_FIELD_COLLISION" in codes)
        audit.check(not row.get("injections"), "NO_MOCK_INJECTIONS", context)
        if row.get("solver_status") == "PROVEN_INFEASIBLE":
            audit.same(row.get("success"), case["oracle_status"] == "PROVEN_INFEASIBLE", "INFEASIBILITY_SCORE", context)
        if row.get("submitted_plan"):
            checked = evaluate_manifest(case, row.get("assignments", []), row.get("claimed_objective"))
            audit.same(row.get("plan_valid"), checked.valid, "SOURCE_PLAN_RECHECK", context + f"/{index}")
            audit.same(row.get("objective"), checked.objective, "SOURCE_OBJECTIVE_RECHECK", context + f"/{index}")
    return collisions


def audit_phase(audit: Audit, phase: str, cases: dict[str, Any]) -> tuple[dict[str, Any], set[tuple[str, str, int]]]:
    path = OUT / f"events_{phase}.jsonl"
    data = path.read_bytes() if path.exists() else b""
    events = []
    lines = data.splitlines()
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            if index == len(lines) - 1 and not data.endswith(b"\n") and phase == "after":
                audit.pending.append("after has an incomplete final line in the captured snapshot")
                continue
            audit.check(False, "EVENT_JSON_INVALID", f"{phase}/line-{index + 1}")
            continue
        events.append(event)
    expected = {(case_id, condition, repeat) for case_id in cases for condition in CONDITIONS for repeat in range(10)}
    keys = [(e.get("case_id"), e.get("condition"), e.get("repeat")) for e in events]
    actual = set(keys)
    audit.check(len(keys) == len(actual), "DUPLICATE_EVENTS", phase)
    audit.check(actual <= expected, "UNEXPECTED_EVENT_KEYS", phase)
    audit.check(all(e.get("event_status") == "completed" for e in events), "COMPLETED_STATUS", phase)
    complete = actual == expected and len(events) == len(expected)
    if not complete:
        if phase == "before":
            audit.check(False, "BEFORE_INCOMPLETE", phase)
        audit.pending.append(f"{phase}: {len(actual & expected)}/1080 completed keys")
    collisions = 0
    safe_errors: Counter[str] = Counter()
    for event, key in zip(events, keys):
        if key not in expected:
            continue
        collisions += audit_event(audit, event, cases[event["case_id"]], phase)
        for label in event.get("api_errors", []):
            is_safe = isinstance(label, str) and bool(re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", label))
            audit.check(is_safe, "UNSAFE_ERROR_LABEL", phase)
            safe_errors[label if is_safe else "UNSAFE_LABEL_REDACTED"] += 1
    recomputed = {condition: aggregate([e for e in events if e.get("condition") == condition], cases)
                  for condition in CONDITIONS}
    denominator = {condition: {str(repeat): sum(e.get("condition") == condition and e.get("repeat") == repeat for e in events)
                              for repeat in range(10)} for condition in CONDITIONS}
    if complete:
        audit.check(all(value == 36 for rows in denominator.values() for value in rows.values()), "CELL_DENOMINATORS", phase)
    metrics_path = OUT / f"metrics_{phase}.json"
    metric_status = "pending"
    if metrics_path.exists():
        metrics = json.loads(metrics_path.read_bytes())
        if metrics.get("events") == len(events):
            metric_status = "checked"
            audit.same(metrics.get("phase"), phase, "METRICS_PHASE", phase)
            audit.same(metrics.get("prompt_versions"), sorted({e.get("prompt_version") for e in events}), "METRICS_PROMPTS", phase)
            for condition, fields in recomputed.items():
                for field, value in fields.items():
                    audit.same(metrics.get("conditions", {}).get(condition, {}).get(field), value,
                               "METRICS_RECOMPUTATION", f"{phase}/{condition}/{field}")
        elif complete:
            audit.check(False, "METRICS_STALE", phase)
        else:
            audit.pending.append(f"metrics_{phase}.json does not yet cover this event snapshot")
    elif complete:
        audit.check(False, "METRICS_MISSING", phase)
    else:
        audit.pending.append(f"metrics_{phase}.json has not been produced")
    return {
        "complete": complete, "captured_events": len(events), "unique_keys": len(actual),
        "planned_events": len(expected), "missing_keys": len(expected - actual),
        "events_sha256": digest(data), "event_bytes": len(data),
        "expected_prompt_version": VERSIONS[phase], "condition_repeat_denominators": denominator,
        "metrics_file_status": metric_status, "safe_api_error_categories": dict(safe_errors),
        "existing_deadline_validation_trigger_rounds": collisions,
        "http_attempts": sum(v["http_attempts"] for v in recomputed.values()),
        "input_tokens_observed": sum(v["input_tokens_observed"] for v in recomputed.values()),
        "output_tokens_observed": sum(v["output_tokens_observed"] for v in recomputed.values()),
        "usage_complete_runs": sum(v["usage_complete_runs"] for v in recomputed.values()),
        "recomputed_conditions": recomputed,
    }, actual


def run() -> dict[str, Any]:
    audit = Audit()
    datasets = {}
    for name, expected in PINNED_DATASETS.items():
        actual = digest((ROOT / name).read_bytes())
        audit.same(actual, expected, "ORIGINAL_DATASET_SHA256", name)
        audit.check(dataset_trust(actual), "ORIGINAL_DATASET_CERTIFICATION", name)
        datasets[name] = {"sha256": actual, "certified": dataset_trust(actual)}
    data = (OUT / "stress_cases.jsonl").read_bytes()
    cases_list = [json.loads(line) for line in data.splitlines() if line.strip()]
    manifest = json.loads((OUT / "stress_manifest.json").read_bytes())
    regenerated = generate_stress_cases(36, start_seed=700000)
    audit.same(data, b"".join(canonical_json_bytes(case) for case in regenerated), "STRESS_GENERATOR_BYTES")
    audit.same(digest(data), manifest.get("files", {}).get("stress_cases.jsonl"), "STRESS_MANIFEST_SHA256")
    audit.same((manifest.get("split"), manifest.get("holdout"), manifest.get("holdout_metrics_included")),
               ("stress", False, False), "STRESS_NOT_HOLDOUT")
    cases = {case["case_id"]: case for case in cases_list}
    audit.check(len(cases_list) == len(cases) == 36, "STRESS_UNIQUE_CASES")
    audit.same(Counter(c["oracle_status"] for c in cases_list),
               Counter({"OPTIMAL": 27, "PROVEN_INFEASIBLE": 9}), "STRESS_ORACLE_STRATA")
    oracle_calls = 0
    for case in cases_list:
        audit.same(case.get("constraints_sha256"), constraints_sha256(case["original_constraints"]),
                   "STRESS_CONSTRAINT_HASH", case["case_id"])
        audit.check(case.get("split") == "stress" and 9 <= len(case["tasks"]) <= 12
                    and 3 <= len(case["resources"]) <= 4 and case["horizon"] > 12, "STRESS_SCALE", case["case_id"])
        oracle_calls += verify_case_oracle(case)
    phases, keys = {}, {}
    for phase in VERSIONS:
        phases[phase], keys[phase] = audit_phase(audit, phase, cases)
    paired = keys["before"] == keys["after"] and all(p["complete"] for p in phases.values())
    if all(p["complete"] for p in phases.values()):
        audit.check(paired, "BEFORE_AFTER_KEY_PAIRING")
    complete = paired and all(p["metrics_file_status"] == "checked" for p in phases.values())
    status = "failed" if audit.failures else "passed" if complete and not audit.pending else "partial"
    return {
        "status": status, "passed": status == "passed", "full_comparison_complete": complete,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "api_calls_by_auditor": 0, "credential_access": False, "original_datasets": datasets,
        "stress": {"cases": len(cases_list), "sha256": digest(data),
                    "generator_byte_match": data == b"".join(canonical_json_bytes(c) for c in regenerated),
                    "oracle_reverification_solver_calls": oracle_calls,
                    "oracle_status_counts": dict(Counter(c["oracle_status"] for c in cases_list)),
                    "split": "stress", "holdout": False},
        "phases": phases, "paired_complete_keys": paired,
        "checks": audit.checks, "failure_count": len(audit.failures),
        "failures": audit.failures, "pending": audit.pending,
    }


def main() -> None:
    try:
        report = run()
    except Exception as exc:
        # Error messages may contain untrusted file content; retain only type.
        report = {"status": "failed", "passed": False, "api_calls_by_auditor": 0,
                  "credential_access": False, "auditor_error_type": type(exc).__name__}
    (OUT / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "passed": report["passed"],
                      "checks": report.get("checks", 0), "failure_count": report.get("failure_count"),
                      "api_calls_by_auditor": 0, "output": "results/api_iter2/audit.json"}))
    if report["status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
