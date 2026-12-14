"""Run the fixed 30-case B0 smoke baseline and write CSV/JSONL evidence."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from src.casegen import canonical_json_bytes, smoke_cases
from src.greedy_baseline import earliest_deadline_first

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"


def run() -> tuple[int, int]:
    RESULTS.mkdir(parents=True, exist_ok=True)
    cases = smoke_cases()
    with (RESULTS / "smoke_cases.jsonl").open("wb") as case_file:
        for case in cases:
            case_file.write(canonical_json_bytes(case))
    failures: list[dict[str, object]] = []
    rows: list[dict[str, object]] = []
    for case in cases:
        result = earliest_deadline_first(case)
        rows.append({
            "case_id": case["case_id"], "seed": case["seed"],
            "split": case["split"], "known_feasibility": case["feasibility"],
            "baseline_status": result.status, "objective": result.objective if result.objective is not None else "",
            "optimal_value": "" if case["optimal_value"] is None else case["optimal_value"],
            "failure_reason": result.failure_reason or "",
        })
        if result.status != "SCHEDULED":
            failures.append({
                "case_id": case["case_id"], "seed": case["seed"],
                "split": case["split"], "known_feasibility": case["feasibility"],
                "failure_category": result.failure_reason.split(":", 1)[0] if result.failure_reason else "UNKNOWN",
                "failure_reason": result.failure_reason,
            })
    with (RESULTS / "smoke_baseline.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with (RESULTS / "smoke_failures.jsonl").open("w", encoding="utf-8") as handle:
        for failure in failures:
            handle.write(json.dumps(failure, ensure_ascii=False, sort_keys=True) + "\n")
    summary = {
        "cases": len(cases),
        "scheduled": sum(row["baseline_status"] == "SCHEDULED" for row in rows),
        "failed": len(failures),
        "csv": str(RESULTS / "smoke_baseline.csv"),
        "failures": str(RESULTS / "smoke_failures.jsonl"),
    }
    print(json.dumps(summary, sort_keys=True))
    return len(cases), len(failures)


if __name__ == "__main__":
    run()
