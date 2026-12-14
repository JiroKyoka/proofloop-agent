"""Evaluate final schedules against immutable, hashed source constraints."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from src.checker import CheckResult, CostBreakdown, Violation, check_schedule
from src.constraint_normalizer import NormalizationError


CONSTRAINT_FIELDS = frozenset({
    "schema_version", "case_id", "seed", "split", "horizon", "resources", "tasks",
})


@dataclass(frozen=True)
class FinalEvaluation:
    valid: bool
    case_id: str | None
    objective: int | None
    violations: tuple[Violation, ...]
    constraints_sha256: str | None
    cost_breakdown: tuple[CostBreakdown, ...] = ()


def canonical_constraints_bytes(constraints: Mapping[str, Any]) -> bytes:
    """Serialize source constraints using the manifest's canonical hash rule."""
    return json.dumps(
        constraints, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def constraints_sha256(constraints: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_constraints_bytes(constraints)).hexdigest()


def _invalid(code: str, message: str, case_id: str | None = None,
             digest: str | None = None) -> FinalEvaluation:
    return FinalEvaluation(False, case_id, None, (Violation(code, message),), digest)


def _load_manifest(source: Mapping[str, Any] | str | Path) -> tuple[Mapping[str, Any] | None, str | None]:
    if isinstance(source, Mapping):
        return source, None
    try:
        content = Path(source).read_text(encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        return None, f"MANIFEST_READ_ERROR: cannot read manifest ({type(exc).__name__})"
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        return None, f"MANIFEST_JSON_INVALID: invalid JSON at line {exc.lineno}, column {exc.colno}"
    if not isinstance(parsed, Mapping):
        return None, "MANIFEST_NOT_OBJECT: manifest root must be an object"
    return parsed, None


def evaluate_manifest(
    manifest: Mapping[str, Any] | str | Path,
    assignments: Iterable[Any],
    claimed_objective: Any = None,
) -> FinalEvaluation:
    """Validate a schedule against a source-constraint manifest.

    A manifest contains original_constraints and constraints_sha256. Hash
    verification occurs before normalization or schedule checking. The source
    snapshot is not rewritten, so changes to tasks or resource rules invalidate
    the digest.
    """
    loaded, load_error = _load_manifest(manifest)
    if load_error is not None:
        code, message = load_error.split(": ", 1)
        return _invalid(code, message)
    assert loaded is not None

    if "original_constraints" not in loaded or "constraints_sha256" not in loaded:
        missing = sorted({"original_constraints", "constraints_sha256"} - set(loaded))
        return _invalid("MANIFEST_FIELD_MISSING", f"manifest is missing fields: {missing}")
    constraints = loaded["original_constraints"]
    expected_digest = loaded["constraints_sha256"]
    if not isinstance(constraints, Mapping):
        return _invalid("CONSTRAINTS_NOT_OBJECT", "original_constraints must be an object")
    case_id = constraints.get("case_id") if isinstance(constraints.get("case_id"), str) else None
    fields = set(constraints)
    if fields != CONSTRAINT_FIELDS:
        missing = sorted(CONSTRAINT_FIELDS - fields)
        extra = sorted(fields - CONSTRAINT_FIELDS)
        return _invalid(
            "CONSTRAINT_FIELDS_INVALID",
            f"original_constraints fields differ from contract; missing={missing}, extra={extra}",
            case_id,
        )
    if not isinstance(expected_digest, str) or len(expected_digest) != 64:
        return _invalid(
            "CONSTRAINTS_HASH_INVALID", "constraints_sha256 must be a 64-character SHA-256 hex digest", case_id,
        )
    try:
        int(expected_digest, 16)
    except ValueError:
        return _invalid("CONSTRAINTS_HASH_INVALID", "constraints_sha256 is not hexadecimal", case_id)
    actual_digest = constraints_sha256(constraints)
    if actual_digest != expected_digest.lower():
        return _invalid(
            "CONSTRAINTS_HASH_MISMATCH",
            f"constraints hash mismatch: expected {expected_digest.lower()}, computed {actual_digest}",
            case_id,
            actual_digest,
        )
    try:
        checked: CheckResult = check_schedule(constraints, assignments, claimed_objective)
    except (NormalizationError, TypeError, ValueError) as exc:
        return _invalid("CONSTRAINTS_INVALID", str(exc), case_id, actual_digest)
    return FinalEvaluation(
        checked.valid, case_id, checked.objective, checked.violations,
        actual_digest, checked.cost_breakdown,
    )


def evaluate_solution_record(
    manifest: Mapping[str, Any] | str | Path,
    solution: Mapping[str, Any],
) -> FinalEvaluation:
    """Adapter for a solution object with assignments and optional objective."""
    if not isinstance(solution, Mapping):
        return _invalid("SOLUTION_NOT_OBJECT", "solution must be an object")
    if "assignments" not in solution:
        return _invalid("SOLUTION_FIELD_MISSING", "solution is missing assignments")
    return evaluate_manifest(manifest, solution["assignments"], solution.get("objective"))

