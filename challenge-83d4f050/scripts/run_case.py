#!/usr/bin/env python3
"""One-command case runner for the biological mechanism/pathway skill.

  run_case.py --input /input --work /app/work --out /app/output

Stages: inventory -> extract -> plan -> (edit | render) -> export -> validate
        -> finalize result.json

The runner is idempotent and degrades honestly: any stage that fails is recorded
in result.json.exceptions, and a partial SVG/result is still written.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (ensure_dir, guess_material_paths, read_json, write_json,
                    now_utc_iso, sha256_file, norm_text)

MATERIAL_EXTS = {".pdf", ".txt", ".md", ".tex", ".csv", ".tsv", ".json", ".xml",
                 ".svg", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp",
                 ".docx", ".pptx", ".xlsx"}


def run_stage(name, fn, errors):
    try:
        return fn()
    except Exception as e:
        errors.append({"stage": name, "error": f"{type(e).__name__}: {e}",
                       "trace": traceback.format_exc()[-1500:]})
        return None


def discover_inputs(input_dir, case_path, task_path):
    """Collect real material files from the input tree (never from file labels)."""
    root = Path(input_dir)
    case = read_json(case_path) if Path(case_path).exists() else {}
    materials = guess_material_paths(case, Path(case_path).parent)
    workorders = []
    skip = {Path(case_path).resolve(), Path(task_path).resolve() if task_path else None}
    for f in sorted(root.rglob("*")):
        if not f.is_file():
            continue
        if f.resolve() in skip:
            continue
        low = f.name.lower()
        if low.endswith(".json") and ("workorder" in low or "figure" in low or
                                      "diagram" in low or "spec" in low or
                                      "artifact" in low):
            try:
                workorders.append((str(f), read_json(f)))
            except Exception:
                pass
            continue
        if f.suffix.lower() in MATERIAL_EXTS and str(f.resolve()) not in materials:
            materials.append(str(f.resolve()))
    return materials, workorders


def text_of(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def find_task(input_dir, task_path):
    if task_path and Path(task_path).exists():
        return text_of(task_path)
    for cand in ("task.md", "TASK.md", "README.md"):
        p = Path(input_dir) / cand
        if p.exists():
            return text_of(p)
    return ""


# ------------------------------------------------------------------ edit ops
def ops_to_patch(root, ops):
    """Convert an ops list (or dict) into edit_svg patch form, resolving ids by text."""
    import xml.etree.ElementTree as ET
    SVG = "http://www.w3.org/2000/svg"
    idx = {}
    parent = {}
    for p_el in root.iter():
        for c in p_el:
            parent[c] = p_el
    texts = []
    for el in root.iter():
        eid = el.get("id")
        if eid:
            idx.setdefault(eid, el)
        if el.tag == f"{{{SVG}}}text" and (el.text or "").strip():
            # a <text> without its own id inherits the enclosing group's id
            eid_use = eid
            cur = el
            while not eid_use and cur in parent:
                cur = parent[cur]
                eid_use = cur.get("id")
            texts.append((el.text.strip(), eid_use))
    patch = {"set_text": {}, "set_attr": {}, "set_style": {}, "move": {},
             "remove": [], "add": []}
    applied = []
    if isinstance(ops, dict):
        ops_list = []
        for eid, spec in ops.items():
            if isinstance(spec, dict):
                op = dict(spec); op.setdefault("id", eid); ops_list.append(op)
            elif isinstance(spec, str):
                ops_list.append({"op": "set_text", "id": eid, "value": spec})
    else:
        ops_list = list(ops or [])
    for op in ops_list:
        kind = str(op.get("op") or op.get("operation") or "").lower()
        eid = op.get("id") or op.get("element_id") or op.get("target")
        if not eid and op.get("old"):
            old = str(op["old"]).strip()
            for t, i in texts:
                if i and (t == old or old in t):
                    eid = i
                    break
        if kind in ("set_text", "text", "rename", "label"):
            new = op.get("text", op.get("value", op.get("new")))
            if eid and new is not None:
                patch["set_text"][eid] = str(new)
                applied.append({"op": "set_text", "id": eid, "value": str(new)})
        elif kind in ("replace_text", "replace"):
            old = str(op.get("old", "")); new = str(op.get("new", ""))
            hits = 0
            for t, i in texts:
                if i and old and old in t:
                    patch["set_text"][i] = t.replace(old, new)
                    applied.append({"op": "replace_text", "id": i, "old": old, "new": new})
                    hits += 1
            if not hits:
                applied.append({"op": "replace_text", "status": "skipped",
                                "reason": "no text element contains old", "old": old})
        elif kind in ("set_attr", "attr", "style", "set_style"):
            attrs = op.get("attrs") or op.get("attributes") or op.get("style") or {}
            if kind in ("style", "set_style"):
                patch["set_style"].setdefault(eid, {}).update(attrs)
            else:
                patch["set_attr"].setdefault(eid, {}).update(attrs)
            applied.append({"op": kind, "id": eid, "attrs": sorted(attrs.keys())})
        elif kind in ("move", "translate"):
            dx = float(op.get("dx", 0)); dy = float(op.get("dy", 0))
            patch["move"][eid] = [dx, dy]
            applied.append({"op": "move", "id": eid, "dx": dx, "dy": dy})
        elif kind in ("remove", "delete"):
            if eid:
                patch["remove"].append(eid)
                applied.append({"op": "remove", "id": eid})
        elif kind == "add":
            patch["add"].append(op)
            applied.append({"op": "add"})
    return patch, applied

def apply_edits(svg_path, ops, out_dir):
    import edit_svg
    import xml.etree.ElementTree as ET
    tree = ET.parse(str(svg_path))
    root = tree.getroot()
    patch, intended = ops_to_patch(root, ops)
    applied, skipped, ok = edit_svg.apply_patch(root, patch, allow_missing=True)
    out_svg = Path(out_dir) / "figure.svg"
    out_svg.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
    report = {"created_at": now_utc_iso(), "source": str(svg_path),
              "output": str(out_svg), "mode": "source-preserving edit",
              "intended": intended, "applied": applied, "skipped": skipped,
              "counts": {"applied": len(applied), "skipped": len(skipped)},
              "summary": f"{len(applied)} operation(s) applied, {len(skipped)} skipped; "
                         f"all untouched element ids preserved"}
    return out_svg, report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--case", default=None)
    ap.add_argument("--task", default=None)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--plan", default=None)
    ap.add_argument("--formats", default="svg,png,pdf")
    args = ap.parse_args()
    input_dir = Path(args.input)
    case_path = args.case or str(input_dir / "case.json")
    task_path = args.task or str(input_dir / "task.md")
    work = ensure_dir(args.work)
    out = ensure_dir(args.out)
    errors = []
    if not Path(case_path).exists():
        # still try to work from materials
        write_json(Path(case_path), {"case_id": input_dir.name or "case",
                                     "materials": []})
    case = read_json(case_path)
    task = find_task(input_dir, task_path)
    (Path(work) / "task_snapshot.md").write_text(task or "", encoding="utf-8")
    materials, workorders = discover_inputs(input_dir, case_path, task_path)

    # 1. inventory
    def stage_inventory():
        import inventory_case
        sys.argv = ["inventory_case.py", "--case", case_path, "--out",
                    str(work / "inventory.json")]
        if Path(task_path).exists():
            sys.argv += ["--task", task_path]
        extra = [m for m in materials if m not in guess_material_paths(case, Path(case_path).parent)]
        if extra:
            sys.argv += ["--extra"] + extra
        inventory_case.main()
        return read_json(work / "inventory.json")
    inv = run_stage("inventory", stage_inventory, errors) or {}

    # 2. extraction
    def stage_extract():
        import extract_sources
        argv = ["extract_sources.py", "--case", case_path, "--out",
                str(work / "sources.json"), "--ocr", "auto"]
        extra = [m for m in materials if m not in guess_material_paths(case, Path(case_path).parent)]
        if extra:
            argv += ["--input"] + extra
        sys.argv = argv
        extract_sources.main()
        return read_json(work / "sources.json")
    sources = run_stage("extract", stage_extract, errors) or {"documents": [], "evidence_index": {}}

    # materials digest for human/agent review of every source span
    def stage_digest():
        docs = sources.get("documents", []) or []
        lines = [f"# Materials digest — {case.get('case_id', 'case')}", "",
                 f"- documents: {len(docs)}",
                 f"- source spans: {sum(len(d.get('blocks', [])) for d in docs)} blocks",
                 ""]
        for d in docs:
            lines.append(f"## {d.get('name')} ({d.get('kind')})")
            for b in (d.get("blocks") or [])[:80]:
                lines.append(f"- `{b.get('id')}` p{b.get('page')}: {b.get('text','')[:300]}")
            for t in (d.get("tables") or []):
                rows = t.get("rows") or []
                lines.append(f"- table `{t.get('id')}` p{t.get('page')}: {len(rows)} rows; "
                             f"header: {rows[0] if rows else ''}")
            lines.append("")
        (work / "materials_digest.md").write_text("\n".join(lines), encoding="utf-8")
    run_stage("digest", stage_digest, errors)

    # 3. plan (reuse a curated plan if the agent already edited one)
    plan = None
    reuse_plan = False
    if args.plan:
        plan = read_json(args.plan)
        write_json(work / "plan.json", plan)
        reuse_plan = True
    elif (work / "plan.json").exists():
        try:
            existing = read_json(work / "plan.json")
            if (existing.get("curation") or {}).get("state") == "curated":
                plan = existing
                reuse_plan = True
        except Exception:
            pass
    if plan is None:
        def stage_plan():
            import plan_builder
            argv = ["plan_builder.py", "--case", case_path,
                    "--sources", str(work / "sources.json"),
                    "--out", str(work / "plan.json"),
                    "--spec-out", str(work / "figure_spec.json"),
                    "--input-dir", str(input_dir)]
            if Path(task_path).exists():
                argv += ["--task", task_path]
            sys.argv = argv
            plan_builder.main()
            return read_json(work / "plan.json")
        plan = run_stage("plan", stage_plan, errors) or {
            "case_id": case.get("case_id", "case"), "entities": [], "relations": [],
            "groups": [], "compartments": [], "chart": None, "edits": [],
            "svg_source": None, "warnings": ["PLAN_FAILED"]}
    # ensure the plan always has the keys the rest expects
    for k, v in (("entities", []), ("relations", []), ("groups", []),
                 ("compartments", []), ("edits", []), ("warnings", [])):
        plan.setdefault(k, v)
    write_json(work / "plan.json", plan)

    # 4. render or edit
    mode = plan.get("mode", "generate")
    build_ok = False
    edit_report = None
    if mode == "edit" and plan.get("svg_source") and plan.get("edits"):
        def stage_edit():
            return apply_edits(plan["svg_source"], plan["edits"], out)
        res = run_stage("edit", stage_edit, errors)
        if res:
            _, edit_report = res
            write_json(out / "edit_report.json", edit_report)
            write_json(out / "change_log.json", {
                "created_at": now_utc_iso(), "mode": "edit",
                "source": plan.get("svg_source"), "operations": edit_report.get("applied", []),
                "summary": edit_report.get("summary")})
            build_ok = True
        else:
            plan["warnings"].append("EDIT_FAILED: falling back to generation")
            mode = "generate"
    if mode != "edit":
        def stage_build():
            import build_figure
            import plan_builder
            spec_path = work / "figure_spec.json"
            if not spec_path.exists() or args.plan or reuse_plan:
                plan_builder.plan_to_spec(plan, str(spec_path))
            spec = read_json(spec_path)
            info = build_figure.render(spec, str(out))
            write_json(work / "render_build.json", {"files": info.get("files"),
                                                    "width": info.get("width"),
                                                    "height": info.get("height"),
                                                    "warnings": info.get("warnings")})
            return info
        info = run_stage("build", stage_build, errors)
        build_ok = bool(info and (info.get("files") or {}).get("svg"))
        if not build_ok:
            plan["warnings"].append("BUILD_FAILED: no SVG produced")
    # keep the resolved spec / plan as editable sources in the output
    if (out / "figure_spec.resolved.json").exists():
        shutil.copyfile(out / "figure_spec.resolved.json", out / "figure_spec.json")
    else:
        spec_src = work / "figure_spec.json"
        if spec_src.exists():
            write_json(out / "figure_spec.json", read_json(spec_src))
            write_json(out / "figure_spec.resolved.json", read_json(spec_src))
    write_json(out / "plan.json", plan)

    # 5. export
    def stage_export():
        import export_figure
        fmts = [f.strip() for f in args.formats.split(",") if f.strip()]
        report = export_figure.export_all(str(out / "figure.svg"), str(out), fmts,
                                          args.dpi, "figure")
        write_json(out / "export_report.json", report)
        return report
    exp = run_stage("export", stage_export, errors) if (out / "figure.svg").exists() else None

    # 6. provenance ledgers
    def stage_ledgers():
        spec = read_json(out / "figure_spec.resolved.json") if (out / "figure_spec.resolved.json").exists() else read_json(work / "figure_spec.json")
        entity_relations = {
            "case_id": plan.get("case_id"),
            "entities": [{"id": e.get("id"), "label": e.get("label"), "type": e.get("type"),
                          "compartment": e.get("compartment"),
                          "source": e.get("source", {})} for e in plan.get("entities", [])],
            "relations": [{"id": r.get("id"), "from": r.get("from"), "to": r.get("to"),
                           "type": r.get("kind"), "label": r.get("label"),
                           "source": r.get("source", {})} for r in plan.get("relations", [])],
            "counts": {"entities": len(plan.get("entities", [])),
                       "relations": len(plan.get("relations", []))},
        }
        write_json(out / "entity_relations.json", entity_relations)
        source_map = {"case_id": plan.get("case_id"),
                      "origin": plan.get("origin"),
                      "elements": {}, "chart": None, "spans": []}
        for e in plan.get("entities", []):
            source_map["elements"][e.get("id")] = {"kind": "entity", "label": e.get("label"),
                                                   "source": e.get("source", {})}
        for r in plan.get("relations", []):
            source_map["elements"][r.get("id")] = {"kind": "relation", "from": r.get("from"),
                                                   "to": r.get("to"), "type": r.get("kind"),
                                                   "source": r.get("source", {})}
        if isinstance(plan.get("chart"), dict):
            source_map["chart"] = {"table": plan["chart"].get("table"),
                                   "x": plan["chart"].get("x"),
                                   "series": [s.get("name") for s in plan["chart"].get("series", [])],
                                   "cells": [
                                       {"series": s.get("name"), "row": i + 2,
                                        "category": (plan["chart"].get("categories") or [])[i]
                                        if i < len(plan["chart"].get("categories") or []) else None,
                                        "value": v}
                                       for s in plan["chart"].get("series", [])
                                       for i, v in enumerate(s.get("values", []))]}
        source_map["spans"] = [{"id": s["span_id"], "doc": s.get("doc"),
                                "page": s.get("page"), "block": s.get("block"),
                                "text": s.get("text")}
                               for s in plan.get("spans", [])[:500]]
        write_json(out / "source_map.json", source_map)
        return True
    run_stage("ledgers", stage_ledgers, errors)

    # 7. validate
    def stage_validate():
        import validate_figure
        argv = ["validate_figure.py", "--spec", str(out / "figure_spec.resolved.json"),
                "--sources", str(work / "sources.json"), "--out", str(out),
                "--dpi", str(args.dpi)]
        sys.argv = argv
        validate_figure.main()
        return read_json(out / "verification_report.json")
    ver = run_stage("validate", stage_validate, errors) if (out / "figure.svg").exists() else None

    # 8. finalize
    def stage_final():
        import finalize_result
        sys.argv = ["finalize_result.py", "--case", case_path, "--work", str(work),
                    "--out", str(out)]
        finalize_result.main()
        return read_json(out / "result.json")
    result = run_stage("finalize", stage_final, errors)

    # record stage errors in result.exceptions even if finalize already ran
    if result is not None and errors:
        result.setdefault("exceptions", [])
        for e in errors:
            result["exceptions"].append({"code": "STAGE-" + e["stage"].upper(),
                                         "severity": "fail", "message": e["error"]})
        result["status"] = (result.get("status") if result.get("status") != "success" else "partial") \
            if result.get("editable_source") else "failed"
        write_json(out / "result.json", result)
    summary = {
        "ok": bool(result), "status": (result or {}).get("status"),
        "entities": len(plan.get("entities", [])),
        "relations": len(plan.get("relations", [])),
        "chart": bool(plan.get("chart")), "mode": mode,
        "files": sorted(p.name for p in Path(out).glob("*") if p.is_file()),
        "stage_errors": [e["error"] for e in errors],
        "warnings": plan.get("warnings", [])[:10],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if result and result.get("editable_source") and result.get("status") == "success":
        sys.exit(0)
    sys.exit(2 if result and result.get("status") == "partial" else 1)


if __name__ == "__main__":
    main()
