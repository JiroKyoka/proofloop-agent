"""Metric and leakage boundaries for the offline experiment."""
import copy
import csv
import gzip
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.casegen import generate_case, write_jsonl
from src.evaluator import load_cases, parsing_metrics, run, paired_seed_differences
from src.audit_results import audit, _recheck_plan
from src.final_evaluator import constraints_sha256


class ParsingMetricTests(unittest.TestCase):
    def setUp(self):
        self.gold = generate_case(100000)["original_constraints"]

    def test_identity_and_nullable_optional_field_equivalence(self):
        changed = copy.deepcopy(self.gold)
        changed["tasks"][0].setdefault("hard_deadline", None)
        self.assertEqual(parsing_metrics(self.gold, changed)["parse_f1"], 1.0)

    def test_error_counts_are_fact_level_and_duplicate_sensitive(self):
        changed = copy.deepcopy(self.gold)
        changed["tasks"][0]["duration"] += 1
        metric = parsing_metrics(self.gold, changed)
        self.assertEqual(metric["parse_fp"], 1)
        self.assertEqual(metric["parse_fn"], 1)
        self.assertEqual(metric["fields"]["duration"]["exact"], 0)
        changed = copy.deepcopy(self.gold)
        changed["tasks"].append(copy.deepcopy(changed["tasks"][0]))
        metric = parsing_metrics(self.gold, changed)
        self.assertGreater(metric["parse_fp"], 0)
        self.assertEqual(metric["parse_fn"], 0)
        self.assertEqual(parsing_metrics(self.gold, "{broken")["parse_f1"], 0.0)

    def test_bool_does_not_equal_integer_and_omitted_empty_relation_detected(self):
        changed = copy.deepcopy(self.gold)
        changed["horizon"] = True
        changed["tasks"][0].pop("predecessors")
        metric = parsing_metrics(self.gold, changed)
        self.assertEqual(metric["fields"]["horizon"]["tp"], 0)
        self.assertGreater(metric["fields"]["predecessors"]["fn"], 0)

    def test_scalar_relation_fields_do_not_match_single_item_lists(self):
        gold = copy.deepcopy(self.gold)
        gold["tasks"][0]["eligible_resources"] = ["R1"]
        gold["tasks"][1]["predecessors"] = [gold["tasks"][0]["id"]]
        changed = copy.deepcopy(gold)
        changed["tasks"][0]["eligible_resources"] = "R1"
        changed["tasks"][1]["predecessors"] = gold["tasks"][0]["id"]
        metric = parsing_metrics(gold, changed)
        self.assertEqual(metric["fields"]["eligible_resources"]["exact"], 0)
        self.assertEqual(metric["fields"]["predecessors"]["exact"], 0)
        self.assertGreater(metric["parse_fp"], 0)
        self.assertGreater(metric["parse_fn"], 0)


class DatasetBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = [generate_case(seed) for seed in range(100000, 100006)]

    def test_manifest_split_and_duplicates_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cases.jsonl"
            write_jsonl(self.cases, path)
            self.assertEqual(len(load_cases(path)), 6)
            for mutation in ("hash", "canonical", "utterance_split", "duplicate_seed"):
                cases = copy.deepcopy(self.cases)
                if mutation == "hash": cases[0]["constraints_sha256"] = "0" * 64
                elif mutation == "canonical": cases[0]["tasks"][0]["duration"] = 3
                elif mutation == "utterance_split": cases[0]["utterances"][0]["split"] = "validation"
                else: cases.append(copy.deepcopy(cases[0]))
                write_jsonl(cases, path)
                with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                    load_cases(path)

    def test_identity_independent_duplicate_is_rejected_across_splits(self):
        from src.casegen import generate_case
        first, second = generate_case(2), generate_case(3)
        self.assertNotEqual(first["split"], second["split"])
        source = copy.deepcopy(first["original_constraints"])
        source.update(case_id=second["case_id"], seed=second["seed"], split=second["split"])
        source["resources"] = list(reversed(source["resources"]))
        source["tasks"] = list(reversed(source["tasks"]))
        for task in source["tasks"]:
            task["eligible_resources"] = list(reversed(task["eligible_resources"]))
            task["predecessors"] = list(reversed(task["predecessors"]))
        second["original_constraints"] = source
        second["constraints_sha256"] = constraints_sha256(source)
        for key in ("horizon", "resources", "tasks"):
            second[key] = copy.deepcopy(source[key])
        second["feasibility"] = first["feasibility"]
        second["optimal_value"] = first["optimal_value"]
        second["oracle_status"] = first["oracle_status"]
        second["oracle_proof"] = copy.deepcopy(first["oracle_proof"])
        second["utterances"] = [dict(form, split=second["split"]) for form in first["utterances"]]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cases.jsonl"
            write_jsonl([first, second], path)
            with self.assertRaisesRegex(ValueError, "duplicate canonical constraint content"):
                load_cases(path)

    def test_full_tiny_run_freezes_before_holdout_and_never_learns_from_it(self):
        from src.skill_store import SkillStore
        from src.repair_controller import run as actual_control
        freeze = SkillStore.freeze; derive = SkillStore.derive
        state = {"frozen": False, "holdout_visits": 0}
        def tracked_freeze(store, version):
            snapshot = freeze(store, version); state["frozen"] = True; return snapshot
        def tracked_derive(store, events, version):
            self.assertFalse(state["frozen"])
            self.assertTrue(all(e["split"] == "development" for e in events))
            return derive(store, events, version)
        def tracked_control(case, *args, **kwargs):
            if case["split"] == "holdout":
                self.assertTrue(state["frozen"]); state["holdout_visits"] += 1
            return actual_control(case, *args, **kwargs)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cases.jsonl"; out = Path(directory) / "report"
            write_jsonl(self.cases, path)
            with patch.object(SkillStore, "freeze", tracked_freeze), patch.object(SkillStore, "derive", tracked_derive), patch("src.repair_controller.run", tracked_control):
                result = run(path, out, error_rates=(0.0,), error_rate=0.25)
            self.assertEqual(result["cases"], 6)
            # B1, B2, B3, B4: one visit per utterance/condition on holdout.
            holdout_n = sum(c["split"] == "holdout" for c in self.cases)
            self.assertEqual(state["holdout_visits"], holdout_n * 3 * 4)
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertEqual(manifest["real_api_calls"], 0)
            self.assertEqual(manifest["holdout_repeats"], 1)
            self.assertEqual(manifest["oracle_integrity"]["method"], "recomputed_oracle")
            self.assertEqual(manifest["oracle_integrity"]["solver_calls"], 6)
            validation = json.loads((out / "skill_validation.json").read_text())
            for metrics in validation["baseline_runs"] + validation["combined_runs"]:
                self.assertEqual(len(metrics["objective_gap_samples"]), metrics["n"])
            self.assertIn("combined_decision", validation)
            for decision in validation["candidate_decisions"] + [validation["combined_decision"]]:
                for pair, baseline, candidate in zip(decision["paired_gap_runs"],
                                                     decision["baseline_runs"],
                                                     decision["candidate_runs"]):
                    identities = lambda row: {(s["case_id"], s["seed"], s["template_id"]): s["objective_gap"]
                                              for s in row["objective_gap_samples"]
                                              if s["objective_gap"] is not None}
                    base, cand = identities(baseline), identities(candidate)
                    shared = base.keys() & cand.keys()
                    self.assertEqual(pair["paired_gap_count"], len(shared))
                    if shared:
                        self.assertAlmostEqual(pair["baseline_mean_objective_gap"],
                                               sum(base[k] for k in shared) / len(shared))
                        self.assertAlmostEqual(pair["candidate_mean_objective_gap"],
                                               sum(cand[k] for k in shared) / len(shared))
            verified = audit(out, path)
            self.assertEqual(verified["event_rows"], result["event_rows"])
            self.assertEqual(verified["solver_calls"], 6)
            self.assertTrue(verified["skill_validation_verified"])
            self.assertGreater(verified["candidate_trace_attempts"], 0)
            with gzip.open(out / "candidate_events.jsonl.gz", "rt", encoding="utf-8") as archive:
                candidate_events = [json.loads(line) for line in archive]
            self.assertTrue(candidate_events)
            for mutation in ("trace", "coverage", "gate"):
                corrupted = Path(directory) / f"corrupt-{mutation}"
                shutil.copytree(out, corrupted)
                candidate_path = corrupted / "candidate_events.jsonl.gz"
                with gzip.open(candidate_path, "rt", encoding="utf-8") as archive:
                    candidate_copy = [json.loads(line) for line in archive]
                if mutation == "trace":
                    candidate_copy[0].pop("trace", None)
                    with gzip.open(candidate_path, "wt", encoding="utf-8") as archive:
                        for item in candidate_copy:
                            archive.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
                elif mutation == "coverage":
                    with gzip.open(candidate_path, "wt", encoding="utf-8") as archive:
                        for item in candidate_copy[1:]:
                            archive.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
                else:
                    gate_path = corrupted / "skill_validation.json"
                    gate = json.loads(gate_path.read_text())
                    gate["combined_decision"]["promoted"] = not gate["combined_decision"]["promoted"]
                    gate_path.write_text(json.dumps(gate, ensure_ascii=False, sort_keys=True))
                with self.subTest(candidate_audit_mutation=mutation), self.assertRaises(ValueError):
                    audit(corrupted, path)
            with gzip.open(out / "events.jsonl.gz", "rt") as archive:
                successful = next(e for e in map(json.loads, archive) if e["row"]["final_plan_valid"])
            attempt = copy.deepcopy(successful["trace"][-1])
            case = next(c for c in self.cases if c["case_id"] == successful["row"]["case_id"])
            self.assertFalse(_recheck_plan(case, attempt))
            attempt["plan_valid"] = False
            attempt["violations"] = [{"code": "OBJECTIVE_MISMATCH", "source": "final"}]
            with self.assertRaisesRegex(ValueError, "source verdict mismatch"):
                _recheck_plan(case, attempt)
            attempt["claimed_objective"] += 1
            self.assertTrue(_recheck_plan(case, attempt))
            attempt.pop("claimed_objective")
            with self.assertRaisesRegex(ValueError, "missing solver claimed objective"):
                _recheck_plan(case, attempt)
            attempt["claimed_objective"] = None
            with self.assertRaisesRegex(ValueError, "invalid solver claimed objective"):
                _recheck_plan(case, attempt)
            attempt["assignments"][0]["end"] += 1
            attempt["claimed_objective"] = attempt["objective"]
            attempt["violations"] = []
            attempt["plan_valid"] = True
            with self.assertRaisesRegex(ValueError, "source verdict mismatch"):
                _recheck_plan(case, attempt)
            # A report changed without its event archive must fail verification.
            metrics = out / "metrics.csv"
            original_metrics = metrics.read_text()
            metrics.write_text(original_metrics.replace("B0_greedy", "altered", 1))
            with self.assertRaisesRegex(ValueError, "metrics"):
                audit(out, path)
            metrics.write_text(original_metrics)

            with gzip.open(out / "events.jsonl.gz", "rt", encoding="utf-8") as archive:
                archived = [json.loads(line) for line in archive]
            contradiction = next(event for event in archived if not event["final_pass"])
            contradiction["final_pass"] = True
            contradiction["row"]["final_pass"] = True
            with gzip.open(out / "events.jsonl.gz", "wt", encoding="utf-8") as archive:
                for event in archived:
                    archive.write(json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
            with (out / "events.csv").open(newline="", encoding="utf-8") as handle:
                csv_rows = list(csv.DictReader(handle))
                headers = list(csv_rows[0])
            csv_target = next(row for row in csv_rows
                              if row["condition"] == contradiction["condition"]
                              and row["seed"] == str(contradiction["seed"])
                              and row["template_id"] == contradiction["template_id"]
                              and row["repeat"] == str(contradiction["repeat"]))
            csv_target["final_pass"] = "True"
            with (out / "events.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=headers)
                writer.writeheader(); writer.writerows(csv_rows)
            with self.assertRaisesRegex(ValueError, "event summary differs from trace: final_pass"):
                audit(out, path)
            with self.assertRaises(FileExistsError):
                run(path, out, error_rates=(0.0,))

    def test_zero_validation_gap_completes_without_skill_promotion(self):
        cases = [generate_case(seed) for seed in range(6)]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "cases.jsonl"
            out = Path(directory) / "report"
            write_jsonl(cases, source)
            result = run(source, out, error_rates=(0.0,), error_rate=1.0)
            self.assertEqual(result["cases"], 6)
            validation = json.loads((out / "skill_validation.json").read_text())
            self.assertTrue(all(row["mean_objective_gap"] is None for row in validation["baseline_runs"]))
            self.assertTrue(all(not decision["promoted"] and not decision["objective_gap_comparable"]
                                and decision["baseline_mean_objective_gap"] is None
                                and decision["candidate_mean_objective_gap"] is None
                                for decision in validation["candidate_decisions"]))
            self.assertTrue(json.loads((out / "skills.json").read_text())["snapshot"]["sha256"])

    def test_audit_rejects_corrupt_individual_skill_evidence(self):
        cases = [generate_case(seed) for seed in range(12)]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "cases.jsonl"
            out = Path(directory) / "report"
            write_jsonl(cases, source)
            run(source, out, error_rates=(0.0,), error_rate=1.0)
            validation = json.loads((out / "skill_validation.json").read_text())
            self.assertTrue(validation["candidate_decisions"])
            clean = audit(out, source)
            self.assertTrue(clean["skill_validation_verified"])
            with gzip.open(out / "candidate_events.jsonl.gz", "rt", encoding="utf-8") as stream:
                archived = [json.loads(line) for line in stream]
            self.assertTrue(any(event["validation_group"] == "individual" for event in archived))
            for mutation in ("trace", "coverage", "gate"):
                corrupted = Path(directory) / f"individual-{mutation}"
                shutil.copytree(out, corrupted)
                candidate_path = corrupted / "candidate_events.jsonl.gz"
                with gzip.open(candidate_path, "rt", encoding="utf-8") as stream:
                    events = [json.loads(line) for line in stream]
                first = next(i for i, event in enumerate(events)
                             if event["validation_group"] == "individual")
                if mutation == "trace":
                    events[first].pop("trace", None)
                    with gzip.open(candidate_path, "wt", encoding="utf-8") as stream:
                        for event in events:
                            stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
                elif mutation == "coverage":
                    del events[first]
                    with gzip.open(candidate_path, "wt", encoding="utf-8") as stream:
                        for event in events:
                            stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
                else:
                    gate_path = corrupted / "skill_validation.json"
                    gate = json.loads(gate_path.read_text())
                    gate["candidate_decisions"][0]["promoted"] = not gate["candidate_decisions"][0]["promoted"]
                    gate_path.write_text(json.dumps(gate, ensure_ascii=False, sort_keys=True))
                with self.subTest(individual_candidate_mutation=mutation), self.assertRaises(ValueError):
                    audit(corrupted, source)

    def test_pairing_rejects_different_utterances(self):
        rows = [
            {"condition": "B2_mock_loop", "split": "holdout", "seed": 5, "repeat": 0, "template_id": "a", "final_pass": True},
            {"condition": "B3_mock_skills", "split": "holdout", "seed": 5, "repeat": 0, "template_id": "b", "final_pass": True},
        ]
        with self.assertRaises(ValueError): paired_seed_differences(rows)


if __name__ == "__main__": unittest.main()
