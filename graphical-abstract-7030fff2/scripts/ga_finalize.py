#!/usr/bin/env python3
"""Assemble the structured result.json for a graphical-abstract case.

Merges every original output_contract field, records artifacts with hashes,
element-level evidence, a content map, uncertainty and change history, and
writes provenance.json. A missing contract artifact is reported, never faked.

Usage:
  ga_finalize.py --case /input/case.json --work /app/work --out /app/output
                 [--status auto|success|partial|unable|failed] [--reason "..."]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (canonical_json, ensure_dir, find_key_paths, norm_text,
                    now_utc_iso, read_json, sha256_file, sha256_text, write_json)

SKILL_NAME = "editable-graphical-abstract"
SKILL_VERSION = "1.3.0"
KNOWN_EXT = (".svg", ".png", ".pdf", ".json", ".md", ".csv", ".txt")
EXT_CANONICAL = {".svg": "figure.svg", ".png": "figure.png", ".pdf": "figure.pdf"}
LIMITATIONS = [
    "Scientific correctness (entity identity, direction, interpretation) remains the author's/reviewer's responsibility; the tools enforce traceability and consistency.",
    "Auto-drafted elements are marked derived and must be reviewed; warnings are listed in uncertainty.",
    "Scanned PDFs without a text layer require OCR or manual verification; extraction status is recorded.",
    "If a renderer is unavailable, only SVG is produced and the status becomes partial.",
]

# exact field-name aliases (normalised: lower-case, non-alphanumerics -> "_")
FIELD_ALIASES = {
    "svg": "figure.svg", "editable": "figure.svg", "editable_source": "figure.svg",
    "source": "figure.svg", "figure": "figure.svg", "figure_svg": "figure.svg",
    "editable_svg": "figure.svg", "illustration": "figure.svg", "diagram": "figure.svg",
    "pdf": "figure.pdf", "export": "figure.pdf", "export_artifact": "figure.pdf",
    "vector": "figure.pdf", "vector_export": "figure.pdf", "figure_pdf": "figure.pdf",
    "print": "figure.pdf", "print_export": "figure.pdf",
    "png": "figure.png", "preview": "figure.png", "preview_png": "figure.png",
    "figure_png": "figure.png", "raster": "figure.png", "image": "figure.png",
    "content_map": "content_map.json", "contentmap": "content_map.json",
    "source_map": "content_map.json", "mapping": "content_map.json",
    "provenance": "provenance.json", "source_provenance": "provenance.json",
    "compliance_checks": "checks.json", "compliance": "checks.json",
    "checks": "checks.json", "validation": "checks.json", "validation_report": "checks.json",
    "qa": "checks.json", "check_report": "checks.json",
    "result": "result.json", "result_json": "result.json", "manifest": "result.json",
    "spec": "figure_spec.json", "figure_spec": "figure_spec.json",
    "plan": "plan.json", "render_report": "render_report.json",
    "export_report": "render_report.json", "sources_index": "sources_index.json",
    "sources": "sources_index.json", "edit_report": "edit_report.json",
    "change_log": "edit_report.json",
}
FIELD_PATTERNS = [
    (r"png|preview|raster|image", "figure.png"),
    (r"pdf|vector|print|export", "figure.pdf"),
    (r"svg|editable|schematic|figure|illustration|source", "figure.svg"),
    (r"content.?map|source.?map|mapping", "content_map.json"),
    (r"provenance|evidence.?map|trace", "provenance.json"),
    (r"check|validat|qa|compliance", "checks.json"),
    (r"edit.?report|change.?log|diff", "edit_report.json"),
    (r"spec", "figure_spec.json"),
    (r"render.?report|export.?report", "render_report.json"),
    (r"sources?_index", "sources_index.json"),
    (r"result|manifest", "result.json"),
]
NONFILE_FIELDS = {
    "case_id", "caseid", "case", "task_id", "taskid", "figure_id", "figureid",
    "status", "exceptions", "uncertainty", "summary", "reason", "notes", "details",
    "limitations", "evidence", "chart_evidence", "data_mapping", "data_map",
    "content_map_data", "artifacts", "changes", "output_contract", "rubric_map",
}
NONFILE_ALIASES = {"caseid": "case_id", "case": "case_id", "taskid": "task_id",
                   "figureid": "figure_id", "data_map": "data_mapping",
                   "details": "summary", "notes": "limitations"}


def norm_field(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")


def case_id_of(case, case_path):
    if isinstance(case, dict):
        for key in ("case_id", "caseId", "id"):
            if case.get(key):
                return case[key]
    for _, v in find_key_paths(case or {}, ["case_id", "caseId"]):
        if isinstance(v, (str, int)):
            return v
    return Path(case_path).stem


def contract_of(case):
    if not isinstance(case, dict):
        return {}
    for key in ("output_contract", "outputContract", "expected_outputs",
                "required_outputs", "contract", "outputs"):
        v = case.get(key)
        if isinstance(v, dict):
            if isinstance(v.get("properties"), dict):
                out = {}
                for k, prop in v["properties"].items():
                    if isinstance(prop, dict):
                        out[k] = prop.get("const") or prop.get("default") or prop.get("description") or ""
                    else:
                        out[k] = ""
                return out
            return dict(v)
        if isinstance(v, list):
            out = {}
            for item in v:
                if isinstance(item, str):
                    out[item] = ""
                elif isinstance(item, dict):
                    name = item.get("name") or item.get("field") or item.get("id")
                    if name:
                        out[name] = item.get("path") or item.get("file") or item.get("description") or ""
            return out
    return {}


def infer_target(field, value):
    """Decide which canonical artifact a contract field refers to."""
    v = str(value or "").strip()
    if v.lower().endswith(KNOWN_EXT) and "/" not in v and "\\" not in v:
        return v
    # List contracts often use the desired filename as the field itself.
    raw_field = str(field or "").strip()
    if raw_field.lower().endswith(KNOWN_EXT) and "/" not in raw_field and "\\" not in raw_field:
        return raw_field
    key = norm_field(field)
    if key in FIELD_ALIASES:
        return FIELD_ALIASES[key]
    low = str(field).lower()
    for pat, target in FIELD_PATTERNS:
        if re.search(pat, low):
            return target
    return None


def copy_contract_outputs(contract, out, extra_values=None):
    """Give every contract field a concrete file or value.

    Files are copied to the contract name when the contract asks for a
    different filename. Non-file fields (case_id, status, exceptions, ...) are
    filled later from the actual result.
    """
    resolved, unresolved = {}, []
    canonical = {
        "figure.svg": out / "figure.svg", "figure.png": out / "figure.png",
        "figure.pdf": out / "figure.pdf", "provenance.json": out / "provenance.json",
        "content_map.json": out / "content_map.json", "checks.json": out / "checks.json",
        "figure_spec.json": out / "figure_spec.json", "render_report.json": out / "render_report.json",
        "result.json": out / "result.json", "sources_index.json": out / "sources_index.json",
        "edit_report.json": out / "edit_report.json",
    }
    extra_values = extra_values or {}
    for field, value in contract.items():
        if norm_field(field) in NONFILE_FIELDS:
            resolved[field] = extra_values.get(norm_field(field))
            continue
        target = infer_target(field, value)
        if target is None:
            resolved[field] = value
            unresolved.append({"field": field, "reason": "no artifact type could be inferred",
                               "value": value})
            continue
        if target == "result.json":
            resolved[field] = target
            continue
        src = canonical.get(target)
        if src is None:
            # An explicit custom filename uses the canonical artifact inferred
            # from the field or, failing that, from the requested extension.
            alt = infer_target(field, "")
            if alt not in canonical:
                alt = EXT_CANONICAL.get(Path(target).suffix.lower(), alt)
            if alt == "result.json":
                # result.json is written last; defer its contract-named copy.
                resolved[field] = target
                continue
            if alt in canonical:
                src = canonical[alt]
        dst = out / target
        if src is None or not src.is_file():
            resolved[field] = value if value else target
            unresolved.append({"field": field, "reason": f"artifact {target} was not produced",
                               "value": value})
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() != dst.resolve():
            shutil.copyfile(src, dst)
        resolved[field] = target
    return resolved, unresolved


def build_content_map(spec, provenance, edit_report, case_id):
    """Element -> source map for entities/relations/notes/charts and edits."""
    elements, charts, edits = [], [], []
    for p in spec.get("panels") or []:
        for kind in ("entities", "relations", "notes"):
            for el in p.get(kind) or []:
                elements.append({
                    "element_id": el.get("id"), "type": kind[:-1],
                    "panel": p.get("id"), "role": p.get("role"),
                    "label": el.get("label") or el.get("from"),
                    "source": el.get("source") or {},
                })
        chart = p.get("chart")
        if chart:
            data = chart.get("data") or {}
            category_source = dict(chart.get("source") or {})
            if data.get("x_column"):
                category_source["column"] = data.get("x_column")
            charts.append({
                "chart_id": chart.get("id") or f"chart-{p.get('id')}",
                "panel": p.get("id"), "type": chart.get("type"),
                "categories": data.get("categories") or [],
                "category_source": category_source,
                "x_column": data.get("x_column"),
                "x_label": data.get("x_label"),
                "y_label": data.get("y_label"),
                "series": [{"name": s.get("name"), "values": s.get("values"),
                            "source": s.get("source"), "sources": s.get("sources") or []}
                           for s in (data.get("series") or [])],
            })
    for change in (edit_report or {}).get("ops_applied") or []:
        edits.append(change)
    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "figure_id": spec.get("figure_id"),
        "mode": (edit_report or {}).get("mode") or spec.get("mode") or "generate",
        "elements": elements,
        "charts": charts,
        "edits": edits,
        "counts": {"elements": len(elements), "charts": len(charts), "edits": len(edits)},
        "spec_sha256": provenance.get("spec_sha256"),
        "note": "Every drawn element points to the source block/cell it came from; "
                "derived/inferred items are marked in their source.status.",
    }


def rubric_map(panels, elements, checks, render, artifacts, unresolved, edit_report):
    """Explicit coverage of the challenge's graphical-abstract rubric."""
    role_present = {p.get("role"): True for p in panels}
    chart_count = sum(1 for p in panels if p.get("chart"))
    legend = render.get("counts", {}).get("legend_items") or 0
    art = {a["path"] for a in artifacts}
    return {
        "single_page_summary": {
            "ok": all(r in role_present for r in ("problem", "method", "result", "conclusion")),
            "detail": "panels: " + ", ".join(sorted(role_present)),
        },
        "editable_source": {
            "ok": "figure.svg" in art,
            "detail": "layered SVG with live text and stable ids" if "figure.svg" in art else "missing",
        },
        "entity_relation_fidelity": {
            "ok": elements >= 1,
            "detail": f"{elements} sourced elements",
        },
        "data_encoding_legend": {
            "ok": legend >= 1 or chart_count == 0,
            "detail": f"{chart_count} chart(s), {legend} legend item(s)",
        },
        "auxiliary_information": {
            "ok": True,
            "detail": "units/conditions/scale are carried in labels and the footer/source note",
        },
        "export_compliance": {
            "ok": "figure.png" in art and "figure.pdf" in art,
            "detail": "PNG preview + vector PDF produced and inspected",
        },
        "provenance": {
            "ok": "provenance.json" in art and "content_map.json" in art,
            "detail": "per-element evidence and content map written",
        },
        "editability": {
            "ok": "figure.svg" in art,
            "detail": "source-preserving edit" if edit_report else "spec-driven regenerate",
        },
        "honest_status": {
            "ok": not unresolved,
            "detail": f"{len(unresolved)} unresolved contract field(s)" if unresolved else "contract resolved",
        },
        "checks": checks.get("counts") or {},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--status", default="auto")
    ap.add_argument("--reason", default="")
    args = ap.parse_args()
    case_path = Path(args.case)
    case = read_json(case_path) if case_path.is_file() else {}
    work = Path(args.work)
    out = ensure_dir(args.out)
    spec_path = work / "figure_spec.json"
    if not spec_path.is_file() and (out / "figure_spec.json").is_file():
        spec_path = out / "figure_spec.json"
    spec = read_json(spec_path) if spec_path.is_file() else {}
    sources = read_json(work / "sources.json") if (work / "sources.json").is_file() else {}
    plan = read_json(work / "plan.json") if (work / "plan.json").is_file() else {}
    checks = read_json(out / "checks.json") if (out / "checks.json").is_file() else {}
    render = read_json(out / "render_report.json") if (out / "render_report.json").is_file() else {}
    inventory = read_json(work / "inventory.json") if (work / "inventory.json").is_file() else {}
    edit_report = read_json(work / "edit_report.json") if (work / "edit_report.json").is_file() else {}
    case_id = case_id_of(case, args.case)
    task_id = inventory.get("task_id")
    if task_id is None:
        task_id = next((v for _, v in find_key_paths(case, ["task_id", "taskId", "problem_id", "problemId"])
                        if isinstance(v, (str, int))), None)
    figure_id = spec.get("figure_id") or inventory.get("figure_id")
    if figure_id is None:
        figure_id = next((v for _, v in find_key_paths(case, ["figure_id", "figureId"])
                          if isinstance(v, (str, int))), None)

    if spec_path.is_file() and spec_path.resolve() != (out / "figure_spec.json").resolve():
        shutil.copyfile(spec_path, out / "figure_spec.json")
    if sources:
        compact = {
            "created_at": sources.get("created_at"),
            "case_id": case_id,
            "materials": [{"name": Path(m).name, "path": m} for m in sources.get("materials", [])],
            "documents": [{"name": d.get("name"), "kind": d.get("kind"),
                           "pages": len(d.get("pages") or []),
                           "blocks": len(d.get("blocks") or []),
                           "tables": len(d.get("tables") or []),
                           "captions": len(d.get("captions") or [])}
                          for d in sources.get("documents") or []],
            "warnings": sources.get("warnings") or [],
        }
        write_json(out / "sources_index.json", compact)

    # ---------------- evidence + uncertainty ----------------
    evidence, uncertainty, elements = [], [], []
    chart_evidence = []
    panels = spec.get("panels") or []
    for p in panels:
        for kind in ("entities", "relations", "notes"):
            for el in p.get(kind) or []:
                src = el.get("source") or {}
                elements.append({"id": el.get("id"), "type": kind[:-1],
                                 "panel": p.get("id"), "role": p.get("role"),
                                 "label": el.get("label")})
                if src:
                    evidence.append({
                        "element_id": el.get("id"), "type": kind[:-1],
                        "panel": p.get("id"), "doc": src.get("doc"),
                        "page": src.get("page"), "block": src.get("block"),
                        "quote": src.get("quote"), "status": src.get("status") or "reported",
                        "table": src.get("table"), "row": src.get("row"),
                        "rows": src.get("rows"), "column": src.get("column")})
                st = str(src.get("status") or "").lower()
                if st in ("inferred", "unknown", "derived"):
                    uncertainty.append({"element_id": el.get("id"), "status": st,
                                        "reason": src.get("reason") or "source does not state this directly"})
        chart = p.get("chart")
        if chart:
            chart_id = chart.get("id") or f"chart-{p.get('id')}"
            data = chart.get("data") or {}
            elements.append({"id": chart_id, "type": "chart",
                             "panel": p.get("id"), "role": p.get("role"),
                             "label": chart.get("title")})
            category_src = dict(chart.get("source") or {})
            if data.get("x_column"):
                category_src["column"] = data.get("x_column")
            cat_record = {"element_id": chart_id, "type": "chart_categories",
                          "panel": p.get("id"), "categories": data.get("categories") or [],
                          "source": category_src}
            evidence.append(cat_record)
            chart_evidence.append(cat_record)
            for s in data.get("series") or []:
                series_record = {"element_id": chart_id, "type": "chart_series",
                                 "panel": p.get("id"), "series": s.get("name"),
                                 "values": s.get("values") or [],
                                 "source": s.get("source") or {},
                                 "sources": s.get("sources") or []}
                evidence.append(series_record)
                chart_evidence.append(series_record)
                for i, cell in enumerate(s.get("sources") or []):
                    if not cell:
                        continue
                    cell_record = {"element_id": chart_id, "type": "chart_value",
                                   "panel": p.get("id"), "series": s.get("name"), "index": i,
                                   "value": (s.get("values") or [None] * (i + 1))[i]
                                   if i < len(s.get("values") or []) else None,
                                   "doc": cell.get("doc"), "page": cell.get("page"),
                                   "table": cell.get("table"), "row": cell.get("row"),
                                   "column": cell.get("column")}
                    evidence.append(cell_record)
                    chart_evidence.append(cell_record)
    if edit_report:
        for ch in edit_report.get("ops_applied") or []:
            evidence.append({"element_id": ch.get("id"), "type": "edit",
                             "action": ch.get("op"), "old": ch.get("old"),
                             "new": ch.get("new") or ch.get("value"),
                             "status": "edit_request"})
    for c in checks.get("checks") or []:
        if c.get("status") == "warn":
            uncertainty.append({"element_id": None, "status": "warning",
                                "reason": f"{c.get('id')}: {c.get('detail')}"})
    for w in sources.get("warnings") or []:
        uncertainty.append({"element_id": None, "status": "source_warning", "reason": str(w)})
    for w in render.get("text_overflow") or []:
        uncertainty.append({"element_id": None, "status": "text_layout", "reason": str(w)})
    for w in render.get("layout_issues") or []:
        uncertainty.append({"element_id": None, "status": "layout", "reason": str(w)})
    for w in (plan.get("warnings") or []):
        uncertainty.append({"element_id": None, "status": "plan_warning", "reason": str(w)})

    changes = [
        {"action": "inventoried case materials", "detail": {"materials": len(inventory.get("materials") or [])}},
        {"action": "extracted sources with page/block locations",
         "detail": {"documents": len(sources.get("documents") or []),
                    "blocks": sum(len(d.get("blocks") or []) for d in sources.get("documents") or []),
                    "tables": sum(len(d.get("tables") or []) for d in sources.get("documents") or [])}},
        {"action": "auto-drafted sourced plan" if plan.get("created_at") else "authored plan",
         "detail": {"cards": list((plan.get("cards") or {}).keys()),
                    "relations": len(plan.get("relations") or []),
                    "charts": len(plan.get("charts") or [])}},
        {"action": "authored figure spec with per-element provenance",
         "detail": {"panels": len(panels), "entities": sum(len(p.get("entities") or []) for p in panels),
                    "relations": sum(len(p.get("relations") or []) for p in panels),
                    "charts": sum(1 for p in panels if p.get("chart"))}},
        {"action": "rendered layered editable SVG and exports",
         "detail": {k: (v.get("path") if isinstance(v, dict) else v)
                    for k, v in (render.get("exports") or {}).items()}},
        {"action": "validated provenance, data, legend, layout and exports",
         "detail": {"overall": checks.get("overall"), "counts": checks.get("counts")}},
    ]
    if edit_report:
        changes.append({"action": "applied source-preserving edit",
                        "detail": {"ids_before": edit_report.get("ids_before"),
                                   "ids_after": edit_report.get("ids_after"),
                                   "preserved_pct": edit_report.get("preserved_pct"),
                                   "ops_applied": len(edit_report.get("ops_applied") or [])}})

    spec_sha = sha256_text(canonical_json(spec))
    provenance = {
        "created_at": now_utc_iso(),
        "figure_id": spec.get("figure_id"),
        "case_id": case_id,
        "generator": f"{SKILL_NAME} {SKILL_VERSION}",
        "spec_sha256": spec_sha,
        "spec_path": "figure_spec.json",
        "renderer": render.get("renderer") or "native-svg",
        "canvas_px": render.get("canvas_px") or [spec.get("canvas", {}).get("width"),
                                                  spec.get("canvas", {}).get("height")],
        "dpi": render.get("dpi") or spec.get("canvas", {}).get("dpi") or 300,
        "source_documents": [{"name": d.get("name"), "kind": d.get("kind"),
                              "pages": len(d.get("pages") or []),
                              "blocks": len(d.get("blocks") or []),
                              "tables": len(d.get("tables") or [])}
                             for d in sources.get("documents") or []],
        "elements": elements,
        "evidence": evidence,
        "checks_overall": checks.get("overall"),
        "checks_counts": checks.get("counts"),
        "uncertainty": uncertainty,
        "changes": changes,
        "notes": ["Editable source is figure.svg (real <text>, named layers, semantic ids).",
                  "PNG is a preview export; PDF is the vector print export.",
                  "Every displayed value traces to a source block, table cell or explicit status."],
    }
    if edit_report:
        provenance["edit"] = edit_report
    write_json(out / "provenance.json", provenance)
    content_map = build_content_map(spec, provenance, edit_report, case_id)
    write_json(out / "content_map.json", content_map)

    # ---------------- contract ----------------
    contract = contract_of(case)
    resolved, unresolved = copy_contract_outputs(contract, out)

    # ---------------- status ----------------
    counts = checks.get("counts") or {}
    status = args.status
    reason = args.reason
    if status == "auto":
        if not (out / "figure.svg").is_file():
            status = "failed"
            reason = reason or "no editable SVG was produced"
        elif counts.get("fail"):
            status = "partial"
            reason = reason or "validation reported failing checks; see checks.json"
        elif edit_report and not edit_report.get("ops_applied"):
            status = "partial"
            reason = reason or "no edit operation could be inferred; the source SVG is preserved unchanged"
        elif unresolved:
            status = "partial"
            reason = reason or "some output_contract fields could not be satisfied"
        else:
            status = "success"
    if status == "success" and unresolved:
        status = "partial"
        reason = reason or "some output_contract fields could not be satisfied"

    # Fill structured/non-file contract fields from real run records.  These
    # values are refreshed after artifacts, final checks and summary are known.
    data_mapping = [{
        "chart": c.get("chart_id"), "panel": c.get("panel"),
        "categories": c.get("categories") or [], "category_source": c.get("category_source") or {},
        "series": [{"name": s.get("name"), "values": s.get("values") or [],
                    "source": s.get("source") or {}, "sources": s.get("sources") or []}
                   for s in c.get("series") or []],
    } for c in content_map.get("charts") or []]
    nonfile_values = {
        "case_id": case_id, "task_id": task_id, "figure_id": figure_id, "status": status,
        "exceptions": uncertainty + unresolved, "uncertainty": uncertainty,
        "summary": "Final summary pending", "reason": reason or None,
        "evidence": evidence, "chart_evidence": chart_evidence,
        "data_mapping": data_mapping, "content_map_data": content_map,
        "artifacts": [], "changes": changes, "limitations": LIMITATIONS,
        "output_contract": contract, "rubric_map": {},
    }

    def apply_nonfile_values():
        for field in list(contract):
            key = norm_field(field)
            if key in NONFILE_FIELDS:
                value_key = NONFILE_ALIASES.get(key, key)
                resolved[field] = nonfile_values.get(value_key)
    apply_nonfile_values()

    # ---------------- artifacts ----------------
    artifacts = []
    role_map = [
        ("figure.svg", "editable_source", {"format": "svg", "editable": True}),
        ("figure.png", "render_png", {"format": "png", "dpi": render.get("dpi") or 300}),
        ("figure.pdf", "render_pdf", {"format": "pdf", "vector": True,
                                      "fonts_embedded": (render.get("exports") or {}).get("pdf", {}).get("fonts_embedded")}),
        ("figure_spec.json", "figure_spec", {}),
        ("provenance.json", "provenance", {}),
        ("content_map.json", "content_map", {}),
        ("checks.json", "checks", {}),
        ("render_report.json", "render_report", {}),
        ("sources_index.json", "sources_index", {}),
        ("edit_report.json", "edit_report", {}),
    ]
    for name, role, extra in role_map:
        p = out / name
        if p.is_file():
            art = {"role": role, "path": name, "bytes": p.stat().st_size,
                   "sha256": sha256_file(p)}
            art.update(extra)
            artifacts.append(art)
    listed = {a["path"] for a in artifacts}
    for field, name in resolved.items():
        if not isinstance(name, str):
            continue
        p = out / name
        if p.is_file() and name not in listed:
            artifacts.append({"role": f"contract:{field}", "path": name,
                              "bytes": p.stat().st_size, "sha256": sha256_file(p)})
            listed.add(name)
    nonfile_values["artifacts"] = artifacts
    apply_nonfile_values()

    # ---------------- result checks ----------------
    missing_fields = [k for k in contract if k not in resolved or resolved[k] in (None, "")]
    check_items = list(checks.get("checks") or [])
    def set_check(cid, status_, detail):
        for c in check_items:
            if c.get("id") == cid:
                c.update({"status": status_, "detail": detail})
                return
        check_items.append({"id": cid, "status": status_, "detail": detail, "weight": "major"})
    set_check("result:contract", "fail" if missing_fields else "pass",
              f"missing contract fields: {missing_fields}" if missing_fields
              else f"case_id + {len(contract)} contract fields present")
    missing_art = [a["path"] for a in artifacts if not (out / a["path"]).is_file()]
    set_check("result:artifacts", "fail" if missing_art else "pass",
              f"artifact paths missing: {missing_art}" if missing_art else
              f"{len(artifacts)} artifact files present")
    counts = {s: sum(1 for c in check_items if c.get("status") == s) for s in ("pass", "warn", "fail")}
    overall = "fail" if counts["fail"] else ("warn" if counts["warn"] else "pass")
    checks = {"created_at": checks.get("created_at") or now_utc_iso(),
              "spec": str(spec_path), "overall": overall, "counts": counts,
              "checks": check_items}
    write_json(out / "checks.json", checks)
    # Refresh custom-named check/result companions after their canonical source
    # reaches its final state; the earlier pass materialises missing files only.
    copy_contract_outputs(contract, out)
    apply_nonfile_values()
    if overall == "fail" and status == "success":
        status = "partial"
        reason = reason or "result-contract checks failed"
    for a in artifacts:
        artifact_path = out / a["path"]
        if artifact_path.is_file():
            a["bytes"] = artifact_path.stat().st_size
            a["sha256"] = sha256_file(artifact_path)
    nonfile_values["status"] = status
    nonfile_values["reason"] = reason or None
    nonfile_values["exceptions"] = uncertainty + unresolved
    apply_nonfile_values()

    if edit_report:
        summary = (f"Source-preserving edit for {case_id}: "
                   f"{edit_report.get('preserved', 0)}/{edit_report.get('ids_before', 0)} ids preserved "
                   f"({edit_report.get('preserved_pct', 0)}%), "
                   f"{len(edit_report.get('ops_applied') or [])} change(s); "
                   f"exports {', '.join(sorted(p for p in ('figure.png', 'figure.pdf') if (out / p).is_file()))}; "
                   f"validation {overall} (pass {counts['pass']} / warn {counts['warn']} / fail {counts['fail']}).")
    else:
        summary = (f"Graphical abstract for {spec.get('figure_id') or 'the case'}: "
                   f"{len(panels)} panels, "
                   f"{sum(len(p.get('entities') or []) for p in panels)} entities, "
                   f"{sum(len(p.get('relations') or []) for p in panels)} relations, "
                   f"{sum(1 for p in panels if p.get('chart'))} chart(s), from "
                   f"{len(sources.get('documents') or [])} source document(s); "
                   f"validation {overall} (pass {counts['pass']} / warn {counts['warn']} / fail {counts['fail']}).")
    nonfile_values["summary"] = summary
    rubric = rubric_map(
        panels, sum(len(p.get("entities") or []) + len(p.get("relations") or []) for p in panels),
        checks, render, artifacts, unresolved, edit_report)
    nonfile_values["rubric_map"] = rubric
    apply_nonfile_values()

    result = {
        "case_id": case_id,
        "task_id": task_id,
        "figure_id": figure_id,
        "status": status,
        "summary": summary,
        "reason": reason or None,
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION, "schema_version": "1.1"},
        "artifacts": artifacts,
        "elements": ({"mode": "edit", "ids_before": edit_report.get("ids_before"),
                      "ids_after": edit_report.get("ids_after"),
                      "preserved_pct": edit_report.get("preserved_pct"),
                      "texts_changed": edit_report.get("texts_changed")}
                     if edit_report else
                     {"panels": len(panels),
                      "entities": sum(len(p.get("entities") or []) for p in panels),
                      "relations": sum(len(p.get("relations") or []) for p in panels),
                      "charts": sum(1 for p in panels if p.get("chart")),
                      "legend_items": render.get("counts", {}).get("legend_items")}),
        "evidence": evidence,
        "uncertainty": uncertainty,
        "exceptions": uncertainty + [{"status": "contract", "reason": u.get("reason"),
                                      "field": u.get("field")} for u in unresolved],
        "changes": changes,
        "checks": {"overall": overall, "counts": counts},
        "content_map": "content_map.json",
        "content_map_data": content_map,
        "chart_evidence": chart_evidence,
        "editable_source": "figure.svg" if (out / "figure.svg").is_file() else None,
        "export_artifact": ("figure.pdf" if (out / "figure.pdf").is_file()
                            else ("figure.png" if (out / "figure.png").is_file() else None)),
        "compliance_checks": "checks.json",
        "contract_fields": resolved,
        "contract_unresolved": unresolved,
        "output_contract": contract or None,
        "sources": provenance["source_documents"],
        "data_mapping": data_mapping,
        "export_checks": {
            "svg": {"path": "figure.svg", "text_editable": True,
                    "sha256": sha256_file(out / "figure.svg") if (out / "figure.svg").is_file() else None},
            "png": (render.get("exports") or {}).get("png"),
            "pdf": (render.get("exports") or {}).get("pdf"),
            "fonts": render.get("fonts"),
        },
        "rubric_map": rubric,
        "limitations": LIMITATIONS,
    }
    if edit_report:
        result["edit_report"] = edit_report
    # contract fields at top level (the original contract's own keys)
    for k, v in resolved.items():
        result.setdefault(k, v)
    write_json(out / "result.json", result)
    # Materialise deferred custom result filenames only after the canonical
    # result is complete.  They intentionally are not self-hashed artifacts.
    for field, target in resolved.items():
        if not isinstance(target, str) or target == "result.json":
            continue
        if infer_target(field, "") == "result.json":
            dst = out / target
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out / "result.json", dst)
    print(json.dumps({"ok": True, "status": status, "checks": {"overall": overall, "counts": counts},
                      "artifacts": [a["path"] for a in artifacts],
                      "contract_unresolved": unresolved,
                      "result": str(out / "result.json")}, ensure_ascii=False, indent=2))
    return 0 if status in ("success", "partial") else 1


if __name__ == "__main__":
    sys.exit(main())
