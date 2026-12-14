"""Deterministic precedence-aware earliest-deadline-first list scheduler."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.constraint_normalizer import Instance, normalize_instance

TARDINESS_MULTIPLIER = 2


@dataclass(frozen=True)
class Assignment:
    task_id: str
    resource_id: str
    start: int
    end: int


@dataclass(frozen=True)
class GreedyResult:
    status: str
    objective: int | None
    assignments: tuple[Assignment, ...]
    failure_reason: str | None


def objective_value(instance: Instance, assignments: tuple[Assignment, ...]) -> int:
    ends = {a.task_id: a.end for a in assignments}
    tasks = {task.id: task for task in instance.tasks}
    return sum(
        tasks[tid].weight * end
        + (TARDINESS_MULTIPLIER * tasks[tid].weight * max(0, end - tasks[tid].due_time)
           if tasks[tid].due_time is not None else 0)
        for tid, end in ends.items()
    )


def earliest_deadline_first(raw: dict[str, Any] | Instance) -> GreedyResult:
    instance = normalize_instance(raw)
    by_id = {task.id: task for task in instance.tasks}
    unfinished = set(by_id)
    scheduled: dict[str, Assignment] = {}
    resource_free = {rid: 0 for rid in instance.resources}

    while unfinished:
        scheduled_ids = set(scheduled)
        ready = [by_id[tid] for tid in unfinished if set(by_id[tid].predecessors) <= scheduled_ids]
        if not ready:
            return GreedyResult("FAILED", None, tuple(scheduled[k] for k in sorted(scheduled)), "NO_READY_TASK")
        task = min(ready, key=lambda t: (t.due_time is None, t.due_time or 0, t.id))
        pred_ready = max((scheduled[p].end for p in task.predecessors), default=0)
        start, rid = min((max(pred_ready, resource_free[r]), r) for r in task.eligible_resources)
        end = start + task.duration
        if end > instance.horizon:
            return GreedyResult(
                "FAILED", None, tuple(scheduled[k] for k in sorted(scheduled)),
                f"HORIZON_EXCEEDED:{task.id}:{end}>{instance.horizon}",
            )
        if task.hard_deadline is not None and end > task.hard_deadline:
            return GreedyResult(
                "FAILED", None, tuple(scheduled[k] for k in sorted(scheduled)),
                f"HARD_DEADLINE_EXCEEDED:{task.id}:{end}>{task.hard_deadline}",
            )
        scheduled[task.id] = Assignment(task.id, rid, start, end)
        resource_free[rid] = end
        unfinished.remove(task.id)

    assignments = tuple(scheduled[tid] for tid in sorted(scheduled))
    return GreedyResult("SCHEDULED", objective_value(instance, assignments), assignments, None)
