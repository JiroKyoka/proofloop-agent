"""Independent schedule validation and objective recomputation.

This module deliberately knows nothing about how a schedule was produced.  It
accepts plain mappings or assignment-like dataclass objects, then rebuilds each
completion time from the instance duration before checking any constraints.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from src.constraint_normalizer import Instance, normalize_instance


TARDINESS_MULTIPLIER = 2


@dataclass(frozen=True)
class Violation:
    """One deterministic, human-readable counterexample.

    ``code`` is the stable machine-readable violation ID. ``task_ids`` and
    ``resource_id`` identify the smallest useful witness for that violation.
    """

    code: str
    message: str
    task_ids: tuple[str, ...] = ()
    resource_id: str | None = None
    assignment_index: int | None = None


@dataclass(frozen=True)
class CheckResult:
    valid: bool
    objective: int | None
    violations: tuple[Violation, ...]
    cost_breakdown: tuple["CostBreakdown", ...] = ()


@dataclass(frozen=True)
class CostBreakdown:
    task_id: str
    completion_time: int
    due_time: int | None
    base_cost: int
    soft_lateness: int
    tardiness_cost: int
    total_cost: int


@dataclass(frozen=True)
class _CheckedAssignment:
    task_id: str
    resource_id: str
    start: int
    end: int
    index: int


def _field(record: Any, name: str) -> tuple[bool, Any]:
    if isinstance(record, Mapping):
        return name in record, record.get(name)
    try:
        return True, getattr(record, name)
    except AttributeError:
        return False, None


def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _violation(
    code: str, message: str, *, task_ids: Iterable[str] = (),
    resource_id: str | None = None, assignment_index: int | None = None,
) -> Violation:
    return Violation(code, message, tuple(task_ids), resource_id, assignment_index)


def check_schedule(
    raw: Mapping[str, Any] | Instance,
    assignments: Iterable[Any],
    claimed_objective: Any = None,
) -> CheckResult:
    """Independently validate a complete schedule and recompute its cost.

    Every assignment must expose ``task_id``, ``resource_id``, ``start``, and
    ``end``. The supplied end is checked for consistency, while all downstream
    interval and objective calculations use ``start + duration``. Due dates
    are soft objective terms; only ``hard_deadline`` creates a deadline
    violation.
    """

    if isinstance(raw, Instance):
        instance = normalize_instance(raw)
    else:
        # The immutable manifest intentionally stores only source constraints,
        # omitting labels and oracle values. Those metadata fields do not affect
        # schedule validation, so give the normalizer neutral defaults.
        normalized_raw = dict(raw)
        normalized_raw.setdefault("feasibility", "UNKNOWN")
        normalized_raw.setdefault("optimal_value", None)
        instance = normalize_instance(normalized_raw)
    task_by_id = {task.id: task for task in instance.tasks}
    resource_ids = set(instance.resources)
    violations: list[Violation] = []
    if isinstance(assignments, (str, bytes, Mapping)):
        return CheckResult(False, None, (_violation(
            "ASSIGNMENTS_NOT_ITERABLE", "assignments must be a sequence of assignment records",
        ),))
    try:
        records = list(assignments)
    except TypeError:
        return CheckResult(False, None, (_violation(
            "ASSIGNMENTS_NOT_ITERABLE", "assignments must be a sequence of assignment records",
        ),))

    checked: list[_CheckedAssignment] = []
    seen: dict[str, int] = {}
    for index, record in enumerate(records):
        has_task, task_id = _field(record, "task_id")
        has_resource, resource_id = _field(record, "resource_id")
        has_start, start = _field(record, "start")
        has_end, supplied_end = _field(record, "end")
        if not (has_task and has_resource and has_start and has_end):
            violations.append(_violation(
                "ASSIGNMENT_FIELDS_MISSING",
                f"assignment {index} must contain task_id, resource_id, start, and end",
                assignment_index=index,
            ))
        if not isinstance(task_id, str) or not task_id:
            violations.append(_violation(
                "ASSIGNMENT_TASK_ID_INVALID", f"assignment {index} has no non-empty task_id",
                assignment_index=index,
            ))
            continue
        if task_id not in task_by_id:
            violations.append(_violation(
                "UNKNOWN_TASK", f"assignment {index} refers to unknown task {task_id!r}",
                task_ids=(task_id,), assignment_index=index,
            ))
            continue
        if task_id in seen:
            violations.append(_violation(
                "DUPLICATE_TASK",
                f"task {task_id!r} appears in assignments {seen[task_id]} and {index}",
                task_ids=(task_id,), assignment_index=index,
            ))
        else:
            seen[task_id] = index

        if not isinstance(resource_id, str) or not resource_id:
            violations.append(_violation(
                "ASSIGNMENT_RESOURCE_ID_INVALID",
                f"assignment for task {task_id!r} has no non-empty resource_id",
                task_ids=(task_id,), assignment_index=index,
            ))
            resource_text = ""
        else:
            resource_text = resource_id
            if resource_id not in resource_ids:
                violations.append(_violation(
                    "UNKNOWN_RESOURCE",
                    f"task {task_id!r} uses unknown resource {resource_id!r}",
                    task_ids=(task_id,), resource_id=resource_id, assignment_index=index,
                ))
            elif resource_id not in task_by_id[task_id].eligible_resources:
                violations.append(_violation(
                    "RESOURCE_INELIGIBLE",
                    f"task {task_id!r} is not eligible for resource {resource_id!r}",
                    task_ids=(task_id,), resource_id=resource_id, assignment_index=index,
                ))

        if not _is_integer(start):
            violations.append(_violation(
                "START_NOT_INTEGER", f"task {task_id!r} start must be an integer",
                task_ids=(task_id,), assignment_index=index,
            ))
            continue
        task = task_by_id[task_id]
        actual_end = start + task.duration
        if not has_end:
            # The missing-field violation above is enough; the independently
            # reconstructed end still supports all useful checks below.
            pass
        elif not _is_integer(supplied_end):
            violations.append(_violation(
                "END_NOT_INTEGER", f"task {task_id!r} end must be an integer",
                task_ids=(task_id,), assignment_index=index,
            ))
        elif supplied_end != actual_end:
            violations.append(_violation(
                "END_MISMATCH",
                f"task {task_id!r} reports end {supplied_end}, but start + duration is {actual_end}",
                task_ids=(task_id,), assignment_index=index,
            ))

        if start < 0 or actual_end > instance.horizon:
            violations.append(_violation(
                "TIME_HORIZON",
                f"task {task_id!r} occupies [{start}, {actual_end}), outside [0, {instance.horizon})",
                task_ids=(task_id,), assignment_index=index,
            ))
        hard_deadline = getattr(task, "hard_deadline", None)
        if hard_deadline is not None and actual_end > hard_deadline:
            violations.append(_violation(
                "HARD_DEADLINE",
                f"task {task_id!r} completes at {actual_end}, after hard deadline {hard_deadline}",
                task_ids=(task_id,), assignment_index=index,
            ))
        checked.append(_CheckedAssignment(task_id, resource_text, start, actual_end, index))

    for task_id in sorted(task_by_id):
        if task_id not in seen:
            violations.append(_violation(
                "MISSING_TASK", f"task {task_id!r} has no assignment", task_ids=(task_id,),
            ))

    # Precedence is checked from recomputed completion times and only when each
    # endpoint has exactly one usable assignment.
    by_task: dict[str, list[_CheckedAssignment]] = {}
    for assignment in checked:
        by_task.setdefault(assignment.task_id, []).append(assignment)
    for task in sorted(instance.tasks, key=lambda item: item.id):
        if len(by_task.get(task.id, ())) != 1:
            continue
        successor = by_task[task.id][0]
        for predecessor_id in sorted(task.predecessors):
            predecessor_assignments = by_task.get(predecessor_id, ())
            if len(predecessor_assignments) != 1:
                continue
            predecessor = predecessor_assignments[0]
            if predecessor.end > successor.start:
                violations.append(_violation(
                    "PRECEDENCE_ORDER",
                    f"predecessor {predecessor_id!r} ends at {predecessor.end} after task {task.id!r} starts at {successor.start}",
                    task_ids=(predecessor_id, task.id),
                ))

    # Pairwise interval checks keep the counterexample minimal and deterministic.
    intervals_by_resource: dict[str, list[_CheckedAssignment]] = {}
    for assignment in checked:
        if assignment.resource_id:
            intervals_by_resource.setdefault(assignment.resource_id, []).append(assignment)
    for resource_id in sorted(intervals_by_resource):
        intervals = sorted(
            intervals_by_resource[resource_id],
            key=lambda item: (item.start, item.end, item.task_id, item.index),
        )
        for left_index, left in enumerate(intervals):
            for right in intervals[left_index + 1:]:
                if right.start >= left.end:
                    break
                if left.start < right.end and right.start < left.end:
                    pair = tuple(sorted((left.task_id, right.task_id)))
                    violations.append(_violation(
                        "RESOURCE_OVERLAP",
                        f"tasks {pair[0]!r} and {pair[1]!r} overlap on resource {resource_id!r} "
                        f"during [{max(left.start, right.start)}, {min(left.end, right.end)})",
                        task_ids=pair, resource_id=resource_id,
                    ))

    complete_unique = all(len(by_task.get(task_id, ())) == 1 for task_id in task_by_id)
    objective: int | None = None
    cost_breakdown: tuple[CostBreakdown, ...] = ()
    if complete_unique:
        costs: list[CostBreakdown] = []
        for task_id in sorted(by_task):
            assignment_list = by_task[task_id]
            task = task_by_id[task_id]
            end = assignment_list[0].end
            due_time = getattr(task, "due_time", None)
            lateness = max(0, end - due_time) if due_time is not None else 0
            base_cost = task.weight * end
            tardiness_cost = TARDINESS_MULTIPLIER * task.weight * lateness
            costs.append(CostBreakdown(
                task_id, end, due_time, base_cost, lateness, tardiness_cost,
                base_cost + tardiness_cost,
            ))
        cost_breakdown = tuple(costs)
        objective = sum(item.total_cost for item in cost_breakdown)

    if claimed_objective is not None:
        if not _is_integer(claimed_objective):
            violations.append(_violation(
                "CLAIMED_OBJECTIVE_INVALID", "claimed objective must be an integer",
            ))
        elif objective is not None and claimed_objective != objective:
            violations.append(_violation(
                "OBJECTIVE_MISMATCH",
                f"claimed objective {claimed_objective} differs from recomputed objective {objective}",
            ))

    return CheckResult(not violations, objective, tuple(violations), cost_breakdown)
