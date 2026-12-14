"""Deterministic synthetic scheduling cases and equivalent text forms."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path
from typing import Any

from src.constraint_normalizer import normalize_instance
from src.solver import DEFAULT_MAX_NODES, DEFAULT_TIME_LIMIT_SECONDS, solve

SCHEMA_VERSION = 1
HORIZON = 12
SPLIT_BY_SEED_RESIDUE = {0: "development", 1: "development", 2: "validation", 3: "holdout", 4: "holdout", 5: "holdout"}
SMOKE_SEED_START = 900_000
SMOKE_COUNT = 30
STRESS_SEED_START = 700_000
STRESS_PROFILE = "stress_v1"


def split_for_seed(seed: int) -> str:
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**63 - 1:
        raise ValueError("seed must be an integer in [0, 2**63 - 1]")
    if SMOKE_SEED_START <= seed < SMOKE_SEED_START + SMOKE_COUNT:
        return "smoke"
    return SPLIT_BY_SEED_RESIDUE[seed % 6]


def _text_forms(case: dict[str, Any]) -> list[dict[str, str]]:
    task_lines = [
        f"{t['id']}：时长 {t['duration']}，可用资源 {','.join(t['eligible_resources'])}，"
        f"前置任务 {','.join(t['predecessors']) if t['predecessors'] else '无'}，"
        f"软截止 {t['due_time'] if t['due_time'] is not None else '无'}，"
        f"硬截止 {t.get('hard_deadline', '无')}，权重 {t['weight']}"
        for t in case["tasks"]
    ]
    resources = ",".join(r["id"] for r in case["resources"])
    head_a = f"时域长度为 {case['horizon']}，槽编号从 0 到 {case['horizon'] - 1}，允许任务在时刻 {case['horizon']} 完工；资源为 {resources}，同一资源不能同时执行两个任务。"
    head_b = f"请在 {case['horizon']} 个时隙内安排任务；资源 {resources} 每个时隙最多执行一个任务。"
    head_c = f"资源集合是 {resources}，排程时域长度为 {case['horizon']}，同一资源上的任务不能重叠。"
    body = "；".join(task_lines) + "。目标为最小化各任务 weight×完工时刻 + 2×weight×逾期时长之和。"
    return [
        {"template_id": "nl_v1_a", "split": case["split"], "text": head_a + body},
        {"template_id": "nl_v1_b", "split": case["split"], "text": head_b + body},
        {"template_id": "nl_v1_c", "split": case["split"], "text": head_c + body},
    ]


def generate_case(seed: int, *, split: str | None = None) -> dict[str, Any]:
    """Generate one valid case, preserve source constraints, then solve it.

    FEASIBLE cases have a hidden witness schedule used only to create consistent
    constraints. INFEASIBLE cases overload one required resource. The witness
    itself is intentionally not emitted as a target answer.
    """
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**63 - 1:
        raise ValueError("seed must be an integer in [0, 2**63 - 1]")
    assigned_split = split_for_seed(seed)
    if split is not None and split != assigned_split:
        raise ValueError(f"split is determined by seed and must be {assigned_split!r}")
    rng = random.Random(seed)
    n_tasks = rng.randint(4, 8)
    n_resources = rng.randint(2, 3)
    resource_ids = [f"R{i + 1}" for i in range(n_resources)]
    infeasible = rng.random() < 0.25
    tasks: list[dict[str, Any]] = []

    if infeasible:
        # Every task requires R1 and the total work exceeds H. This directly
        # proves impossibility while keeping each individual field in range.
        for i in range(n_tasks):
            tasks.append({
                "id": f"T{i + 1}", "duration": 4,
                "eligible_resources": [resource_ids[0]],
                "predecessors": [f"T{i}"] if i else [],
                "due_time": rng.choice([4, 8, 12]), "weight": rng.randint(1, 5),
            })
    else:
        # Build a hidden witness by list-scheduling onto a least-loaded
        # resource, then add precedence edges only along its valid task order.
        loads = {rid: 0 for rid in resource_ids}
        assigned_resource: list[str] = []
        durations: list[int] = []
        witness_ends: list[int] = []
        for _ in range(n_tasks):
            duration = rng.randint(1, 2)
            rid = min(resource_ids, key=lambda r: (loads[r], r))
            loads[rid] += duration
            assigned_resource.append(rid)
            durations.append(duration)
            witness_ends.append(loads[rid])
        last_on_resource: dict[str, int] = {}
        for i in range(n_tasks):
            rid = assigned_resource[i]
            preds = [f"T{last_on_resource[rid] + 1}"] if rid in last_on_resource and rng.random() < 0.8 else []
            last_on_resource[rid] = i
            eligible = [rid]
            for alt in resource_ids:
                if alt != rid and rng.random() < 0.35:
                    eligible.append(alt)
            due = rng.randint(2, max(2, min(HORIZON, loads[rid]))) if rng.random() < 0.5 else rng.randint(8, HORIZON)
            task = {
                "id": f"T{i + 1}", "duration": durations[i],
                "eligible_resources": eligible, "predecessors": preds,
                "due_time": due, "weight": rng.randint(1, 5),
            }
            if rng.random() < 0.25:
                task["hard_deadline"] = rng.randint(witness_ends[i], HORIZON)
            tasks.append(task)

    case: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": f"case-{seed:08d}",
        "seed": seed,
        "split": assigned_split,
        "horizon": HORIZON,
        "resources": [{"id": rid} for rid in resource_ids],
        "tasks": tasks,
        "feasibility": "INFEASIBLE" if infeasible else "FEASIBLE",
        "optimal_value": None,
        "oracle_status": "UNKNOWN_BUDGET",
    }
    snapshot_keys = ("schema_version", "case_id", "seed", "split", "horizon", "resources", "tasks")
    snapshot = {key: case[key] for key in snapshot_keys}
    snapshot_bytes = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    # Detach the source snapshot: edits to an Agent-facing tasks/resources list
    # must never rewrite the original constraints used by final evaluation.
    case["original_constraints"] = json.loads(snapshot_bytes)
    case["constraints_sha256"] = hashlib.sha256(snapshot_bytes).hexdigest()
    case["utterances"] = _text_forms(case)
    normalize_instance(case)
    oracle = solve(case)
    case["oracle_status"] = oracle.status
    case["optimal_value"] = oracle.objective if oracle.status == "OPTIMAL" else None
    case["oracle_proof"] = {
        "method": "deterministic_branch_and_bound_v1",
        "max_nodes": DEFAULT_MAX_NODES,
        "time_limit_seconds": DEFAULT_TIME_LIMIT_SECONDS,
        "nodes": oracle.nodes,
        "budget_reason": oracle.budget_reason,
    }
    normalize_instance(case)
    return case


def canonical_json_bytes(case: dict[str, Any]) -> bytes:
    return (json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def generate_cases(count: int, *, start_seed: int = 0) -> list[dict[str, Any]]:
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer")
    if isinstance(start_seed, bool) or not isinstance(start_seed, int) or start_seed < 0 or start_seed + count - 1 > 2**63 - 1:
        raise ValueError("seed range is outside [0, 2**63 - 1]")
    return [generate_case(seed) for seed in range(start_seed, start_seed + count)]


def write_jsonl(cases: list[dict[str, Any]], path: str | Path) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as handle:
        for case in cases:
            handle.write(canonical_json_bytes(case))


def smoke_cases() -> list[dict[str, Any]]:
    return [generate_case(SMOKE_SEED_START + i) for i in range(SMOKE_COUNT)]


def generate_stress_case(seed: int, *, index: int) -> dict[str, Any]:
    """Generate one larger, explicitly non-holdout stress instance.

    A deterministic profile balance selects 9 infeasible and 27 feasible
    cases in a 36-case run. Labels and optimum values always come from the
    exact branch-and-bound solver; any budget-limited result fails generation.
    """
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < STRESS_SEED_START:
        raise ValueError(f"stress seed must be an integer >= {STRESS_SEED_START}")
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise ValueError("stress index must be a non-negative integer")
    rng = random.Random(seed)
    n_tasks = 9 + (index % 4)
    n_resources = 3 + ((seed + index // 2) % 2)
    resource_ids = [f"R{i + 1}" for i in range(n_resources)]
    infeasible_design = index % 4 == 0
    tasks: list[dict[str, Any]] = []
    witness_ends: dict[str, int] = {}

    if infeasible_design:
        duration = 3
        horizon = max(20, n_tasks * duration - 3)
        for i in range(n_tasks):
            tasks.append({
                "id": f"T{i + 1}", "duration": duration,
                "eligible_resources": [resource_ids[0]],
                "predecessors": [f"T{i}"] if i else [],
                "due_time": rng.randint(max(1, horizon // 3), horizon),
                "weight": rng.randint(1, 5),
            })
    else:
        loads = {rid: 0 for rid in resource_ids}
        assigned_lane: list[str] = []
        durations: list[int] = []
        for i in range(n_tasks):
            duration = rng.randint(2, 4)
            rid = min(resource_ids, key=lambda resource: (loads[resource], resource))
            start = loads[rid]
            end = start + duration
            preds = [f"T{j + 1}" for j, pred_rid in enumerate(assigned_lane)
                     if witness_ends[f"T{j + 1}"] <= start
                     and (pred_rid == rid or rng.random() < 0.72)]
            # The same-lane predecessor is mandatory even if earlier code's
            # random choice would otherwise leave a resource order implicit.
            same_lane = [j for j, pred_rid in enumerate(assigned_lane) if pred_rid == rid]
            if same_lane:
                mandatory = f"T{same_lane[-1] + 1}"
                if mandatory not in preds:
                    preds.append(mandatory)
            due = max(1, end - rng.randint(0, min(5, end))) if rng.random() < 0.65 else None
            task = {
                "id": f"T{i + 1}", "duration": duration,
                "eligible_resources": [rid], "predecessors": preds,
                "due_time": due, "weight": rng.randint(1, 5),
            }
            if rng.random() < 0.3:
                task["hard_deadline"] = min(max(1, end + rng.randint(0, 5)), 48)
            tasks.append(task)
            assigned_lane.append(rid)
            witness_ends[f"T{i + 1}"] = end
            loads[rid] = end
        horizon = max(20, max(loads.values()) + 4)
        for task in tasks:
            if task.get("hard_deadline") is not None:
                task["hard_deadline"] = min(task["hard_deadline"], horizon)
            if task.get("due_time") is not None:
                task["due_time"] = min(task["due_time"], horizon)

    case: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": f"stress-{seed:08d}", "seed": seed, "split": "stress",
        "horizon": horizon, "resources": [{"id": rid} for rid in resource_ids],
        "tasks": tasks, "feasibility": "UNKNOWN", "optimal_value": None,
        "oracle_status": "UNKNOWN_BUDGET",
    }
    snapshot_keys = ("schema_version", "case_id", "seed", "split", "horizon", "resources", "tasks")
    snapshot = {key: case[key] for key in snapshot_keys}
    snapshot_bytes = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    case["original_constraints"] = json.loads(snapshot_bytes)
    case["constraints_sha256"] = hashlib.sha256(snapshot_bytes).hexdigest()
    case["utterances"] = [{
        "template_id": "api_iter2_stress_v1", "split": "stress",
        "text": _text_forms(case)[0]["text"],
    }]
    normalize_instance(case)
    oracle = solve(case)
    if oracle.status == "UNKNOWN_BUDGET":
        raise RuntimeError(f"stress oracle budget exhausted for seed {seed}: {oracle.budget_reason}")
    expected = "PROVEN_INFEASIBLE" if infeasible_design else "OPTIMAL"
    if oracle.status != expected:
        raise RuntimeError(f"stress construction for seed {seed} expected {expected}, got {oracle.status}")
    case["oracle_status"] = oracle.status
    case["feasibility"] = "FEASIBLE" if oracle.status == "OPTIMAL" else "INFEASIBLE"
    case["optimal_value"] = oracle.objective if oracle.status == "OPTIMAL" else None
    case["oracle_proof"] = {
        "method": "deterministic_branch_and_bound_v1",
        "max_nodes": DEFAULT_MAX_NODES, "time_limit_seconds": DEFAULT_TIME_LIMIT_SECONDS,
        "nodes": oracle.nodes, "budget_reason": oracle.budget_reason,
    }
    normalize_instance(case)
    return case


def generate_stress_cases(count: int = 36, *, start_seed: int = STRESS_SEED_START) -> list[dict[str, Any]]:
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer")
    if isinstance(start_seed, bool) or not isinstance(start_seed, int) or start_seed < STRESS_SEED_START:
        raise ValueError(f"stress seed must be >= {STRESS_SEED_START}")
    return [generate_stress_case(start_seed + i, index=i) for i in range(count)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--start-seed", type=int, default=0)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cases = generate_cases(args.count, start_seed=args.start_seed)
    write_jsonl(cases, args.out)
    counts = {name: sum(case["split"] == name for case in cases) for name in ("development", "validation", "holdout", "smoke")}
    oracle_counts = {name: sum(case["oracle_status"] == name for case in cases)
                     for name in ("OPTIMAL", "PROVEN_INFEASIBLE", "UNKNOWN_BUDGET")}
    print(json.dumps({"count": len(cases), "split_counts": counts, "oracle_counts": oracle_counts, "out": str(args.out)}, sort_keys=True))


if __name__ == "__main__":
    main()
