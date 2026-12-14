"""Independently check F2 paired validation evidence and replay stability.

Reads only the two saved result directories and the separately produced raw
replay report. No solver, adapter, credentials, or external service is used.
The raw comparator remains unchanged; expected schema additions are checked
explicitly here before comparing the existing metadata fields.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import gzip
import hashlib
import json
import math
from pathlib import Path
from statistics import fmean
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.verify_replay import ARTIFACTS, compare_streams

NEW_DECISION_FIELDS = {"objective_gap_method", "paired_gap_counts", "paired_gap_runs"}
METADATA_ARTIFACTS = {"skills.json", "skill_validation.json", "manifest.json"}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def same(left, right):
    if isinstance(left, (int, float)) and not isinstance(left, bool) and isinstance(right, (int, float)) and not isinstance(right, bool):
        return math.isclose(left, right, rel_tol=1e-12, abs_tol=1e-12)
    return left == right


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def content_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def sample_key(sample):
    return sample["case_id"], sample["seed"], sample["template_id"]


def archive_groups(result_dir):
    groups, counts = defaultdict(list), Counter()
    for name in ("events.jsonl.gz", "candidate_events.jsonl.gz"):
        with gzip.open(result_dir / name, "rt", encoding="utf-8") as handle:
            for line in handle:
                event = json.loads(line)
                counts[name] += 1
                row = event["row"]
                if row["split"] != "validation":
                    require(name == "events.jsonl.gz", "candidate evidence outside validation")
                    continue
                condition = row["condition"]
                if condition == "B3_validation_candidate":
                    require(name == "candidate_events.jsonl.gz" and len(event["skills"]) == 1,
                            "candidate event does not identify exactly one skill")
                    label = event["skills"][0]["skill_id"]
                elif condition in {"B2_mock_loop", "B3_mock_skills"}:
                    require(name == "events.jsonl.gz", "unexpected combined candidate archive for this fixed run")
                    label = condition
                else:
                    continue
                require(event["run_seed"] == row["repeat"], "unexpected fixed run seed")
                for field in ("final_pass", "final_plan_valid", "objective"):
                    require(event[field] == row[field], f"archive event/row mismatch in {field}")
                gap = row["objective_gap"]
                if gap is not None:
                    require(row["oracle_status"] == "OPTIMAL" and row["final_plan_valid"]
                            and math.isfinite(gap) and gap >= 0, "invalid archived gap outcome")
                groups[label, row["repeat"]].append(row)
    return groups, counts


def verify_run(run, rows, context, stats):
    require(run["split"] == "validation", f"{context}: non-validation run")
    require(run["n"] == len(rows), f"{context}: n differs from archive")
    require(all(row["repeat"] == run["run_seed"] and row["condition"] == run["condition"] for row in rows),
            f"{context}: run identity differs from archive")
    samples = run["objective_gap_samples"]
    require(len(samples) == len(rows), f"{context}: missing sample outcomes")
    expected = {(row["case_id"], row["seed"], row["template_id"]): row["objective_gap"] for row in rows}
    require(len(expected) == len(rows), f"{context}: duplicate archive identity")
    actual = {}
    for sample in samples:
        require(set(sample) == {"case_id", "seed", "template_id", "objective_gap"},
                f"{context}: unexpected sample fields")
        identity = sample_key(sample)
        require(identity not in actual and identity in expected, f"{context}: duplicate or unknown sample identity")
        require(same(sample["objective_gap"], expected[identity]), f"{context}: sample gap differs from archive")
        actual[identity] = sample["objective_gap"]
    require(actual.keys() == expected.keys(), f"{context}: sample universe differs")
    gaps = [gap for gap in expected.values() if gap is not None]
    for field, value in {"gap_count": len(gaps),
                         "mean_objective_gap": fmean(gaps) if gaps else None,
                         "final_pass_rate": sum(row["final_pass"] for row in rows) / len(rows)}.items():
        require(same(run[field], value), f"{context}: {field} differs from independent computation")
    stats["run_reports_checked"] += 1
    stats["sample_rows_checked"] += len(samples)
    return expected


def verify_decision(decision, baseline_runs, candidate_runs, groups, candidate_label, context, stats):
    require(decision["baseline_runs"] == baseline_runs and decision["candidate_runs"] == candidate_runs,
            f"{context}: nested run reports differ")
    require(len(baseline_runs) == len(candidate_runs) == 3, f"{context}: requires three repeats")
    paired, baseline_rates, candidate_rates, universe = [], [], [], None
    for base, candidate in zip(baseline_runs, candidate_runs):
        repeat = base["run_seed"]
        require(candidate["run_seed"] == repeat, f"{context}: run seeds unpaired")
        require(base["manifest_sha256"] == candidate["manifest_sha256"], f"{context}: manifests unpaired")
        left = verify_run(base, groups["B2_mock_loop", repeat], context + " baseline", stats)
        right = verify_run(candidate, groups[candidate_label, repeat], context + " candidate", stats)
        require(left.keys() == right.keys(), f"{context}: full sample identities differ")
        require(universe is None or left.keys() == universe, f"{context}: repeats use different universe")
        universe = left.keys()
        common = sorted(key for key in left if left[key] is not None and right[key] is not None)
        paired.append({"run_seed": repeat, "paired_gap_count": len(common),
                       "baseline_mean_objective_gap": fmean(left[key] for key in common) if common else None,
                       "candidate_mean_objective_gap": fmean(right[key] for key in common) if common else None,
                       "objective_gap_comparable": bool(common),
                       "reason": None if common else "empty_common_gap_subset"})
        baseline_rates.append(sum(row["final_pass"] for row in groups["B2_mock_loop", repeat]) / len(left))
        candidate_rates.append(sum(row["final_pass"] for row in groups[candidate_label, repeat]) / len(right))
    comparable = all(row["objective_gap_comparable"] for row in paired)
    base_gap = fmean(row["baseline_mean_objective_gap"] for row in paired) if comparable else None
    candidate_gap = fmean(row["candidate_mean_objective_gap"] for row in paired) if comparable else None
    delta = fmean(candidate_rates) - fmean(baseline_rates)
    enabled = bool(delta >= .05 - 1e-12 and comparable and candidate_gap <= base_gap + 1e-12)
    expected = {"split": "validation", "repeats": 3, "baseline_final_pass_rate": fmean(baseline_rates),
                "candidate_final_pass_rate": fmean(candidate_rates), "pass_rate_delta": delta,
                "baseline_mean_objective_gap": base_gap, "candidate_mean_objective_gap": candidate_gap,
                "objective_gap_comparable": comparable,
                "objective_gap_method": "paired_common_valid_optimal_outcomes",
                "paired_gap_counts": [row["paired_gap_count"] for row in paired],
                "paired_gap_runs": paired, "threshold_pp": 5, "enabled": enabled, "promoted": enabled}
    require(set(decision) == set(expected) | {"baseline_runs", "candidate_runs"}, f"{context}: unexpected decision fields")
    for field, value in expected.items():
        require(same(decision[field], value), f"{context}: incorrect decision {field}")
    stats["paired_decisions_checked"] += 1
    return {key: expected[key] for key in ("pass_rate_delta", "paired_gap_counts", "baseline_mean_objective_gap",
                                          "candidate_mean_objective_gap", "promoted")}


def project_run(run):
    return {key: value for key, value in run.items() if key != "objective_gap_samples"}


def project_decision(decision):
    projected = {key: deepcopy(value) for key, value in decision.items() if key not in NEW_DECISION_FIELDS}
    for key in ("baseline_runs", "candidate_runs"):
        projected[key] = [project_run(row) for row in projected[key]]
    return projected


def project_validation(document):
    result = deepcopy(document)
    result.pop("combined_decision")
    for key in ("baseline_runs", "combined_runs"):
        result[key] = [project_run(row) for row in result[key]]
    result["candidate_decisions"] = [project_decision(row) for row in result["candidate_decisions"]]
    return result


def project_store(document):
    result = deepcopy(document)
    result.pop("sha256")
    for record in result["records"].values():
        record["validation"] = project_decision(record["validation"])
    for index, entry in enumerate(result["audit"]):
        if entry["action"] == "evaluate":
            result["audit"][index] = project_decision(entry)
    return result


def check(reference, replay, raw_path):
    started, stats = perf_counter(), Counter()
    raw = read_json(raw_path)
    require(raw["reference"] == str(reference) and raw["replay"] == str(replay), "raw report uses different directories")
    require(set(raw["comparisons"]) == set(ARTIFACTS), "raw report missing artifact comparisons")
    for label, directory in (("reference", reference), ("replay", replay)):
        for name in ARTIFACTS:
            require(digest(directory / name) == raw["raw_artifact_sha256"][label][name],
                    f"raw report stale: {label}/{name}")
            stats["raw_artifact_hashes_verified"] += 1
    stable_comparisons = {name: raw["comparisons"][name] for name in ARTIFACTS if name not in METADATA_ARTIFACTS}
    require(all(item["different_records"] == 0 for item in stable_comparisons.values()),
            "unexpected stable event, metric, denominator or failure differences")
    old_manifest, manifest = [read_json(directory / "manifest.json") for directory in (reference, replay)]
    old_store, store = [read_json(directory / "skills.json") for directory in (reference, replay)]
    old_validation, validation = [read_json(directory / "skill_validation.json") for directory in (reference, replay)]
    require(manifest["skill_snapshot"] == old_manifest["skill_snapshot"] == store["snapshot"] == old_store["snapshot"],
            "frozen snapshot changed")
    require(store["snapshot"]["skills"] == [], "fixed F2 replay unexpectedly enabled skills")
    for document in (old_store, store):
        content = {key: value for key, value in document.items() if key != "sha256"}
        require(document["sha256"] == content_digest(content), "skill store digest mismatch")
    require(manifest["oracle_integrity"] == {"input_sha256": old_manifest["input_sha256"],
            "method": "pinned_dataset_sha256", "solver_calls": 0,
            "verified_cases": old_manifest["canonical_cases"]}, "incorrect oracle integrity metadata")
    require(manifest["skill_gap_method"] == "paired_common_valid_optimal_cases", "incorrect skill method metadata")
    require(isinstance(manifest["input_verification_seconds"], (int, float))
            and math.isfinite(manifest["input_verification_seconds"]) and manifest["input_verification_seconds"] >= 0,
            "invalid verification cost")
    groups, archive_counts = archive_groups(replay)
    require(len(groups) == 18, "unexpected validation group coverage")
    require(archive_counts == {"events.jsonl.gz": 25200, "candidate_events.jsonl.gz": 7200}, "unexpected archive counts")
    summaries = {}
    records_by_decision = {}
    for skill_id, record in store["records"].items():
        matches = [index for index, decision in enumerate(validation["candidate_decisions"]) if decision == record["validation"]]
        require(len(matches) == 1 and matches[0] not in records_by_decision, "candidate decision has ambiguous skill identity")
        records_by_decision[matches[0]] = skill_id
        decision = record["validation"]
        summaries[skill_id] = verify_decision(decision, validation["baseline_runs"], decision["candidate_runs"],
                                             groups, skill_id, skill_id, stats)
        require(not record["enabled"] and record["status"] == "candidate", "unexpected skill status")
        evaluations = [entry for entry in store["audit"] if entry["action"] == "evaluate" and entry["skill_id"] == skill_id]
        require(evaluations == [{"action": "evaluate", "skill_id": skill_id, **decision}], "audit decision differs from skill record")
    require(len(records_by_decision) == len(validation["candidate_decisions"]) == 4, "candidate coverage differs")
    summaries["combined"] = verify_decision(validation["combined_decision"], validation["baseline_runs"],
                                             validation["combined_runs"], groups, "B3_mock_skills", "combined", stats)
    require(validation["combined_accepted"] == (any(row["promoted"] for row in validation["candidate_decisions"])
            and validation["combined_decision"]["promoted"]), "combined acceptance differs")
    projected_manifest = {key: value for key, value in manifest.items()
                          if key not in {"oracle_integrity", "skill_gap_method", "input_verification_seconds"}}
    old_store_without_digest = {key: value for key, value in old_store.items() if key != "sha256"}
    projected_comparisons = {
        "manifest.json": compare_streams([old_manifest], [projected_manifest]),
        "skill_validation.json": compare_streams([old_validation], [project_validation(validation)]),
        "skills.json": compare_streams([old_store_without_digest], [project_store(store)]),
    }
    require(all(row["different_records"] == 0 for row in projected_comparisons.values()),
            "unexpected differences after individually verified schema additions")
    return {"status": "passed", "reference": str(reference), "replay": str(replay),
            "purpose": "independent F2 validation evidence audit and exposed-input replay check",
            "raw_verification": str(raw_path), "raw_verification_status": raw["status"],
            "raw_different_records": sum(item["different_records"] for item in raw["comparisons"].values()),
            "raw_different_fields": sum(item["different_fields"] for item in raw["comparisons"].values()),
            "stable_comparisons": stable_comparisons, "validated_metadata_comparisons": projected_comparisons,
            "explicit_schema_additions_checked": {
                "manifest": ["oracle_integrity", "skill_gap_method", "input_verification_seconds"],
                "run": ["objective_gap_samples"], "decision": sorted(NEW_DECISION_FIELDS),
                "validation": ["combined_decision"]},
            "archive_counts": dict(archive_counts), "checks": dict(stats),
            "validation_decisions": summaries, "frozen_snapshot_unchanged": True,
            "unexpected_differences": 0, "solver_calls": 0, "api_calls": 0,
            "elapsed_seconds": perf_counter() - started}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-verification", type=Path, default=Path("results/f2_replay_verification.json"))
    args = parser.parse_args()
    output = Path("results/f2_artifact_check.json")
    try:
        report = check(Path("results/offline_f1_resume"), Path("results/offline_f2_replay"), args.raw_verification)
    except (AssertionError, KeyError, ValueError, OSError) as exc:
        report = {"status": "failed", "error": str(exc), "solver_calls": 0, "api_calls": 0}
    output.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report if report["status"] != "passed" else {key: report[key] for key in (
        "status", "checks", "archive_counts", "raw_verification_status", "raw_different_records",
        "raw_different_fields", "unexpected_differences", "elapsed_seconds")}, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
