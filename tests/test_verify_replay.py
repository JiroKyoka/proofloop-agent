"""Ensure replay verification cannot hide constraint or coverage changes."""
import unittest
from pathlib import Path
from unittest.mock import patch

from src.verify_replay import _records, compare_streams, strip_volatile


class ReplayVerificationTests(unittest.TestCase):
    def test_only_runtime_measurements_are_excluded(self):
        value = {"elapsed_seconds": 1.2, "time_limit_seconds": 2.0,
                 "trace": [{"adapter_seconds": 0.2, "runtime_valid": True,
                            "payload": {"due_time": 4}}]}
        self.assertEqual(strip_volatile(value), {"time_limit_seconds": 2.0,
            "trace": [{"runtime_valid": True, "payload": {"due_time": 4}}]})

    def test_cost_changes_preserve_stable_digest(self):
        result = compare_streams([{"latency_seconds": 1, "nodes": 12}],
                                 [{"latency_seconds": 2, "nodes": 12}])
        self.assertEqual(result["different_records"], 0)
        self.assertEqual(result["reference_stable_sha256"], result["replay_stable_sha256"])

    def test_nested_plan_change_is_detected(self):
        left = [{"trace": [{"assignments": [{"start": 0}]}]}]
        right = [{"trace": [{"assignments": [{"start": 1}]}]}]
        result = compare_streams(left, right)
        self.assertEqual(result["different_records"], 1)
        self.assertEqual(result["difference_samples"][0]["changed_paths"],
                         ["$.trace[0].assignments[0].start"])

    def test_extra_records_and_type_changes_are_detected(self):
        result = compare_streams([{"budget": 2}], [{"budget": 2.0}, {}])
        self.assertEqual(result["different_records"], 2)
        self.assertEqual(result["different_fields"], 2)
        self.assertEqual((result["reference_records"], result["replay_records"]), (1, 2))

    def test_frozen_snapshot_digest_is_not_excluded_with_file_digest(self):
        text = '{"sha256": "file-with-cost", "snapshot": {"sha256": "frozen-version"}}'
        with patch.object(Path, "read_text", return_value=text):
            records = list(_records(Path("skills.json")))
        self.assertEqual(records, [{"snapshot": {"sha256": "frozen-version"}}])
        other = [{"snapshot": {"sha256": "different-version"}}]
        self.assertEqual(compare_streams(records, other)["different_records"], 1)

    def test_reordered_events_are_detected(self):
        result = compare_streams([{"seed": 1}, {"seed": 2}],
                                 [{"seed": 2}, {"seed": 1}])
        self.assertEqual(result["different_records"], 2)


if __name__ == "__main__":
    unittest.main()
