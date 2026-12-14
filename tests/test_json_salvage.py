"""JSON salvage boundaries using synthetic response bodies and fake credentials.

No test makes a network request or reads an actual API credential.
"""

from dataclasses import asdict
import json
import unittest
from unittest.mock import Mock, patch

from src.agent_adapter import OpenMindsAdapter, _salvage_json_object
from src.api_evaluator import _execute
from src.casegen import generate_case
from tests.test_agent_adapter import completed, event_stream, request_for


class JsonSalvageBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.case = generate_case(1)
        self.request = request_for(self.case)
        # A fabricated unit-test marker, never an actual credential.
        self.marker = "synthetic-salvage-unit-test-marker"

    def parse_response(self, text, *, complete=True):
        opener = Mock()
        event = completed(text) if complete else {
            "type": "response.output_text.done", "text": text,
        }
        opener.open.return_value = event_stream(event)
        with patch("src.agent_adapter.os.environ.get", return_value=self.marker), \
                patch("urllib.request.build_opener", return_value=opener):
            response = OpenMindsAdapter().parse(self.request)
        return response

    def test_fences_prefix_suffix_and_first_object_preserve_values(self):
        expected = {"horizon": 20, "tasks": [], "resources": []}
        encoded = json.dumps(expected)
        fence = chr(96) * 3
        samples = (
            fence + "json\n" + encoded + "\n" + fence,
            "说明文字\n" + encoded + "\n解析结束。",
            "\ufeff" + encoded,
            encoded + '\n{"horizon": 999, "tasks": []}',
        )
        for text in samples:
            with self.subTest(text=text):
                self.assertEqual(_salvage_json_object(text), expected)
                result = self.parse_response(text)
                self.assertIsNone(result.error)
                self.assertTrue(result.json_salvage_triggered)
                self.assertTrue(result.json_salvage_succeeded)
                for key, value in expected.items():
                    self.assertEqual(result.payload[key], value)

    def test_nested_trailing_commas_and_json_scalar_types_preserve_values(self):
        text = r'''{"items":[{"duration":2,"weight":0,"due_time":null,"active":true,"disabled":false,"ratio":1.25,"negative":-2,"exponent":1e3,"unicode":"任务\u4e00","literal":",} and ,]","escaped":"quote: \" and slash: \\ and brace: }",},],"empty_array":[],"empty_object":{},}'''
        expected = {
            "items": [{
                "duration": 2, "weight": 0, "due_time": None, "active": True,
                "disabled": False, "ratio": 1.25, "negative": -2,
                "exponent": 1000.0, "unicode": "任务一", "literal": ",} and ,]",
                "escaped": 'quote: " and slash: ' + chr(92) + " and brace: }",
            }],
            "empty_array": [], "empty_object": {},
        }
        actual = _salvage_json_object(text)
        self.assertEqual(actual, expected)
        # Equality alone equates booleans and integers, so verify scalar types.
        for key, value in expected["items"][0].items():
            self.assertIs(type(actual["items"][0][key]), type(value))

    def test_irrecoverable_syntax_still_returns_output_json_invalid(self):
        samples = (
            '{"tasks": [{"id": "T1"}',
            "{'tasks': []}",
            '{"tasks": [] /* comment */}',
            '{"tasks": [/* comment */]}',
            '{"tasks": [...]}',
            '{"tasks": [] "horizon": 20}',
            '{"tasks": [1,,2]}',
            '{"tasks": [,]}',
            '{,}',
            '{"tasks": [UNKNOWN]}',
            'plain text with no JSON object',
            '{"tasks": [BAD], "nested": {"horizon": 20, "tasks": []}}',
            '{"tasks": [BAD]} {"horizon": 20, "tasks": []}',
        )
        for text in samples:
            with self.subTest(text=text):
                self.assertIsNone(_salvage_json_object(text))
                result = self.parse_response(text)
                self.assertEqual(result.error, "OUTPUT_JSON_INVALID")
                self.assertTrue(result.json_salvage_triggered)
                self.assertFalse(result.json_salvage_succeeded)
                self.assertIsNone(result.payload)

    def test_valid_json_bypasses_salvage(self):
        result = self.parse_response('{"horizon":20,"tasks":[],"resources":[]}')
        self.assertIsNone(result.error)
        self.assertFalse(result.json_salvage_triggered)
        self.assertFalse(result.json_salvage_succeeded)

    def test_complete_json_in_incomplete_sse_cannot_trigger_salvage(self):
        result = self.parse_response('prefix {"horizon":20,"tasks":[],}', complete=False)
        self.assertEqual(result.error, "SSE_NOT_COMPLETED")
        self.assertIsNone(result.payload)
        self.assertFalse(result.json_salvage_triggered)
        self.assertFalse(result.json_salvage_succeeded)

    def test_unicode_escaped_secret_is_filtered_after_successful_json_recovery(self):
        escaped = "".join(chr(92) + "u" + format(ord(char), "04x") for char in self.marker)
        text = 'prefix {"tasks":[{"id":"' + escaped + '",}],} suffix'
        self.assertNotIn(self.marker, text)
        result = self.parse_response(text)
        self.assertEqual(result.error, "SECRET_IN_RESPONSE")
        self.assertIsNone(result.payload)
        self.assertTrue(result.json_salvage_triggered)
        self.assertFalse(result.json_salvage_succeeded)
        self.assertNotIn(self.marker, json.dumps(asdict(result)))

    def test_retry_wrapper_trace_and_event_keep_salvage_counts(self):
        payload = {key: self.case["original_constraints"][key]
                   for key in ("horizon", "resources", "tasks")}
        text = "prefix\n" + json.dumps(payload) + "\nsuffix"
        opener = Mock()
        opener.open.return_value = event_stream(completed(text))
        with patch("src.agent_adapter.os.environ.get", return_value=self.marker), \
                patch("urllib.request.build_opener", return_value=opener):
            event = _execute(self.case, "B1", 0, "unit-test", 0)
        self.assertNotIn("runner_error", event)
        self.assertEqual(event["http_attempts"], 1)
        self.assertEqual(event["json_salvage_triggered"], 1)
        self.assertEqual(event["json_salvage_succeeded"], 1)
        self.assertEqual(len(event["trace"]), 1)
        self.assertTrue(event["trace"][0]["json_salvage_triggered"])
        self.assertTrue(event["trace"][0]["json_salvage_succeeded"])
        self.assertEqual(event["parse_f1"], 1.0)
        self.assertTrue(event["first_pass"])
        self.assertTrue(event["final_pass"])
        self.assertTrue(event["usage_complete"])


if __name__ == "__main__":
    unittest.main()
