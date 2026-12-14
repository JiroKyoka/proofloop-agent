"""Authenticate oracle labels before they can select evaluation denominators.

The source-controlled whole-file digests are the trust root for the two
published datasets. A custom file gets no trust from a digest stored beside it:
each of its labels is recomputed from neutral original constraints instead.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from src.solver import DEFAULT_MAX_NODES, DEFAULT_TIME_LIMIT_SECONDS, solve


TRUSTED_DATASET_SHA256 = frozenset({
    # examples/cases_1200.jsonl (S2/S3 historical input)
    "b92be7517b7a7a6d3748d14f6d30a5fa9e672c32a752f2f9daf7bac36fc89f3c",
    # examples/cases_s3_final_1200.jsonl (first formal S3 input)
    "2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b",
})
PROOF_METHOD = "deterministic_branch_and_bound_v1"
# This cap belongs to verification, not the untrusted case. The fixed node
# budget determines UNKNOWN; a verifier wall timeout is a rejection, never
# permission to downgrade a known label to UNKNOWN_BUDGET.
VERIFICATION_TIME_LIMIT_SECONDS = 60.0


def dataset_trust(input_sha256: str) -> bool:
    """Recognize the digest of the exact bytes the caller parsed."""
    return input_sha256 in TRUSTED_DATASET_SHA256


def _reject(message: str) -> None:
    raise ValueError("oracle integrity: " + message)


def verify_case_oracle(case: Mapping[str, Any], *, trusted_dataset: bool = False) -> int:
    """Validate a label/proof, returning the number of verifier solver calls.

    ``trusted_dataset`` must come only from ``dataset_trust`` on all original
    file bytes, never from input metadata or a caller-supplied expected hash.
    Unknown custom labels must be reproducible with the fixed node budget;
    wall-time-only UNKNOWN labels need a separately reviewed dataset digest.
    """
    status = case.get("oracle_status")
    feasibility = case.get("feasibility")
    optimum = case.get("optimal_value")
    proof = case.get("oracle_proof")
    required = {"method", "max_nodes", "time_limit_seconds", "nodes", "budget_reason"}
    if not isinstance(proof, Mapping) or not required <= set(proof):
        _reject("missing or incomplete oracle_proof")
    if proof["method"] != PROOF_METHOD:
        _reject("unsupported oracle proof method")
    if (isinstance(proof["max_nodes"], bool) or not isinstance(proof["max_nodes"], int)
            or proof["max_nodes"] != DEFAULT_MAX_NODES):
        _reject("oracle proof node budget differs from trusted policy")
    time_limit = proof["time_limit_seconds"]
    if (isinstance(time_limit, bool) or not isinstance(time_limit, (int, float))
            or not math.isfinite(time_limit) or time_limit != DEFAULT_TIME_LIMIT_SECONDS):
        _reject("oracle proof time budget differs from trusted policy")
    nodes = proof["nodes"]
    if isinstance(nodes, bool) or not isinstance(nodes, int) or not 0 <= nodes <= DEFAULT_MAX_NODES:
        _reject("oracle proof nodes must be an integer within the trusted budget")
    if status == "OPTIMAL":
        if (feasibility != "FEASIBLE" or isinstance(optimum, bool)
                or not isinstance(optimum, int) or optimum < 0 or proof["budget_reason"] is not None):
            _reject("inconsistent optimal oracle metadata")
    elif status == "PROVEN_INFEASIBLE":
        if feasibility != "INFEASIBLE" or optimum is not None or proof["budget_reason"] is not None:
            _reject("inconsistent infeasible oracle metadata")
    elif status == "UNKNOWN_BUDGET":
        if (feasibility not in ("FEASIBLE", "UNKNOWN") or optimum is not None
                or proof["budget_reason"] not in ("NODE_LIMIT", "TIME_LIMIT")):
            _reject("inconsistent unknown oracle metadata")
    else:
        _reject("missing or invalid oracle status")
    if trusted_dataset:
        return 0

    source = case.get("original_constraints")
    if not isinstance(source, Mapping):
        _reject("missing original constraints")
    neutral = dict(source, feasibility="UNKNOWN", optimal_value=None)
    result = solve(neutral, max_nodes=DEFAULT_MAX_NODES,
                   time_limit_seconds=VERIFICATION_TIME_LIMIT_SECONDS)
    if result.budget_reason == "TIME_LIMIT":
        _reject("independent verification exceeded its wall-time limit")
    expected_optimum = result.objective if result.status == "OPTIMAL" else None
    if status != result.status or optimum != expected_optimum:
        _reject("label or optimum differs from independent verification")
    if nodes != result.nodes or proof["budget_reason"] != result.budget_reason:
        _reject("oracle proof differs from independent verification")
    if result.status == "UNKNOWN_BUDGET":
        expected_feasibility = "FEASIBLE" if result.assignments else "UNKNOWN"
        if feasibility != expected_feasibility:
            _reject("unknown oracle feasibility is not independently supported")
    return 1
