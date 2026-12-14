from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from src.skill_store import SkillStore, compare_validation_runs


def event(seed=1, split="development", category="constraint_omission"):
    return {"case_id": f"case-{seed}", "seed": seed, "split": split,
            "template_id": "nl_v1_a", "final_pass": True, "trace": [
                {"failure_category": category, "violations": [{"code": "MISSING_TASK"}]},
                {"failure_category": "none", "violations": []}]}


def sample_runs(rate, gaps):
    measured = [gap for gap in gaps if gap is not None]
    return [{"final_pass_rate": rate,
             "mean_objective_gap": sum(measured) / len(measured) if measured else None,
             "run_seed": s, "split": "validation", "n": len(gaps),
             "manifest_sha256": "fixture-validation-hash", "gap_count": len(measured),
             "objective_gap_samples": [
                 {"case_id": f"validation-{i}", "seed": 2 + 6 * i,
                  "template_id": "nl_v1_a", "objective_gap": gap}
                 for i, gap in enumerate(gaps)]} for s in range(3)]


def runs(rate, gap=0.0):
    return sample_runs(rate, [gap] * 20 + [None] * 10)


class SkillStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = SkillStore()
        self.skill = self.store.derive([event()], "fixture-v1")[0]

    def test_development_evidence_includes_repaired_failures_and_detaches(self):
        self.assertEqual(self.skill["evidence_seeds"], [1])
        self.assertEqual(self.skill["status"], "candidate")
        self.assertFalse(self.skill["enabled"])
        self.skill["enabled"] = True
        self.assertFalse(self.store.records[0]["enabled"])
        with self.assertRaises(ValueError):
            self.store.retrieve()

    def test_holdout_validation_and_forged_split_cannot_enter_memory(self):
        before = self.store.records
        for malicious in (event(2, "validation"), event(3, "holdout"), event(3, "development")):
            with self.assertRaises(ValueError):
                self.store.derive([event(6), malicious], "bad-v2")
            self.assertEqual(self.store.records, before)

    def test_versions_have_independent_evidence(self):
        another = self.store.derive([event(6)], "fixture-v2")[0]
        self.assertEqual(another["version"], 2)
        self.assertEqual(another["evidence_seeds"], [6])
        self.assertNotEqual(another["skill_id"], self.skill["skill_id"])

    def test_threshold_exactly_five_pp_and_no_gap_degradation(self):
        skill_id = self.skill["skill_id"]
        decision = self.store.evaluate(skill_id, runs(0.80), runs(0.85))
        self.assertTrue(decision["promoted"])
        self.assertAlmostEqual(decision["pass_rate_delta"], .05)
        self.assertFalse(self.store.evaluate(skill_id, runs(.8), runs(.8499))["enabled"])
        self.assertFalse(self.store.evaluate(skill_id, runs(.8), runs(.9, .001))["enabled"])
        self.assertFalse(self.store.evaluate(skill_id, runs(.8, None), runs(.9, None))["enabled"])

    def test_gate_uses_three_repeat_mean(self):
        candidate = runs(.9)
        candidate[0]["final_pass_rate"] = .1
        self.assertFalse(self.store.evaluate(self.skill["skill_id"], runs(.8), candidate)["enabled"])

    def test_improving_aggregate_cannot_hide_regression_on_shared_cases(self):
        baseline = sample_runs(.8, [1 / 3] * 65 + [1.] * 15 + [None] * 20)
        candidate = sample_runs(.85, [.5] * 65 + [None] * 15 + [0.] * 20)
        self.assertLess(candidate[0]["mean_objective_gap"], baseline[0]["mean_objective_gap"])
        decision = self.store.evaluate(self.skill["skill_id"], baseline, candidate)
        self.assertFalse(decision["promoted"])
        self.assertTrue(decision["objective_gap_comparable"])
        self.assertEqual(decision["paired_gap_counts"], [65] * 3)
        self.assertAlmostEqual(decision["baseline_mean_objective_gap"], 1 / 3)
        self.assertEqual(decision["candidate_mean_objective_gap"], .5)
        self.assertEqual(self.store.freeze("manifest-v1")["skills"], [])

    def test_changing_success_subset_with_improving_shared_gap_can_promote(self):
        baseline = sample_runs(.8, [.2] * 65 + [1.] * 15 + [None] * 20)
        candidate = sample_runs(.85, [.1] * 65 + [None] * 15 + [0.] * 20)
        decision = self.store.evaluate(self.skill["skill_id"], baseline, candidate)
        self.assertTrue(decision["promoted"])
        self.assertEqual(decision["paired_gap_counts"], [65] * 3)
        self.assertAlmostEqual(decision["baseline_mean_objective_gap"], .2)
        self.assertAlmostEqual(decision["candidate_mean_objective_gap"], .1)
        # The combined-skill gate uses the same public comparison function.
        self.assertEqual(compare_validation_runs(baseline, candidate), decision)

    def test_equal_gap_counts_on_disjoint_cases_are_not_comparable(self):
        baseline = sample_runs(.4, [0., 0., None, None, None])
        candidate = sample_runs(.6, [None, None, 0., 0., None])
        decision = self.store.evaluate(self.skill["skill_id"], baseline, candidate)
        self.assertFalse(decision["promoted"])
        self.assertFalse(decision["objective_gap_comparable"])
        self.assertEqual(decision["paired_gap_counts"], [0] * 3)
        self.assertTrue(all(row["reason"] == "empty_common_gap_subset"
                            for row in decision["paired_gap_runs"]))

    def test_missing_samples_cannot_promote_even_with_equal_denominators(self):
        baseline, candidate = runs(.8), runs(.9)
        del candidate[0]["objective_gap_samples"]
        decision = self.store.evaluate(self.skill["skill_id"], baseline, candidate)
        self.assertFalse(decision["promoted"])
        self.assertFalse(decision["objective_gap_comparable"])
        self.assertIsNone(decision["baseline_mean_objective_gap"])
        self.assertIsNone(decision["candidate_mean_objective_gap"])
        self.assertEqual(decision["paired_gap_runs"][0]["reason"], "missing_objective_gap_samples")

    def test_gap_samples_reject_mismatched_identities_and_false_aggregates(self):
        mutations = {
            "identity": lambda row: row["objective_gap_samples"][0].update(case_id="other-case"),
            "seed_split": lambda row: row["objective_gap_samples"][0].update(seed=3),
            "duplicate": lambda row: row["objective_gap_samples"].__setitem__(1, row["objective_gap_samples"][0]),
            "gap_count": lambda row: row.update(gap_count=21),
            "mean": lambda row: row.update(mean_objective_gap=.1),
            "missing_outcome": lambda row: row["objective_gap_samples"].pop(),
            "nonfinite": lambda row: row["objective_gap_samples"][0].update(objective_gap=float("nan")),
            "negative": lambda row: row["objective_gap_samples"][0].update(objective_gap=-.1),
        }
        for label, mutate in mutations.items():
            with self.subTest(label=label):
                candidate = runs(.9)
                mutate(candidate[0])
                before = self.store.records
                with self.assertRaises(ValueError):
                    self.store.evaluate(self.skill["skill_id"], runs(.8), candidate)
                self.assertEqual(self.store.records, before)

    def test_validation_identity_and_nonempty_denominators(self):
        skill_id = self.skill["skill_id"]
        variants = []
        duplicate = runs(.9)
        duplicate[2]["run_seed"] = 1
        variants.append(duplicate)
        empty = runs(.9)
        empty[0]["n"] = 0
        variants.append(empty)
        missing_identity = [{"final_pass_rate": .9, "mean_objective_gap": 0}] * 3
        variants.append(missing_identity)
        negative_gap = runs(.9, -.1)
        variants.append(negative_gap)
        for candidate in variants:
            with self.assertRaises(ValueError):
                self.store.evaluate(skill_id, runs(.8), candidate)
        with self.assertRaises(ValueError):
            self.store.evaluate(skill_id, runs(.8)[:2], runs(.9)[:2])
        with self.assertRaises(ValueError):
            self.store.evaluate(skill_id, runs(.8), runs(.9), split="holdout")

    def test_withdraw_before_freeze_and_frozen_version_cannot_change(self):
        skill_id = self.skill["skill_id"]
        self.store.evaluate(skill_id, runs(.8), runs(.9))
        self.store.withdraw(skill_id, "combined validation did not meet threshold")
        frozen = self.store.freeze("manifest-v1")
        self.assertEqual(frozen["skills"], [])
        self.assertEqual(self.store.retrieve(), ())
        with self.assertRaises(ValueError):
            self.store.derive([event(6)], "fixture-v2")
        with self.assertRaises(ValueError):
            self.store.withdraw(skill_id, "holdout failed", split="holdout")
        with self.assertRaises(ValueError):
            self.store.evaluate(skill_id, runs(.8), runs(.9))
        self.assertEqual(self.store.freeze("manifest-v1"), frozen)

    def test_frozen_retrieval_filters_conditions_and_returns_detached_records(self):
        self.store.evaluate(self.skill["skill_id"], runs(.8), runs(.9))
        frozen = self.store.freeze("manifest-v1")
        self.assertEqual(len(frozen["sha256"]), 64)
        archived_validation = frozen["skills"][0]["validation"]
        self.assertEqual(len(archived_validation["candidate_runs"][0]["objective_gap_samples"]), 30)
        self.assertEqual(len(self.store.retrieve({"template_id": "nl_v1_a"})), 1)
        self.assertEqual(self.store.retrieve()[0]["validation"], archived_validation)
        self.assertEqual(self.store.retrieve({"template_id": "unseen"}), ())
        result = self.store.retrieve()
        result[0]["enabled"] = False
        self.assertTrue(self.store.retrieve()[0]["enabled"])

    def test_persistence_integrity(self):
        self.store.evaluate(self.skill["skill_id"], runs(.8), runs(.9))
        frozen = self.store.freeze("manifest-v1")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "skills.json"
            self.store.save(path)
            loaded = SkillStore.load(path)
            self.assertEqual(loaded.freeze("manifest-v1"), frozen)
            self.assertEqual(loaded.retrieve(), self.store.retrieve())
            document = json.loads(path.read_text())
            document["snapshot"]["skills"][0]["enabled"] = False
            path.write_text(json.dumps(document))
            with self.assertRaises(ValueError):
                SkillStore.load(path)


if __name__ == "__main__":
    unittest.main()
