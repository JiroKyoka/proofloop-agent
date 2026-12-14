"""Contract regressions discovered by the S4 mutation spot check.

These examples assert public behavior, never mutation IDs or source spelling.
They use hand-written smoke instances, not development/validation/holdout data.
"""
from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from src.checker import check_schedule
from src.constraint_normalizer import NormalizationError, normalize_instance
from src.solver import solve
from tests.test_checker import make_case, make_schedule
from tests.test_solver import _trivial_feasible_case


class SolverBudgetRegressions(unittest.TestCase):
    def test_zero_node_budget_never_searches_or_returns_unearned_incumbent(self):
        result = solve(_trivial_feasible_case(), max_nodes=0, time_limit_seconds=5)
        self.assertEqual(result.status, "UNKNOWN_BUDGET")
        self.assertEqual(result.budget_reason, "NODE_LIMIT")
        self.assertEqual(result.nodes, 0)
        self.assertEqual(result.assignments, ())
        self.assertIsNone(result.objective)

    def test_exact_wall_clock_boundary_stops_before_greedy(self):
        with patch("src.solver.perf_counter", side_effect=[0.0, 0.1, 0.2, 0.2]):
            with patch("src.solver.earliest_deadline_first") as greedy:
                result = solve(_trivial_feasible_case(), time_limit_seconds=0.1)
        self.assertEqual(result.status, "UNKNOWN_BUDGET")
        self.assertEqual(result.nodes, 0)
        greedy.assert_not_called()

    def test_one_node_retains_checked_greedy_incumbent_without_claiming_optimality(self):
        case = _trivial_feasible_case()
        result = solve(case, max_nodes=1, time_limit_seconds=5)
        self.assertEqual(result.status, "UNKNOWN_BUDGET")
        self.assertEqual(result.nodes, 1)
        self.assertEqual(len(result.assignments), 4)
        self.assertTrue(check_schedule(case, result.assignments, result.objective).valid)


class CheckerBoundaryRegressions(unittest.TestCase):
    def test_boolean_start_end_and_claimed_objective_are_rejected(self):
        changes = [("start", False, "START_NOT_INTEGER"),
                   ("end", True, "END_NOT_INTEGER")]
        for field, value, expected in changes:
            with self.subTest(field=field):
                schedule = make_schedule()
                schedule[0][field] = value
                result = check_schedule(make_case(), schedule)
                self.assertFalse(result.valid)
                self.assertIn(expected, {v.code for v in result.violations})
        for claimed in (True, False, 13.0, "13"):
            with self.subTest(claimed=claimed):
                result = check_schedule(make_case(), make_schedule(), claimed)
                self.assertFalse(result.valid)
                self.assertIn("CLAIMED_OBJECTIVE_INVALID", {v.code for v in result.violations})

    def test_overlap_witness_uses_intersection_of_staggered_intervals(self):
        schedule = make_schedule()
        schedule[0].update(start=1, end=3)
        schedule[1].update(start=2, end=3)
        result = check_schedule(make_case(), schedule)
        overlaps = [v for v in result.violations if v.code == "RESOURCE_OVERLAP"]
        self.assertEqual(len(overlaps), 1)
        self.assertEqual(overlaps[0].task_ids, ("T1", "T2"))
        self.assertEqual(overlaps[0].message,
                         "tasks 'T1' and 'T2' overlap on resource 'R1' during [2, 3)")

    def test_each_missing_mapping_field_has_missing_field_violation(self):
        for field in ("task_id", "resource_id", "start", "end"):
            with self.subTest(field=field):
                schedule = make_schedule()
                del schedule[0][field]
                result = check_schedule(make_case(), schedule)
                self.assertFalse(result.valid)
                self.assertIn("ASSIGNMENT_FIELDS_MISSING", {v.code for v in result.violations})

    def test_negative_start_is_reported_without_crashing_witness_selection(self):
        schedule = make_schedule()
        schedule[0].update(start=-1, end=1)
        result = check_schedule(make_case(), schedule)
        self.assertFalse(result.valid)
        self.assertIn("TIME_HORIZON", {v.code for v in result.violations})


class BoundaryNormalizerRegressions(unittest.TestCase):
    def assert_rejected(self, case, code, path):
        with self.assertRaises(NormalizationError) as caught:
            normalize_instance(case)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(caught.exception.path, path)

    def test_accepts_integer_contract_both_endpoints(self):
        case = make_case()
        case.update(seed=0, horizon=12, feasibility="UNKNOWN", optimal_value=0)
        case["tasks"][0].update(duration=12, due_time=0, hard_deadline=12, weight=10)
        # Convert a wrongly raised validation error to a descriptive contract
        # assertion; this also distinguishes it from an import/process error.
        try:
            normalized = normalize_instance(case)
        except NormalizationError as error:
            self.fail(f"valid inclusive integer endpoints were rejected: {error.code}")
        self.assertEqual(normalized.seed, 0)
        self.assertEqual(normalized.horizon, 12)
        self.assertEqual(normalized.tasks[0].duration, 12)
        self.assertEqual(normalized.tasks[0].weight, 10)
        self.assertEqual(normalized.tasks[0].due_time, 0)
        self.assertEqual(normalized.tasks[0].hard_deadline, 12)

    def test_duplicate_resources_are_rejected_before_reference_resolution(self):
        case = make_case()
        case["resources"][1]["id"] = "R1"
        self.assert_rejected(case, "DUPLICATE_RESOURCE", "$.resources[1].id")

    def test_duplicate_resource_eligibility_is_rejected(self):
        case = make_case()
        case["tasks"][0]["eligible_resources"] = ["R1", "R1"]
        self.assert_rejected(case, "DUPLICATE_ELIGIBILITY", "$.tasks[0].eligible_resources")

    def test_duplicate_predecessors_are_rejected(self):
        case = make_case()
        case["tasks"][1]["predecessors"] = ["T1", "T1"]
        self.assert_rejected(case, "DUPLICATE_PREDECESSOR", "$.tasks[1].predecessors")

    def test_self_predecessor_keeps_specific_rejection_code(self):
        case = make_case()
        case["tasks"][0]["predecessors"] = ["T1"]
        self.assert_rejected(case, "SELF_PREDECESSOR", "$.tasks[0].predecessors")

    def test_oracle_status_and_optimum_must_agree(self):
        scenarios = [
            ({"oracle_status": "OPTIMAL", "optimal_value": None}, "MISSING_OPTIMUM", "$.optimal_value"),
            ({"oracle_status": "UNKNOWN_BUDGET", "optimal_value": 1}, "CONTRADICTORY_ORACLE", "$.optimal_value"),
            ({"oracle_status": "PROVEN_INFEASIBLE", "feasibility": "FEASIBLE"}, "CONTRADICTORY_ORACLE", "$.oracle_status"),
        ]
        for changes, code, path in scenarios:
            with self.subTest(changes=changes):
                case = make_case()
                case.update(changes)
                self.assert_rejected(case, code, path)

    def test_unknown_task_fields_are_rejected(self):
        case = copy.deepcopy(make_case())
        case["tasks"][0]["priority"] = 1
        self.assert_rejected(case, "TASK_FIELDS", "$.tasks[0]")


if __name__ == "__main__":
    unittest.main()
