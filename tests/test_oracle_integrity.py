"""Oracle labels must be authenticated before they affect metric denominators."""
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.casegen import generate_case, write_jsonl
from src.oracle_integrity import dataset_trust, verify_case_oracle
from src.solver import DEFAULT_MAX_NODES, SolverResult


class OracleIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.feasible = generate_case(3)
        cls.infeasible = generate_case(0)

    def test_source_controlled_whole_file_digests_cover_labels(self):
        for name in ("cases_1200.jsonl", "cases_s3_final_1200.jsonl"):
            data = (Path(__file__).resolve().parents[1] / "examples" / name).read_bytes()
            self.assertTrue(dataset_trust(hashlib.sha256(data).hexdigest()))
            changed = data.replace(b'"optimal_value":', b'"changed_optimum":', 1)
            self.assertFalse(dataset_trust(hashlib.sha256(changed).hexdigest()))
        self.assertFalse(dataset_trust("0" * 64))

    def test_authentic_custom_cases_are_independently_verified(self):
        self.assertEqual(verify_case_oracle(self.feasible), 1)
        self.assertEqual(verify_case_oracle(self.infeasible), 1)

    def test_trusted_dataset_uses_no_solver(self):
        with patch("src.oracle_integrity.solve", side_effect=AssertionError("must not solve")):
            self.assertEqual(verify_case_oracle(self.feasible, trusted_dataset=True), 0)

    def test_missing_proof_and_forged_budget_are_rejected(self):
        for field, value in (("method", "arbitrary"), ("max_nodes", 0),
                             ("max_nodes", True), ("time_limit_seconds", 0.0),
                             ("time_limit_seconds", float("nan")), ("nodes", True)):
            changed = deepcopy(self.feasible)
            changed["oracle_proof"][field] = value
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "oracle integrity"):
                verify_case_oracle(changed)
        for proof in (None, {}, {"method": "deterministic_branch_and_bound_v1"}):
            changed = dict(self.feasible, oracle_proof=proof)
            with self.subTest(proof=proof), self.assertRaisesRegex(ValueError, "oracle_proof"):
                verify_case_oracle(changed)

    def test_status_optimum_and_proof_tampering_rejected_with_unchanged_constraints(self):
        mutations = []
        changed = deepcopy(self.feasible)
        changed.update(oracle_status="UNKNOWN_BUDGET", optimal_value=None, feasibility="UNKNOWN")
        changed["oracle_proof"].update(nodes=DEFAULT_MAX_NODES, budget_reason="NODE_LIMIT")
        mutations.append(changed)
        changed = deepcopy(self.feasible)
        changed["optimal_value"] += 1
        mutations.append(changed)
        changed = deepcopy(self.feasible)
        changed.update(oracle_status="PROVEN_INFEASIBLE", optimal_value=None, feasibility="INFEASIBLE")
        mutations.append(changed)
        changed = deepcopy(self.feasible)
        changed["oracle_proof"]["nodes"] += 1
        mutations.append(changed)
        for changed in mutations:
            with self.subTest(status=changed["oracle_status"]):
                self.assertEqual(changed["constraints_sha256"], self.feasible["constraints_sha256"])
                with self.assertRaisesRegex(ValueError, "independent verification"):
                    verify_case_oracle(changed)

    def test_feasibility_and_budget_reason_must_match_proved_status(self):
        for base in (self.feasible, self.infeasible):
            for field, value in (("feasibility", "UNKNOWN"), ("budget_reason", "NODE_LIMIT")):
                changed = deepcopy(base)
                if field == "budget_reason":
                    changed["oracle_proof"][field] = value
                else:
                    changed[field] = value
                with self.subTest(field=field, status=base["oracle_status"]), self.assertRaisesRegex(ValueError, "inconsistent"):
                    verify_case_oracle(changed)

    def test_custom_verifier_uses_neutral_constraints_and_its_own_budget(self):
        from src.oracle_integrity import VERIFICATION_TIME_LIMIT_SECONDS
        result = SolverResult("OPTIMAL", self.feasible["optimal_value"], (),
                              self.feasible["oracle_proof"]["nodes"], 0.0)
        with patch("src.oracle_integrity.solve", return_value=result) as verifier:
            self.assertEqual(verify_case_oracle(self.feasible), 1)
        arguments, budgets = verifier.call_args
        self.assertEqual(arguments[0], dict(self.feasible["original_constraints"],
                                             feasibility="UNKNOWN", optimal_value=None))
        self.assertEqual(budgets, {"max_nodes": DEFAULT_MAX_NODES,
                                   "time_limit_seconds": VERIFICATION_TIME_LIMIT_SECONDS})

    def test_verifier_wall_timeout_fails_closed(self):
        result = SolverResult("UNKNOWN_BUDGET", None, (), 12, 60.0, "TIME_LIMIT")
        with patch("src.oracle_integrity.solve", return_value=result):
            with self.assertRaisesRegex(ValueError, "exceeded its wall-time limit"):
                verify_case_oracle(self.feasible)

    def test_custom_unknown_requires_reproducible_node_limit_and_supported_feasibility(self):
        changed = deepcopy(self.feasible)
        changed.update(oracle_status="UNKNOWN_BUDGET", optimal_value=None, feasibility="UNKNOWN")
        changed["oracle_proof"].update(nodes=DEFAULT_MAX_NODES, budget_reason="NODE_LIMIT")
        result = SolverResult("UNKNOWN_BUDGET", None, (), DEFAULT_MAX_NODES, 1.0, "NODE_LIMIT")
        with patch("src.oracle_integrity.solve", return_value=result):
            self.assertEqual(verify_case_oracle(changed), 1)
            changed["feasibility"] = "FEASIBLE"
            with self.assertRaisesRegex(ValueError, "not independently supported"):
                verify_case_oracle(changed)


class OracleLoaderIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parents[1]
        cls.cases = [generate_case(seed) for seed in range(6)]

    def test_exact_published_bytes_trusted_at_any_path_and_limit_hashes_whole_file(self):
        from src.evaluator import load_cases
        with tempfile.TemporaryDirectory(dir=self.root / "results") as directory:
            path = Path(directory) / "renamed.jsonl"
            path.write_bytes((self.root / "examples" / "cases_s3_final_1200.jsonl").read_bytes())
            record = {}
            with patch("src.oracle_integrity.solve", side_effect=AssertionError("must not solve")):
                loaded = load_cases(path, limit=3, oracle_audit=record)
            self.assertEqual(len(loaded), 3)
            self.assertEqual(record["method"], "pinned_dataset_sha256")
            self.assertEqual(record["solver_calls"], 0)
            # A modified tail invalidates trust even if limit stops at line 3.
            path.write_bytes(path.read_bytes() + b"\n")
            record = {}
            loaded = load_cases(path, limit=3, oracle_audit=record)
            self.assertEqual(len(loaded), 3)
            self.assertEqual(record["method"], "recomputed_oracle")
            self.assertEqual(record["solver_calls"], 3)

    def test_custom_case_file_recomputed_with_exact_solver_call_count(self):
        from src.evaluator import load_cases
        with tempfile.TemporaryDirectory(dir=self.root / "results") as directory:
            path = Path(directory) / "cases.jsonl"
            write_jsonl(self.cases, path)
            record = {}
            self.assertEqual(len(load_cases(path, oracle_audit=record)), 6)
            self.assertEqual(record["solver_calls"], 6)
            self.assertEqual(record["method"], "recomputed_oracle")

    def test_tampered_file_and_recomputed_self_hash_cannot_authenticate_labels(self):
        from src.evaluator import load_cases, run
        with tempfile.TemporaryDirectory(dir=self.root / "results") as directory:
            path = Path(directory) / "cases.jsonl"
            mutations = []
            changed = deepcopy(self.cases)
            changed[3].update(oracle_status="UNKNOWN_BUDGET", optimal_value=None, feasibility="UNKNOWN")
            changed[3].pop("oracle_proof")
            mutations.append(changed)
            changed = deepcopy(self.cases)
            changed[3].update(oracle_status="UNKNOWN_BUDGET", optimal_value=None, feasibility="UNKNOWN")
            changed[3]["oracle_proof"].update(nodes=500_000, budget_reason="NODE_LIMIT")
            mutations.append(changed)
            changed = deepcopy(self.cases)
            changed[3]["optimal_value"] += 1
            mutations.append(changed)
            changed = deepcopy(self.cases)
            changed[3]["oracle_proof"]["nodes"] += 1
            mutations.append(changed)
            for index, changed in enumerate(mutations):
                self.assertEqual(changed[3]["constraints_sha256"], self.cases[3]["constraints_sha256"])
                write_jsonl(changed, path)
                # A same-directory, self-recomputed digest is not a trust root.
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                path.with_suffix(".sha256").write_text(digest + "\n")
                self.assertFalse(dataset_trust(digest))
                with self.subTest(index=index), self.assertRaisesRegex(ValueError, "oracle integrity"):
                    load_cases(path)
            out = Path(directory) / "rejected-output"
            with self.assertRaisesRegex(ValueError, "oracle integrity"):
                run(path, out)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
