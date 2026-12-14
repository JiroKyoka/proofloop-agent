"""Print a solved case and its independent final verification."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.casegen import generate_case
from src.final_evaluator import evaluate_manifest
from src.solver import solve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=100001)
    args = parser.parse_args()
    case = generate_case(args.seed)
    result = solve(case)
    final = evaluate_manifest(case, result.assignments, result.objective)
    print(json.dumps({
        "case_id": case["case_id"],
        "solver": asdict(result),
        "final_check": asdict(final),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
