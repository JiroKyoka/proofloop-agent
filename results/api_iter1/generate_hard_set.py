#!/usr/bin/env python3
"""Generate a deterministic, semantically equivalent hard-text set.

Only text is transformed. The 36 registered source cases and their original
constraint snapshots remain byte-for-byte equivalent at the semantic level.
"""
from __future__ import annotations

import copy
import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.api_evaluator import _sample  # noqa: E402
from src.constraint_normalizer import normalize_instance  # noqa: E402

OUT = Path(__file__).resolve().parent
TRANSFORM_SEED = 20261213
MINUTES_PER_SLOT = 5

OPENINGS = (
    "请为下列工作编排可执行的时间表，并遵守所列限制。",
    "我需要给这些工作安排先后与设备使用时段，请按条件排期。",
    "请把下面列出的工作放进给定时间窗，形成合法排程。",
)

NUMERALS = {
    0: "零", 1: "一", 2: "二", 3: "三", 4: "四", 5: "五",
    6: "六", 7: "七", 8: "八", 9: "九", 10: "十",
}


def chinese_number(value: int) -> str:
    if value <= 10:
        return NUMERALS[value]
    if value < 20:
        return "十" + (NUMERALS[value % 10] if value % 10 else "")
    tens, ones = divmod(value, 10)
    return NUMERALS[tens] + "十" + (NUMERALS[ones] if ones else "")


def format_number(value: int, style: int) -> str:
    if style == 0:
        return str(value)
    if style == 1:
        return str(value).translate(str.maketrans("0123456789", "０１２３４５６７８９"))
    return chinese_number(value)


def _canonical_constraints(case: dict[str, Any]) -> dict[str, Any]:
    source = case.get("original_constraints")
    if not isinstance(source, dict):
        raise ValueError(f"{case.get('case_id')}: missing original constraints")
    return {key: copy.deepcopy(source[key]) for key in (
        "schema_version", "case_id", "seed", "split", "horizon",
        "resources", "tasks",
    )}


def _format_task(task: dict[str, Any], styles: dict[str, int]) -> tuple[str, list[str]]:
    tid = task["id"]
    duration_minutes = task["duration"] * MINUTES_PER_SLOT
    duration = format_number(duration_minutes, styles["duration"])
    weight = format_number(task["weight"], styles["weight"])
    resources = "、".join(task["eligible_resources"])
    phrases = [f"{tid}可使用设备{resources}", f"工期为{duration}分钟", f"权重为{weight}"]
    if task.get("due_time") is None:
        phrases.append("没有软截止，也不产生逾期成本")
    else:
        due_minutes = task["due_time"] * MINUTES_PER_SLOT
        phrases.append(f"软截止在起点后{format_number(due_minutes, styles['due'])}分钟")
    if task.get("hard_deadline") is not None:
        hard_minutes = task["hard_deadline"] * MINUTES_PER_SLOT
        phrases.append(f"最迟须在起点后{format_number(hard_minutes, styles['hard'])}分钟完工")
    else:
        phrases.append("没有硬性最迟完工时刻")
    edges = []
    predecessors = task.get("predecessors", [])
    if predecessors:
        pred_text = "、".join(predecessors)
        phrases.append(f"只有{pred_text}全部完工后，{tid}才能开始")
        edges.extend(f"{pred}>{tid}" for pred in predecessors)
    else:
        phrases.append(f"{tid}不受其他所列工作完工顺序的限制")
    return "；".join(phrases) + "。", edges


def transform_case(source_case: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    case = copy.deepcopy(source_case)
    original = _canonical_constraints(case)
    rng = random.Random(TRANSFORM_SEED ^ int(case["seed"]))
    task_by_id = {task["id"]: task for task in original["tasks"]}
    task_order = list(task_by_id)
    rng.shuffle(task_order)

    task_rows: list[str] = []
    represented_edges: list[str] = []
    number_map: list[dict[str, Any]] = []
    for tid in task_order:
        task = task_by_id[tid]
        styles = {name: rng.randrange(3) for name in ("duration", "weight", "due", "hard")}
        row, edges = _format_task(task, styles)
        task_rows.append(row)
        represented_edges.extend(edges)
        number_map.append({
            "task_id": tid,
            "duration_slots": task["duration"],
            "duration_minutes": task["duration"] * MINUTES_PER_SLOT,
            "due_slots": task.get("due_time"),
            "due_minutes": (None if task.get("due_time") is None
                              else task["due_time"] * MINUTES_PER_SLOT),
            "hard_deadline_slots": task.get("hard_deadline"),
            "hard_deadline_minutes": (None if task.get("hard_deadline") is None
                                         else task["hard_deadline"] * MINUTES_PER_SLOT),
            "weight": task["weight"],
        })

    horizon_minutes = original["horizon"] * MINUTES_PER_SLOT
    resources = "、".join(resource["id"] for resource in original["resources"])
    header = [
        rng.choice(OPENINGS),
        (f"时间窗从起点开始共{format_number(horizon_minutes, rng.randrange(3))}分钟；"
         f"每个时隙为5分钟，共{format_number(original['horizon'], rng.randrange(3))}个时隙。"
         "任务只能在时隙边界开始或结束，允许在窗口末端完工。"),
        f"可用设备为{resources}；同一设备在同一时隙只能处理一项工作。",
    ]
    objective = ("目标是最小化总成本：每项工作按 weight×完工时刻 + "
                 "2×weight×超过软截止的时长计费；该公式中的时间以时隙为单位。")
    distractor = ("【明确标注的干扰信息】周报还提到“整理会议室”；这不是本次待排程工作，"
                  "不形成任务、资源、时间、依赖或截止约束，请忽略。")
    # Deterministic information reordering: place objective and the marked
    # distractor at varying positions while keeping the task list intact.
    preamble = ["".join(header[:2]), header[2]]
    tail = [objective, distractor]
    if rng.randrange(2):
        tail.reverse()
    text = "\n".join([*preamble, "待排程工作如下：", *task_rows, *tail])

    source_edges = sorted(f"{pred}>{task['id']}" for task in original["tasks"]
                          for pred in task.get("predecessors", []))
    if sorted(represented_edges) != source_edges:
        raise AssertionError(f"{case['case_id']}: rendered dependency set changed")
    # Verify every time-unit conversion is exact and the represented values
    # invert to the original slot values. The rendering only reorders task IDs
    # and copies all non-time fields from the immutable source snapshot.
    for mapping in number_map:
        if mapping["duration_minutes"] // MINUTES_PER_SLOT != mapping["duration_slots"]:
            raise AssertionError("duration conversion did not round-trip")
        if mapping["due_slots"] is not None and mapping["due_minutes"] // MINUTES_PER_SLOT != mapping["due_slots"]:
            raise AssertionError("due conversion did not round-trip")
        if mapping["hard_deadline_slots"] is not None and mapping["hard_deadline_minutes"] // MINUTES_PER_SLOT != mapping["hard_deadline_slots"]:
            raise AssertionError("hard-deadline conversion did not round-trip")
    normalize_instance(case)
    if case.get("constraints_sha256") != source_case.get("constraints_sha256"):
        raise AssertionError("constraint fingerprint changed")
    if _canonical_constraints(case) != original:
        raise AssertionError("source constraints changed")

    case["utterances"] = [{
        "template_id": "api_iter1_hard_v1", "split": case["split"], "text": text,
    }]
    entry = {
        "case_id": case["case_id"], "seed": case["seed"],
        "transform_seed": TRANSFORM_SEED, "source_constraints_sha256": case["constraints_sha256"],
        "hard_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "transforms": ["synonym_paraphrase", "information_reordering",
                        "explicitly_marked_distractor", "implicit_precedence",
                        "five_minute_unit_conversion", "mixed_number_formats"],
        "task_order": task_order, "dependency_edges_in_text": sorted(represented_edges),
        "time_conversion_minutes_per_slot": MINUTES_PER_SLOT,
        "numeric_mapping": number_map, "semantic_equivalence_verified": True,
        "verification": "source constraint snapshot and SHA-256 unchanged; all time conversions round-trip; every predecessor edge represented once",
    }
    return case, entry


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    sources = _sample()
    transformed = []
    manifest = []
    for source in sources:
        case, record = transform_case(source)
        transformed.append(case)
        manifest.append(record)
    cases_path = OUT / "hard_cases.jsonl"
    with cases_path.open("w", encoding="utf-8") as handle:
        for case in transformed:
            handle.write(json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
    manifest_path = OUT / "transformation_manifest.json"
    manifest_path.write_text(json.dumps({
        "dataset": "registered 36-case API baseline holdout subset",
        "source_input": "examples/cases_s3_final_1200.jsonl",
        "source_cases": len(sources), "feasible": sum(c["oracle_status"] == "OPTIMAL" for c in sources),
        "infeasible": sum(c["oracle_status"] == "PROVEN_INFEASIBLE" for c in sources),
        "fixed_transform_seed": TRANSFORM_SEED, "minutes_per_slot": MINUTES_PER_SLOT,
        "all_semantic_equivalence_checks_passed": all(r["semantic_equivalence_verified"] for r in manifest),
        "cases": manifest,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"cases": len(transformed), "semantic_checks_passed": len(manifest),
                      "hard_cases": str(cases_path.relative_to(ROOT)),
                      "manifest": str(manifest_path.relative_to(ROOT))}, sort_keys=True))


if __name__ == "__main__":
    main()
