#!/usr/bin/env python3
"""One-command case runner: inventory -> extract -> render -> validate -> result.

The harness agent still authors figure_spec.json when the case only supplies
raw materials; this runner handles the mechanical steps around it.

Usage:
  run_case.py --case /input/case.json --out /app/output [--work /app/work]
              [--task /input/task.md] [--spec figure_spec.json]
              [--formats svg,png,pdf] [--dpi 300]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import ensure_dir, find_key_paths, read_json, write_json


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def extract_spec_from_case(case):
    for _, v in find_key_paths(case, ["figure_spec", "figure", "spec", "diagram"]):
        if isinstance(v, dict) and ("nodes" in v or "kind" in v):
            return v
    if isinstance(case, dict) and ("nodes" in case or ("kind" in case and "canvas" in case)):
        return case
    return None


def auto_chart_spec(case):
    data = None
    for _, v in find_key_paths(case, ["chart_data", "series", "data"]):
        if isinstance(v, (dict, list)):
            data = v
            break
    if isinstance(data, dict) and data.get("series"):
        spec = {
            "schema_version": "1.0",
            "figure_id": str(case.get("figure_id") or case.get("case_id") or "figure"),
            "kind": "chart",
            "title": case.get("title") or "",
            "canvas": {"width": 1200, "height": 800, "background": "#FFFFFF"},
            "layers": [{"id": "layer-main", "label": "main", "z": 1}],
            "legend": [{"key": s.get("name", f"s{i+1}"),
                        "label": s.get("name", f"series {i+1}"),
                        "color": s.get("color"), "shape": "box"}
                       for i, s in enumerate(data.get("series", []))],
            "data": data,
            "chart": case.get("chart") or {},
            "exports": {"formats": ["svg", "png", "pdf"], "png_dpi": 300},
        }
        return spec
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--task")
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", default=None)
    ap.add_argument("--spec")
    ap.add_argument("--formats", default="svg,png,pdf")
    ap.add_argument("--dpi", type=int, default=300)
    args = ap.parse_args()
    case = read_json(args.case)
    work = Path(args.work or "/app/work")
    out = ensure_dir(args.out)
    ensure_dir(work)

    inv_out = work / "inventory.json"
    cmd = [sys.executable, str(HERE / "inventory_case.py"), "--case", args.case,
           "--out", str(inv_out)]
    if args.task:
        cmd += ["--task", args.task]
    rc, so, se = run(cmd)
    if rc != 0:
        print(json.dumps({"ok": False, "stage": "inventory", "stderr": se[:2000]}))
        sys.exit(rc)

    src_out = work / "sources.json"
    cmd = [sys.executable, str(HERE / "extract_sources.py"), "--case", args.case,
           "--out", str(src_out)]
    rc, so, se = run(cmd)
    if rc != 0:
        print(json.dumps({"ok": False, "stage": "extract", "stderr": se[:2000]}))
        sys.exit(rc)

    spec = None
    if args.spec:
        spec = read_json(args.spec)
    else:
        spec = extract_spec_from_case(case) or auto_chart_spec(case)
    if spec is None:
        template = {
            "schema_version": "1.0",
            "figure_id": str(case.get("figure_id") or case.get("case_id") or "figure"),
            "kind": "schematic",
            "title": case.get("title") or "",
            "canvas": {"width": 1400, "height": 900, "background": "#FFFFFF",
                       "units_per_inch": 100},
            "style": {"font_family": "DejaVu Sans", "base_font_size": 20},
            "layers": [{"id": "layer-main", "label": "main", "z": 1},
                       {"id": "layer-legend", "label": "legend", "z": 9}],
            "nodes": [],
            "edges": [],
            "legend": [],
            "exports": {"formats": ["svg", "png", "pdf"], "png_dpi": 300},
            "provenance": {"created_by": "agent", "sources": [],
                           "notes": ["Template: author nodes/edges from sources.json, "
                                     "then rerun build_figure.py."]},
        }
        write_json(work / "figure_spec.template.json", template)
        print(json.dumps({"ok": False, "stage": "spec",
                          "message": "No figure spec found. Author figure_spec.json from "
                                     "sources.json, then run build_figure.py / "
                                     "validate_figure.py / finalize_result.py. "
                                     "A template is at work/figure_spec.template.json.",
                          "sources": str(src_out)}, ensure_ascii=False, indent=2))
        sys.exit(75)
    spec_path = work / "figure_spec.json"
    write_json(spec_path, spec)

    rc, so, se = run([sys.executable, str(HERE / "build_figure.py"),
                      "--spec", str(spec_path), "--out", str(out),
                      "--formats", args.formats, "--dpi", str(args.dpi)])
    build_ok = rc == 0
    rc2, so2, se2 = run([sys.executable, str(HERE / "validate_figure.py"),
                         "--spec", str(spec_path), "--sources", str(src_out),
                         "--out", str(out), "--dpi", str(args.dpi)])
    rc3, so3, se3 = run([sys.executable, str(HERE / "finalize_result.py"),
                         "--case", args.case, "--work", str(work), "--out", str(out)])
    # re-validate now that result.json exists, then refresh the result's check summary
    rc4, so4, se4 = run([sys.executable, str(HERE / "validate_figure.py"),
                         "--spec", str(spec_path), "--sources", str(src_out),
                         "--out", str(out), "--dpi", str(args.dpi)])
    rc5, so5, se5 = run([sys.executable, str(HERE / "finalize_result.py"),
                         "--case", args.case, "--work", str(work), "--out", str(out)])
    result = read_json(out / "result.json") if (out / "result.json").is_file() else {}
    success = bool(build_ok and rc2 == 0 and rc4 == 0 and rc3 == 0 and rc5 == 0
                   and result.get("status") == "success")
    print(json.dumps({"ok": success, "status": result.get("status"), "build": so[:1200],
                      "validate": so4[:1600] or so2[:1600], "finalize": so5[:800],
                      "stderr": (se + se2 + se3 + se4 + se5)[:1000]},
                     ensure_ascii=False, indent=2))
    sys.exit(0 if success else (2 if result.get("status") in ("partial", "unable") else 1))


if __name__ == "__main__":
    main()
