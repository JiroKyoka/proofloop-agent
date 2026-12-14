"""Aggregate rates with explicit unknown/missing denominators."""
import csv
import json
import tempfile
import unittest
from pathlib import Path

from src.reporter import summarize, percentile, write_reports
from src.evaluator import paired_seed_differences


def row(**extra):
    base = {"condition": "B2_mock_loop", "split": "holdout", "oracle_status": "OPTIMAL", "first_pass": False, "final_pass": False, "first_plan_submitted": True, "first_plan_valid": False, "plan_submitted": True, "final_plan_valid": False, "recognized_infeasible": False, "objective_gap": None, "repair_success": False, "repair_rounds": 0, "latency_seconds": 0.001, "nodes": 1, "api_calls": 0, "parse_tp": 1, "parse_fp": 1, "parse_fn": 1, "parse_unparseable": False, "total_tokens": None, "failure_category": "wrong_value"}
    base.update(extra); return base


class ReporterTests(unittest.TestCase):
    def test_micro_not_macro_and_plan_not_infeasible_denominator(self):
        rows = [row(parse_tp=1, parse_fp=0, parse_fn=0, first_pass=True, final_pass=True, first_plan_valid=True, final_plan_valid=True, objective_gap=0.1),
                row(parse_tp=0, parse_fp=9, parse_fn=9, oracle_status="PROVEN_INFEASIBLE", first_pass=True, final_pass=True, plan_submitted=False, first_plan_submitted=False, recognized_infeasible=True),
                row(parse_tp=0, parse_fp=0, parse_fn=0, oracle_status="UNKNOWN_BUDGET", plan_submitted=False, first_plan_submitted=False)]
        metric = summarize(rows)[0]
        self.assertAlmostEqual(metric["parse_f1"], 0.1)
        self.assertAlmostEqual(metric["first_pass_rate"], 2 / 3)
        self.assertEqual(metric["first_checker_pass_rate"], 1.0)
        self.assertEqual(metric["mean_objective_gap"], 0.1)
        self.assertEqual(metric["known_infeasible_identification_rate"], 1.0)
        self.assertEqual(metric["unknown_budget_count"], 1)
        self.assertIsNone(metric["tokens_per_success"])

    def test_missing_tokens_never_treated_as_zero(self):
        metric = summarize([row(total_tokens=5, final_pass=True), row(total_tokens=None)])[0]
        self.assertIsNone(metric["tokens_per_success"])
        self.assertEqual(metric["token_missing_count"], 1)
        self.assertIsNone(percentile([], .95))
        self.assertEqual(percentile([1, 2, 3], .95), 3)

    def test_report_has_missing_optimal_plan_denominators(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            write_reports([row(), row(final_plan_valid=True, final_pass=True, objective_gap=0.0)], out, metadata={"mode": "mock_driven_not_real_model"})
            with (out / "denominators.csv").open() as handle:
                gap = next(r for r in csv.DictReader(handle) if r["metric"] == "objective_gap")
            self.assertEqual(gap["n_optimal"], "2")
            self.assertEqual(gap["denominator"], "1")
            self.assertEqual(gap["missing"], "1")
            self.assertIn("not real-model", (out / "comparison.md").read_text())
            self.assertEqual(json.loads((out / "manifest.json").read_text())["row_count"], 2)

    def test_paired_seed_gap_reports_eligible_and_missing_denominators(self):
        rows = []
        for condition in ("B2_mock_loop", "B3_mock_skills"):
            rows.extend([
                {"condition": condition, "split": "validation", "seed": 7,
                 "repeat": 0, "template_id": "a", "oracle_status": "PROVEN_INFEASIBLE",
                 "final_pass": True, "objective_gap": None},
                {"condition": condition, "split": "validation", "seed": 7,
                 "repeat": 0, "template_id": "b", "oracle_status": "OPTIMAL",
                 "final_pass": True, "objective_gap": 0.0},
                {"condition": condition, "split": "validation", "seed": 7,
                 "repeat": 0, "template_id": "c", "oracle_status": "OPTIMAL",
                 "final_pass": False, "objective_gap": None},
            ])
        pair = paired_seed_differences(rows)[0]
        self.assertEqual(pair["n"], 3)
        self.assertEqual(pair["b2_gap_eligible"], 2)
        self.assertEqual(pair["b2_gap_denominator"], 1)
        self.assertEqual(pair["b2_gap_missing"], 1)
        self.assertEqual(pair["b3_gap_eligible"], 2)
        self.assertEqual(pair["b3_gap_denominator"], 1)
        self.assertEqual(pair["b3_gap_missing"], 1)


if __name__ == "__main__": unittest.main()
