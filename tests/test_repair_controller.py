from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from src.agent_adapter import AdapterRequest, AdapterResponse, MockAdapter, PROMPT_VERSION
from src.casegen import generate_case
from src.final_evaluator import constraints_sha256
from src.repair_controller import _counterexamples, run


class ScriptedAdapter:
    model = "mock-scripted-test"

    def __init__(self, payloads):
        self.payloads = payloads
        self.requests = []

    def parse(self, request):
        self.requests.append(deepcopy(request))
        return AdapterResponse(deepcopy(self.payloads[min(request.round_index, len(self.payloads) - 1)]),
                               self.model, 0.0)


def simple_case():
    case = generate_case(1)
    case["tasks"] = [{"id": f"T{i}", "duration": 1, "eligible_resources": ["R1"],
                      "predecessors": [], "due_time": 4, "weight": 1} for i in range(1, 5)]
    case["resources"] = [{"id": "R1"}, {"id": "R2"}]
    case["horizon"] = 4
    case["oracle_status"], case["optimal_value"], case["feasibility"] = "OPTIMAL", 10, "FEASIBLE"
    keys = ("schema_version", "case_id", "seed", "split", "horizon", "resources", "tasks")
    case["original_constraints"] = deepcopy({k: case[k] for k in keys})
    case["constraints_sha256"] = constraints_sha256(case["original_constraints"])
    return case


class RepairControllerTests(unittest.TestCase):
    def setUp(self):
        self.case = simple_case()
        self.utterance = {"text": "visible scheduling text only", "template_id": "test-v1"}

    def test_no_error_source_verified_and_label_fields_not_trusted(self):
        forged = deepcopy(self.case)
        forged.update(case_id="forged", seed=99, split="holdout", optimal_value=-999,
                      oracle_status="PROVEN_INFEASIBLE")
        result = run(self.case, self.utterance, ScriptedAdapter([forged]))
        self.assertTrue(result["final_pass"])
        self.assertTrue(result["final_plan_valid"])
        self.assertEqual(result["objective"], 10)
        self.assertEqual(result["repair_rounds"], 0)
        self.assertIsNone(result["initial_payload"]["optimal_value"])
        self.assertEqual(result["initial_payload"]["case_id"], self.case["case_id"])
        self.assertEqual(result["prompt_version"], PROMPT_VERSION)

    def test_oracle_metadata_poison_preserves_public_context_feedback_and_trace(self):
        original = deepcopy(self.case)
        poisoned = deepcopy(self.case)
        poisoned.update(oracle_status="PROVEN_INFEASIBLE", feasibility="INFEASIBLE",
                        optimal_value=999999,
                        oracle_proof={"status": "PROVEN_INFEASIBLE", "marker": "poison-only"})

        def public_context(case):
            utterance = case["utterances"][0]
            return AdapterRequest(text=utterance["text"], case_id=case["case_id"],
                                  seed=case["seed"], split=case["split"],
                                  template_id=utterance["template_id"])

        self.assertEqual(public_context(original), public_context(poisoned))
        utterance = original["utterances"][0]
        correct = {key: deepcopy(original["original_constraints"][key])
                   for key in ("horizon", "resources", "tasks")}
        flawed = deepcopy(correct)
        flawed["tasks"][0]["due_time"] += 1

        class RepairCaptureAdapter:
            model = "mock-poison-differential"

            def __init__(self):
                self.requests = []

            def parse(self, request):
                self.requests.append(deepcopy(request))
                payload = flawed if request.round_index == 0 else correct
                return AdapterResponse(deepcopy(payload), self.model, 0.0)

        runs = []
        for case in (original, poisoned):
            adapter = RepairCaptureAdapter()
            result = run(case, utterance, adapter, max_repairs=2)
            runs.append((adapter.requests, result))

        self.assertEqual(len(runs[0][0]), 2)
        self.assertEqual(len(runs[1][0]), 2)
        for requests, _result in runs:
            self.assertEqual(public_context(original),
                             AdapterRequest(requests[0].text, requests[0].case_id, requests[0].seed,
                                            requests[0].split, requests[0].template_id))
        self.assertEqual([request.feedback for request in runs[0][0]],
                         [request.feedback for request in runs[1][0]])
        stable_trace = lambda result: [
            {key: value for key, value in attempt.items() if key != "elapsed_seconds"}
            for attempt in result["trace"]
        ]
        self.assertEqual(stable_trace(runs[0][1]), stable_trace(runs[1][1]))
        self.assertTrue(runs[0][1]["final_pass"])
        self.assertTrue(runs[1][1]["final_pass"])

    def test_original_checker_catches_wrong_duration_and_repairs_without_answers(self):
        bad = deepcopy(self.case)
        bad["tasks"][0]["duration"] = 2
        # Adding eligibility changes the Agent problem to stay feasible.
        bad["tasks"][0]["eligible_resources"] = ["R2"]
        adapter = ScriptedAdapter([bad, self.case])
        result = run(self.case, self.utterance, adapter)
        self.assertFalse(result["first_pass"])
        self.assertTrue(result["trace"][0]["runtime_valid"])
        self.assertTrue(result["final_pass"])
        self.assertTrue(result["repair_success"])
        self.assertIn("END_MISMATCH", result["violation_ids"])
        request = adapter.requests[1]
        serialized = json.dumps(request.__dict__, ensure_ascii=False)
        for forbidden in ("original_constraints", "constraints_sha256", "oracle_status", "oracle_proof"):
            self.assertNotIn(forbidden, serialized)
        self.assertTrue(request.feedback)
        for violation in request.feedback:
            self.assertNotIn("message", violation)
            self.assertNotIn("objective", violation)

    def test_equal_deadlines_conflict_with_explicit_absence_and_trigger_repair(self):
        bad = deepcopy(self.case["original_constraints"])
        bad["tasks"][0]["hard_deadline"] = bad["tasks"][0]["due_time"]
        text = ("时域长度为 4，槽编号从 0 到 3，允许任务在时刻 4 完工；资源为 R1,R2。"
                "T1：时长 1，可用资源 R1，前置任务 无，软截止 4，硬截止 无，权重 1。")
        adapter = ScriptedAdapter([bad, self.case["original_constraints"]])
        result = run(self.case, {"text": text, "template_id": "stress-test"}, adapter)
        self.assertFalse(result["first_pass"])
        self.assertEqual(result["trace"][0]["failure_category"], "deadline_field_collision")
        self.assertIn("DEADLINE_FIELD_COLLISION", result["violation_ids"])
        self.assertTrue(result["repair_success"])
        self.assertEqual(adapter.requests[1].feedback[0]["task_ids"], ["T1"])

    def test_schema_failures_have_two_repairs_and_complete_trace(self):
        adapter = ScriptedAdapter(["{bad JSON"])
        result = run(self.case, self.utterance, adapter)
        self.assertFalse(result["final_pass"])
        self.assertEqual(result["repair_rounds"], 2)
        self.assertEqual(len(result["trace"]), 3)
        self.assertEqual(len(adapter.requests), 3)
        self.assertEqual(result["failure_category"], "schema_error")
        no_feedback = run(self.case, self.utterance, adapter, max_repairs=0)
        self.assertEqual(no_feedback["repair_rounds"], 0)

    def test_false_infeasibility_stops_without_label_feedback(self):
        bad = deepcopy(self.case)
        for task in bad["tasks"]:
            task["duration"] = 2
        adapter = ScriptedAdapter([bad, self.case])
        result = run(self.case, self.utterance, adapter)
        self.assertFalse(result["final_pass"])
        self.assertFalse(result["recognized_infeasible"])
        self.assertEqual(result["failure_category"], "false_infeasibility")
        self.assertEqual(len(adapter.requests), 1)
        self.assertEqual(result["repair_rounds"], 0)
        self.assertEqual(adapter.requests[0].feedback, ())

    def test_correct_infeasibility_is_success_but_not_a_valid_plan(self):
        case = generate_case(0)
        adapter = ScriptedAdapter([case])
        result = run(case, case["utterances"][0], adapter)
        self.assertTrue(result["final_pass"])
        self.assertTrue(result["recognized_infeasible"])
        self.assertFalse(result["submitted_plan"])
        self.assertFalse(result["final_plan_valid"])
        self.assertEqual(len(adapter.requests), 1)

    def test_unknown_oracle_cannot_be_called_false_infeasibility(self):
        case = generate_case(0)
        case["oracle_status"] = "UNKNOWN_BUDGET"
        result = run(case, case["utterances"][0], ScriptedAdapter([case]))
        self.assertFalse(result["final_pass"])
        self.assertEqual(result["failure_category"], "unscored_infeasibility")
        self.assertIn("ORACLE_UNKNOWN", result["violation_ids"])
        self.assertNotIn("FALSE_INFEASIBILITY", result["violation_ids"])

    def test_resource_counterexample_only_exposes_intersection(self):
        from src.checker import CheckResult, Violation
        from src.solver import Assignment
        assignments = (Assignment("T1", "R1", 0, 1), Assignment("T2", "R1", 1, 2))
        checked = CheckResult(False, None, (Violation("RESOURCE_OVERLAP", "private message",
                                                     ("T1", "T2"), "R1"),))
        feedback = _counterexamples(checked, "final", assignments, {"T1": 3, "T2": 2})[0]
        self.assertEqual(feedback["interval"], [1, 3])
        self.assertEqual(set(feedback), {"code", "task_ids", "resource_id", "source", "interval"})

    def test_budget_exhaustion_never_turns_into_infeasibility(self):
        result = run(self.case, self.utterance, ScriptedAdapter([self.case]), max_nodes=0)
        self.assertFalse(result["final_pass"])
        self.assertEqual(result["failure_category"], "budget_exhausted")
        self.assertEqual(result["trace"][-1]["solver_status"], "UNKNOWN_BUDGET")
        self.assertFalse(result["recognized_infeasible"])

    def test_manifest_tampering_is_terminal_not_repaired(self):
        self.case["original_constraints"]["horizon"] = 3
        adapter = ScriptedAdapter([self.case])
        result = run(self.case, self.utterance, adapter)
        self.assertFalse(result["final_pass"])
        self.assertEqual(result["failure_category"], "manifest_error")
        self.assertIn("CONSTRAINTS_HASH_MISMATCH", result["violation_ids"])
        self.assertEqual(len(adapter.requests), 1)
        self.case["original_constraints"]["extra"] = True
        self.case["constraints_sha256"] = constraints_sha256(self.case["original_constraints"])
        result = run(self.case, self.utterance, ScriptedAdapter([self.case]))
        self.assertEqual(result["failure_category"], "manifest_error")
        self.assertEqual(result["repair_rounds"], 0)

    def test_runtime_and_source_must_both_pass(self):
        from src.checker import CheckResult, Violation
        broken = CheckResult(False, 10, (Violation("RESOURCE_OVERLAP", "test"),))
        with patch("src.repair_controller.check_schedule", return_value=broken):
            result = run(self.case, self.utterance, ScriptedAdapter([self.case]))
        self.assertFalse(result["final_pass"])
        self.assertEqual(result["repair_rounds"], 2)

    def test_adapter_exception_does_not_persist_exception_message(self):
        class BadAdapter:
            def parse(self, request):
                raise RuntimeError("sensitive request headers sentinel")
        result = run(self.case, self.utterance, BadAdapter())
        self.assertEqual(result["failure_category"], "adapter_error")
        self.assertNotIn("sensitive request headers sentinel", json.dumps(result))

    def test_all_mock_zero_error_templates_run_and_no_model_tokens_fabricated(self):
        case = generate_case(1)
        for utterance in case["utterances"]:
            result = run(case, utterance, MockAdapter(error_rate=0))
            self.assertTrue(result["final_pass"])
            self.assertIsNone(result["input_tokens"])
            self.assertIsNone(result["output_tokens"])
            self.assertEqual(result["api_calls"], 0)

    def test_repair_tokens_require_usage_for_every_round(self):
        class UsageAdapter(ScriptedAdapter):
            def __init__(self, payloads, usage):
                super().__init__(payloads)
                self.usage = usage

            def parse(self, request):
                response = super().parse(request)
                input_tokens, output_tokens = self.usage[request.round_index]
                return AdapterResponse(response.payload, self.model, 0.0,
                                       input_tokens, output_tokens)

        scenarios = (
            ([(0, 2), (3, 4), (5, 6)], 8, 12),
            ([(1, 2), (3, None), (5, 6)], 9, None),
            ([(None, 2), (3, 4), (5, 6)], None, 12),
        )
        for usage, expected_input, expected_output in scenarios:
            with self.subTest(usage=usage):
                adapter = UsageAdapter(["{bad JSON", "{bad JSON", self.case], usage)
                result = run(self.case, self.utterance, adapter)
                self.assertTrue(result["final_pass"])
                self.assertEqual(result["repair_rounds"], 2)
                self.assertEqual(result["input_tokens"], expected_input)
                self.assertEqual(result["output_tokens"], expected_output)
                self.assertEqual([(entry["input_tokens"], entry["output_tokens"])
                                  for entry in result["trace"]], usage)

    def test_more_than_two_repairs_rejected(self):
        for value in (3, -1, True, .5):
            with self.assertRaises(ValueError):
                run(self.case, self.utterance, ScriptedAdapter([self.case]), max_repairs=value)


if __name__ == "__main__":
    unittest.main()
