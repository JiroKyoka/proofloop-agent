import json
import unittest
from pathlib import Path

from src.casegen import (canonical_json_bytes, generate_case, generate_cases,
                         generate_stress_cases, split_for_seed)
from src.constraint_normalizer import NormalizationError, normalize_instance
from src.greedy_baseline import earliest_deadline_first


class CasegenTests(unittest.TestCase):
    def test_stress_profile_is_deterministic_separate_and_solver_labeled(self):
        cases = generate_stress_cases(36)
        self.assertEqual(cases, generate_stress_cases(36))
        self.assertEqual(len({case["seed"] for case in cases}), 36)
        self.assertEqual({case["split"] for case in cases}, {"stress"})
        self.assertEqual((sum(case["oracle_status"] == "OPTIMAL" for case in cases),
                          sum(case["oracle_status"] == "PROVEN_INFEASIBLE" for case in cases)),
                         (27, 9))
        for case in cases:
            self.assertIn(len(case["tasks"]), range(9, 13))
            self.assertIn(len(case["resources"]), range(3, 5))
            self.assertGreater(case["horizon"], 12)
            self.assertNotEqual(case["oracle_status"], "UNKNOWN_BUDGET")
            normalize_instance(case)

    def test_expanded_scale_is_limited_to_stress_split(self):
        case = generate_stress_cases(1)[0]
        standard = dict(case, split="holdout")
        with self.assertRaises(NormalizationError) as caught:
            normalize_instance(standard)
        self.assertEqual(caught.exception.code, "RANGE_INTEGER")

    def test_same_seed_is_byte_identical(self):
        case = generate_case(123456)
        self.assertEqual(canonical_json_bytes(case), canonical_json_bytes(generate_case(123456)))
        self.assertIn(case["oracle_status"], {"OPTIMAL", "PROVEN_INFEASIBLE", "UNKNOWN_BUDGET"})
        self.assertEqual(case["oracle_status"] == "OPTIMAL", case["optimal_value"] is not None)
        self.assertEqual(case["original_constraints"]["case_id"], case["case_id"])

    def test_original_constraints_are_detached_from_mutable_input(self):
        case = generate_case(123456)
        source_duration = case["original_constraints"]["tasks"][0]["duration"]
        case["tasks"][0]["duration"] += 1
        self.assertEqual(case["original_constraints"]["tasks"][0]["duration"], source_duration)
        self.assertIsNot(case["resources"], case["original_constraints"]["resources"])
        self.assertEqual(case["oracle_proof"]["max_nodes"], 500_000)

    def test_large_dataset_generation_and_split_isolation(self):
        cases = generate_cases(1001, start_seed=120000)
        self.assertEqual(len(cases), 1001)
        for case in cases:
            self.assertEqual(case["split"], split_for_seed(case["seed"]))
            self.assertEqual({u["split"] for u in case["utterances"]}, {case["split"]})
            self.assertEqual(len(case["utterances"]), 3)

    def test_schema_rejects_unknown_resource_with_reason(self):
        case = generate_case(7)
        case["tasks"][0]["eligible_resources"] = ["R-UNKNOWN"]
        with self.assertRaises(NormalizationError) as caught:
            normalize_instance(case)
        self.assertEqual(caught.exception.code, "UNKNOWN_RESOURCE")
        self.assertIn("eligible_resources", caught.exception.path)

    def test_schema_rejects_type_and_unknown_predecessor(self):
        case = generate_case(17)
        case["tasks"][0]["duration"] = True
        with self.assertRaises(NormalizationError) as caught:
            normalize_instance(case)
        self.assertEqual(caught.exception.code, "TYPE_INTEGER")

        case = generate_case(18)
        case["tasks"][0]["predecessors"] = ["MISSING"]
        with self.assertRaises(NormalizationError) as caught:
            normalize_instance(case)
        self.assertEqual(caught.exception.code, "UNKNOWN_TASK")

    def test_json_schema_artifact_is_valid_json_and_records_objective(self):
        schema_path = Path(__file__).resolve().parents[1] / "src" / "schema_v1.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertIn("2 * weight_i", schema["x-objective"])

    def test_schema_rejects_cycle_and_out_of_scope_horizon(self):
        cyclic = generate_case(8)
        cyclic["tasks"][0]["predecessors"] = [cyclic["tasks"][1]["id"]]
        cyclic["tasks"][1]["predecessors"] = [cyclic["tasks"][0]["id"]]
        with self.assertRaises(NormalizationError) as caught:
            normalize_instance(cyclic)
        self.assertEqual(caught.exception.code, "PRECEDENCE_CYCLE")

        out_of_scope = generate_case(9)
        out_of_scope["horizon"] = 13
        with self.assertRaises(NormalizationError) as caught:
            normalize_instance(out_of_scope)
        self.assertEqual(caught.exception.code, "RANGE_INTEGER")

    def test_split_is_case_seed_based(self):
        case = generate_case(30)
        repeated = generate_case(30)
        self.assertEqual(case["split"], repeated["split"])
        self.assertEqual(case["split"], "development")
        self.assertTrue(all(u["split"] == "development" for u in case["utterances"]))
        smoke_case = generate_case(900005)
        self.assertEqual(smoke_case["split"], split_for_seed(900005))
        with self.assertRaises(ValueError):
            generate_case(900005, split="holdout")

    def test_edf_order_respects_deadlines_and_precedence(self):
        case = {
            "schema_version": 1, "case_id": "edf-contract", "seed": 0,
            "split": "smoke", "horizon": 5,
            "resources": [{"id": "R1"}, {"id": "R2"}],
            "tasks": [
                {"id": "T1", "duration": 2, "eligible_resources": ["R1"], "predecessors": [], "due_time": 5, "weight": 1},
                {"id": "T2", "duration": 1, "eligible_resources": ["R1"], "predecessors": [], "due_time": 1, "weight": 1},
                {"id": "T3", "duration": 2, "eligible_resources": ["R1"], "predecessors": ["T2"], "due_time": 4, "weight": 1},
                {"id": "T4", "duration": 1, "eligible_resources": ["R2"], "predecessors": [], "due_time": 5, "weight": 1},
            ],
            "feasibility": "FEASIBLE", "optimal_value": None,
        }
        result = earliest_deadline_first(case)
        by_id = {assignment.task_id: assignment for assignment in result.assignments}
        self.assertEqual(result.status, "SCHEDULED")
        self.assertEqual((by_id["T2"].start, by_id["T2"].end), (0, 1))
        self.assertEqual((by_id["T3"].start, by_id["T3"].end), (1, 3))
        self.assertEqual((by_id["T1"].start, by_id["T1"].end), (3, 5))
        self.assertEqual(by_id["T4"].resource_id, "R2")
        self.assertEqual(result.objective, 10)

    def test_edf_schedules_feasible_case_and_reports_overload(self):
        feasible = next(generate_case(seed) for seed in range(900000, 900030)
                        if generate_case(seed)["feasibility"] == "FEASIBLE")
        result = earliest_deadline_first(feasible)
        self.assertEqual(result.status, "SCHEDULED")
        self.assertEqual(len(result.assignments), len(feasible["tasks"]))
        self.assertIsNotNone(result.objective)

        infeasible = next(generate_case(seed) for seed in range(900000, 900030)
                          if generate_case(seed)["feasibility"] == "INFEASIBLE")
        result = earliest_deadline_first(infeasible)
        self.assertEqual(result.status, "FAILED")
        self.assertTrue(result.failure_reason.startswith("HORIZON_EXCEEDED:"))


if __name__ == "__main__":
    unittest.main()
