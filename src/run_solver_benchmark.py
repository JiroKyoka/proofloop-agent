"""Measure solver and independent checker latency on a fixed case file."""

from __future__ import annotations

import argparse
import csv
import json
import math
import platform
from pathlib import Path
from statistics import fmean
from time import perf_counter
from typing import Any

from src.checker import check_schedule
from src.solver import DEFAULT_MAX_NODES, DEFAULT_TIME_LIMIT_SECONDS, solve

ROOT = Path(__file__).resolve().parents[1]


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


def run(count: int = 1000, input_path: Path | None = None) -> dict[str, Any]:
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer")
    source = input_path or ROOT / "examples" / "cases_1200.jsonl"
    cases = []
    with source.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                cases.append(json.loads(line))
                if len(cases) == count:
                    break
    if len(cases) != count:
        raise ValueError(f"requested {count} cases but found {len(cases)} in {source}")

    rows = []
    for case in cases:
        instance = case.get("original_constraints", case)
        start = perf_counter()
        # The solver input carries oracle metadata for the current contract;
        # the implementation deliberately ignores those labels and reads only
        # normalized constraints. The checker receives the isolated snapshot.
        result = solve(case)
        after_solver = perf_counter()
        checked = check_schedule(instance, result.assignments, claimed_objective=result.objective)
        after_checker = perf_counter()
        rows.append({
            "case_id": case.get("case_id", ""),
            "oracle_status": result.status,
            "oracle_label_match": (
                result.status == case.get("oracle_status")
                and (result.status != "OPTIMAL" or result.objective == case.get("optimal_value"))
            ),
            "nodes": result.nodes,
            "solver_ms": (after_solver - start) * 1000,
            "checker_ms": (after_checker - after_solver) * 1000,
            "total_ms": (after_checker - start) * 1000,
            "has_incumbent": result.objective is not None,
            "checker_valid": checked.valid,
            "checker_violation_count": len(checked.violations),
        })

    results_dir = ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    csv_path = results_dir / f"solver_benchmark_{count}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    def distribution(field: str) -> dict[str, float]:
        values = [float(row[field]) for row in rows]
        return {
            "mean_ms": fmean(values),
            "p50_ms": percentile(values, 0.50),
            "p95_ms": percentile(values, 0.95),
            "max_ms": max(values),
        }

    status_counts = {status: sum(row["oracle_status"] == status for row in rows)
                     for status in ("OPTIMAL", "PROVEN_INFEASIBLE", "UNKNOWN_BUDGET")}
    incumbent_rows = [row for row in rows if row["has_incumbent"]]
    summary = {
        "python_version": platform.python_version(),
        "execution": "single_process_sequential",
        "max_nodes": DEFAULT_MAX_NODES,
        "time_limit_seconds": DEFAULT_TIME_LIMIT_SECONDS,
        "cases": count,
        "input": str(source.relative_to(ROOT) if source.is_relative_to(ROOT) else source),
        "status_counts": status_counts,
        "checker_valid_count": sum(row["checker_valid"] for row in rows),
        "incumbent_count": len(incumbent_rows),
        "checker_valid_incumbent_count": sum(row["checker_valid"] for row in incumbent_rows),
        "casegen_oracle_label_match_count": sum(row["oracle_label_match"] for row in rows),
        "latency": {key: distribution(key) for key in ("solver_ms", "checker_ms", "total_ms")},
        "csv": str(csv_path.relative_to(ROOT)),
    }
    summary_path = results_dir / f"solver_benchmark_{count}_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    summary["summary"] = str(summary_path.relative_to(ROOT))
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")
    run(args.count, args.input)


if __name__ == "__main__":
    main()
