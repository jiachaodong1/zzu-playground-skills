#!/usr/bin/env python3
"""Assemble /app/output/result.json from the plan, spec, verification and exports.

The result always contains the platform's original output-contract fields:
  case_id, status, editable_source, export_artifact, content_map,
  compliance_checks, exceptions
plus artifacts, evidence, uncertainty and change records.

Usage:
  finalize_result.py --case /input/case.json --work /app/work --out /app/output
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (ensure_dir, find_key_paths, read_json, write_json,
                    now_utc_iso, sha256_file)

CONTRACT_FIELDS = ["case_id", "status", "editable_source", "export_artifact",
                   "content_map", "compliance_checks", "exceptions"]


def load(path, default=None):
    try:
        return read_json(path)
    except Exception:
        return default


def find_contract(case):
    for path, v in find_key_paths(case, ["output_contract", "outputContract",
                                         "contract", "expected_outputs",
                                         "required_outputs", "outputs"]):
        if isinstance(v, (dict, list)):
            return {"path": list(path), "value": v}
    return None


def contract_fields(case):
    c = find_contract(case)
    if not c:
        return [], None
    v = c["value"]
    if isinstance(v, list):
        return [str(x) for x in v], c
    if isinstance(v, dict):
        return [str(k) for k in v.keys()], c
    return [], c


def resolve_contract_artifacts(case, out_dir, artifacts):
    """Copy exact contract filenames without substring format or role guessing."""
    c = find_contract(case)
    resolved, unresolved = {}, []
    if not c or not isinstance(c["value"], dict):
        return resolved, unresolved
    v = c["value"]
    by_role = {a.get("role"): a for a in artifacts}
    role_guess = {"svg": "editable_source", "pdf": "vector_pdf", "png": "preview_png"}
    supported = {"svg", "pdf", "png", "json", "csv", "md", "txt", "tif", "tiff", "eps"}
    artifact_keys = {"editable_source", "export_artifact", "figure", "preview", "export",
                     "content_map", "compliance_checks", "exceptions", "source_map",
                     "entity_relations", "verification", "export_report"}
    for key, spec in v.items():
        fname = spec if isinstance(spec, str) else (
            spec.get("path") or spec.get("filename") or spec.get("name")
            if isinstance(spec, dict) else None)
        declared_fmt = spec.get("format") if isinstance(spec, dict) else None
        if not fname:
            if declared_fmt or key in artifact_keys and spec is None:
                unresolved.append(key)
            continue
        fname = Path(str(fname).strip()).name
        fmt = str(declared_fmt or Path(fname).suffix.lstrip(".")).lower().lstrip(".")
        if not Path(fname).suffix or fmt not in supported:
            if key in artifact_keys or declared_fmt:
                unresolved.append(key)
            continue
        if fname.lower() in ("result.json", "result"):
            resolved[key] = "result.json"
            continue
        role = key if key in by_role else role_guess.get(fmt)
        if key == "export_artifact":
            role = role_guess.get(fmt)
        src = (by_role.get(role or {}) or {}).get("path")
        if not src:
            matches = [a for a in artifacts if str(a.get("format", "")).lower() == fmt]
            src = matches[0].get("path") if len(matches) == 1 else None
        srcp = Path(out_dir) / str(src or "")
        if not src or not srcp.is_file():
            unresolved.append(key)
            continue
        dst = Path(out_dir) / fname
        try:
            if srcp.resolve() != dst.resolve():
                shutil.copyfile(srcp, dst)
            resolved[key] = fname
            if fname != src:
                artifacts.append({"role": "contract_alias", "path": fname, "format": fmt,
                                  "bytes": dst.stat().st_size, "sha256": sha256_file(dst),
                                  "editable": fmt == "svg"})
        except Exception:
            unresolved.append(key)
    return resolved, unresolved


def build_content_map(plan, spec):
    cm = {"entities": [], "relations": [], "legend": [], "data": [], "compartments": []}
    for e in plan.get("entities", []) or []:
        cm["entities"].append({
            "id": e.get("id"), "label": e.get("label"), "type": e.get("type"),
            "compartment": e.get("compartment"),
            "type_source": e.get("type_source"),
            "source": e.get("source", {}),
        })
    for r in plan.get("relations", []) or []:
        cm["relations"].append({
            "id": r.get("id"), "from": r.get("from"), "to": r.get("to"),
            "type": r.get("kind"), "label": r.get("label"),
            "source": r.get("source", {}),
        })
    for c in plan.get("compartments", []) or []:
        cm["compartments"].append({"id": c.get("id"), "label": c.get("label"),
                                   "members": c.get("members", [])})
    chart = plan.get("chart")
    if isinstance(chart, dict):
        for si, s in enumerate(chart.get("series", []) or []):
            for i, v in enumerate(s.get("values", []) or []):
                cm["data"].append({
                    "element": f"{s.get('name')}[{i}]", "series": s.get("name"),
                    "category": (chart.get("categories") or [None] * (i + 1))[i]
                    if i < len(chart.get("categories") or []) else None,
                    "value": v,
                    "error": (s.get("errors") or [None] * (i + 1))[i]
                    if i < len(s.get("errors") or []) else None,
                    "source": {"table": chart.get("table"),
                               "row": i + 2, "column": s.get("name"),
                               **{k: (chart.get("source") or {}).get(k)
                                  for k in ("doc", "page")}},
                })
    for entry in spec.get("legend", []) or []:
        cm["legend"].append(entry)
    return cm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--status", default="auto")
    args = ap.parse_args()
    case = load(args.case, {}) or {}
    work = Path(args.work)
    out = ensure_dir(args.out)
    plan = load(work / "plan.json", {}) or {}
    spec = load(out / "figure_spec.resolved.json", None) or load(work / "figure_spec.json", {}) or {}
    ver = load(out / "verification_report.json", {}) or {}
    exp = load(out / "export_report.json", {}) or {}
    inv = load(work / "inventory.json", {}) or {}
    edit_report = load(out / "edit_report.json", {}) or {}

    case_id = str(case.get("case_id") or case.get("caseId") or case.get("id")
                  or inv.get("case_id") or plan.get("case_id") or "unknown")
    artifacts = []
    def add_artifact(role, path, fmt, editable=False, **extra):
        p = Path(path)
        if not p.is_absolute():
            p = p if p.exists() else out / p.name
        if not p.exists():
            return None
        item = {"role": role, "path": p.name, "format": fmt, "bytes": p.stat().st_size,
                "sha256": sha256_file(p), "editable": editable}
        item.update(extra)
        artifacts.append(item)
        return item
    svg = add_artifact("editable_source", out / "figure.svg", "svg", True)
    png = add_artifact("preview_png", out / "figure.png", "png",
                       dpi=(exp.get("exports", {}).get("png") or {}).get("dpi", [300])[0])
    pdf = add_artifact("vector_pdf", out / "figure.pdf", "pdf")
    add_artifact("figure_spec", out / "figure_spec.resolved.json", "json", True)
    add_artifact("source_map", out / "source_map.json", "json")
    add_artifact("entity_relations", out / "entity_relations.json", "json")
    add_artifact("verification", out / "verification_report.json", "json")
    add_artifact("export_report", out / "export_report.json", "json")
    if (out / "change_log.json").exists():
        add_artifact("change_log", out / "change_log.json", "json")
    if (out / "edit_report.json").exists():
        add_artifact("edit_report", out / "edit_report.json", "json")
    # status
    fails = ver.get("critical_failures") or []
    have_core = bool(svg) and (bool(png) or bool(pdf))
    if args.status and args.status != "auto":
        status = args.status
    elif not have_core:
        status = "failed"
    elif fails:
        status = "partial"
    else:
        status = "success"

    content_map = build_content_map(plan, spec)
    # a real content_map.json (element -> source) for contract readers
    write_json(out / "content_map.json", content_map)
    add_artifact("content_map", out / "content_map.json", "json")
    contract_map, contract_unresolved = resolve_contract_artifacts(case, out, artifacts)
    checks = [{"id": c.get("id"), "check": c.get("check"), "status": c.get("status"),
               "detail": c.get("detail")} for c in ver.get("checks", [])]
    exceptions = []
    for c in ver.get("checks", []):
        if c.get("status") in ("warn", "fail"):
            exceptions.append({
                "code": c.get("id"), "severity": c.get("status"),
                "message": c.get("check"), "detail": c.get("detail"),
                "evidence": c.get("evidence"),
            })
    for w in plan.get("warnings", []) or []:
        exceptions.append({"code": "PLAN", "severity": "warn", "message": str(w)})
    for w in inv.get("warnings", []) or []:
        exceptions.append({"code": "INVENTORY", "severity": "warn", "message": str(w)})
    for w in exp.get("warnings", []) or []:
        exceptions.append({"code": "EXPORT", "severity": "warn", "message": str(w)})
    if not case.get("case_id") and case:
        exceptions.append({"code": "CASE-ID", "severity": "warn",
                           "message": "case.json did not declare case_id; used inventory/plan value"})

    # evidence + uncertainty from the plan
    evidence = []
    for e in plan.get("entities", []) or []:
        src = e.get("source") or {}
        evidence.append({"element_id": e.get("id"), "element": "entity",
                         "label": e.get("label"), "doc": src.get("doc"),
                         "page": src.get("page"), "block": src.get("block"),
                         "quote": src.get("quote"), "status": src.get("status")})
    for r in plan.get("relations", []) or []:
        src = r.get("source") or {}
        evidence.append({"element_id": r.get("id"), "element": "relation",
                         "from": r.get("from"), "to": r.get("to"),
                         "type": r.get("kind"), "doc": src.get("doc"),
                         "page": src.get("page"), "block": src.get("block"),
                         "quote": src.get("quote"), "status": src.get("status")})
    uncertainty = []
    for e in plan.get("entities", []) or []:
        if e.get("compartment_assumed"):
            uncertainty.append({"element_id": e.get("id"), "issue": "compartment_assumed",
                                "detail": "no explicit localization cue in the source"})
        if e.get("type_assumed"):
            uncertainty.append({"element_id": e.get("id"), "issue": "entity_type_assumed",
                                "detail": "entity type not stated; defaulted to protein"})
    for w in plan.get("warnings", []) or []:
        uncertainty.append({"element_id": None, "issue": "plan", "detail": str(w)})
    changes = []
    if edit_report:
        changes.append({"action": "source-preserving edit",
                        "detail": edit_report.get("summary") or "applied patch",
                        "operations": edit_report.get("operations", [])})
    else:
        changes.append({"action": "generated", "detail":
                        f"figure generated from {plan.get('origin','materials')}; "
                        f"{len(plan.get('entities',[]) or [])} entities, "
                        f"{len(plan.get('relations',[]) or [])} relations"
                        + (", 1 chart" if plan.get("chart") else "")})

    fields, contract = contract_fields(case)
    if contract_unresolved:
        for key in contract_unresolved:
            exceptions.append({"code": "CONTRACT-UNRESOLVED", "severity": "fail",
                               "message": f"required output artifact unresolved: {key}"})
        if status == "success":
            status = "partial"
    resolved_primary = contract_map.get("editable_source") or (svg or {}).get("path")
    resolved_export = contract_map.get("export_artifact") or (pdf or {}).get("path") \
        or (png or {}).get("path")
    result = {
        "case_id": case_id,
        "status": status,
        "editable_source": resolved_primary,
        "export_artifact": resolved_export,
        "content_map": content_map,
        "compliance_checks": checks,
        "exceptions": exceptions,
        # ---- extended, non-contract evidence ----
        "summary": (f"Source-bound biological figure: {len(plan.get('entities',[]) or [])} "
                    f"entities, {len(plan.get('relations',[]) or [])} relations"
                    + (f", {len(plan.get('chart',{}).get('series',[]))} chart series"
                       if isinstance(plan.get("chart"), dict) else "")
                    + f"; editable SVG + {'PNG' if png else ''}{'/' if png and pdf else ''}"
                    f"{'PDF' if pdf else ''}."),
        "artifacts": artifacts,
        "output_artifacts": {a["role"]: a["path"] for a in artifacts},
        "contract": (contract or {}).get("value"),
        "contract_fields": fields,
        "contract_resolved": contract_map,
        "contract_unresolved": contract_unresolved,
        "evidence": evidence,
        "uncertainty": uncertainty,
        "changes": changes,
        "figure": {
            "title": spec.get("title") or plan.get("title"),
            "kind": spec.get("kind"),
            "mode": plan.get("mode", "generate"),
            "canvas_px": [spec.get("canvas", {}).get("width"),
                          spec.get("canvas", {}).get("height")],
            "counts": {
                "entities": len(plan.get("entities", []) or []),
                "relations": len(plan.get("relations", []) or []),
                "compartments": len(plan.get("compartments", []) or []),
                "chart_series": len(plan.get("chart", {}).get("series", []) or [])
                if isinstance(plan.get("chart"), dict) else 0,
            },
        },
        "verification": {"counts": ver.get("counts", {}),
                         "critical_failures": [c.get("id") for c in fails]},
        "export": {"png_dpi": (exp.get("exports", {}).get("png") or {}).get("dpi"),
                   "pdf_text_chars": (exp.get("exports", {}).get("pdf") or {}).get("text_chars"),
                   "backends": exp.get("backends", {})},
        "skill": {"name": "biological-mechanism-pathways", "version": "1.1.0"},
        "generated_at": now_utc_iso(),
    }
    if isinstance((contract or {}).get("value"), dict):
        for key, value in contract["value"].items():
            if key not in result:
                result[key] = contract_map.get(key, value)
    required_missing = [key for key in fields if key in CONTRACT_FIELDS
                        and (result.get(key) is None or result.get(key) == "")]
    if required_missing:
        result["contract_unresolved"] = list(dict.fromkeys(
            result["contract_unresolved"] + required_missing))
        for key in required_missing:
            result["exceptions"].append({"code": "CONTRACT-UNRESOLVED", "severity": "fail",
                                         "message": f"required output field unresolved: {key}"})
        if result["status"] == "success":
            result["status"] = "partial"
    write_json(out / "result.json", result)
    # human-readable summary
    lines = [f"# Result — {case_id}", "",
             f"- status: **{status}**",
             f"- editable source: `{result['editable_source']}`",
             f"- export: `{result['export_artifact']}`",
             f"- entities / relations: {result['figure']['counts']['entities']} / "
             f"{result['figure']['counts']['relations']}",
             f"- checks: {ver.get('counts', {})}", ""]
    if exceptions:
        lines.append("## Exceptions")
        for e in exceptions[:40]:
            lines.append(f"- {e.get('severity')} **{e.get('code')}**: {e.get('message')} — {e.get('detail','')}")
        lines.append("")
    if evidence:
        lines.append("## Evidence (first 30)")
        for e in evidence[:30]:
            q = (e.get("quote") or "")[:140]
            lines.append(f"- `{e.get('element_id')}` {e.get('label') or e.get('type','')} "
                         f"[{e.get('doc')} p{e.get('page')} {e.get('block')}] {q}")
    (out / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "status": result["status"],
                      "editable_source": result["editable_source"],
                      "export_artifact": result["export_artifact"],
                      "checks": ver.get("counts", {})}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
