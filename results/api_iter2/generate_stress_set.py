"""Generate the isolated 36-case API iteration 2 stress set.

Run from the repository root with: python3 results/api_iter2/generate_stress_set.py
This writes only stress_cases.jsonl and stress_manifest.json in this directory.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.casegen import STRESS_PROFILE, STRESS_SEED_START, canonical_json_bytes, generate_stress_cases

OUT = Path(__file__).resolve().parent


def main() -> None:
    cases = generate_stress_cases(36, start_seed=STRESS_SEED_START)
    cases_path = OUT / "stress_cases.jsonl"
    data = b"".join(canonical_json_bytes(case) for case in cases)
    cases_path.write_bytes(data)
    feasible = sum(case["oracle_status"] == "OPTIMAL" for case in cases)
    infeasible = sum(case["oracle_status"] == "PROVEN_INFEASIBLE" for case in cases)
    manifest = {
        "dataset": "API iteration 2 deterministic stress set",
        "split": "stress",
        "holdout": False,
        "holdout_metrics_included": False,
        "profile": STRESS_PROFILE,
        "generator": "src.casegen.generate_stress_cases",
        "seed_start": STRESS_SEED_START,
        "count": len(cases),
        "feasible_optimal": feasible,
        "proven_infeasible": infeasible,
        "unknown_budget": sum(case["oracle_status"] == "UNKNOWN_BUDGET" for case in cases),
        "task_count_range": [min(len(case["tasks"]) for case in cases), max(len(case["tasks"]) for case in cases)],
        "resource_count_range": [min(len(case["resources"]) for case in cases), max(len(case["resources"]) for case in cases)],
        "horizon_range": [min(case["horizon"] for case in cases), max(case["horizon"] for case in cases)],
        "precedence_edges": sum(len(task["predecessors"]) for case in cases for task in case["tasks"]),
        "mean_predecessors_per_task": round(
            sum(len(task["predecessors"]) for case in cases for task in case["tasks"])
            / sum(len(case["tasks"]) for case in cases), 4),
        "oracle": {
            "method": "deterministic_branch_and_bound_v1",
            "max_nodes": cases[0]["oracle_proof"]["max_nodes"],
            "time_limit_seconds": cases[0]["oracle_proof"]["time_limit_seconds"],
            "all_labels_confirmed": all(case["oracle_status"] != "UNKNOWN_BUDGET" for case in cases),
            "nodes_per_case": {case["case_id"]: case["oracle_proof"]["nodes"] for case in cases},
        },
        "files": {
            cases_path.name: hashlib.sha256(data).hexdigest(),
        },
        "cases": [{
            "case_id": case["case_id"], "seed": case["seed"],
            "oracle_status": case["oracle_status"],
            "optimal_value": case["optimal_value"],
            "tasks": len(case["tasks"]), "resources": len(case["resources"]),
            "horizon": case["horizon"], "constraints_sha256": case["constraints_sha256"],
        } for case in cases],
    }
    manifest_path = OUT / "stress_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "count": len(cases), "feasible_optimal": feasible,
        "proven_infeasible": infeasible, "cases_sha256": manifest["files"][cases_path.name],
        "output": str(cases_path.relative_to(OUT.parent.parent)),
    }, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
