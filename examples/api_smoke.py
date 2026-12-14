"""One optional connectivity call; emits only safe status and usage metadata."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent_adapter import AdapterRequest, OpenMindsAdapter
from src.casegen import generate_case
from src.constraint_normalizer import NormalizationError, normalize_instance


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "api_smoke_s3.json")
    args = parser.parse_args()
    case = generate_case(900001)
    utterance = case["utterances"][0]
    metrics = []
    response = OpenMindsAdapter(timeout=45, metrics_callback=metrics.append).parse(
        AdapterRequest(utterance["text"], case["case_id"], case["seed"],
                       case["split"], utterance["template_id"])
    )
    schema_valid = False
    if response.error is None:
        try:
            normalize_instance(response.payload)
            schema_valid = True
        except (NormalizationError, TypeError, ValueError):
            pass
    report = {
        "purpose": "connectivity_only_not_model_evaluation",
        "network_attempts": 0 if response.error == "API_KEY_MISSING" else 1,
        "error": response.error,
        "schema_valid": schema_valid,
        "calls": metrics,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
