"""Development-only skill proposals, validation gates and immutable snapshots.

Skills are JSON data, never executable code. Validation is the only selection
surface. Once frozen, this store cannot learn from or react to holdout results.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from statistics import fmean
from typing import Any, Iterable, Mapping

from src.casegen import split_for_seed


FAILURE_CATEGORIES = frozenset({
    "constraint_omission", "relation_direction", "wrong_value", "schema_error",
    "false_infeasibility", "budget_exhausted", "adapter_error", "manifest_error",
})


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _metric(run: Mapping[str, Any], field: str, *, optional: bool = False) -> float | None:
    value = run.get(field)
    if optional and value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite measured number")
    if field == "final_pass_rate" and not 0 <= value <= 1:
        raise ValueError("final_pass_rate must lie in [0, 1]")
    if field == "mean_objective_gap" and value < 0:
        raise ValueError("mean_objective_gap cannot be negative")
    return float(value)


def _gap_samples(run: Mapping[str, Any]) -> dict[tuple[str, int, str], float | None] | None:
    """Validate the full run universe, including outcomes without a gap."""
    if "objective_gap_samples" not in run:
        return None
    samples = run["objective_gap_samples"]
    if not isinstance(samples, list) or len(samples) != run["n"]:
        raise ValueError("objective_gap_samples must contain all n validation outcomes")
    indexed = {}
    for sample in samples:
        if not isinstance(sample, Mapping) or set(sample) != {"case_id", "seed", "template_id", "objective_gap"}:
            raise ValueError("gap samples require case_id, seed, template_id and objective_gap")
        if (not isinstance(sample["case_id"], str) or not sample["case_id"]
                or not isinstance(sample["template_id"], str) or not sample["template_id"]
                or split_for_seed(sample["seed"]) != "validation"):
            raise ValueError("gap samples require validation identities")
        identity = (sample["case_id"], sample["seed"], sample["template_id"])
        if identity in indexed:
            raise ValueError("duplicate validation gap sample identity")
        gap = sample["objective_gap"]
        indexed[identity] = _metric({"mean_objective_gap": gap}, "mean_objective_gap", optional=True)
    gaps = [gap for gap in indexed.values() if gap is not None]
    if run.get("gap_count") != len(gaps):
        raise ValueError("validation gap_count differs from objective_gap_samples")
    measured = _metric(run, "mean_objective_gap", optional=True)
    if ((not gaps and measured is not None) or (gaps and (measured is None
            or not math.isclose(measured, fmean(gaps), rel_tol=1e-12, abs_tol=1e-12)))):
        raise ValueError("validation mean_objective_gap differs from objective_gap_samples")
    return indexed


def compare_validation_runs(baseline_runs: list[Mapping[str, Any]],
                            candidate_runs: list[Mapping[str, Any]], *,
                            split: str = "validation") -> dict[str, Any]:
    """Apply the promotion gate to paired outcomes on a fixed validation set.

    Gap means use only identities with measured gaps in both conditions, in
    each repeat. Aggregate-only reports cannot establish comparability.
    """
    if split != "validation":
        raise ValueError("promotion decisions require validation data")
    if len(baseline_runs) < 3 or len(candidate_runs) != len(baseline_runs):
        raise ValueError("validation requires at least three paired repeated runs")
    for row in baseline_runs + candidate_runs:
        if (isinstance(row.get("run_seed"), bool) or not isinstance(row.get("run_seed"), int)
                or isinstance(row.get("n"), bool) or not isinstance(row.get("n"), int) or row["n"] <= 0
                or not isinstance(row.get("manifest_sha256"), str) or not row["manifest_sha256"]):
            raise ValueError("validation needs run_seed, positive n and a manifest hash")
        if "gap_count" in row and (isinstance(row["gap_count"], bool)
                or not isinstance(row["gap_count"], int) or not 0 <= row["gap_count"] <= row["n"]):
            raise ValueError("validation gap denominator must lie in [0, n]")
        _metric(row, "mean_objective_gap", optional=True)
    seeds = [row["run_seed"] for row in baseline_runs]
    if len(set(seeds)) != len(seeds):
        raise ValueError("validation repetition run seeds must be distinct")
    if len({row["manifest_sha256"] for row in baseline_runs + candidate_runs}) != 1:
        raise ValueError("validation repetitions must use the same manifest")
    paired_runs = []
    universe = None
    for baseline, candidate in zip(baseline_runs, candidate_runs):
        if baseline.get("split", split) != split or candidate.get("split", split) != split:
            raise ValueError("holdout and development metrics cannot select a skill")
        for identity in ("run_seed", "manifest_sha256", "n"):
            if baseline.get(identity) != candidate.get(identity):
                raise ValueError(f"validation pair differs in {identity}")
        base_samples, candidate_samples = _gap_samples(baseline), _gap_samples(candidate)
        for samples in (base_samples, candidate_samples):
            if samples is not None:
                if universe is None:
                    universe = set(samples)
                elif set(samples) != universe:
                    raise ValueError("validation runs differ in sample identities")
        common = []
        if base_samples is not None and candidate_samples is not None:
            common = sorted(identity for identity in base_samples
                            if base_samples[identity] is not None and candidate_samples[identity] is not None)
        reason = ("missing_objective_gap_samples" if base_samples is None or candidate_samples is None
                  else "empty_common_gap_subset" if not common else None)
        paired_runs.append({
            "run_seed": baseline["run_seed"], "paired_gap_count": len(common),
            "baseline_mean_objective_gap": fmean(base_samples[key] for key in common) if common else None,
            "candidate_mean_objective_gap": fmean(candidate_samples[key] for key in common) if common else None,
            "objective_gap_comparable": bool(common), "reason": reason,
        })
    baseline_rate = fmean(_metric(row, "final_pass_rate") for row in baseline_runs)
    candidate_rate = fmean(_metric(row, "final_pass_rate") for row in candidate_runs)
    comparable_gap = all(row["objective_gap_comparable"] for row in paired_runs)
    baseline_gap = fmean(row["baseline_mean_objective_gap"] for row in paired_runs) if comparable_gap else None
    candidate_gap = fmean(row["candidate_mean_objective_gap"] for row in paired_runs) if comparable_gap else None
    delta = candidate_rate - baseline_rate
    enabled = (delta >= 0.05 - 1e-12 and comparable_gap
               and candidate_gap <= baseline_gap + 1e-12)
    return {"split": split, "repeats": len(baseline_runs),
            "baseline_final_pass_rate": baseline_rate,
            "candidate_final_pass_rate": candidate_rate, "pass_rate_delta": delta,
            "baseline_mean_objective_gap": baseline_gap,
            "candidate_mean_objective_gap": candidate_gap,
            "objective_gap_comparable": comparable_gap,
            "objective_gap_method": "paired_common_valid_optimal_outcomes",
            "paired_gap_counts": [row["paired_gap_count"] for row in paired_runs],
            "paired_gap_runs": paired_runs,
            "threshold_pp": 5, "enabled": enabled, "promoted": enabled,
            "baseline_runs": deepcopy(baseline_runs), "candidate_runs": deepcopy(candidate_runs)}


class SkillStore:
    def __init__(self) -> None:
        self._records: dict[str, dict[str, Any]] = {}
        self._snapshot: dict[str, Any] | None = None
        self._audit: list[dict[str, Any]] = []

    @property
    def frozen(self) -> bool:
        return self._snapshot is not None

    @property
    def records(self) -> list[dict[str, Any]]:
        return deepcopy(list(self._records.values()))

    def _mutable(self) -> None:
        if self.frozen:
            raise ValueError("skill version is frozen; holdout cannot change it")

    def derive(self, events: Iterable[Mapping[str, Any]], dataset_version: str) -> list[dict[str, Any]]:
        """Propose one strategy per observed development failure category.

        Includes first-round failures that were repaired. Evidence consists of
        source case/seed/template identifiers and violation IDs, not answers.
        Mixed splits reject atomically, rather than silently filtering leakage.
        """
        self._mutable()
        if not isinstance(dataset_version, str) or not dataset_version:
            raise ValueError("dataset_version must be a nonempty string")
        events = list(events)
        if any(event.get("split") != "development" for event in events):
            raise ValueError("skills may only be derived from development events")
        if any(split_for_seed(event.get("seed")) != "development" for event in events):
            raise ValueError("evidence seed does not belong to development")
        evidence: dict[str, list[dict[str, Any]]] = {}
        for event in events:
            if isinstance(event.get("seed"), bool) or not isinstance(event.get("seed"), int):
                raise ValueError("evidence requires an integer seed")
            for attempt in event.get("trace", ()) or (event,):
                category = attempt.get("failure_category")
                if category not in FAILURE_CATEGORIES:
                    continue
                record = {"case_id": event.get("case_id"), "seed": event["seed"],
                          "split": "development", "template_id": event.get("template_id"),
                          "violation_ids": sorted({v["code"] for v in attempt.get("violations", ())})}
                if record not in evidence.setdefault(category, []):
                    evidence[category].append(record)
        proposals = []
        for category, proof in sorted(evidence.items()):
            proof.sort(key=lambda e: (e["seed"], str(e["template_id"])))
            version = 1 + sum(r["failure_category"] == category for r in self._records.values())
            skill_id = f"reread-{category}-v{version}"
            candidate = {
                "skill_id": skill_id, "version": version, "failure_category": category,
                "failure_signature": category, "strategy": "reread_fields",
                "prevent_errors": [category],
                "applicable_conditions": {"schema_version": 1,
                    "template_ids": sorted({e["template_id"] for e in proof if e["template_id"] is not None})},
                "advice": "Reread every stated task field and directed relation before submitting JSON.",
                "dataset_version": dataset_version, "evidence": proof,
                "evidence_seeds": sorted({e["seed"] for e in proof}),
                "status": "candidate", "enabled": False, "validation": None,
            }
            self._records[skill_id] = candidate
            proposals.append(deepcopy(candidate))
        self._audit.append({"action": "derive", "split": "development",
                            "dataset_version": dataset_version,
                            "skill_ids": [c["skill_id"] for c in proposals]})
        return proposals

    def evaluate(self, skill_id: str, baseline_runs: list[Mapping[str, Any]],
                 candidate_runs: list[Mapping[str, Any]], *, split: str = "validation") -> dict[str, Any]:
        """Require three measured validation repeats, +5pp and no worse gap.

        The evaluator supplies each validation outcome, including null gaps.
        Missing samples or an empty common gap subset prevent promotion.
        """
        self._mutable()
        if skill_id not in self._records:
            raise KeyError(skill_id)
        decision = compare_validation_runs(baseline_runs, candidate_runs, split=split)
        enabled = decision["promoted"]
        record = self._records[skill_id]
        record.update(enabled=enabled, status="promoted" if enabled else "candidate",
                      validation=decision)
        self._audit.append({"action": "evaluate", "skill_id": skill_id, **deepcopy(decision)})
        return deepcopy(decision)

    def withdraw(self, skill_id: str, reason: str, *, split: str = "validation") -> None:
        """Withdraw before freezing, never in response to final holdout scores."""
        self._mutable()
        if split != "validation":
            raise ValueError("withdrawal must be decided on validation")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("withdrawal requires a reason")
        self._records[skill_id].update(enabled=False, status="withdrawn", withdrawal_reason=reason)
        self._audit.append({"action": "withdraw", "skill_id": skill_id, "split": split, "reason": reason})

    def freeze(self, manifest_version: str) -> dict[str, Any]:
        if self._snapshot is not None:
            if self._snapshot["manifest_version"] != manifest_version:
                raise ValueError("store already frozen against a different manifest")
            return deepcopy(self._snapshot)
        if not isinstance(manifest_version, str) or not manifest_version:
            raise ValueError("manifest_version must be a nonempty string")
        selected = [deepcopy(r) for r in self._records.values() if r["enabled"]]
        for record in selected:
            if not record["validation"] or not record["validation"]["promoted"]:
                raise ValueError("unvalidated skills cannot be frozen as enabled")
            record["status"] = "frozen"
        content = {"version": 1, "manifest_version": manifest_version, "skills": selected}
        self._snapshot = {**content, "sha256": _digest(content)}
        self._audit.append({"action": "freeze", "sha256": self._snapshot["sha256"]})
        return deepcopy(self._snapshot)

    def retrieve(self, case_features: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], ...]:
        if self._snapshot is None:
            raise ValueError("default retrieval requires a frozen version")
        selected = []
        for record in self._snapshot["skills"]:
            conditions = record["applicable_conditions"]
            if case_features is not None:
                if case_features.get("schema_version", 1) != conditions["schema_version"]:
                    continue
                if ("template_id" in case_features and conditions["template_ids"]
                        and case_features["template_id"] not in conditions["template_ids"]):
                    continue
            selected.append(deepcopy(record))
        return tuple(selected)

    def save(self, path: str | Path) -> None:
        document = {"format_version": 1, "records": self._records,
                    "snapshot": self._snapshot, "audit": self._audit}
        document["sha256"] = _digest(document)
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2,
                                     allow_nan=False) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> SkillStore:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        expected = document.pop("sha256", None)
        if expected != _digest(document) or document.get("format_version") != 1:
            raise ValueError("skill store integrity verification failed")
        snapshot = document["snapshot"]
        if snapshot is not None:
            content = {k: v for k, v in snapshot.items() if k != "sha256"}
            if snapshot.get("sha256") != _digest(content):
                raise ValueError("frozen skill digest mismatch")
        store = cls()
        store._records = document["records"]
        store._snapshot = snapshot
        store._audit = document["audit"]
        return store
