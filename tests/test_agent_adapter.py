"""Adapter regression tests: visible text, reproducible faults and safe SSE.

All credential markers in this file are fabricated test-only placeholders
(样本伪造值), never real keys. Tests replace the environment with those markers.
"""

from __future__ import annotations

import io
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import monotonic, sleep
import urllib.error
import urllib.request
import unittest
from dataclasses import asdict, replace
from unittest.mock import Mock, patch

from src.agent_adapter import (
    API_MODEL, API_URL, ERROR_CATEGORIES, AdapterRequest, MockAdapter,
    OpenMindsAdapter, StreamProtocolError, _NoRedirect, _salvage_json_object,
    parse_responses_sse,
)
from src.casegen import generate_case
from src.constraint_normalizer import normalize_instance


def request_for(case, template=0, **kwargs):
    utterance = case["utterances"][template]
    return AdapterRequest(text=utterance["text"], case_id=case["case_id"], seed=case["seed"],
                          split=case["split"], template_id=utterance["template_id"], **kwargs)


def event_stream(*events):
    return io.BytesIO(b": keepalive\n\n" + b"".join(
        ("data: " + json.dumps(event, ensure_ascii=False) + "\n\n").encode() for event in events))


def completed(text='{}', **extra):
    response = {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": text}]}], "usage": {"input_tokens": 12, "output_tokens": 34}}
    response.update(extra)
    return {"type": "response.completed", "response": response}


class MockAdapterTests(unittest.TestCase):
    def test_zero_error_reads_all_three_text_templates_not_oracle(self):
        adapter = MockAdapter(0)
        for seed in range(30):
            case = generate_case(seed)
            for template in range(3):
                with self.subTest(seed=seed, template=template):
                    response = adapter.parse(request_for(case, template))
                    self.assertIsNone(response.error)
                    self.assertEqual(response.injections, ())
                    normalized = normalize_instance(response.payload)
                    self.assertEqual(normalized.tasks, normalize_instance(case).tasks)
                    self.assertEqual(response.payload["resources"], case["resources"])
                    self.assertEqual(response.payload["horizon"], case["horizon"])
                    self.assertEqual(response.payload["feasibility"], "UNKNOWN")
                    self.assertIsNone(response.payload["optimal_value"])
                    self.assertNotIn("oracle_status", response.payload)
                    self.assertNotIn("original_constraints", response.payload)
                    self.assertIsNone(response.total_tokens)

    def test_visible_text_change_changes_parser_output(self):
        case = generate_case(8)
        request = request_for(case)
        original = MockAdapter(0).parse(request).payload
        edited = replace(request, text=request.text.replace("权重 " + str(case["tasks"][0]["weight"]), "权重 9", 1))
        self.assertNotEqual(original, MockAdapter(0).parse(edited).payload)
        self.assertEqual(MockAdapter(0).parse(edited).payload["tasks"][0]["weight"], 9)

    def test_faults_repeat_across_instances_and_nested_rates(self):
        adapter = MockAdapter(0.25, seed=31)
        high = MockAdapter(0.5, seed=31)
        requests = [request_for(generate_case(seed)) for seed in range(50)]
        faults = []
        for request in requests:
            first, second = adapter.parse(request), adapter.parse(request)
            self.assertEqual(first.payload, second.payload)
            self.assertEqual(first.injections, second.injections)
            if first.injections:
                self.assertEqual(high.parse(request).injections, first.injections)
                faults.extend(first.injections)
        self.assertTrue(faults)
        self.assertLess(len(faults), len(requests))
        self.assertNotEqual([adapter.parse(r).injections for r in requests],
                            [MockAdapter(.25, seed=32).parse(r).injections for r in requests])

    def test_each_fault_category_and_repair_has_no_reference_input(self):
        request = request_for(generate_case(20))
        for category in ERROR_CATEGORIES:
            with self.subTest(category=category):
                adapter = MockAdapter(1, enabled_errors=(category,), repair_success_rate=1)
                first = adapter.parse(request)
                self.assertEqual(first.injections, (category,))
                self.assertNotEqual(first.payload, MockAdapter(0).parse(request).payload)
                no_feedback = adapter.parse(replace(request, round_index=1))
                self.assertEqual(no_feedback.payload, first.payload)
                fixed = adapter.parse(replace(request, round_index=1, previous_output=first.payload,
                                              feedback=({"code": "DURATION_MISMATCH", "task_ids": ["T1"]},)))
                self.assertEqual(fixed.injections, ())
                self.assertEqual(fixed.payload, MockAdapter(0).parse(request).payload)
                never_fix = MockAdapter(1, enabled_errors=(category,), repair_success_rate=0)
                self.assertEqual(never_fix.parse(replace(request, round_index=2, feedback=({"code": "X"},))).payload, first.payload)

    def test_skills_are_explicit_category_limited_and_inactive_ignored(self):
        request = request_for(generate_case(3))
        adapter = MockAdapter(1, enabled_errors=("wrong_value",))
        record = {"strategy": "reread_fields", "failure_category": "wrong_value",
                  "enabled": True, "status": "frozen"}
        self.assertEqual(adapter.parse(replace(request, skills=(record,))).injections, ())
        for record in ({**record, "enabled": False}, {**record, "status": "candidate"},
                       {**record, "failure_category": "schema_error"}, {**record, "strategy": "execute"},
                       {**record, "applicable_conditions": {"template_ids": ["other_template"]}},
                       {**record, "applicable_conditions": {"schema_version": 2}}):
            self.assertEqual(adapter.parse(replace(request, skills=(record,))).injections, ("wrong_value",))

    def test_invalid_configuration_and_unknown_text(self):
        for probability in (-1, 2, float("nan"), True):
            with self.assertRaises(ValueError):
                MockAdapter(probability)
            with self.assertRaises(ValueError):
                MockAdapter(repair_success_rate=probability)
        with self.assertRaises(ValueError):
            MockAdapter(enabled_errors=("unknown",))
        request = request_for(generate_case(0))
        self.assertEqual(MockAdapter(0).parse(replace(request, text="no synthetic template")).error,
                         "MOCK_TEXT_UNSUPPORTED")


class StreamTests(unittest.TestCase):
    def test_delta_done_completed_are_not_duplicated(self):
        stream = event_stream(
            {"type": "response.output_text.delta", "delta": '{"horizon":'},
            {"type": "response.output_text.delta", "delta": '12}'},
            {"type": "response.output_text.done", "text": '{"horizon":12}'},
            completed('{"horizon":12}'))
        self.assertEqual(parse_responses_sse(stream), ('{"horizon":12}', 12, 34))

    def test_completion_only_and_multiple_parts(self):
        self.assertEqual(parse_responses_sse(event_stream(completed("中文")))[0], "中文")
        stream = event_stream(
            {"type": "response.output_text.delta", "output_index": 1, "content_index": 0, "delta": "B"},
            {"type": "response.output_text.done", "output_index": 0, "content_index": 1, "text": "A1"},
            {"type": "response.output_text.done", "output_index": 0, "content_index": 0, "text": "A0"},
            {"type": "response.completed", "response": {"status": "completed"}})
        self.assertEqual(parse_responses_sse(stream), ("A0A1B", None, None))

    def test_explicit_completed_output_replaces_streamed_draft(self):
        draft = {"type": "response.output_text.delta", "delta": "draft text"}
        self.assertEqual(parse_responses_sse(event_stream(draft, completed("final text")))[0],
                         "final text")
        for final_output in ([], [{"type": "message", "content": [
                {"type": "refusal", "refusal": "declined"}]}]):
            with self.subTest(output=final_output):
                stream = event_stream(draft, completed(output=final_output))
                with self.assertRaisesRegex(StreamProtocolError, "MISSING_OUTPUT_TEXT"):
                    parse_responses_sse(stream)

    def test_sse_event_name_multiline_and_eof_event(self):
        data = ('event: response.completed\ndata: {"response":\n'
                'data: {"output_text":"{}"}}').encode()
        self.assertEqual(parse_responses_sse(io.BytesIO(data)), ("{}", None, None))

    def test_completed_is_terminal_without_waiting_for_connection_close(self):
        stream = event_stream(completed("{}"))
        original_readline = stream.readline

        def read_or_fail(size):
            data = original_readline(size)
            if not data:
                raise AssertionError("read beyond completed event")
            return data

        stream.readline = read_or_fail
        self.assertEqual(parse_responses_sse(stream), ("{}", 12, 34))

    def test_truncated_and_failed_streams_are_rejected(self):
        streams = [
            event_stream({"type": "response.output_text.done", "text": "{}"}),
            io.BytesIO(b"data: [DONE]\n\n"),
            event_stream(completed("{}", status="incomplete")),
            event_stream({"type": "response.failed", "error": "private details"}),
            event_stream({"type": "error", "message": "private details"}),
            io.BytesIO(b"data: broken json\n\n"),
        ]
        for stream in streams:
            with self.assertRaises(StreamProtocolError) as error:
                parse_responses_sse(stream)
            self.assertNotIn("private details", str(error.exception))

    def test_size_limit_and_invalid_token_counts(self):
        with self.assertRaisesRegex(StreamProtocolError, "SSE_SIZE_LIMIT"):
            parse_responses_sse(event_stream(completed("{}")), max_response_bytes=2)
        result = parse_responses_sse(event_stream(completed("{}", usage={"input_tokens": True, "output_tokens": -2})))
        self.assertEqual(result, ("{}", None, None))

    def test_total_deadline_stops_keepalive_stream(self):
        class KeepAliveHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for _ in range(100):
                    try:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                    except OSError:
                        break
                    sleep(0.02)

        server = ThreadingHTTPServer(("127.0.0.1", 0), KeepAliveHandler)
        server.daemon_threads = True
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        marker = "unit-test-secret-placeholder"
        timeout = 0.1
        try:
            with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                    patch("src.agent_adapter.API_URL", f"http://127.0.0.1:{server.server_port}"):
                started = monotonic()
                result = OpenMindsAdapter(timeout=timeout).parse(
                    AdapterRequest("synthetic test", "timeout-test", 1, "smoke", "keepalive"))
                elapsed = monotonic() - started
            self.assertEqual(result.error, "TOTAL_TIMEOUT")
            self.assertLess(elapsed, timeout * 4)
            self.assertNotIn(marker, json.dumps(asdict(result)))
        finally:
            server.shutdown()
            server.server_close()


class OpenMindsTests(unittest.TestCase):
    def setUp(self):
        self.request = request_for(generate_case(0))

    def test_missing_key_never_makes_a_call(self):
        with patch.dict("os.environ", {}, clear=True), patch("urllib.request.build_opener") as build:
            result = OpenMindsAdapter().parse(self.request)
        self.assertEqual(result.error, "API_KEY_MISSING")
        build.assert_not_called()

    def test_request_headers_body_identity_usage_and_allowlisted_log(self):
        # Synthetic test-only marker: not an actual credential.
        marker = "unit-test-secret-placeholder"
        opener = Mock()
        opener.open.return_value = event_stream(completed(json.dumps({"horizon": 12, "tasks": [],
            "resources": [], "case_id": "forged", "oracle_status": "OPTIMAL", "optimal_value": 0})))
        logs = []
        with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                patch("urllib.request.build_opener", return_value=opener):
            result = OpenMindsAdapter(metrics_callback=logs.append).parse(self.request)
        self.assertIsNone(result.error)
        self.assertEqual(result.model, API_MODEL)
        self.assertEqual(result.total_tokens, 46)
        self.assertEqual(result.payload["case_id"], self.request.case_id)
        self.assertEqual(result.payload["feasibility"], "UNKNOWN")
        self.assertNotIn("oracle_status", result.payload)
        self.assertIsNone(result.payload["optimal_value"])
        http = opener.open.call_args.args[0]
        self.assertEqual(http.full_url, API_URL)
        self.assertEqual(http.method, "POST")
        self.assertEqual(http.get_header("Authorization"), "Bearer " + marker)
        self.assertEqual(http.get_header("User-agent"), "codex_cli_rs/0.164.0")
        self.assertEqual(http.get_header("Originator"), "codex_cli_rs")
        body = json.loads(http.data)
        self.assertEqual(body["model"], API_MODEL)
        self.assertIs(body["stream"], True)
        self.assertNotIn(marker, http.data.decode())
        self.assertEqual(set(logs[0]), {"model", "elapsed_seconds", "input_tokens", "output_tokens"})
        self.assertNotIn(marker, json.dumps(asdict(result)) + json.dumps(logs))

    def test_promoted_skill_request_projection_excludes_validation_poison(self):
        api_marker = "unit-test-secret-placeholder"
        poison = {"case_id": "validation-case-poison", "objective_gap": 999.0,
                  "objective_gap_samples": [{"case_id": "validation-case-poison",
                                               "objective_gap": 999.0}],
                  "validation_marker": "validation-poison-marker"}
        skill = {"skill_id": "reread-test-v1", "version": 1,
                 "strategy": "reread_fields", "prevent_errors": ["wrong_value"],
                 "advice": "Check every stated task field.",
                 "applicable_conditions": {"schema_version": 1,
                                               "template_ids": [self.request.template_id],
                                               "validation": {"case_id": "nested-validation-poison",
                                                              "objective_gap_samples": [999.0]},
                                               "arbitrary": {"nested": {"marker": "unknown-field-poison"}}},
                 "enabled": True, "status": "frozen", "validation": poison}
        request = replace(self.request, skills=(skill,))
        opener = Mock()
        opener.open.return_value = event_stream(completed(json.dumps({"horizon": 12, "tasks": [], "resources": []})))
        with patch.dict("os.environ", {"OPENMINDS_API_KEY": api_marker}, clear=True), \
                patch("urllib.request.build_opener", return_value=opener):
            OpenMindsAdapter().parse(request)
        body = json.loads(opener.open.call_args.args[0].data)
        prompt = json.loads(body["input"][1]["content"][0]["text"])
        self.assertEqual(prompt["skills"], [{
            "strategy": "reread_fields",
            "prevent_errors": ["wrong_value"],
            "advice": "Check every stated task field.",
            "applicable_conditions": {"schema_version": 1,
                                         "template_ids": [self.request.template_id]},
        }])
        serialized = json.dumps(prompt, ensure_ascii=False)
        for forbidden in ("validation-case-poison", "objective_gap_samples",
                          "nested-validation-poison", "unknown-field-poison",
                          "validation-poison-marker", "skill_id", "enabled", "status"):
            self.assertNotIn(forbidden, serialized)
        self.assertIn("validation-case-poison", json.dumps(skill))

    def test_invalid_applicable_conditions_are_omitted_as_a_unit(self):
        from src.agent_adapter import _project_prompt_skill

        for conditions in (
            {"schema_version": True, "template_ids": [self.request.template_id]},
            {"schema_version": 1, "template_ids": [self.request.template_id, {"poison": 1}]},
            {"schema_version": 1, "template_ids": [""]},
        ):
            with self.subTest(conditions=conditions):
                projected = _project_prompt_skill({"strategy": "reread_fields",
                                                   "applicable_conditions": conditions})
                self.assertNotIn("applicable_conditions", projected)

    def test_errors_never_include_transport_auth_details_or_remote_text(self):
        marker = "unit-test-secret-placeholder"
        failures = [
            urllib.error.HTTPError(API_URL, 403, marker, {"Authorization": marker}, io.BytesIO(marker.encode())),
            urllib.error.URLError(marker),
            ValueError(marker),
            RuntimeError(marker),
        ]
        for failure in failures:
            opener = Mock()
            opener.open.side_effect = failure
            logs = []
            with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                    patch("urllib.request.build_opener", return_value=opener):
                result = OpenMindsAdapter(metrics_callback=logs.append).parse(self.request)
            self.assertIsNone(result.payload)
            self.assertIsNotNone(result.error)
            self.assertNotIn(marker, json.dumps(asdict(result)) + json.dumps(logs))

    def test_echoed_key_is_removed_and_redirects_rejected(self):
        marker = "unit-test-secret-placeholder"
        opener = Mock()
        opener.open.return_value = event_stream(completed(json.dumps({"tasks": marker})))
        with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                patch("urllib.request.build_opener", return_value=opener):
            result = OpenMindsAdapter().parse(self.request)
        self.assertEqual(result.error, "SECRET_IN_RESPONSE")
        self.assertIsNone(result.payload)
        req = urllib.request.Request(API_URL, headers={"Authorization": "Bearer " + marker})
        self.assertIsNone(_NoRedirect().redirect_request(req, None, 302, "redirect", {}, "https://different.invalid/"))

    def test_unicode_escaped_secret_in_json_is_filtered_after_decoding(self):
        marker = "unit-test-secret-placeholder"
        escaped = "".join("\\u" + format(ord(c), "04x") for c in marker)
        text = '{"tasks":[{"id":"' + escaped + '"}]}'
        self.assertNotIn(marker, text)
        opener = Mock()
        opener.open.return_value = event_stream(completed(text))
        with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                patch("urllib.request.build_opener", return_value=opener):
            result = OpenMindsAdapter().parse(self.request)
        self.assertEqual(result.error, "SECRET_IN_RESPONSE")
        self.assertIsNone(result.payload)

    def test_invalid_json_and_incomplete_stream_dont_crash(self):
        marker = "unit-test-secret-placeholder"  # fabricated test-only value
        for stream, expected in ((event_stream(completed("bad-json")), "OUTPUT_JSON_INVALID"),
                                 (event_stream({"type": "response.output_text.done", "text": "{}"}), "SSE_NOT_COMPLETED")):
            opener = Mock()
            opener.open.return_value = stream
            with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                    patch("urllib.request.build_opener", return_value=opener):
                result = OpenMindsAdapter().parse(self.request)
            self.assertEqual(result.error, expected)

    def test_json_salvage_preserves_values_for_safe_formatting(self):
        expected = {"horizon": 20, "tasks": [{"id": "T1", "note": 'brace } and quote "x"'}],
                    "resources": [{"id": "R1"}]}
        samples = (
            "~~~json\\n" + json.dumps(expected, ensure_ascii=False) + "\\n~~~",
            "Here is the object:\\n" + json.dumps(expected, ensure_ascii=False) + "\\nDone.",
            '{"horizon":20,"tasks":[{"id":"T1","note":"brace } and quote \\\"x\\\"",}],"resources":[{"id":"R1",}],}',
        )
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(_salvage_json_object(sample), expected)

    def test_json_salvage_rejects_unbalanced_or_nested_fallback(self):
        self.assertIsNone(_salvage_json_object('{"tasks":[MALFORMED],"nested":{"x":2}}'))
        self.assertIsNone(_salvage_json_object('{"tasks": [1]'))

    def test_completed_stream_malformed_json_uses_salvage_and_records_flags(self):
        marker = "unit-test-secret-placeholder"
        text = 'prefix ~~~json\\n{"horizon": 12, "tasks": [], "resources": [],}\\n~~~ suffix'
        opener = Mock()
        opener.open.return_value = event_stream(completed(text))
        with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                patch("urllib.request.build_opener", return_value=opener):
            result = OpenMindsAdapter().parse(self.request)
        self.assertIsNone(result.error)
        self.assertTrue(result.json_salvage_triggered)
        self.assertTrue(result.json_salvage_succeeded)
        self.assertEqual(result.payload["horizon"], 12)

    def test_failed_salvage_remains_output_json_invalid(self):
        marker = "unit-test-secret-placeholder"
        opener = Mock()
        opener.open.return_value = event_stream(completed('{"tasks":[MALFORMED]}'))
        with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                patch("urllib.request.build_opener", return_value=opener):
            result = OpenMindsAdapter().parse(self.request)
        self.assertEqual(result.error, "OUTPUT_JSON_INVALID")
        self.assertTrue(result.json_salvage_triggered)
        self.assertFalse(result.json_salvage_succeeded)
        self.assertIsNone(result.payload)

    def test_malformed_json_never_returns_untrusted_body_in_payload(self):
        marker = "unit-test-secret-placeholder"
        escaped = "".join("\\u" + format(ord(c), "04x") for c in marker)
        # The secret is hidden by JSON escapes, and malformed syntax prevents
        # decoding it for the normal decoded-object secret check.
        malformed = '{"tasks":"' + escaped + '",BROKEN}'
        self.assertNotIn(marker, malformed)
        opener = Mock()
        opener.open.return_value = event_stream(completed(malformed))
        logs = []
        with patch.dict("os.environ", {"OPENMINDS_API_KEY": marker}, clear=True), \
                patch("urllib.request.build_opener", return_value=opener):
            result = OpenMindsAdapter(metrics_callback=logs.append).parse(self.request)
        self.assertEqual(result.error, "OUTPUT_JSON_INVALID")
        self.assertIsNone(result.payload)
        self.assertNotIn(marker, json.dumps(asdict(result)) + json.dumps(logs))


if __name__ == "__main__":
    unittest.main()
