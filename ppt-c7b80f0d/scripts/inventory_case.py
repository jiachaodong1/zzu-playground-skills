#!/usr/bin/env python3
"""Inventory a Harbar/Science-Bench case: ids, materials, output contract.

Usage:
  inventory_case.py --case /input/case.json --out work/inventory.json
                    [--extra /input/other.pdf ...] [--task /input/task.md]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (find_key_paths, guess_material_paths, read_json, write_json,
                    now_utc_iso, ensure_dir)


def first_value(obj, names):
    for _, v in find_key_paths(obj, names):
        if isinstance(v, (str, int, float)) and str(v).strip():
            return v
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--task")
    ap.add_argument("--extra", nargs="*", default=[])
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    case_path = Path(args.case)
    base = case_path.parent
    case = read_json(case_path)
    materials = guess_material_paths(case, base)
    for p in args.extra:
        p = str(Path(p).resolve())
        if os.path.isfile(p) and p not in materials:
            materials.append(p)
    if args.task and os.path.isfile(args.task) and str(Path(args.task).resolve()) not in materials:
        materials.insert(0, str(Path(args.task).resolve()))

    contract = None
    for path, v in find_key_paths(case, ["output_contract", "outputContract", "contract", "expected_outputs", "required_outputs"]):
        if isinstance(v, (dict, list)):
            contract = {"path": list(path), "value": v}
            break

    # template / starting deck (may live outside the materials list)
    template = {"path": None, "mode": "layout"}
    for keypath, v in find_key_paths(case, ["template", "template_path", "templatePath",
                                            "deck_template", "starting_deck",
                                            "starter_deck", "starterDeck", "base_deck"]):
        if isinstance(v, str) and v.strip():
            p = Path(v.strip())
            if not p.is_absolute():
                p = base / p
            if p.is_file() and p.suffix.lower() == ".pptx":
                template = {"path": str(p.resolve()),
                            "mode": "starter" if "deck" in str(keypath[-1]).lower() else "layout",
                            "key": list(keypath)}
                break
        elif isinstance(v, dict):
            for pk in ("path", "file", "template_path"):
                if isinstance(v.get(pk), str):
                    p = Path(v[pk])
                    if not p.is_absolute():
                        p = base / p
                    if p.is_file() and p.suffix.lower() == ".pptx":
                        template = {"path": str(p.resolve()),
                                    "mode": str(v.get("mode") or ("starter" if "deck" in str(keypath[-1]).lower() else "layout")),
                                    "key": list(keypath)}
                        break
            if template["path"]:
                break

    inv = {
        "created_at": now_utc_iso(),
        "case_path": str(case_path.resolve()),
        "case_dir": str(base.resolve()),
        "case_id": first_value(case, ["case_id", "caseId", "id"]) or case_path.stem,
        "task_id": first_value(case, ["task_id", "taskId", "problem_id", "problemId"]),
        "figure_id": first_value(case, ["figure_id", "figureId", "figure"]),
        "title": first_value(case, ["title", "name", "task_name"]),
        "mode": first_value(case, ["mode", "operation", "task_type"]),
        "audience": first_value(case, ["audience", "target_audience", "listeners"]),
        "duration_min": first_value(case, ["duration_min", "minutes", "talk_length_min",
                                           "time_limit_min", "duration"]),
        "slide_limit": first_value(case, ["max_slides", "slide_limit", "slides", "slide_count"]),
        "template": template,
        "materials": materials,
        "output_contract": contract,
        "case_keys": sorted(case.keys()) if isinstance(case, dict) else [],
        "warnings": [],
    }
    for m in materials:
        if not os.path.isfile(m):
            inv["warnings"].append(f"material listed but missing: {m}")
    if not materials:
        inv["warnings"].append("no material files were resolved from case.json; pass --extra or inspect the case directory")

    ensure_dir(Path(args.out).parent)
    write_json(args.out, inv)
    print(json.dumps(inv, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
