"""Deterministic finite-domain branch-and-bound scheduling solver.

No external solver and no feasibility labels or known optima are used. Domains
contain every legal (resource, integer start) position. Each decision removes
resource conflicts and propagates precedence bounds in both directions.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from time import perf_counter
from typing import Any

from src.constraint_normalizer import Instance, NormalizationError, Task, normalize_instance
from src.greedy_baseline import earliest_deadline_first

DEFAULT_MAX_NODES = 500_000
DEFAULT_TIME_LIMIT_SECONDS = 2.0


@dataclass(frozen=True, order=True)
class Assignment:
    task_id: str
    resource_id: str
    start: int
    end: int


@dataclass(frozen=True)
class SolverResult:
    status: str
    objective: int | None
    assignments: tuple[Assignment, ...]
    nodes: int
    elapsed_seconds: float
    budget_reason: str | None = None


def _cost(task: Task, end: int) -> int:
    return task.weight * end + (2 * task.weight * max(0, end - task.due_time)
                                if task.due_time is not None else 0)


def solve(
    raw: dict[str, Any] | Instance, *,
    max_nodes: int = DEFAULT_MAX_NODES,
    time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS,
) -> SolverResult:
    """Prove optimality/infeasibility, or explicitly return UNKNOWN_BUDGET.

    A budget-limited result may carry a feasible incumbent. Node counts, output
    schedules and tie breaks are reproducible when the time cap is not hit;
    elapsed time and a wall-time interruption naturally depend on the machine.
    """
    if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or max_nodes < 0:
        raise ValueError("max_nodes must be a nonnegative integer")
    if (isinstance(time_limit_seconds, bool)
            or not isinstance(time_limit_seconds, (int, float))
            or not math.isfinite(time_limit_seconds) or time_limit_seconds < 0):
        raise ValueError("time_limit_seconds must be finite and nonnegative")
    started = perf_counter()
    instance = normalize_instance(raw)
    tasks = {task.id: task for task in sorted(instance.tasks, key=lambda t: t.id)}
    # A stable topological order supports forward and backward propagation.
    topo: list[str] = []
    remaining = set(tasks)
    while remaining:
        ready = sorted(tid for tid in remaining if set(tasks[tid].predecessors) <= set(topo))
        if not ready:
            raise NormalizationError("PRECEDENCE_CYCLE", "$.tasks",
                                     "precedence graph cannot make progress")
        topo.extend(ready)
        remaining.difference_update(ready)
    successors = {tid: [] for tid in tasks}
    for tid, task in tasks.items():
        for pred in task.predecessors:
            successors[pred].append(tid)

    nodes = 0
    budget_reason: str | None = None
    best_value: int | None = None
    best_assignments: tuple[Assignment, ...] = ()
    scheduled: dict[str, Assignment] = {}

    def budget_hit() -> bool:
        nonlocal budget_reason
        if nodes >= max_nodes:
            budget_reason = "NODE_LIMIT"
            return True
        if perf_counter() - started >= time_limit_seconds:
            budget_reason = "TIME_LIMIT"
            return True
        return False

    def propagate(domains: dict[str, tuple[Assignment, ...]]) -> dict[str, tuple[Assignment, ...]] | None:
        # Domains already exclude all earlier assignments; each child filters
        # the newest occupied interval before entering this propagation.
        domains = domains.copy()
        earliest_end = {tid: a.end for tid, a in scheduled.items()}
        latest_start = {tid: a.start for tid, a in scheduled.items()}
        for tid in topo:
            if tid in scheduled:
                continue
            lower = max((earliest_end[p] for p in tasks[tid].predecessors), default=0)
            domain = tuple(a for a in domains[tid] if a.start >= lower)
            if not domain:
                return None
            domains[tid] = domain
            earliest_end[tid] = min(a.end for a in domain)
        for tid in reversed(topo):
            if tid in scheduled:
                continue
            upper = min((latest_start[s] for s in successors[tid]), default=instance.horizon)
            domain = tuple(a for a in domains[tid] if a.end <= upper)
            if not domain:
                return None
            domains[tid] = domain
            latest_start[tid] = max(a.start for a in domain)
        return domains

    def visit(domains: dict[str, tuple[Assignment, ...]], fixed_cost: int) -> None:
        nonlocal nodes, best_value, best_assignments
        if budget_hit():
            return
        nodes += 1
        domains = propagate(domains)
        if domains is None:
            return
        # Every cost is monotone in completion; taking separate domain minima
        # ignores contention, hence cannot overestimate a completion's optimum.
        bound = fixed_cost + sum(_cost(tasks[tid], min(a.end for a in d)) for tid, d in domains.items())
        if best_value is not None and bound >= best_value:
            return
        if not domains:
            best_value = fixed_cost
            best_assignments = tuple(scheduled[tid] for tid in sorted(scheduled))
            return
        # MRV considers every unassigned task, including successors. Propagation
        # constrains both directions, so selecting a successor first is sound.
        tid = min(domains, key=lambda k: (len(domains[k]), k))
        for assignment in domains[tid]:
            child = {}
            for other, domain in domains.items():
                if other != tid:
                    child[other] = tuple(a for a in domain if (
                        a.resource_id != assignment.resource_id
                        or a.end <= assignment.start or a.start >= assignment.end))
            scheduled[tid] = assignment
            visit(child, fixed_cost + _cost(tasks[tid], assignment.end))
            del scheduled[tid]
            if budget_reason is not None:
                return

    if not budget_hit():
        # A deterministic feasible upper bound improves pruning and guarantees
        # the returned incumbent is no worse than a successful EDF schedule.
        greedy = earliest_deadline_first(instance)
        if greedy.status == "SCHEDULED":
            best_value = greedy.objective
            best_assignments = tuple(Assignment(a.task_id, a.resource_id, a.start, a.end) for a in greedy.assignments)
        domains = {}
        for tid, task in tasks.items():
            limit = min(instance.horizon, task.hard_deadline if task.hard_deadline is not None else instance.horizon)
            domains[tid] = tuple(Assignment(tid, rid, start, start + task.duration)
                                 for start in range(limit - task.duration + 1)
                                 for rid in sorted(task.eligible_resources))
        visit(domains, 0)
    elapsed = perf_counter() - started
    # A final propagation or leaf evaluation may cross the wall-time boundary
    # without entering another node. Enforce the cap on that path as well.
    if budget_reason is None and elapsed >= time_limit_seconds:
        budget_reason = "TIME_LIMIT"
    status = "UNKNOWN_BUDGET" if budget_reason else ("OPTIMAL" if best_value is not None else "PROVEN_INFEASIBLE")
    return SolverResult(status, best_value, best_assignments, nodes, elapsed, budget_reason)
