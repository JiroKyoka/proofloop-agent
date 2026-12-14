"""Exhaustive and randomized cross-checks for the exact scheduler."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import random
import subprocess
import sys
import unittest
from unittest.mock import patch

from src.checker import check_schedule
from src.constraint_normalizer import NormalizationError, normalize_instance
from src.exhaustive_oracle import exhaustive_oracle
from src.greedy_baseline import earliest_deadline_first
from src.solver import solve


def _random_case(seed: int) -> dict:
    rng = random.Random(seed)
    horizon = rng.choice((3, 4))
    resource_ids = ("R1", "R2")
    task_ids = tuple(f"T{i + 1}" for i in range(4))
    tasks = []
    for index, task_id in enumerate(task_ids):
        eligible = [rid for rid in resource_ids if rng.random() < 0.65]
        if not eligible:
            eligible = [rng.choice(resource_ids)]
        predecessors = [prior for prior in task_ids[:index] if rng.random() < 0.22]
        duration = rng.choice((1, 2))
        due_time = rng.choice([None, *range(horizon + 1)])
        hard_deadline = rng.choice([None, None, *range(horizon + 1)])
        tasks.append({
            "id": task_id,
            "duration": duration,
            "eligible_resources": eligible,
            "predecessors": predecessors,
            "due_time": due_time,
            "hard_deadline": hard_deadline,
            "weight": rng.randint(1, 10),
        })
    return {
        "schema_version": 1,
        "case_id": f"random-{seed}",
        "seed": seed,
        "split": "smoke",
        "horizon": horizon,
        "resources": [{"id": rid} for rid in resource_ids],
        "tasks": tasks,
        "feasibility": "UNKNOWN",
        "optimal_value": None,
    }


def _trivial_feasible_case() -> dict:
    return {
        "schema_version": 1,
        "case_id": "budget-case",
        "seed": 1,
        "split": "smoke",
        "horizon": 4,
        "resources": [{"id": "R1"}, {"id": "R2"}],
        "tasks": [
            {"id": f"T{i}", "duration": 1, "eligible_resources": ["R1", "R2"],
             "predecessors": [], "due_time": None, "hard_deadline": None, "weight": 1}
            for i in range(1, 5)
        ],
        "feasibility": "UNKNOWN",
        "optimal_value": None,
    }


def _random_feasible_case(seed: int) -> dict:
    """Construct a witness, then retain only constraints it satisfies."""
    rng = random.Random(seed)
    case = _trivial_feasible_case()
    case["seed"] = seed
    case["case_id"] = f"feasible-random-{seed}"
    loads = {"R1": 0, "R2": 0}
    witness = {}
    for task in case["tasks"]:
        duration = rng.randint(1, 2)
        rid = min(loads, key=lambda resource: (loads[resource], resource))
        start, end = loads[rid], loads[rid] + duration
        loads[rid] = end
        task["duration"] = duration
        task["eligible_resources"] = [rid]
        if rng.random() < 0.5:
            task["eligible_resources"] = ["R1", "R2"]
        task["predecessors"] = [tid for tid, completion in witness.items()
                                if completion <= start and rng.random() < 0.4]
        task["due_time"] = rng.choice([None, *range(5)])
        task["hard_deadline"] = rng.randint(end, 4) if rng.random() < 0.4 else None
        task["weight"] = rng.randint(1, 10)
        witness[task["id"]] = end
    return case


class ExhaustiveOracleTests(unittest.TestCase):
    def test_cyclic_typed_input_is_rejected_within_watchdog(self):
        # An in-process assertion alone would hang the whole suite if the
        # solver ever trusts hand-constructed dataclasses again.
        worker = '''
from dataclasses import replace
import json
from src.constraint_normalizer import NormalizationError, normalize_instance
from src.solver import solve
from tests.test_solver import _trivial_feasible_case
instance = normalize_instance(_trivial_feasible_case())
tasks = list(instance.tasks)
tasks[0] = replace(tasks[0], predecessors=(tasks[1].id,))
tasks[1] = replace(tasks[1], predecessors=(tasks[0].id,))
try:
    solve(replace(instance, tasks=tuple(tasks)), time_limit_seconds=0.01)
except NormalizationError as exc:
    print(json.dumps({"code": exc.code, "path": exc.path}))
else:
    raise AssertionError("malformed typed input was accepted")
'''
        child = subprocess.run([sys.executable, "-B", "-c", worker],
                               cwd=Path(__file__).resolve().parents[1],
                               capture_output=True, text=True, timeout=1.0,
                               check=False, env={})
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(json.loads(child.stdout),
                         {"code": "PRECEDENCE_CYCLE", "path": "$.tasks"})

    def test_all_typed_entry_points_revalidate_contract(self):
        instance = normalize_instance(_trivial_feasible_case())
        first = instance.tasks[0]
        def changed_task(**fields):
            return replace(instance, tasks=(replace(first, **fields), *instance.tasks[1:]))

        cyclic = replace(instance, tasks=(
            replace(first, predecessors=(instance.tasks[1].id,)),
            replace(instance.tasks[1], predecessors=(first.id,)),
            *instance.tasks[2:],
        ))
        malformed = [
            (cyclic, "PRECEDENCE_CYCLE"),
            (replace(instance, horizon=13), "RANGE_INTEGER"),
            (replace(instance, resources=("R1", "R1")), "DUPLICATE_RESOURCE"),
            (replace(instance, tasks=(first, *instance.tasks[1:], first)), "DUPLICATE_TASK"),
            (changed_task(duration=True), "TYPE_INTEGER"),
            (changed_task(eligible_resources=("missing",)), "UNKNOWN_RESOURCE"),
            (changed_task(predecessors=("missing",)), "UNKNOWN_TASK"),
            (changed_task(predecessors="T2"), "TYPE_LIST"),
            (replace(instance, tasks=("T1", *instance.tasks[1:])), "TYPE_OBJECT"),
        ]
        entries = [normalize_instance, solve, exhaustive_oracle,
                   earliest_deadline_first, lambda raw: check_schedule(raw, ())]
        for bad, expected_code in malformed:
            for entry in entries:
                with self.subTest(code=expected_code, entry=entry.__name__):
                    with self.assertRaises(NormalizationError) as caught:
                        entry(bad)
                    self.assertEqual(caught.exception.code, expected_code)

    def test_valid_typed_inputs_keep_schedule_and_objective(self):
        raw = _trivial_feasible_case()
        instance = normalize_instance(raw)
        self.assertEqual(normalize_instance(instance), instance)
        for entry in (solve, exhaustive_oracle, earliest_deadline_first):
            plain, typed = entry(raw), entry(instance)
            self.assertEqual(typed.status, plain.status)
            self.assertEqual(typed.objective, plain.objective)
            self.assertEqual(typed.assignments, plain.assignments)
            self.assertEqual(check_schedule(instance, typed.assignments, typed.objective),
                             check_schedule(raw, plain.assignments, plain.objective))

    def test_constructive_feasible_random_instances_match_oracle(self):
        greedy_successes = 0
        for seed in range(60):
            with self.subTest(seed=seed):
                case = _random_feasible_case(seed)
                oracle = exhaustive_oracle(case)
                result = solve(case, max_nodes=100_000, time_limit_seconds=5.0)
                self.assertEqual(result.status, "OPTIMAL")
                self.assertEqual(oracle.status, result.status)
                self.assertEqual(oracle.objective, result.objective)
                self.assertTrue(check_schedule(case, result.assignments, result.objective).valid)
                greedy = earliest_deadline_first(case)
                if greedy.status == "SCHEDULED":
                    greedy_successes += 1
                    self.assertLessEqual(result.objective, greedy.objective)
        self.assertGreater(greedy_successes, 20)

    def test_oracle_matches_solver_and_checker_on_random_small_instances(self):
        for seed in range(40):
            with self.subTest(seed=seed):
                case = _random_case(seed)
                oracle = exhaustive_oracle(case)
                result = solve(case, max_nodes=100_000, time_limit_seconds=5.0)

                self.assertIn(result.status, {"OPTIMAL", "PROVEN_INFEASIBLE"})
                self.assertEqual(result.status, oracle.status)
                self.assertEqual(result.objective, oracle.objective)
                if result.status == "PROVEN_INFEASIBLE":
                    self.assertEqual(result.assignments, ())
                    continue

                checked = check_schedule(case, result.assignments, result.objective)
                self.assertTrue(checked.valid, checked.violations)
                self.assertEqual(checked.objective, oracle.objective)
                self.assertEqual(len(result.assignments), len(case["tasks"]))

                greedy = earliest_deadline_first(case)
                if greedy.status == "SCHEDULED":
                    self.assertLessEqual(result.objective, greedy.objective)

    def test_node_budget_returns_unknown_instead_of_infeasible(self):
        result = solve(_trivial_feasible_case(), max_nodes=1, time_limit_seconds=5.0)
        self.assertEqual(result.status, "UNKNOWN_BUDGET")
        self.assertEqual(result.budget_reason, "NODE_LIMIT")

    def test_tie_break_is_reproducible(self):
        case = _trivial_feasible_case()
        first = solve(case, max_nodes=100_000, time_limit_seconds=5.0)
        second = solve(case, max_nodes=100_000, time_limit_seconds=5.0)
        self.assertEqual(first.status, second.status)
        self.assertEqual(first.objective, second.objective)
        self.assertEqual(first.assignments, second.assignments)

    def test_mocked_time_budget_returns_unknown(self):
        with patch("src.solver.perf_counter", side_effect=[10.0, 10.5, 10.5]):
            result = solve(_trivial_feasible_case(), max_nodes=100_000, time_limit_seconds=0.1)
        self.assertEqual(result.status, "UNKNOWN_BUDGET")
        self.assertEqual(result.budget_reason, "TIME_LIMIT")

    def test_time_limit_crossed_in_final_propagation_is_unknown(self):
        case = _trivial_feasible_case()
        case["tasks"][0]["hard_deadline"] = 0
        with patch("src.solver.perf_counter", side_effect=[0.0, 0.0, 0.0, 2.0]):
            result = solve(case, time_limit_seconds=1.0)
        self.assertEqual(result.status, "UNKNOWN_BUDGET")
        self.assertEqual(result.budget_reason, "TIME_LIMIT")

    def test_oracle_refuses_accidentally_large_search(self):
        with self.assertRaisesRegex(ValueError, "exceeds limit"):
            exhaustive_oracle(_trivial_feasible_case(), max_candidate_products=2)

    def test_empty_candidate_domain_short_circuits_large_prefix(self):
        case = _trivial_feasible_case()
        case["horizon"] = 12
        case["tasks"] = [
            {"id": f"T{i}", "duration": 1, "eligible_resources": ["R1", "R2"],
             "predecessors": [], "due_time": None, "hard_deadline": None, "weight": 1}
            for i in range(1, 8)
        ] + [{"id": "T8", "duration": 1, "eligible_resources": ["R1", "R2"],
              "predecessors": [], "due_time": None, "hard_deadline": 0, "weight": 1}]
        result = exhaustive_oracle(case)
        self.assertEqual(result.status, "PROVEN_INFEASIBLE")
        self.assertEqual(result.complete_schedules_checked, 0)


if __name__ == "__main__":
    unittest.main()
