"""Small-instance exhaustive oracle, deliberately separate from the solver.

The oracle fixes a lexicographic topological task order and enumerates every
resource/start-time placement for each task. It is intended for tiny test cases
and independent cross-checks, not for production-sized generated instances.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import prod
from typing import Any, Mapping

from src.constraint_normalizer import Instance, normalize_instance

TARDINESS_MULTIPLIER = 2
DEFAULT_MAX_CANDIDATE_PRODUCTS = 5_000_000


@dataclass(frozen=True, order=True)
class OracleAssignment:
    task_id: str
    resource_id: str
    start: int
    end: int


@dataclass(frozen=True)
class OracleResult:
    status: str
    objective: int | None
    assignments: tuple[OracleAssignment, ...]
    complete_schedules_checked: int


def _task_cost(task: Any, completion: int) -> int:
    due = task.due_time
    tardiness = 0 if due is None else max(0, completion - due)
    return task.weight * completion + TARDINESS_MULTIPLIER * task.weight * tardiness


def _fixed_topological_order(tasks: tuple[Any, ...]) -> tuple[Any, ...]:
    """Return a deterministic lexicographic topological ordering."""
    pending = {task.id: set(task.predecessors) for task in tasks}
    by_id = {task.id: task for task in tasks}
    order: list[Any] = []
    completed: set[str] = set()
    while pending:
        ready = sorted(task_id for task_id, preds in pending.items() if preds <= completed)
        if not ready:
            raise ValueError("oracle requires an acyclic precedence graph")
        for task_id in ready:
            order.append(by_id[task_id])
            completed.add(task_id)
            del pending[task_id]
    return tuple(order)


def exhaustive_oracle(
    raw: Mapping[str, Any] | Instance,
    *,
    max_candidate_products: int = DEFAULT_MAX_CANDIDATE_PRODUCTS,
) -> OracleResult:
    """Enumerate all placements and prove the optimum for a small instance.

    The candidate-product guard prevents accidental use on large cases. Search
    order and tie handling are fixed so equal-cost optima yield stable output.
    """
    if isinstance(max_candidate_products, bool) or not isinstance(max_candidate_products, int) or max_candidate_products < 1:
        raise ValueError("max_candidate_products must be a positive integer")
    instance = normalize_instance(raw)
    tasks = tuple(instance.tasks)
    order = _fixed_topological_order(tasks)
    by_id = {task.id: task for task in tasks}

    # The upper bound counts each task's resource/time choices before conflict
    # filtering. This is conservative and cheap to compute.
    choice_counts = []
    choices: dict[str, tuple[OracleAssignment, ...]] = {}
    for task in order:
        latest_end = instance.horizon
        hard_deadline = getattr(task, "hard_deadline", None)
        if hard_deadline is not None:
            latest_end = min(latest_end, hard_deadline)
        latest_start = latest_end - task.duration
        candidates = tuple(
            OracleAssignment(task.id, resource_id, start, start + task.duration)
            for resource_id in sorted(task.eligible_resources)
            for start in range(0, latest_start + 1)
        )
        choices[task.id] = candidates
        choice_counts.append(len(candidates))
    if any(count == 0 for count in choice_counts):
        # An empty domain proves infeasibility directly. It must be handled
        # before multiplying domain sizes, because prod(..., 0) hides a large
        # prefix of otherwise enormous domains.
        return OracleResult("PROVEN_INFEASIBLE", None, (), 0)
    candidate_product = prod(choice_counts)
    if candidate_product > max_candidate_products:
        raise ValueError(
            f"oracle candidate product {candidate_product} exceeds limit {max_candidate_products}"
        )

    scheduled: dict[str, OracleAssignment] = {}
    occupied: dict[str, list[tuple[int, int, str]]] = {resource_id: [] for resource_id in instance.resources}
    best_value: int | None = None
    best_assignments: tuple[OracleAssignment, ...] = ()
    complete_schedules_checked = 0

    def visit(position: int) -> None:
        nonlocal best_value, best_assignments, complete_schedules_checked
        if position == len(order):
            complete_schedules_checked += 1
            value = sum(_task_cost(by_id[task_id], assignment.end) for task_id, assignment in scheduled.items())
            canonical = tuple(sorted(scheduled.values(), key=lambda item: item.task_id))
            if best_value is None or value < best_value:
                best_value, best_assignments = value, canonical
            return

        task = order[position]
        for candidate in choices[task.id]:
            if any(scheduled[pred].end > candidate.start for pred in task.predecessors):
                continue
            intervals = occupied[candidate.resource_id]
            if any(candidate.start < end and start < candidate.end for start, end, _ in intervals):
                continue
            scheduled[task.id] = candidate
            intervals.append((candidate.start, candidate.end, task.id))
            visit(position + 1)
            intervals.pop()
            del scheduled[task.id]

    visit(0)
    if best_value is None:
        return OracleResult("PROVEN_INFEASIBLE", None, (), complete_schedules_checked)
    return OracleResult("OPTIMAL", best_value, best_assignments, complete_schedules_checked)
