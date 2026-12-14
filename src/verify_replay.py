"""Compare complete offline archives, excluding only measured runtime costs.

This reads saved artifacts; it never solves a case or invokes an adapter. A
replay checks reproducibility of a previously exposed dataset, not new holdout
performance. Use src.audit_results separately to recheck source constraints.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from itertools import zip_longest
from pathlib import Path
from typing import Any, Iterable


# Deliberately exact names: time_limit_seconds and all constraint fields remain
# compared. Excluding every key containing 'time' would hide semantic changes.
VOLATILE_FIELDS = frozenset({
    "adapter_seconds", "elapsed_seconds", "latency_seconds",
    "p50_latency_ms", "p95_latency_ms", "peak_rss_kib", "input_verification_seconds",
})
ARTIFACTS = (
    "events.jsonl.gz", "candidate_events.jsonl.gz", "events.csv",
    "metrics.csv", "parsing_fields.csv", "denominators.csv",
    "paired_seed_differences.csv", "error_categories.csv",
    "failures.jsonl", "selected_examples.json", "skills.json",
    "skill_validation.json", "manifest.json",
)


def strip_volatile(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: strip_volatile(item) for key, item in value.items()
                if key not in VOLATILE_FIELDS}
    if isinstance(value, list):
        return [strip_volatile(item) for item in value]
    return value


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8") + b"\n"


def _changed_paths(left: Any, right: Any, path: str = "$") -> Iterable[str]:
    if type(left) is not type(right):
        yield path
    elif isinstance(left, dict):
        for key in sorted(left.keys() | right.keys()):
            child = f"{path}.{key}"
            if key not in left or key not in right:
                yield child
            else:
                yield from _changed_paths(left[key], right[key], child)
    elif isinstance(left, list):
        if len(left) != len(right):
            yield path + ".length"
        for index, (a, b) in enumerate(zip(left, right)):
            yield from _changed_paths(a, b, f"{path}[{index}]")
    elif left != right:
        yield path


def compare_streams(reference: Iterable[Any], replay: Iterable[Any]) -> dict[str, Any]:
    """Compare every ordered record; retain paths, never duplicate payloads."""
    missing = object()
    left_hash, right_hash = hashlib.sha256(), hashlib.sha256()
    left_count = right_count = different_records = different_fields = 0
    samples = []
    for index, (left, right) in enumerate(zip_longest(reference, replay, fillvalue=missing)):
        if left is not missing:
            left = strip_volatile(left)
            left_hash.update(_canonical(left)); left_count += 1
        if right is not missing:
            right = strip_volatile(right)
            right_hash.update(_canonical(right)); right_count += 1
        if left is missing or right is missing:
            paths = ["$.record_missing"]
        elif _canonical(left) != _canonical(right):
            paths = list(_changed_paths(left, right))
        else:
            continue
        different_records += 1
        different_fields += len(paths)
        if len(samples) < 20:
            samples.append({"record_index": index, "changed_paths": paths[:20]})
    return {
        "reference_records": left_count, "replay_records": right_count,
        "different_records": different_records, "different_fields": different_fields,
        "reference_stable_sha256": left_hash.hexdigest(),
        "replay_stable_sha256": right_hash.hexdigest(),
        "difference_samples": samples,
    }


def _records(path: Path) -> Iterable[Any]:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                yield json.loads(line)
    elif path.suffix == ".jsonl":
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                yield json.loads(line)
    elif path.suffix == ".csv":
        with path.open(newline="", encoding="utf-8") as handle:
            yield from csv.DictReader(handle)
    else:
        document = json.loads(path.read_text(encoding="utf-8"))
        if path.name == "skills.json":
            # The whole-file digest includes validation latency. Its integrity
            # is checked by SkillStore.load in audit_results. Keep the frozen
            # snapshot digest and every source/evidence digest in comparison.
            document.pop("sha256", None)
        yield document


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(reference: str | Path, replay: str | Path, input_path: str | Path) -> dict[str, Any]:
    reference, replay, source = Path(reference), Path(replay), Path(input_path)
    input_sha256 = _file_hash(source)
    manifests = [json.loads((p / "manifest.json").read_text(encoding="utf-8"))
                 for p in (reference, replay)]
    if any(m["input_sha256"] != input_sha256 for m in manifests):
        raise ValueError("input digest does not match both run manifests")
    if reference.resolve() == replay.resolve():
        raise ValueError("reference and replay must be distinct result directories")
    comparisons = {name: compare_streams(_records(reference / name), _records(replay / name))
                   for name in ARTIFACTS}
    passed = all(item["different_records"] == 0 for item in comparisons.values())
    code_root = Path(__file__).resolve().parent
    holdout = {}
    for label, root in (("reference", reference), ("replay", replay)):
        holdout[label] = [row for row in _records(root / "metrics.csv") if row["split"] == "holdout"]
    return {
        "status": "passed" if passed else "failed",
        "stable_fields_match": passed,
        "purpose": "same-input offline replay; not a new blind holdout; no skill tuning",
        "input_path": str(source), "input_sha256": input_sha256,
        "reference": str(reference), "replay": str(replay),
        "solver_calls_by_verifier": 0, "api_calls_by_verifier": 0,
        "excluded_fields": sorted(VOLATILE_FIELDS),
        "excluded_derived_digest_paths": {
            "skills.json:$.sha256": "whole-file digest includes validation latency; verified by separate audit",
        },
        "excluded_artifacts": {
            "audit.json": "per-run audit includes elapsed time and raw artifact hashes",
            "comparison.md": "rendered metrics include measured p95; source metrics.csv compared",
        },
        "comparisons": comparisons,
        "raw_artifact_sha256": {
            label: {name: _file_hash(root / name) for name in ARTIFACTS}
            for label, root in (("reference", reference), ("replay", replay))
        },
        "current_source_sha256": {p.name: _file_hash(p) for p in sorted(code_root.glob("*.py"))},
        "code_provenance_note": "current source hashes recorded at verification; S3 manifest did not record source hashes",
        "costs": {label: {key: m[key] for key in ("elapsed_seconds", "peak_rss_kib", "real_api_calls")}
                  for label, m in zip(("reference", "replay"), manifests)},
        "holdout_metrics": holdout,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=Path("results/offline_s3_final"))
    parser.add_argument("--replay", type=Path, default=Path("results/offline_s4_replay"))
    parser.add_argument("--input", type=Path, default=Path("examples/cases_s3_final_1200.jsonl"))
    parser.add_argument("--out", type=Path, default=Path("results/s4_replay_verification.json"))
    args = parser.parse_args()
    result = verify(args.reference, args.replay, args.input)
    args.out.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": result["status"], "artifacts_compared": len(result["comparisons"]),
        "different_records": sum(v["different_records"] for v in result["comparisons"].values()),
        "out": str(args.out), "costs": result["costs"],
    }, sort_keys=True))
    if not result["stable_fields_match"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
