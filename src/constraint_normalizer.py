"""Validate and normalize the version 1 scheduling instance contract.

All validation failures have stable machine-readable codes so later solver,
checker, and agent layers can report the same input defect consistently.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


class NormalizationError(ValueError):
    """A rejected instance with a stable code and JSON-style path."""

    def __init__(self, code: str, path: str, message: str) -> None:
        self.code = code
        self.path = path
        self.message = message
        super().__init__(f"{code} at {path}: {message}")


@dataclass(frozen=True)
class Task:
    id: str
    duration: int
    eligible_resources: tuple[str, ...]
    predecessors: tuple[str, ...]
    due_time: int | None
    weight: int
    hard_deadline: int | None = None


@dataclass(frozen=True)
class Instance:
    schema_version: int
    case_id: str
    seed: int
    split: str
    horizon: int
    resources: tuple[str, ...]
    tasks: tuple[Task, ...]
    feasibility: str
    optimal_value: int | None
    oracle_status: str | None = None


def _reject(code: str, path: str, message: str) -> None:
    raise NormalizationError(code, path, message)


def _integer(value: Any, path: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _reject("TYPE_INTEGER", path, "must be an integer (booleans are not integers here)")
    if value < low or value > high:
        _reject("RANGE_INTEGER", path, f"must be in [{low}, {high}]")
    return value


def _identifier(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _reject("TYPE_IDENTIFIER", path, "must be a non-empty string")
    return value


def normalize_instance(raw: Mapping[str, Any] | Instance) -> Instance:
    """Return a typed instance or raise NormalizationError.

    Standard bounds are 4–8 tasks, 2–3 resources, and horizon 1–12. The
    explicitly labeled stress split allows up to 12 tasks, 4 resources, and
    horizon 48. Duration and deadline bounds follow the selected horizon.
    Slots are [0, H); ending at H is valid. Missing due dates incur no penalty.
    A hand-constructed Instance receives the same validation as JSON input;
    dataclass annotations and frozen=True do not establish its validity.
    """
    if isinstance(raw, Instance):
        # Convert only actual sequences. In particular, a scalar string must
        # not become a list of resource/predecessor characters by accident.
        def sequence(value: Any) -> Any:
            return list(value) if isinstance(value, (tuple, list)) else value

        resources = sequence(raw.resources)
        tasks = sequence(raw.tasks)
        if not isinstance(resources, list):
            _reject("TYPE_LIST", "$.resources", "must be a sequence of resource ids")
        if not isinstance(tasks, list):
            _reject("TYPE_LIST", "$.tasks", "must be a sequence of Task objects")
        stress = raw.split == "stress"
        resource_max, task_max = (4, 12) if stress else (3, 8)
        horizon_max = 48 if stress else 12
        if not 2 <= len(resources) <= resource_max:
            _reject("RANGE_RESOURCES", "$.resources", f"must contain 2 through {resource_max} resources")
        if not 4 <= len(tasks) <= task_max:
            _reject("RANGE_TASKS", "$.tasks", f"must contain 4 through {task_max} tasks")
        if isinstance(raw.horizon, bool) or not isinstance(raw.horizon, int) or not 1 <= raw.horizon <= horizon_max:
            _reject("RANGE_INTEGER", "$.horizon", f"must be in [1, {horizon_max}]")
        task_records = []
        for index, task in enumerate(tasks):
            if not isinstance(task, Task):
                _reject("TYPE_OBJECT", f"$.tasks[{index}]", "must be a Task object")
            task_records.append({
                "id": task.id, "duration": task.duration,
                "eligible_resources": sequence(task.eligible_resources),
                "predecessors": sequence(task.predecessors),
                "due_time": task.due_time, "weight": task.weight,
                "hard_deadline": task.hard_deadline,
            })
        raw = {
            "schema_version": raw.schema_version, "case_id": raw.case_id,
            "seed": raw.seed, "split": raw.split, "horizon": raw.horizon,
            "resources": [{"id": rid} for rid in resources], "tasks": task_records,
            "feasibility": raw.feasibility, "optimal_value": raw.optimal_value,
            "oracle_status": raw.oracle_status,
        }
    if not isinstance(raw, Mapping):
        _reject("TYPE_OBJECT", "$", "instance must be a JSON object")
    required_fields = {"schema_version", "case_id", "seed", "split", "horizon", "resources", "tasks", "feasibility", "optimal_value"}
    missing_fields = sorted(required_fields - set(raw))
    if missing_fields:
        _reject("MISSING_FIELD", "$", f"required fields are missing: {missing_fields}")
    schema_version = _integer(raw.get("schema_version"), "$.schema_version", 1, 1)
    case_id = _identifier(raw.get("case_id"), "$.case_id")
    seed = _integer(raw.get("seed"), "$.seed", 0, 2**63 - 1)
    split = raw.get("split")
    if not isinstance(split, str) or split not in {"development", "validation", "holdout", "smoke", "stress"}:
        _reject("ENUM_SPLIT", "$.split", "must be development, validation, holdout, smoke, or stress")
    stress = split == "stress"
    max_resources, max_tasks, max_horizon = (4, 12, 48) if stress else (3, 8, 12)
    horizon = _integer(raw.get("horizon"), "$.horizon", 1, max_horizon)

    resources_raw = raw.get("resources")
    if not isinstance(resources_raw, list):
        _reject("TYPE_LIST", "$.resources", "must be a list of resource objects")
    if not 2 <= len(resources_raw) <= max_resources:
        _reject("RANGE_RESOURCES", "$.resources", f"must contain 2 through {max_resources} resources")
    resource_ids: list[str] = []
    for index, item in enumerate(resources_raw):
        path = f"$.resources[{index}]"
        if not isinstance(item, Mapping):
            _reject("TYPE_OBJECT", path, "resource must be an object")
        if set(item) != {"id"}:
            _reject("UNKNOWN_FIELD", path, "resource object must contain only id")
        rid = _identifier(item.get("id"), path + ".id")
        if rid in resource_ids:
            _reject("DUPLICATE_RESOURCE", path + ".id", f"duplicate resource id {rid!r}")
        resource_ids.append(rid)

    tasks_raw = raw.get("tasks")
    if not isinstance(tasks_raw, list):
        _reject("TYPE_LIST", "$.tasks", "must be a list of task objects")
    if not 4 <= len(tasks_raw) <= max_tasks:
        _reject("RANGE_TASKS", "$.tasks", f"must contain 4 through {max_tasks} tasks")
    task_ids: list[str] = []
    for index, item in enumerate(tasks_raw):
        path = f"$.tasks[{index}]"
        if not isinstance(item, Mapping):
            _reject("TYPE_OBJECT", path, "task must be an object")
        required_task_fields = {"id", "duration", "eligible_resources", "predecessors", "weight"}
        optional_task_fields = {"due_time", "hard_deadline"}
        if not required_task_fields <= set(item) or set(item) - required_task_fields - optional_task_fields:
            missing = sorted(required_task_fields - set(item))
            extra = sorted(set(item) - required_task_fields - optional_task_fields)
            _reject("TASK_FIELDS", path, f"missing fields: {missing}; unknown fields: {extra}")
        tid = _identifier(item.get("id"), path + ".id")
        if tid in task_ids:
            _reject("DUPLICATE_TASK", path + ".id", f"duplicate task id {tid!r}")
        task_ids.append(tid)

    known_tasks = set(task_ids)
    known_resources = set(resource_ids)
    tasks: list[Task] = []
    for index, item in enumerate(tasks_raw):
        path = f"$.tasks[{index}]"
        eligible = item.get("eligible_resources")
        if not isinstance(eligible, list):
            _reject("TYPE_LIST", path + ".eligible_resources", "must be a list of resource ids")
        if not eligible:
            _reject("EMPTY_ELIGIBILITY", path + ".eligible_resources", "at least one eligible resource is required")
        if any(not isinstance(r, str) for r in eligible):
            _reject("TYPE_IDENTIFIER", path + ".eligible_resources", "resource ids must be strings")
        if len(set(eligible)) != len(eligible):
            _reject("DUPLICATE_ELIGIBILITY", path + ".eligible_resources", "resource ids must be unique")
        unknown_resources = sorted(set(eligible) - known_resources)
        if unknown_resources:
            _reject("UNKNOWN_RESOURCE", path + ".eligible_resources", f"unknown resource ids: {unknown_resources}")

        predecessors = item.get("predecessors")
        if not isinstance(predecessors, list):
            _reject("TYPE_LIST", path + ".predecessors", "must be a list of task ids")
        if any(not isinstance(p, str) for p in predecessors):
            _reject("TYPE_IDENTIFIER", path + ".predecessors", "predecessor ids must be strings")
        if len(set(predecessors)) != len(predecessors):
            _reject("DUPLICATE_PREDECESSOR", path + ".predecessors", "predecessor ids must be unique")
        tid = item["id"]
        if tid in predecessors:
            _reject("SELF_PREDECESSOR", path + ".predecessors", "a task cannot precede itself")
        unknown_tasks = sorted(set(predecessors) - known_tasks)
        if unknown_tasks:
            _reject("UNKNOWN_TASK", path + ".predecessors", f"unknown predecessor ids: {unknown_tasks}")

        tasks.append(Task(
            id=tid,
            duration=_integer(item.get("duration"), path + ".duration", 1, horizon),
            eligible_resources=tuple(eligible),
            predecessors=tuple(predecessors),
            due_time=None if item.get("due_time") is None else _integer(item["due_time"], path + ".due_time", 0, horizon),
            weight=_integer(item.get("weight"), path + ".weight", 1, 10),
            hard_deadline=None if item.get("hard_deadline") is None else _integer(item["hard_deadline"], path + ".hard_deadline", 0, horizon),
        ))

    # A cycle is a structural contradiction, distinct from a valid scheduling
    # instance that is infeasible because of resource or horizon constraints.
    pending = {task.id: set(task.predecessors) for task in tasks}
    completed: set[str] = set()
    while pending:
        ready = sorted(tid for tid, preds in pending.items() if preds <= completed)
        if not ready:
            _reject("PRECEDENCE_CYCLE", "$.tasks", "precedence graph contains a cycle")
        for tid in ready:
            completed.add(tid)
            del pending[tid]

    feasibility = raw.get("feasibility")
    if not isinstance(feasibility, str) or feasibility not in {"FEASIBLE", "INFEASIBLE", "UNKNOWN"}:
        _reject("ENUM_FEASIBILITY", "$.feasibility", "must be FEASIBLE, INFEASIBLE, or UNKNOWN")
    optimal_value = raw.get("optimal_value")
    if optimal_value is not None:
        optimal_value = _integer(optimal_value, "$.optimal_value", 0, 2**63 - 1)
    if feasibility == "INFEASIBLE" and optimal_value is not None:
        _reject("CONTRADICTORY_OPTIMUM", "$.optimal_value", "infeasible instances cannot have a finite optimum")
    oracle_status = raw.get("oracle_status")
    if oracle_status is not None and (not isinstance(oracle_status, str) or oracle_status not in {"OPTIMAL", "PROVEN_INFEASIBLE", "UNKNOWN_BUDGET"}):
        _reject("ENUM_ORACLE_STATUS", "$.oracle_status", "must be OPTIMAL, PROVEN_INFEASIBLE, or UNKNOWN_BUDGET")
    if oracle_status == "OPTIMAL" and optimal_value is None:
        _reject("MISSING_OPTIMUM", "$.optimal_value", "OPTIMAL oracle status requires a finite optimal_value")
    if oracle_status == "OPTIMAL" and feasibility == "INFEASIBLE":
        _reject("CONTRADICTORY_ORACLE", "$.oracle_status", "an INFEASIBLE label cannot have an OPTIMAL schedule")
    if oracle_status == "PROVEN_INFEASIBLE" and optimal_value is not None:
        _reject("CONTRADICTORY_ORACLE", "$.optimal_value", "proven infeasible cases cannot have an optimal_value")
    if oracle_status == "PROVEN_INFEASIBLE" and feasibility == "FEASIBLE":
        _reject("CONTRADICTORY_ORACLE", "$.oracle_status", "a FEASIBLE label cannot be proven infeasible")
    if oracle_status == "UNKNOWN_BUDGET" and optimal_value is not None:
        _reject("CONTRADICTORY_ORACLE", "$.optimal_value", "an unproved incumbent is not an optimal_value")

    return Instance(schema_version, case_id, seed, split, horizon, tuple(resource_ids), tasks=tuple(tasks), feasibility=feasibility, optimal_value=optimal_value, oracle_status=oracle_status)
