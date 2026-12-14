"""CSV, Markdown and machine readable reporting for offline evaluations."""

from __future__ import annotations

import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping


def percentile(values: Iterable[float], p: float) -> float | None:
    xs = sorted(float(v) for v in values)
    if not xs:
        return None
    return xs[max(0, min(len(xs) - 1, math.ceil(p * len(xs)) - 1))]


def _rate(num: int, den: int) -> float | None:
    return num / den if den else None


def summarize(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate one output row per condition and split.

    The summary intentionally keeps separate denominators for submitted plans,
    known feasible cases and proven infeasible cases.
    """
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(str(row.get("condition", "")), str(row.get("split", "")))].append(row)
    output: list[dict[str, Any]] = []
    for (condition, split), rs in sorted(groups.items()):
        n = len(rs)
        plans = [r for r in rs if r.get("plan_submitted")]
        opt = [r for r in rs if r.get("oracle_status") == "OPTIMAL"]
        inf = [r for r in rs if r.get("oracle_status") == "PROVEN_INFEASIBLE"]
        gaps = [float(r["objective_gap"]) for r in opt if r.get("objective_gap") is not None]
        lat = [float(r["latency_seconds"]) * 1000 for r in rs if r.get("latency_seconds") is not None]
        tokens = [float(r["total_tokens"]) for r in rs if r.get("total_tokens") is not None]
        successful = [r for r in rs if r.get("final_pass")]
        parse = [r for r in rs if r.get("parse_tp") is not None]
        tp = sum(r["parse_tp"] for r in parse)
        fp = sum(r["parse_fp"] for r in parse)
        fn = sum(r["parse_fn"] for r in parse)
        first_plans = [r for r in rs if r.get("first_plan_submitted")]
        unparseable = [r for r in rs if r.get("parse_unparseable") is not None]
        row = {
            "condition": condition, "split": split, "n": n,
            "parse_f1": _rate(2 * tp, 2 * tp + fp + fn) if parse else None,
            "parse_tp": tp if parse else None, "parse_fp": fp if parse else None, "parse_fn": fn if parse else None,
            "unparseable_rate": _rate(sum(bool(r.get("parse_unparseable")) for r in unparseable), len(unparseable)),
            "first_pass_rate": _rate(sum(bool(r.get("first_pass")) for r in rs), n),
            "first_checker_pass_rate": _rate(sum(bool(r.get("first_plan_valid")) for r in first_plans), len(first_plans)),
            "final_pass_rate": _rate(len(successful), n),
            "plan_submission_rate": _rate(len(plans), n),
            "plan_final_valid_rate": _rate(sum(bool(r.get("final_plan_valid")) for r in plans), len(plans)),
            "repair_success_rate": _rate(sum(bool(r.get("repair_success")) for r in rs), sum(bool(r.get("first_pass") is False) for r in rs)),
            "mean_objective_gap": statistics.fmean(gaps) if gaps else None,
            "median_objective_gap": statistics.median(gaps) if gaps else None,
            "known_infeasible_identification_rate": _rate(sum(bool(r.get("recognized_infeasible")) for r in inf), len(inf)),
            "known_feasibility_identification_rate": _rate(sum(bool(r.get("final_plan_valid")) for r in opt) + sum(bool(r.get("recognized_infeasible")) for r in inf), len(opt) + len(inf)),
            "mean_repair_rounds": statistics.fmean(float(r.get("repair_rounds", 0)) for r in rs),
            "unknown_budget_count": sum(r.get("oracle_status") == "UNKNOWN_BUDGET" for r in rs),
            "p50_latency_ms": percentile(lat, 0.50), "p95_latency_ms": percentile(lat, 0.95),
            "mean_nodes": statistics.fmean([float(r.get("nodes", 0)) for r in rs]) if rs else 0.0,
            "tokens_per_success": (sum(tokens) / len(successful)) if len(tokens) == n and successful else None,
            "mean_tokens": statistics.fmean(tokens) if len(tokens) == n else None,
            "token_missing_count": n - len(tokens),
            "total_nodes": sum(int(r.get("nodes", 0)) for r in rs),
            "api_calls": sum(int(r.get("api_calls", 0)) for r in rs),
        }
        output.append(row)
    return output


def _write_csv(path: Path, rows: list[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader(); writer.writerows(rows)


def write_reports(rows: list[Mapping[str, Any]], out_dir: str | Path, *, metadata: Mapping[str, Any] | None = None, failures: list[Mapping[str, Any]] | None = None, paired: list[Mapping[str, Any]] | None = None) -> dict[str, str]:
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    summaries = summarize(rows)
    _write_csv(out / "events.csv", [dict(r) for r in rows])
    _write_csv(out / "metrics.csv", summaries)
    failures = failures if failures is not None else [r for r in rows if not r.get("final_pass")]
    with (out / "failures.jsonl").open("w", encoding="utf-8") as handle:
        for failure in failures:
            handle.write(json.dumps(dict(failure), ensure_ascii=False, sort_keys=True) + "\n")
    categories: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        categories[(str(row.get("condition", "")), str(row.get("initial_failure_category") or "none"), str(row.get("failure_category") or "none"))].append(row)
    totals = Counter(str(r.get("condition", "")) for r in rows)
    cat_rows = [{"condition": c, "initial_failure_category": first, "final_failure_category": last, "count": len(rs), "fraction_of_condition": len(rs) / totals[c], "checker_caught_count": sum(bool(r.get("checker_caught")) for r in rs), "repair_success_count": sum(bool(r.get("repair_success")) for r in rs)} for (c, first, last), rs in sorted(categories.items())]
    _write_csv(out / "error_categories.csv", cat_rows)
    denominator_rows = []
    for metric in ("plan_submitted", "final_plan_valid", "recognized_infeasible", "objective_gap"):
        for s in summaries:
            rs = [r for r in rows if r.get("condition") == s["condition"] and r.get("split") == s["split"]]
            if metric == "plan_submitted": den = len(rs)
            elif metric == "final_plan_valid": den = sum(bool(r.get("plan_submitted")) for r in rs)
            elif metric == "recognized_infeasible": den = sum(r.get("oracle_status") == "PROVEN_INFEASIBLE" for r in rs)
            else: den = sum(r.get("oracle_status") == "OPTIMAL" and r.get("objective_gap") is not None for r in rs)
            eligible = sum(r.get("oracle_status") == "OPTIMAL" for r in rs) if metric == "objective_gap" else den
            denominator_rows.append({"condition": s["condition"], "split": s["split"], "metric": metric, "denominator": den, "eligible": eligible, "missing": eligible - den, "n_optimal": sum(r.get("oracle_status") == "OPTIMAL" for r in rs), "n_infeasible": sum(r.get("oracle_status") == "PROVEN_INFEASIBLE" for r in rs), "n_unknown": sum(r.get("oracle_status") == "UNKNOWN_BUDGET" for r in rs)})
    _write_csv(out / "denominators.csv", denominator_rows)
    if paired is not None:
        _write_csv(out / "paired_seed_differences.csv", [dict(r) for r in paired])
    lines = ["# Offline S3 comparison", "", "All values below are generated from the event CSV. Latency is milliseconds.", "", "| System | Split | N | Parse F1 | First pass | Final pass | Mean gap | Repair success | p95 ms | Tokens/success |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for s in summaries:
        def fmt(v: Any) -> str:
            return "—" if v is None else (f"{v:.4f}" if isinstance(v, float) else str(v))
        lines.append(f"| {s['condition']} | {s['split']} | {s['n']} | {fmt(s['parse_f1'])} | {fmt(s['first_pass_rate'])} | {fmt(s['final_pass_rate'])} | {fmt(s['mean_objective_gap'])} | {fmt(s['repair_success_rate'])} | {fmt(s['p95_latency_ms'])} | {fmt(s['tokens_per_success'])} |")
    lines += ["", "First/final pass count valid original-constraint schedules or correct proven-infeasible decisions.", "Checker-only submitted-plan rates and every denominator are in metrics.csv and denominators.csv.", "Objective gap uses valid submitted plans with OPTIMAL source oracles; missing plans remain explicit.", "UNKNOWN_BUDGET is excluded from optimality and known-infeasibility denominators.", "B1/B2/B3 are mock-driven mechanism checks, not real-model language-understanding results.", "B0 uses canonical input; its parsing numbers are a canonical-input upper bound. Mock token values are unavailable, never imputed as real API usage."]
    (out / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = dict(metadata or {})
    manifest["row_count"] = len(rows); manifest["summary_count"] = len(summaries)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return {"events": str(out / "events.csv"), "metrics": str(out / "metrics.csv"), "comparison": str(out / "comparison.md"), "failures": str(out / "failures.jsonl")}

