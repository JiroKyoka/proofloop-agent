"""Audit archived offline results without parsing again or rerunning holdout."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path
from time import perf_counter
from typing import Any

from src.checker import check_schedule
from src.evaluator import _event_row, load_cases, parsing_metrics
from src.final_evaluator import evaluate_manifest
from src.reporter import summarize
from src.skill_store import SkillStore, compare_validation_runs


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _csv_value(value: Any) -> str:
    return "" if value is None else str(value)


def _recheck_plan(case: dict[str, Any], attempt: dict[str, Any]) -> bool:
    _require("claimed_objective" in attempt,
             "archived plan is missing solver claimed objective")
    claimed_objective = attempt["claimed_objective"]
    _require(isinstance(claimed_objective, int) and not isinstance(claimed_objective, bool),
             "archived plan has invalid solver claimed objective")
    # Recompute both the source constraints and the solver's objective claim.
    checked = evaluate_manifest(case, attempt["assignments"], claimed_objective)
    recorded = [v["code"] for v in attempt.get("violations", []) if v.get("source") == "final"]
    _require(Counter(v.code for v in checked.violations) == Counter(recorded),
             "archived plan source verdict mismatch")
    _require(attempt["plan_valid"] == (not recorded), "archived plan verdict mismatch")
    _require(checked.objective == attempt["objective"], "archived objective mismatch")
    return "OBJECTIVE_MISMATCH" in recorded


def _check_trace_summary(event: dict[str, Any], case: dict[str, Any]) -> int:
    """Tie every archived event summary back to its attempts and source plan checks."""
    trace = event.get("trace")
    _require(isinstance(trace, list) and bool(trace), "missing evaluation trace")
    _require(len(trace) - 1 == event.get("repair_rounds") <= 2, "invalid repair trace")
    objective_mismatch_claims_verified = 0
    for index, attempt in enumerate(trace):
        _require(attempt.get("round_index") == index, "trace round sequence mismatch")
        submitted = bool(attempt.get("submitted_plan"))
        recognized = bool(attempt.get("recognized_infeasible"))
        violations = attempt.get("violations", [])
        runtime_codes = [v["code"] for v in violations if v.get("source") == "runtime"]
        if submitted:
            checked_source = evaluate_manifest(case, attempt["assignments"])
            mismatch_claim = _recheck_plan(case, attempt)
            objective_mismatch_claims_verified += mismatch_claim
            _require(attempt.get("plan_valid") == (not checked_source.violations and not mismatch_claim),
                     "trace source validity mismatch")
            if event.get("condition") == "B0_greedy":
                # The greedy baseline intentionally records only its final
                # source check; it has no separate runtime checker pass.
                expected_runtime_valid = attempt.get("plan_valid")
            else:
                _require("claimed_objective" in attempt,
                         "archived plan is missing solver claimed objective")
                checked_runtime = check_schedule(attempt["payload"], attempt["assignments"],
                                                 attempt["claimed_objective"])
                _require(Counter(v.code for v in checked_runtime.violations) == Counter(runtime_codes),
                         "trace runtime verdict mismatch")
                expected_runtime_valid = not checked_runtime.violations
            _require(attempt.get("runtime_valid") == expected_runtime_valid,
                     "trace runtime validity mismatch")
            _require(not recognized and attempt.get("success") ==
                     (expected_runtime_valid and attempt.get("plan_valid")),
                     "trace plan success mismatch")
        else:
            _require(not attempt.get("plan_valid") and not attempt.get("runtime_valid")
                     and attempt.get("objective") is None,
                     "unscheduled trace contains plan result")
            expected_recognized = attempt.get("solver_status") == "PROVEN_INFEASIBLE" and case.get("oracle_status") == "PROVEN_INFEASIBLE"
            _require(recognized == expected_recognized and attempt.get("success") == expected_recognized,
                     "trace infeasibility decision mismatch")

    first, last = trace[0], trace[-1]
    expected_summary = {
        "initial_payload": first.get("payload"), "final_payload": last.get("payload"),
        "first_pass": first.get("success"), "final_pass": last.get("success"),
        "first_plan_valid": first.get("plan_valid"), "final_plan_valid": last.get("plan_valid"),
        "first_submitted_plan": first.get("submitted_plan"),
        "submitted_plan": last.get("submitted_plan"),
        "recognized_infeasible": bool(last.get("recognized_infeasible", False)),
        "objective": last.get("objective"), "assignments": last.get("assignments"),
        "repair_rounds": len(trace) - 1,
        "repair_success": (not first.get("success") and last.get("success") and len(trace) > 1),
        "nodes": sum(attempt.get("nodes", 0) for attempt in trace),
        "api_calls": sum(bool(attempt.get("api_call")) for attempt in trace),
        "failure_category": last.get("failure_category"),
        "violation_ids": sorted({v["code"] for attempt in trace for v in attempt.get("violations", [])}),
    }
    if event.get("condition") == "B0_greedy":
        # The baseline preserves final-check violations in their original
        # order, including repeated codes, while controller events de-duplicate.
        expected_summary["violation_ids"] = [v["code"] for v in last.get("violations", [])]
    for key, expected in expected_summary.items():
        if key in event:
            _require(event.get(key) == expected, f"event summary differs from trace: {key}")
    for token_field in ("input_tokens", "output_tokens"):
        values = [attempt.get(token_field) for attempt in trace]
        expected = sum(values) if values and all(value is not None for value in values) else None
        if token_field in event:
            _require(event.get(token_field) == expected, f"event summary differs from trace: {token_field}")
    return objective_mismatch_claims_verified


def _validation_runs(rows_by_repeat: dict[int, dict[tuple[str, int, str], dict[str, Any]]],
                     expected_identities: list[tuple[str, int, str]], repeats: int,
                     validation_hash: str, run_seed: int) -> list[dict[str, Any]]:
    runs = []
    for repeat in range(repeats):
        indexed = rows_by_repeat.get(repeat, {})
        _require(set(indexed) == set(expected_identities),
                 "validation candidate coverage differs from fixed validation set")
        rows = [indexed[identity] for identity in expected_identities]
        summaries = summarize(rows)
        _require(len(summaries) == 1, "validation repeat has inconsistent condition or split")
        samples = [{key: row.get(key) for key in ("case_id", "seed", "template_id", "objective_gap")}
                   for row in rows]
        runs.append(dict(summaries[0], run_seed=run_seed + repeat,
                         manifest_sha256=validation_hash,
                         gap_count=sum(row.get("objective_gap") is not None for row in rows),
                         objective_gap_samples=samples))
    _require(set(rows_by_repeat) == set(range(repeats)),
             "validation repeat coverage differs from fixed repeats")
    return runs


def audit(result_dir: str | Path, input_path: str | Path) -> dict[str, Any]:
    """Recheck saved plans; custom source labels also require oracle verification."""
    started = perf_counter()
    out, source = Path(result_dir), Path(input_path)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    _require(hashlib.sha256(source.read_bytes()).hexdigest() == manifest["input_sha256"],
             "input hash mismatch")
    oracle_checks: dict[str, Any] = {}
    cases = load_cases(source, oracle_audit=oracle_checks)
    _require(oracle_checks["input_sha256"] == manifest["input_sha256"],
             "loaded input hash mismatch")
    by_id = {c["case_id"]: c for c in cases}
    _require(len(cases) == manifest["canonical_cases"], "case count mismatch")
    store = SkillStore.load(out / "skills.json")
    _require(store.frozen and store.freeze(manifest["input_sha256"]) == manifest["skill_snapshot"],
             "frozen skill snapshot mismatch")
    rows, counts, identities = [], Counter(), set()
    events_by_identity: dict[tuple[Any, ...], dict[str, Any]] = {}
    plans = attempts = candidate_count = objective_mismatch_claims_verified = 0
    with gzip.open(out / "events.jsonl.gz", "rt", encoding="utf-8") as events, \
            (out / "events.csv").open(newline="", encoding="utf-8") as table:
        reader = csv.DictReader(table)
        for line in events:
            event = json.loads(line)
            row = event["row"]
            stored = next(reader, None)
            _require(stored == {k: _csv_value(v) for k, v in row.items()},
                     "event archive and CSV differ")
            case = by_id[row["case_id"]]
            identity = (row["condition"], row["seed"], row["template_id"], row["repeat"])
            _require(identity not in identities, "duplicate evaluation identity")
            identities.add(identity)
            _require((row["seed"], row["split"], row["constraints_sha256"]) ==
                     (case["seed"], case["split"], case["constraints_sha256"]),
                     "event source identity mismatch")
            _require(event["purpose"] == "evaluation", "unexpected event purpose")
            _require(event["parsing_fields"] == parsing_metrics(
                case["original_constraints"], event["initial_payload"]), "parsing facts mismatch")
            trace = event["trace"]
            _require(bool(trace) and len(trace) - 1 == event["repair_rounds"] <= 2,
                     "invalid repair trace")
            objective_mismatch_claims_verified += _check_trace_summary(event, case)
            _require(row == _event_row(event, case, row["condition"], row["repeat"]),
                     "event row differs from recomputed trace summary")
            for attempt in trace:
                attempts += 1
                if attempt.get("submitted_plan"):
                    plans += 1
            counts[(row["condition"], row["split"], row["repeat"])] += 1
            rows.append(row)
            events_by_identity[identity] = event
        _require(next(reader, None) is None, "extra CSV rows")
    _require(len(rows) == manifest["row_count"], "event count mismatch")
    conditions = {"B0_greedy", "B1_mock_solver", "B2_mock_loop", "B3_mock_skills"}
    conditions.update(f"B4_mock_{format(rate * 100, '.12g')}%" for rate in manifest["error_rates"])
    _require({r["condition"] for r in rows} == conditions, "missing evaluation condition")
    expected = set()
    for case in cases:
        for condition in conditions:
            templates = ["canonical"] if condition == "B0_greedy" else [u["template_id"] for u in case["utterances"]]
            repeats = range(3) if case["split"] == "validation" and condition in {"B2_mock_loop", "B3_mock_skills"} else range(1)
            expected.update((condition, case["seed"], t, r) for t in templates for r in repeats)
    _require(identities == expected, "evaluation coverage differs from fixed matrix")
    with (out / "metrics.csv").open(newline="", encoding="utf-8") as handle:
        stored_metrics = list(csv.DictReader(handle))
    recomputed = [{k: _csv_value(v) for k, v in s.items()} for s in summarize(rows)]
    _require(stored_metrics == recomputed, "metrics do not match archived events")
    failed = {(r["condition"], r["seed"], r["template_id"], r["repeat"])
              for r in rows if not r["final_pass"]}
    failures = [json.loads(line) for line in (out / "failures.jsonl").read_text(encoding="utf-8").splitlines()]
    failure_ids = {(r["condition"], r["seed"], r["template_id"], r["repeat"]) for r in failures}
    _require(failed == failure_ids and len(failures) == len(failed), "failure records mismatch")
    for record in failures:
        identity = (record["condition"], record["seed"], record["template_id"], record["repeat"])
        event = events_by_identity[identity]
        _require(not event["final_pass"], "failure record points to a passing event")
        _require(all(record.get(key) == value for key, value in event["row"].items()),
                 "failure record summary differs from event")
        projected_trace = [{k: t.get(k) for k in ("round_index", "payload", "solver_status",
                                                   "parse_valid", "runtime_valid", "plan_valid",
                                                   "success", "objective", "claimed_objective",
                                                   "violations", "failure_category", "nodes",
                                                   "injections")} for t in event["trace"]]
        _require(record.get("trace") == projected_trace, "failure trace differs from event archive")
        source_case = by_id[record["case_id"]]
        _require(record.get("original_constraints_version") == event.get("original_constraints_version")
                 and record.get("input_text") == event.get("input_text")
                 and record.get("oracle_proof") == source_case.get("oracle_proof"),
                 "failure source metadata differs from event")
    validation_path = out / "skill_validation.json"
    validation = json.loads(validation_path.read_text(encoding="utf-8"))
    validation_cases = [case for case in cases if case["split"] == "validation"]
    expected_validation_ids = [(case["case_id"], case["seed"], utterance["template_id"])
                               for case in validation_cases for utterance in case["utterances"]]
    validation_hash = hashlib.sha256("\n".join(
        case["constraints_sha256"] for case in validation_cases).encode()).hexdigest()
    run_seed = manifest.get("run_seed")
    validation_repeats = manifest.get("validation_repeats")
    _require(isinstance(run_seed, int) and not isinstance(run_seed, bool)
             and isinstance(validation_repeats, int) and validation_repeats >= 3,
             "manifest lacks validation seed or repeat count")
    baseline_rows: dict[int, dict[tuple[str, int, str], dict[str, Any]]] = {}
    for identity, event in events_by_identity.items():
        condition, seed, template_id, repeat = identity
        row = event["row"]
        if condition == "B2_mock_loop" and row["split"] == "validation":
            baseline_rows.setdefault(repeat, {})[(row["case_id"], seed, template_id)] = row
    baseline_runs = _validation_runs(baseline_rows, expected_validation_ids,
                                     validation_repeats, validation_hash, run_seed)
    _require(validation.get("baseline_runs") == baseline_runs,
             "saved baseline validation evidence differs from evaluation events")

    records = {record["skill_id"]: record for record in store.records}
    _require(len(records) == len(store.records), "duplicate skill record id")
    development_events = [event for event in events_by_identity.values()
                          if event.get("condition") == "B2_mock_loop"
                          and event.get("split") == "development"]
    derived_store = SkillStore()
    derived_records = derived_store.derive(development_events, manifest["input_sha256"])
    _require({record["skill_id"] for record in derived_records} == set(records),
             "skill candidates differ from development traces")
    source_fields = ("skill_id", "version", "failure_category", "failure_signature",
                     "strategy", "prevent_errors", "applicable_conditions", "advice",
                     "dataset_version", "evidence", "evidence_seeds")
    for candidate in derived_records:
        stored = records[candidate["skill_id"]]
        _require(all(candidate.get(field) == stored.get(field) for field in source_fields),
                 "skill development evidence differs from archived traces")
    candidate_decisions = validation.get("candidate_decisions")
    _require(isinstance(candidate_decisions, list), "missing candidate skill decisions")
    decisions_by_id = {decision.get("skill_id"): decision for decision in candidate_decisions}
    _require(len(decisions_by_id) == len(candidate_decisions)
             and set(decisions_by_id) == set(records),
             "candidate decisions differ from skill records")
    individual_rows: dict[str, dict[int, dict[tuple[str, int, str], dict[str, Any]]]] = {}
    combined_rows: dict[int, dict[tuple[str, int, str], dict[str, Any]]] = {}
    combined_skill_ids = [decision["skill_id"] for decision in candidate_decisions
                          if decision.get("promoted")]
    candidate_identity_set = set()
    candidate_trace_attempts = 0
    with gzip.open(out / "candidate_events.jsonl.gz", "rt", encoding="utf-8") as handle:
        for line in handle:
            event = json.loads(line)
            case = by_id.get(event.get("case_id"))
            _require(case is not None and event.get("split") == case["split"] == "validation",
                     "candidate archive source identity mismatch")
            _require(event.get("purpose") == "validation_candidate",
                     "invalid candidate purpose")
            _require(event.get("seed") == case["seed"]
                     and event.get("original_constraints_version") == case["constraints_sha256"],
                     "candidate source metadata mismatch")
            group_name = event.get("validation_group")
            skill_ids = event.get("validation_skill_ids")
            _require(group_name in ("individual", "combined")
                     and isinstance(skill_ids, list)
                     and all(isinstance(skill_id, str) for skill_id in skill_ids),
                     "candidate archive lacks validation group identity")
            if group_name == "individual":
                _require(len(skill_ids) == 1 and skill_ids[0] in records
                         and event.get("condition") == "B3_validation_candidate",
                         "invalid individual candidate identity")
            else:
                _require(skill_ids == combined_skill_ids
                         and event.get("condition") == "B3_mock_skills",
                         "combined candidate identity differs from individual decisions")
            event_skill_ids = [skill.get("skill_id") for skill in event.get("skills", [])]
            _require(event_skill_ids == skill_ids,
                     "candidate trace skills differ from validation group identity")
            repeat = event.get("repeat")
            _require(isinstance(repeat, int) and not isinstance(repeat, bool)
                     and 0 <= repeat < validation_repeats
                     and event.get("run_seed") == run_seed + repeat,
                     "candidate repeat identity mismatch")
            _require(event.get("parsing_fields") == parsing_metrics(
                case["original_constraints"], event.get("initial_payload")),
                "candidate parsing facts mismatch")
            trace = event.get("trace")
            _require(isinstance(trace, list) and bool(trace)
                     and len(trace) - 1 == event.get("repair_rounds") <= 2,
                     "invalid candidate trace")
            objective_mismatch_claims_verified += _check_trace_summary(event, case)
            _require(event.get("row") == _event_row(event, case, event["condition"], repeat),
                     "candidate event row differs from recomputed trace summary")
            key = (group_name, tuple(skill_ids), repeat, case["case_id"],
                   event["template_id"])
            _require(key not in candidate_identity_set, "duplicate candidate validation event")
            candidate_identity_set.add(key)
            index = (case["case_id"], case["seed"], event["template_id"])
            bucket = (individual_rows.setdefault(skill_ids[0], {}).setdefault(repeat, {})
                      if group_name == "individual" else combined_rows.setdefault(repeat, {}))
            bucket[index] = event["row"]
            candidate_count += 1
            for attempt in trace:
                candidate_trace_attempts += 1
                if attempt.get("submitted_plan"):
                    plans += 1
    _require(set(individual_rows) == set(records),
             "candidate trace coverage differs from skill records")
    for skill_id in records:
        runs = _validation_runs(individual_rows[skill_id], expected_validation_ids,
                                validation_repeats, validation_hash, run_seed)
        saved = decisions_by_id[skill_id]
        expected_decision = compare_validation_runs(baseline_runs, runs)
        _require({key: value for key, value in saved.items() if key != "skill_id"}
                 == expected_decision,
                 "candidate threshold decision differs from archived traces")
        _require(records[skill_id].get("validation") == expected_decision,
                 "skill record validation differs from recomputed decision")
    combined_runs = _validation_runs(combined_rows, expected_validation_ids,
                                     validation_repeats, validation_hash, run_seed)
    _require(validation.get("combined_runs") == combined_runs,
             "combined validation evidence differs from candidate traces")
    combined_decision = compare_validation_runs(baseline_runs, combined_runs)
    _require(validation.get("combined_decision") == combined_decision,
             "combined threshold decision differs from candidate traces")
    combined_accepted = bool(combined_skill_ids) and combined_decision["promoted"]
    _require(validation.get("combined_accepted") is combined_accepted,
             "combined acceptance flag differs from recomputed gate")
    expected_enabled = set(combined_skill_ids) if combined_accepted else set()
    _require({skill_id for skill_id, record in records.items() if record["enabled"]}
             == expected_enabled, "enabled skills differ from combined validation decision")
    for skill_id, record in records.items():
        expected_status = ("withdrawn" if record["validation"]["promoted"] and not combined_accepted
                           else "promoted" if record["validation"]["promoted"]
                           else "candidate")
        _require(record["status"] == expected_status,
                 "skill status differs from recomputed validation decisions")
    snapshot_ids = {skill["skill_id"] for skill in store.freeze(manifest["input_sha256"])["skills"]}
    _require(snapshot_ids == expected_enabled, "frozen skills differ from verified validation decisions")
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(out.iterdir()) if p.is_file() and p.name != "audit.json"}
    return {
        "status": "passed", "solver_calls": oracle_checks["solver_calls"], "api_calls": 0,
        "oracle_integrity": oracle_checks,
        "canonical_cases": len(cases), "event_rows": len(rows),
        "candidate_events": candidate_count, "candidate_trace_attempts": candidate_trace_attempts,
        "skill_validation_verified": True, "failure_rows": len(failed),
        "trace_attempts": attempts, "rechecked_submitted_plans": plans,
        "objective_mismatch_claims_verified": objective_mismatch_claims_verified,
        "holdout_once_per_condition_and_utterance": True,
        "metrics_match_archive": True, "skill_snapshot_verified": True,
        "input_sha256": manifest["input_sha256"], "artifact_sha256": hashes,
        "elapsed_seconds": perf_counter() - started,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path("results/offline_merge_replay_final"))
    parser.add_argument("--input", type=Path, default=Path("examples/cases_s3_final_1200.jsonl"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = audit(args.results, args.input)
    if args.out is not None:
        args.out.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "artifact_sha256"}, sort_keys=True))


if __name__ == "__main__":
    main()
