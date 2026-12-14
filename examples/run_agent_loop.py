"""Run one offline smoke case through the bounded Agent loop."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent_adapter import MockAdapter
from src.casegen import generate_case
from src.repair_controller import run


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=900000)
    parser.add_argument("--error-rate", type=float, default=1.0)
    parser.add_argument("--run-seed", type=int, default=0)
    args = parser.parse_args()
    case = generate_case(args.seed)
    record = run(case, case["utterances"][0],
                 MockAdapter(args.error_rate, seed=args.run_seed))
    print(json.dumps({
        "mode": "offline_mock_not_model_performance",
        "case_id": record["case_id"], "split": record["split"],
        "oracle_status": record["oracle_status"],
        "first_pass": record["first_pass"], "final_pass": record["final_pass"],
        "repair_rounds": record["repair_rounds"],
        "violation_ids": record["violation_ids"],
        "objective": record["objective"], "nodes": record["nodes"],
        "assignments": record["assignments"],
        "trace": [{key: entry[key] for key in
                   ("round_index", "solver_status", "success", "injections", "violations")}
                  for entry in record["trace"]],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
