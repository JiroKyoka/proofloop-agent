"""Bounded parse / normalize / solve / independently check repair loop.

Only text, public identity metadata, previous parses and minimal counterexamples
cross the adapter boundary. Oracle labels score decisions without influencing
the controller's next repair request.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
import json
import re
from time import perf_counter
from typing import Any

from src.agent_adapter import AdapterRequest, PROMPT_VERSION
from src.checker import check_schedule
from src.constraint_normalizer import NormalizationError, normalize_instance
from src.final_evaluator import evaluate_manifest
from src.solver import DEFAULT_MAX_NODES, DEFAULT_TIME_LIMIT_SECONDS, solve


CONSTRAINT_KEYS = frozenset({"horizon", "resources", "tasks"})


def classify_failure(codes: list[str] | tuple[str, ...], *, stage: str = "checker") -> str:
    """Map stable tool IDs into an auditable, non-executable failure taxonomy."""
    values = set(codes)
    if stage == "adapter":
        return "adapter_error"
    if stage == "normalizer":
        return "schema_error"
    if "SOLVER_BUDGET" in values:
        return "budget_exhausted"
    if "FALSE_INFEASIBILITY" in values:
        return "false_infeasibility"
    if any(code.startswith(("MANIFEST_", "CONSTRAINTS_", "CONSTRAINT_")) for code in values):
        return "manifest_error"
    if "PRECEDENCE_ORDER" in values:
        return "relation_direction"
    if "MISSING_TASK" in values:
        return "constraint_omission"
    return "wrong_value" if values else "none"


def _attribute(category: str, parsed: Any, original: Mapping[str, Any]) -> str:
    """Refine observed failures offline; never feeds ground truth back."""
    if category in {"schema_error", "adapter_error", "manifest_error", "budget_exhausted", "none"}:
        return category
    if not isinstance(parsed, Mapping) or not isinstance(parsed.get("tasks"), list):
        return category
    source = {t["id"]: t for t in original.get("tasks", ())}
    target = {t.get("id"): t for t in parsed["tasks"] if isinstance(t, Mapping)}
    if set(source) - set(target):
        return "constraint_omission"
    for tid, task in source.items():
        candidate = target.get(tid, {})
        if any(key in task and key not in candidate for key in ("duration", "weight", "due_time", "hard_deadline")):
            return "constraint_omission"
        if set(task.get("predecessors", ())) - set(candidate.get("predecessors", ())):
            for pred in task.get("predecessors", ()):
                if tid in target.get(pred, {}).get("predecessors", ()):
                    return "relation_direction"
            return "constraint_omission"
    return category


def _counterexamples(result: Any, source: str, assignments: tuple[Any, ...] = (),
                     durations: Mapping[str, int] | None = None) -> list[dict[str, Any]]:
    # Messages can contain full objective values or hidden deadline fields.
    rows = []
    for violation in result.violations:
        row = {"code": violation.code, "task_ids": list(violation.task_ids),
               "resource_id": violation.resource_id, "source": source}
        if violation.code == "RESOURCE_OVERLAP" and durations is not None:
            implicated = [a for a in assignments if a.task_id in violation.task_ids
                          and a.resource_id == violation.resource_id]
            if len(implicated) == 2 and all(a.task_id in durations for a in implicated):
                lower = max(a.start for a in implicated)
                upper = min(a.start + durations[a.task_id] for a in implicated)
                if lower < upper:
                    row["interval"] = [lower, upper]
        rows.append(row)
    return rows


def _prepare_payload(payload: Any, case: Mapping[str, Any]) -> Any:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (json.JSONDecodeError, ValueError):
            return payload
    if not isinstance(payload, Mapping):
        return payload
    # Labels, manifests and model-supplied identity never enter solver input.
    clean = {key: deepcopy(payload[key]) for key in CONSTRAINT_KEYS if key in payload}
    clean.update(schema_version=1, case_id=case["case_id"], seed=case["seed"],
                 split=case["split"], feasibility="UNKNOWN", optimal_value=None)
    return clean


def _deadline_field_collisions(text: str, payload: Any) -> list[str]:
    """Catch equal soft/hard values when that task explicitly has no hard date.

    This narrow text check is a repair trigger only; it does not supply or
    replace parsed constraints. It is scoped to the canonical task-row syntax.
    """
    if not isinstance(text, str) or not isinstance(payload, Mapping):
        return []
    parsed_tasks = payload.get("tasks")
    if not isinstance(parsed_tasks, list):
        return []
    by_id = {task.get("id"): task for task in parsed_tasks if isinstance(task, Mapping)}
    collisions = []
    for match in re.finditer(r"(?P<task_id>T[0-9]+)：(?P<body>[^；。]+)", text):
        task_id, body = match.group("task_id"), match.group("body")
        if not re.search(r"硬截止\s*无", body):
            continue
        parsed = by_id.get(task_id)
        if not isinstance(parsed, Mapping):
            continue
        due, hard = parsed.get("due_time"), parsed.get("hard_deadline")
        if type(due) is int and type(hard) is int and due == hard:
            collisions.append(task_id)
    return sorted(set(collisions))


def _sum_tokens(trace: list[dict[str, Any]], key: str) -> int | None:
    values = [entry[key] for entry in trace]
    # Partial usage is a lower bound, not a complete cost for this case.
    return sum(values) if values and all(value is not None for value in values) else None


def run(case: Mapping[str, Any], utterance: Mapping[str, Any] | str, adapter: Any, *,
        max_repairs: int = 2, skills: tuple[dict[str, Any], ...] = (),
        max_nodes: int = DEFAULT_MAX_NODES,
        time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS) -> dict[str, Any]:
    """Execute an initial parse and at most two feedback repair attempts.

    first_pass / final_pass include correct proven-infeasible decisions;
    *_plan_valid count only complete feasible source-checked schedules. Parsed
    infeasibility stops identically for true and false claims. Its correctness
    is scored against a known source oracle after the control flow decision.
    """
    if isinstance(max_repairs, bool) or not isinstance(max_repairs, int) or not 0 <= max_repairs <= 2:
        raise ValueError("max_repairs must be an integer in [0, 2]")
    if isinstance(utterance, str):
        text, template_id = utterance, "custom"
    else:
        text, template_id = utterance["text"], utterance["template_id"]
    if not isinstance(text, str):
        raise ValueError("utterance text must be a string")
    started = perf_counter()
    trace: list[dict[str, Any]] = []
    feedback: tuple[dict[str, Any], ...] = ()
    previous: Any = None
    frozen_skills = tuple(deepcopy(list(skills)))
    original = case.get("original_constraints", {})
    for round_index in range(max_repairs + 1):
        round_started = perf_counter()
        entry: dict[str, Any] = {
            "round_index": round_index, "payload": None, "model": getattr(adapter, "model", "unknown"),
            "parse_valid": False, "solver_status": None, "nodes": 0,
            "runtime_valid": False, "plan_valid": False, "submitted_plan": False,
            "recognized_infeasible": False, "success": False, "objective": None,
            "claimed_objective": None,
            "assignments": [], "violations": [], "failure_category": "none",
            "input_tokens": None, "output_tokens": None, "adapter_seconds": 0.0,
            "injections": [], "api_call": False,
        }
        request = AdapterRequest(text=text, case_id=case["case_id"], seed=case["seed"],
                                 split=case["split"], template_id=template_id,
                                 round_index=round_index, previous_output=deepcopy(previous),
                                 feedback=deepcopy(feedback), skills=deepcopy(frozen_skills))
        try:
            response = adapter.parse(request)
        except Exception:
            # Exception messages may carry request headers: do not stringify.
            response = None
        if response is None:
            entry["violations"] = [{"code": "ADAPTER_ERROR", "source": "adapter"}]
            entry["failure_category"] = "adapter_error"
        else:
            entry.update(model=response.model, input_tokens=response.input_tokens,
                         output_tokens=response.output_tokens, adapter_seconds=response.elapsed_seconds,
                         injections=list(response.injections),
                         json_salvage_triggered=bool(response.json_salvage_triggered),
                         json_salvage_succeeded=bool(response.json_salvage_succeeded),
                         api_call=(not response.model.startswith("mock") and response.error != "API_KEY_MISSING"))
            entry["payload"] = _prepare_payload(response.payload, case)
            if response.error:
                entry["violations"] = [{"code": "ADAPTER_ERROR", "source": "adapter"}]
                entry["failure_category"] = "adapter_error"
            else:
                try:
                    instance = normalize_instance(entry["payload"])
                    deadline_collisions = _deadline_field_collisions(text, entry["payload"])
                    if deadline_collisions:
                        raise NormalizationError(
                            "DEADLINE_FIELD_COLLISION", "$.tasks",
                            "equal due_time and hard_deadline conflict with explicit no-hard-deadline wording",
                        )
                except NormalizationError as exc:
                    if exc.code == "DEADLINE_FIELD_COLLISION":
                        entry["violations"] = [{
                            "code": exc.code, "path": exc.path, "source": "post_validation",
                            "task_ids": deadline_collisions,
                        }]
                        entry["failure_category"] = "deadline_field_collision"
                    else:
                        entry["violations"] = [{"code": exc.code, "path": exc.path, "source": "normalizer"}]
                        entry["failure_category"] = "schema_error"
                else:
                    entry["parse_valid"] = True
                    solution = solve(instance, max_nodes=max_nodes, time_limit_seconds=time_limit_seconds)
                    entry.update(solver_status=solution.status, nodes=solution.nodes,
                                 budget_reason=solution.budget_reason,
                                 claimed_objective=solution.objective,
                                 assignments=[asdict(a) for a in solution.assignments])
                    final = evaluate_manifest(case, solution.assignments, solution.objective)
                    manifest_errors = [v for v in _counterexamples(final, "final")
                                       if v["code"].startswith(("MANIFEST_", "CONSTRAINTS_", "CONSTRAINT_"))]
                    if manifest_errors:
                        entry["violations"] = manifest_errors
                        entry["failure_category"] = "manifest_error"
                    elif solution.status == "PROVEN_INFEASIBLE":
                        source_status = case.get("oracle_status")
                        recognized = source_status == "PROVEN_INFEASIBLE"
                        entry.update(recognized_infeasible=recognized, success=recognized)
                        if not recognized:
                            known_feasible = source_status == "OPTIMAL"
                            entry["failure_category"] = ("false_infeasibility" if known_feasible
                                                         else "unscored_infeasibility")
                            entry["violations"] = [{"code": "FALSE_INFEASIBILITY" if known_feasible
                                                    else "ORACLE_UNKNOWN", "source": "scoring"}]
                    elif solution.objective is not None:
                        runtime = check_schedule(instance, solution.assignments, solution.objective)
                        entry.update(runtime_valid=runtime.valid, plan_valid=final.valid,
                                     submitted_plan=True, objective=final.objective,
                                     success=runtime.valid and final.valid)
                        entry["violations"] = (
                            _counterexamples(runtime, "runtime", solution.assignments,
                                             {t.id: t.duration for t in instance.tasks})
                            + _counterexamples(final, "final", solution.assignments,
                                               {t["id"]: t["duration"] for t in original.get("tasks", ())}))
                        entry["failure_category"] = _attribute(
                            classify_failure([v["code"] for v in entry["violations"]]),
                            entry["payload"], original)
                    else:
                        entry["violations"] = [{"code": "SOLVER_BUDGET", "source": "solver"}]
                        entry["failure_category"] = "budget_exhausted"
        entry["elapsed_seconds"] = perf_counter() - round_started
        trace.append(entry)
        # No decision below depends on oracle correctness of an infeasible claim.
        if ((entry["success"] and entry["plan_valid"]) or entry["solver_status"] == "PROVEN_INFEASIBLE"
                or entry["failure_category"] == "manifest_error"):
            break
        previous = entry["payload"]
        feedback = tuple(v for v in entry["violations"] if v["source"] != "scoring")
    first, last = trace[0], trace[-1]
    return {
        "case_id": case["case_id"], "seed": case["seed"], "split": case["split"],
        "template_id": template_id, "model": last["model"], "prompt_version": PROMPT_VERSION,
        "constraints_sha256": case.get("constraints_sha256"),
        "oracle_status": case.get("oracle_status"), "oracle_proof": deepcopy(case.get("oracle_proof")),
        "initial_payload": first["payload"], "final_payload": last["payload"],
        "first_pass": first["success"], "final_pass": last["success"],
        "first_plan_valid": first["plan_valid"], "final_plan_valid": last["plan_valid"],
        "first_submitted_plan": first["submitted_plan"], "submitted_plan": last["submitted_plan"],
        "recognized_infeasible": last["recognized_infeasible"],
        "objective": last["objective"], "assignments": last["assignments"],
        "repair_rounds": len(trace) - 1,
        "repair_success": not first["success"] and last["success"] and len(trace) > 1,
        "nodes": sum(e["nodes"] for e in trace), "latency_seconds": perf_counter() - started,
        "input_tokens": _sum_tokens(trace, "input_tokens"),
        "output_tokens": _sum_tokens(trace, "output_tokens"),
        "api_calls": sum(e["api_call"] for e in trace),
        "failure_category": last["failure_category"],
        "violation_ids": sorted({v["code"] for e in trace for v in e["violations"]}),
        "skills": [{"skill_id": s.get("skill_id"), "version": s.get("version")} for s in frozen_skills],
        "trace": trace,
    }
