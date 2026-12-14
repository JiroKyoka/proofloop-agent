"""Run reproducible offline baselines, bounded repair and skill validation.

The only adapter used here is MockAdapter. Real API evaluation deliberately
requires a separate invocation outside this offline experiment.
"""
from __future__ import annotations

import argparse
import copy
import gzip
import hashlib
import io
import json
import platform
import resource
import statistics
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from typing import Any, Mapping

from src.casegen import split_for_seed
from src.constraint_normalizer import normalize_instance, NormalizationError
from src.final_evaluator import CONSTRAINT_FIELDS, constraints_sha256, evaluate_manifest
from src.greedy_baseline import earliest_deadline_first
from src.oracle_integrity import dataset_trust, verify_case_oracle
from src.reporter import summarize, write_reports, _write_csv
from src.solver import DEFAULT_MAX_NODES, DEFAULT_TIME_LIMIT_SECONDS


PARSING_FIELDS = ("tasks", "duration", "eligible_resources", "predecessors", "due_time", "hard_deadline", "horizon", "resources", "weight")


def _atom(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def parsing_facts(payload: Any) -> dict[str, Counter[str]]:
    """Typed field facts; multiset counting penalizes duplicate predictions.

    Missing nullable due/deadline fields mean null as in schema v1. Empty lists
    have an explicit marker, so omitted predecessor fields are observable.
    """
    facts: dict[str, Counter[str]] = {name: Counter() for name in PARSING_FIELDS}
    if not isinstance(payload, Mapping):
        return facts
    if "horizon" in payload:
        facts["horizon"][_atom(payload["horizon"])] += 1
    resources = payload.get("resources")
    if isinstance(resources, list):
        for record in resources:
            facts["resources"][_atom(record.get("id") if isinstance(record, Mapping) else record)] += 1
    tasks = payload.get("tasks")
    if not isinstance(tasks, list):
        return facts
    for index, task in enumerate(tasks):
        if not isinstance(task, Mapping):
            facts["tasks"][_atom(["invalid", index, task])] += 1
            continue
        tid = task.get("id", ["missing-id", index])
        facts["tasks"][_atom(tid)] += 1
        for field in PARSING_FIELDS:
            if field in ("tasks", "horizon", "resources"):
                continue
            if field not in task and field not in ("due_time", "hard_deadline"):
                continue
            value = task.get(field)
            if field in ("eligible_resources", "predecessors"):
                if not isinstance(value, list):
                    facts[field][_atom([tid, "invalid-list-type", value])] += 1
                    continue
                if not value:
                    facts[field][_atom([tid, "empty-list"])] += 1
                for item in value:
                    if not isinstance(item, str):
                        facts[field][_atom([tid, "invalid-item-type", item])] += 1
                    else:
                        facts[field][_atom([tid, item])] += 1
            else:
                facts[field][_atom([tid, value])] += 1
    return facts


def parsing_metrics(original: Mapping[str, Any], payload: Any) -> dict[str, Any]:
    gold, predicted = parsing_facts(original), parsing_facts(payload)
    fields = {}
    for name in PARSING_FIELDS:
        tp = sum((gold[name] & predicted[name]).values())
        fp = sum(predicted[name].values()) - tp
        fn = sum(gold[name].values()) - tp
        fields[name] = {"tp": tp, "fp": fp, "fn": fn, "exact": int(gold[name] == predicted[name])}
    tp = sum(v["tp"] for v in fields.values()); fp = sum(v["fp"] for v in fields.values()); fn = sum(v["fn"] for v in fields.values())
    return {"parse_tp": tp, "parse_fp": fp, "parse_fn": fn, "parse_f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None, "fields": fields}


def load_cases(path: str | Path, *, limit: int | None = None,
               oracle_audit: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Validate source constraints and authenticate or recompute oracle labels."""
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise ValueError("limit must be positive")
    cases = []; seen_ids: set[str] = set(); seen_seeds: set[int] = set()
    seen_constraints: set[str] = set()
    # Hash and parse the same immutable bytes, including when limit is used.
    source_bytes = Path(path).read_bytes()
    source_digest = hashlib.sha256(source_bytes).hexdigest()
    trusted = dataset_trust(source_digest)
    oracle_calls = 0
    with io.StringIO(source_bytes.decode("utf-8")) as handle:
        for line in handle:
            if not line.strip():
                continue
            case = json.loads(line)
            if not isinstance(case, dict):
                raise ValueError("case must be an object")
            normalize_instance(case)
            source = case.get("original_constraints")
            if not isinstance(source, dict) or set(source) != CONSTRAINT_FIELDS:
                raise ValueError("invalid original constraint snapshot")
            if constraints_sha256(source) != case.get("constraints_sha256"):
                raise ValueError("source constraints hash mismatch")
            neutral = dict(source, feasibility="UNKNOWN", optimal_value=None)
            normalized = normalize_instance(neutral)
            semantic_constraints = {
                "horizon": normalized.horizon,
                "resources": sorted(normalized.resources),
                "tasks": [{
                    "id": task.id, "duration": task.duration,
                    "eligible_resources": sorted(task.eligible_resources),
                    "predecessors": sorted(task.predecessors),
                    "due_time": task.due_time, "hard_deadline": task.hard_deadline,
                    "weight": task.weight,
                } for task in sorted(normalized.tasks, key=lambda item: item.id)],
            }
            semantic_fingerprint = hashlib.sha256(_atom(semantic_constraints).encode("utf-8")).hexdigest()
            if semantic_fingerprint in seen_constraints:
                raise ValueError("duplicate canonical constraint content")
            if any(case.get(k) != source.get(k) for k in CONSTRAINT_FIELDS):
                raise ValueError("source and public canonical instance differ")
            if case["seed"] in seen_seeds or case["case_id"] in seen_ids:
                raise ValueError("duplicate seed or case_id")
            if split_for_seed(case["seed"]) != case["split"]:
                raise ValueError("case split must be determined by seed")
            if case["split"] == "smoke":
                raise ValueError("smoke cases cannot enter final evaluation")
            forms = case.get("utterances")
            if not isinstance(forms, list) or len(forms) != 3:
                raise ValueError("each case requires exactly three utterances")
            templates = set()
            for form in forms:
                if not isinstance(form, dict) or form.get("split") != case["split"] or not isinstance(form.get("text"), str) or not form["text"]:
                    raise ValueError("utterance split/text invalid")
                template = form.get("template_id")
                if not isinstance(template, str) or template in templates:
                    raise ValueError("duplicate/missing utterance template")
                templates.add(template)
            if case.get("oracle_status") not in {"OPTIMAL", "PROVEN_INFEASIBLE", "UNKNOWN_BUDGET"}:
                raise ValueError("missing source oracle status")
            oracle_calls += verify_case_oracle(case, trusted_dataset=trusted)
            seen_ids.add(case["case_id"]); seen_seeds.add(case["seed"])
            seen_constraints.add(semantic_fingerprint); cases.append(case)
            if limit is not None and len(cases) == limit:
                break
    if not cases:
        raise ValueError("empty evaluation data")
    if oracle_audit is not None:
        oracle_audit.update(input_sha256=source_digest,
                            method="pinned_dataset_sha256" if trusted else "recomputed_oracle",
                            verified_cases=len(cases), solver_calls=oracle_calls)
    return cases


def _event_row(event: Mapping[str, Any], case: Mapping[str, Any], condition: str, repeat: int = 0) -> dict[str, Any]:
    parsed = parsing_metrics(case["original_constraints"], event.get("initial_payload"))
    tokens = None
    if event.get("input_tokens") is not None and event.get("output_tokens") is not None:
        tokens = event["input_tokens"] + event["output_tokens"]
    opt = case.get("optimal_value")
    gap = None
    if case["oracle_status"] == "OPTIMAL" and event.get("final_plan_valid") and event.get("objective") is not None:
        gap = (event["objective"] - opt) / max(1, abs(opt))
    trace = event.get("trace", [])
    return {
        "condition": condition, "split": case["split"], "case_id": case["case_id"], "seed": case["seed"],
        "template_id": event["template_id"], "repeat": repeat, "model": event["model"], "mode": "canonical_input" if condition == "B0_greedy" else "mock_driven_not_real_model",
        "prompt_version": event.get("prompt_version"), "constraints_sha256": case["constraints_sha256"],
        "oracle_status": case["oracle_status"], "oracle_budget_reason": case.get("oracle_proof", {}).get("budget_reason"),
        "parse_tp": parsed["parse_tp"], "parse_fp": parsed["parse_fp"], "parse_fn": parsed["parse_fn"], "parse_f1": parsed["parse_f1"],
        "parse_unparseable": not trace[0].get("parse_valid") if trace else None,
        "first_pass": event["first_pass"], "final_pass": event["final_pass"],
        "first_plan_submitted": event.get("first_submitted_plan", False), "first_plan_valid": event["first_plan_valid"],
        "plan_submitted": event["submitted_plan"], "final_plan_valid": event["final_plan_valid"],
        "recognized_infeasible": event["recognized_infeasible"], "objective": event.get("objective"), "objective_gap": gap,
        "repair_rounds": event["repair_rounds"], "repair_success": event["repair_success"],
        "latency_seconds": event["latency_seconds"], "nodes": event["nodes"], "api_calls": event.get("api_calls", 0),
        "input_tokens": event.get("input_tokens"), "output_tokens": event.get("output_tokens"), "total_tokens": tokens,
        "failure_category": event["failure_category"], "violation_ids": ";".join(event.get("violation_ids", [])),
        "initial_failure_category": trace[0].get("failure_category", "none") if trace else event["failure_category"],
        "checker_caught": any(v.get("source") in ("runtime", "final") for t in trace for v in t.get("violations", [])),
        "skill_versions": ";".join(str(s.get("skill_id")) + "@" + str(s.get("version")) for s in event.get("skills", [])),
    }


def _greedy_event(case: Mapping[str, Any]) -> dict[str, Any]:
    start = perf_counter()
    source = dict(case["original_constraints"], feasibility="UNKNOWN", optimal_value=None)
    result = earliest_deadline_first(source)
    submitted = result.status == "SCHEDULED"
    final = evaluate_manifest(case, result.assignments, result.objective)
    valid = submitted and final.valid
    greedy_trace = [{"round_index": 0, "payload": source, "model": "deterministic-edf", "parse_valid": True, "solver_status": result.status, "nodes": 0, "runtime_valid": valid, "plan_valid": valid, "submitted_plan": submitted, "success": valid, "objective": final.objective, "claimed_objective": result.objective, "assignments": [asdict(a) for a in result.assignments], "violations": [{"code": v.code, "task_ids": list(v.task_ids), "resource_id": v.resource_id, "source": "final"} for v in final.violations], "failure_category": "none" if valid else "greedy_no_plan", "injections": []}]
    return {"template_id": "canonical", "model": "deterministic-edf", "initial_payload": source, "first_pass": valid, "final_pass": valid, "first_plan_valid": valid, "final_plan_valid": valid, "first_submitted_plan": submitted, "submitted_plan": submitted, "recognized_infeasible": False, "objective": final.objective if submitted else None, "repair_rounds": 0, "repair_success": False, "nodes": 0, "latency_seconds": perf_counter() - start, "failure_category": "none" if valid else "greedy_no_plan", "violation_ids": [v.code for v in final.violations] if not valid else [], "trace": greedy_trace, "assignments": [asdict(a) for a in result.assignments]}


def paired_seed_differences(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, int, int], dict[str, list[Mapping[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if row["condition"] in ("B2_mock_loop", "B3_mock_skills"):
            groups[(row["split"], row["seed"], row["repeat"])][row["condition"]].append(row)
    paired = []
    for (split, seed, repeat), systems in sorted(groups.items()):
        b2, b3 = systems.get("B2_mock_loop", []), systems.get("B3_mock_skills", [])
        if not b2 or not b3:
            continue
        if {r["template_id"] for r in b2} != {r["template_id"] for r in b3}:
            raise ValueError("B2/B3 templates are not paired")
        pass2 = statistics.fmean(bool(r["final_pass"]) for r in b2); pass3 = statistics.fmean(bool(r["final_pass"]) for r in b3)
        g2 = [r["objective_gap"] for r in b2 if r.get("objective_gap") is not None]; g3 = [r["objective_gap"] for r in b3 if r.get("objective_gap") is not None]
        n_optimal_2 = sum(r.get("oracle_status") == "OPTIMAL" for r in b2)
        n_optimal_3 = sum(r.get("oracle_status") == "OPTIMAL" for r in b3)
        paired.append({"split": split, "seed": seed, "repeat": repeat, "n": len(b2), "b2_final_pass": pass2, "b3_final_pass": pass3, "final_pass_delta": pass3 - pass2, "b2_mean_gap": statistics.fmean(g2) if g2 else None, "b2_gap_denominator": len(g2), "b2_gap_eligible": n_optimal_2, "b2_gap_missing": n_optimal_2 - len(g2), "b3_mean_gap": statistics.fmean(g3) if g3 else None, "b3_gap_denominator": len(g3), "b3_gap_eligible": n_optimal_3, "b3_gap_missing": n_optimal_3 - len(g3), "objective_gap_delta": statistics.fmean(g3) - statistics.fmean(g2) if g2 and g3 else None})
    return paired


def run(input_path: str | Path = "examples/cases_1200.jsonl", out_dir: str | Path = "results/offline_s3", *, error_rates: tuple[float, ...] = (0.0, 0.1, 0.25), error_rate: float = 0.25, run_seed: int = 0, limit: int | None = None, max_nodes: int = DEFAULT_MAX_NODES, time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS) -> dict[str, Any]:
    out = Path(out_dir)
    if out.exists():
        raise FileExistsError("evaluation output already exists; use a fresh output directory (holdout is not rerun in-place)")
    oracle_audit: dict[str, Any] = {}
    verification_started = perf_counter()
    cases = load_cases(input_path, limit=limit, oracle_audit=oracle_audit)
    verification_seconds = perf_counter() - verification_started
    for rate in (*error_rates, error_rate):
        if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 <= rate <= 1:
            raise ValueError("error rates must be between 0 and 1")
    if len(set(error_rates)) != len(error_rates):
        raise ValueError("duplicate error rate")
    splits = {name: [c for c in cases if c["split"] == name] for name in ("development", "validation", "holdout")}
    if not all(splits.values()):
        raise ValueError("evaluation requires nonempty development, validation and holdout splits")
    out.mkdir(parents=True)
    with ExitStack() as stack:
        def open_archive(name: str) -> Any:
            raw = stack.enter_context((out / name).open("wb"))
            compressed = stack.enter_context(gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0))
            return stack.enter_context(io.TextIOWrapper(compressed, encoding="utf-8"))
        events_stream = open_archive("events.jsonl.gz")
        candidate_stream = open_archive("candidate_events.jsonl.gz")
        return _execute(cases, splits, input_path, out, events_stream, candidate_stream, oracle_audit=oracle_audit, verification_seconds=verification_seconds, error_rates=error_rates, error_rate=error_rate, run_seed=run_seed, max_nodes=max_nodes, time_limit_seconds=time_limit_seconds)


def _execute(cases: list[dict[str, Any]], splits: dict[str, list[dict[str, Any]]], input_path: str | Path, out: Path, events_stream: Any, candidate_stream: Any, *, oracle_audit: dict[str, Any], verification_seconds: float, error_rates: tuple[float, ...], error_rate: float, run_seed: int, max_nodes: int, time_limit_seconds: float) -> dict[str, Any]:
    from src.agent_adapter import MockAdapter, PROMPT_VERSION
    from src.repair_controller import run as control_run
    from src.skill_store import SkillStore, compare_validation_runs

    started = perf_counter(); rows: list[dict[str, Any]] = []; failures: list[dict[str, Any]] = []
    parsing_counts: dict[tuple[str, str, str], Counter[str]] = defaultdict(Counter)
    selected_examples: dict[str, Any] = {"first_per_failure_category": {}, "worst_objective_gap": None, "repair_exhausted": None}

    archive_counts = {"evaluation": 0, "validation_candidate": 0}

    def persist(event: dict[str, Any], case: dict[str, Any], row: dict[str, Any], purpose: str,
                *, validation_group: str | None = None,
                validation_skill_ids: tuple[str, ...] = ()) -> None:
        text = next((u["text"] for u in case.get("utterances", []) if u["template_id"] == event["template_id"]), "canonical constraints")
        record = dict(event, condition=row["condition"], repeat=row["repeat"], run_seed=run_seed + row["repeat"], input_text=text, original_constraints_version=case["constraints_sha256"], parsing_fields=parsing_metrics(case["original_constraints"], event.get("initial_payload")), purpose=purpose, row=row)
        if validation_group is not None:
            record["validation_group"] = validation_group
            record["validation_skill_ids"] = list(validation_skill_ids)
        stream = events_stream if purpose == "evaluation" else candidate_stream
        stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
        archive_counts[purpose] += 1

    def record(event: dict[str, Any], case: dict[str, Any], condition: str, repeat: int = 0) -> dict[str, Any]:
        row = _event_row(event, case, condition, repeat); rows.append(row)
        persist(event, case, row, "evaluation")
        detail = parsing_metrics(case["original_constraints"], event.get("initial_payload"))
        for field, counts in detail["fields"].items():
            parsing_counts[(condition, case["split"], field)].update(counts); parsing_counts[(condition, case["split"], field)]["n"] += 1
        text = next((u["text"] for u in case["utterances"] if u["template_id"] == event["template_id"]), "canonical constraints")
        if not event["final_pass"]:
            # Compact traces contain parsed fields and minimal witnesses, not
            # repeated schedules or full source snapshots.
            traces = [{k: t.get(k) for k in ("round_index", "payload", "solver_status",
                                              "parse_valid", "runtime_valid", "plan_valid",
                                              "success", "objective", "claimed_objective",
                                              "violations", "failure_category", "nodes",
                                              "injections")} for t in event.get("trace", [])]
            failure = dict(row, input_text=text, original_constraints_version=case["constraints_sha256"], oracle_proof=case.get("oracle_proof"), trace=traces)
            failures.append(failure)
            selected_examples["first_per_failure_category"].setdefault(event["failure_category"], failure)
            if event["repair_rounds"] == 2 and selected_examples["repair_exhausted"] is None:
                selected_examples["repair_exhausted"] = failure
        gap = row["objective_gap"]
        previous_worst = selected_examples["worst_objective_gap"]
        if gap is not None and (previous_worst is None or gap > previous_worst["objective_gap"]):
            selected_examples["worst_objective_gap"] = dict(row, input_text=text, original_constraints_version=case["constraints_sha256"], assignments=event.get("assignments"))
        return row

    def group(cs: list[dict[str, Any]], condition: str, *, rate: float, repeat: int = 0, repairs: int = 2, skills: tuple[dict[str, Any], ...] = (), retain: bool = True, purpose: str = "validation_candidate", persist_candidate: bool = True, validation_group: str | None = None, validation_skill_ids: tuple[str, ...] = ()) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        adapter = MockAdapter(error_rate=rate, seed=run_seed + repeat)
        events = []; group_rows = []
        for case in cs:
            for utterance in case["utterances"]:
                event = control_run(case, utterance, adapter, max_repairs=repairs, skills=skills, max_nodes=max_nodes, time_limit_seconds=time_limit_seconds)
                events.append(event)
                row = record(event, case, condition, repeat) if retain else _event_row(event, case, condition, repeat)
                if not retain and persist_candidate:
                    persist(event, case, row, purpose, validation_group=validation_group,
                            validation_skill_ids=validation_skill_ids)
                group_rows.append(row)
        return events, group_rows

    # Development precedes every validation or final holdout evaluation.
    development_events, _ = group(splits["development"], "B2_mock_loop", rate=error_rate)
    dataset_hash = oracle_audit["input_sha256"]
    store = SkillStore(); candidates = store.derive(development_events, dataset_hash)
    baseline_validation = []
    validation_hash = hashlib.sha256("\n".join(c["constraints_sha256"] for c in splits["validation"]).encode()).hexdigest()
    def validation_metric(rs: list[dict[str, Any]], repeat: int) -> dict[str, Any]:
        samples = [{key: row.get(key) for key in ("case_id", "seed", "template_id", "objective_gap")}
                   for row in rs]
        return dict(summarize(rs)[0], run_seed=run_seed + repeat,
                    manifest_sha256=validation_hash,
                    gap_count=sum(r.get("objective_gap") is not None for r in rs),
                    objective_gap_samples=samples)
    for repeat in range(3):
        _, rs = group(splits["validation"], "B2_mock_loop", rate=error_rate, repeat=repeat)
        baseline_validation.append(validation_metric(rs, repeat))
    decisions = []
    for candidate in candidates:
        active = dict(candidate, enabled=True, status="active")
        metrics = []
        for repeat in range(3):
            _, rs = group(splits["validation"], "B3_validation_candidate", rate=error_rate, repeat=repeat, skills=(active,), retain=False, validation_group="individual", validation_skill_ids=(candidate["skill_id"],))
            metrics.append(validation_metric(rs, repeat))
        decisions.append(dict(store.evaluate(candidate["skill_id"], baseline_validation, metrics, split="validation"), skill_id=candidate["skill_id"]))
    promoted = [dict(c, enabled=True, status="active") for c, d in zip(candidates, decisions) if d.get("promoted", d.get("enabled", False))]
    # Combining individually useful rules can change behavior. Check the full
    # proposed default set against the same paired validation seeds too.
    combined_metrics = []; combined_events = []
    for repeat in range(3):
        events, rs = group(splits["validation"], "B3_mock_skills", rate=error_rate, repeat=repeat, skills=tuple(promoted), retain=False, purpose="validation_candidate", persist_candidate=True, validation_group="combined", validation_skill_ids=tuple(c["skill_id"] for c in promoted))
        combined_events.append(events)
        combined_metrics.append(validation_metric(rs, repeat))
    combined_decision = compare_validation_runs(baseline_validation, combined_metrics)
    combined_accepted = bool(promoted) and combined_decision["promoted"]
    if promoted and not combined_accepted:
        for candidate in promoted:
            store.withdraw(candidate["skill_id"], "combined validation set failed the predeclared promotion gate", split="validation")
        # Proposed skill events stay in candidate_events.jsonl.gz. Only the
        # final no-skill configuration below enters the accepted event table.
        for repeat in range(3):
            group(splits["validation"], "B3_mock_skills", rate=error_rate, repeat=repeat)
    else:
        validation_by_id = {c["case_id"]: c for c in splits["validation"]}
        for repeat, events in enumerate(combined_events):
            for event in events:
                record(event, validation_by_id[event["case_id"]], "B3_mock_skills", repeat)
    snapshot = store.freeze(dataset_hash)
    store.save(out / "skills.json")
    (out / "skill_validation.json").write_text(json.dumps({"candidate_decisions": decisions, "baseline_runs": baseline_validation, "combined_runs": combined_metrics, "combined_decision": combined_decision, "combined_accepted": combined_accepted}, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    skills = store.retrieve()
    # No derive/evaluate/withdraw calls occur below this boundary. Holdout is
    # visited once for each fixed condition; its failures never enter memory.
    for case in cases:
        record(_greedy_event(case), case, "B0_greedy")
    group(cases, "B1_mock_solver", rate=error_rate, repairs=0)
    group(splits["holdout"], "B2_mock_loop", rate=error_rate)
    group(splits["development"] + splits["holdout"], "B3_mock_skills", rate=error_rate, skills=skills)
    for rate in error_rates:
        group(cases, f"B4_mock_{format(rate * 100, '.12g')}%", rate=rate)
    field_rows = []
    for (condition, split, field), cnt in sorted(parsing_counts.items()):
        tp, fp, fn = cnt["tp"], cnt["fp"], cnt["fn"]
        field_rows.append({"condition": condition, "split": split, "field": field, "tp": tp, "fp": fp, "fn": fn, "micro_f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None, "exact_match": cnt["exact"] / cnt["n"], "n": cnt["n"]})
    _write_csv(out / "parsing_fields.csv", field_rows)
    (out / "selected_examples.json").write_text(json.dumps(selected_examples, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    metadata = {"evaluation_version": "offline-s3-v1", "python": platform.python_version(), "mode": "mock_driven_not_real_model", "prompt_version": PROMPT_VERSION, "canonical_cases": len(cases), "utterances": len(cases) * 3, "split_counts": {s: len(cs) for s, cs in splits.items()}, "oracle_counts": dict(Counter(c["oracle_status"] for c in cases)), "input_path": str(input_path), "input_sha256": dataset_hash, "evaluated_constraints_sha256": hashlib.sha256("\n".join(c["constraints_sha256"] for c in cases).encode()).hexdigest(), "error_rates": error_rates, "primary_mock_error_rate": error_rate, "run_seed": run_seed, "repair_success_rate": 0.75, "max_repairs": 2, "max_nodes": max_nodes, "time_limit_seconds": time_limit_seconds, "validation_repeats": 3, "holdout_repeats": 1, "skill_snapshot": snapshot, "execution": "single_process_sequential", "environment_constraint": "1.5 CPU cores / 6GB / no GPU", "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, "elapsed_seconds": perf_counter() - started, "real_api_calls": 0, "metric_rules": {"first_final_pass": "valid source-checked plan or correct proven-infeasible decision; B0 cannot prove infeasibility", "parsing": "initial parse micro-F1 over typed field facts; B0 canonical-input upper bound; multiset duplicates penalized", "objective_gap": "valid plans with OPTIMAL oracle only; missing denominator reported", "tokens": "unavailable for mock; null rather than fabricated API cost"}}
    metadata.update(oracle_integrity=oracle_audit, input_verification_seconds=verification_seconds,
                    skill_gap_method="paired_common_valid_optimal_cases")
    paths = write_reports(rows, out, metadata=metadata, failures=failures, paired=paired_seed_differences(rows))
    return {"out": str(out), "cases": len(cases), "event_rows": len(rows), "failure_rows": len(failures), "enabled_skills": len(skills), "elapsed_seconds": metadata["elapsed_seconds"], "peak_rss_kib": metadata["peak_rss_kib"], "paths": paths}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("examples/cases_1200.jsonl"))
    parser.add_argument("--out", type=Path, default=Path("results/offline_s3"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--run-seed", type=int, default=0)
    parser.add_argument("--error-rate", type=float, default=0.25)
    parser.add_argument("--error-rates", type=float, nargs="+", default=[0.0, 0.1, 0.25])
    args = parser.parse_args()
    result = run(args.input, args.out, error_rates=tuple(args.error_rates), error_rate=args.error_rate, run_seed=args.run_seed, limit=args.limit)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
