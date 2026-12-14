import copy
import json
import random
import tempfile
import unittest
from pathlib import Path

from src.checker import check_schedule
from src.final_evaluator import constraints_sha256, evaluate_manifest, evaluate_solution_record


def make_case():
    return {
        "schema_version": 1,
        "case_id": "checker-contract",
        "seed": 1,
        "split": "development",
        "horizon": 8,
        "resources": [{"id": "R1"}, {"id": "R2"}],
        "tasks": [
            {"id": "T1", "duration": 2, "eligible_resources": ["R1"], "predecessors": [], "due_time": 1, "weight": 1},
            {"id": "T2", "duration": 1, "eligible_resources": ["R1"], "predecessors": ["T1"], "due_time": 8, "weight": 2},
            {"id": "T3", "duration": 1, "eligible_resources": ["R2"], "predecessors": [], "due_time": 3, "weight": 1},
            {"id": "T4", "duration": 1, "eligible_resources": ["R2"], "predecessors": [], "due_time": None, "weight": 1},
        ],
        "feasibility": "UNKNOWN",
        "optimal_value": None,
    }


def make_schedule():
    return [
        {"task_id": "T1", "resource_id": "R1", "start": 0, "end": 2},
        {"task_id": "T2", "resource_id": "R1", "start": 2, "end": 3},
        {"task_id": "T3", "resource_id": "R2", "start": 0, "end": 1},
        {"task_id": "T4", "resource_id": "R2", "start": 1, "end": 2},
    ]


class Assignment:
    def __init__(self, task_id, resource_id, start, end):
        self.task_id = task_id
        self.resource_id = resource_id
        self.start = start
        self.end = end


class CheckerTests(unittest.TestCase):
    def test_randomized_injected_violations_are_each_caught(self):
        for seed in range(80):
            rng = random.Random(seed)
            case, schedule = make_case(), make_schedule()
            # Translate the two valid chains through the horizon, varying
            # their costs, soft due dates and task weights deterministically.
            offset = rng.randrange(4)
            for assignment in schedule:
                assignment["start"] += offset
                assignment["end"] += offset
            for task in case["tasks"]:
                task["weight"] = rng.randint(1, 10)
                task["due_time"] = rng.choice([None, *range(9)])
            valid = check_schedule(case, schedule)
            self.assertTrue(valid.valid, valid.violations)
            with self.subTest(seed=seed, violation="RESOURCE_OVERLAP"):
                changed = copy.deepcopy(schedule)
                changed[3]["start"] = changed[2]["start"]
                changed[3]["end"] = changed[3]["start"] + 1
                result = check_schedule(case, changed)
                self.assertIn("RESOURCE_OVERLAP", {v.code for v in result.violations})
            with self.subTest(seed=seed, violation="PRECEDENCE_ORDER"):
                changed = copy.deepcopy(schedule)
                changed[1]["start"] = schedule[0]["end"] - 1
                changed[1]["end"] = changed[1]["start"] + 1
                result = check_schedule(case, changed)
                self.assertIn("PRECEDENCE_ORDER", {v.code for v in result.violations})
            with self.subTest(seed=seed, violation="HARD_DEADLINE"):
                changed_case = copy.deepcopy(case)
                index = rng.randrange(4)
                changed_case["tasks"][index]["hard_deadline"] = schedule[index]["end"] - 1
                result = check_schedule(changed_case, schedule)
                self.assertIn("HARD_DEADLINE", {v.code for v in result.violations})
            with self.subTest(seed=seed, violation="OBJECTIVE_MISMATCH"):
                result = check_schedule(case, schedule, valid.objective + rng.randint(1, 100))
                self.assertEqual({v.code for v in result.violations}, {"OBJECTIVE_MISMATCH"})
            with self.subTest(seed=seed, violation="TIME_HORIZON"):
                changed = copy.deepcopy(schedule)
                changed[0]["start"], changed[0]["end"] = -1, 1
                result = check_schedule(case, changed)
                self.assertIn("TIME_HORIZON", {v.code for v in result.violations})

    def test_mapping_and_dataclass_records_are_accepted(self):
        case = make_case()
        mappings = make_schedule()
        result = check_schedule(case, mappings, claimed_objective=13)
        records = [Assignment(**record) for record in mappings]
        dataclass_result = check_schedule(case, records, claimed_objective=13)
        self.assertTrue(result.valid)
        self.assertTrue(dataclass_result.valid)
        self.assertEqual(result.objective, 13)
        self.assertEqual(dataclass_result.objective, 13)

    def test_soft_due_lateness_changes_cost_but_is_not_a_violation(self):
        result = check_schedule(make_case(), make_schedule(), claimed_objective=13)
        self.assertTrue(result.valid)
        t1 = next(item for item in result.cost_breakdown if item.task_id == "T1")
        self.assertEqual(t1.completion_time, 2)
        self.assertEqual(t1.soft_lateness, 1)
        self.assertEqual(t1.base_cost, 2)
        self.assertEqual(t1.tardiness_cost, 2)
        self.assertEqual(t1.total_cost, 4)

    def test_omitted_soft_due_means_no_tardiness_cost(self):
        case = make_case()
        case["tasks"][3].pop("due_time")
        result = check_schedule(case, make_schedule(), claimed_objective=13)
        self.assertTrue(result.valid)
        t4 = next(item for item in result.cost_breakdown if item.task_id == "T4")
        self.assertIsNone(t4.due_time)
        self.assertEqual(t4.tardiness_cost, 0)
        t4 = next(item for item in result.cost_breakdown if item.task_id == "T4")
        self.assertIsNone(t4.due_time)
        self.assertEqual(t4.soft_lateness, 0)
        self.assertEqual(t4.tardiness_cost, 0)

    def test_checker_recomputes_end_and_objective(self):
        schedule = make_schedule()
        schedule[0]["end"] = 7
        result = check_schedule(make_case(), schedule, claimed_objective=999)
        codes = {v.code for v in result.violations}
        self.assertIn("END_MISMATCH", codes)
        self.assertIn("OBJECTIVE_MISMATCH", codes)
        self.assertEqual(result.objective, 13)

    def test_resource_overlap_and_precedence_conflict_are_reported(self):
        schedule = make_schedule()
        schedule[1]["start"] = 0
        schedule[1]["end"] = 1
        result = check_schedule(make_case(), schedule)
        codes = {v.code for v in result.violations}
        self.assertIn("RESOURCE_OVERLAP", codes)
        self.assertIn("PRECEDENCE_ORDER", codes)
        overlap = next(v for v in result.violations if v.code == "RESOURCE_OVERLAP")
        self.assertEqual(overlap.task_ids, ("T1", "T2"))
        self.assertEqual(overlap.resource_id, "R1")

    def test_hard_deadline_is_enforced_separately_from_soft_due(self):
        case = make_case()
        case["tasks"][0]["hard_deadline"] = 1
        result = check_schedule(case, make_schedule())
        self.assertIn("HARD_DEADLINE", {v.code for v in result.violations})
        self.assertNotIn("SOFT_DEADLINE", {v.code for v in result.violations})

    def test_horizon_violation_uses_half_open_interval_bounds(self):
        schedule = make_schedule()
        schedule[0]["start"] = -1
        schedule[0]["end"] = 1
        result = check_schedule(make_case(), schedule)
        violation = next(v for v in result.violations if v.code == "TIME_HORIZON")
        self.assertEqual(violation.task_ids, ("T1",))
        self.assertEqual(violation.message, "task 'T1' occupies [-1, 1), outside [0, 8)")

    def test_violation_ids_and_order_are_stable(self):
        schedule = make_schedule()
        schedule[1]["start"] = 0
        schedule[1]["end"] = 1
        first = check_schedule(make_case(), schedule)
        second = check_schedule(make_case(), schedule)
        self.assertEqual(first.violations, second.violations)

    def test_duplicate_missing_and_ineligible_assignments_are_reported(self):
        schedule = make_schedule()
        schedule.append(dict(schedule[0]))
        schedule[-1]["resource_id"] = "R2"
        schedule.pop(2)
        result = check_schedule(make_case(), schedule)
        codes = {v.code for v in result.violations}
        self.assertIn("DUPLICATE_TASK", codes)
        self.assertIn("MISSING_TASK", codes)
        self.assertIn("RESOURCE_INELIGIBLE", codes)


class FinalEvaluatorTests(unittest.TestCase):
    def manifest(self):
        case = make_case()
        original = {key: copy.deepcopy(case[key]) for key in (
            "schema_version", "case_id", "seed", "split", "horizon", "resources", "tasks",
        )}
        return {"original_constraints": original, "constraints_sha256": constraints_sha256(original)}

    def test_hash_verified_manifest_and_solution_record(self):
        manifest = self.manifest()
        result = evaluate_solution_record(manifest, {"assignments": make_schedule(), "objective": 13})
        self.assertTrue(result.valid)
        self.assertEqual(result.case_id, "checker-contract")
        self.assertEqual(result.objective, 13)
        self.assertEqual(len(result.cost_breakdown), 4)

    def test_changed_constraints_fail_before_schedule_check(self):
        manifest = self.manifest()
        manifest["original_constraints"]["tasks"][0]["duration"] = 3
        result = evaluate_manifest(manifest, make_schedule(), 13)
        self.assertFalse(result.valid)
        self.assertEqual(result.violations[0].code, "CONSTRAINTS_HASH_MISMATCH")

    def test_manifest_path_is_supported(self):
        manifest = self.manifest()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            result = evaluate_manifest(path, make_schedule(), 13)
        self.assertTrue(result.valid)


if __name__ == "__main__":
    unittest.main()
