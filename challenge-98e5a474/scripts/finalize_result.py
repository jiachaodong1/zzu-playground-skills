#!/usr/bin/env python3
"""Assemble the standard result.json for a case.

Merges every original output_contract field, sets case_id, records artifacts,
evidence, uncertainty and changes, and writes provenance.json.

Usage:
  finalize_result.py --case /input/case.json --work /app/work --out /app/output
                     [--status auto|success|partial|unable|failed] [--reason ...]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, find_key_paths, read_json, write_json,
                    now_utc_iso, sha256_file)


def find_contract(case):
    for path, v in find_key_paths(case, ["output_contract", "outputContract",
                                        "expected_outputs", "required_outputs",
                                        "contract", "outputs"]):
        if isinstance(v, (dict, list)):
            return v
    return None


def contract_fields(case):
    contract = find_contract(case)
    if isinstance(contract, list):
        return [str(x) for x in contract]
    if isinstance(contract, dict):
        return [str(k) for k in contract]
    return []


def case_id_of(case, case_path):
    for key in ("case_id", "caseId", "id"):
        if isinstance(case, dict) and case.get(key):
            return case[key]
    m = None
    for path, v in find_key_paths(case, ["case_id", "caseId"]):
        if isinstance(v, (str, int)):
            return v
    return Path(case_path).stem


CONTRACT_EXTS = {".svg", ".png", ".pdf", ".json", ".md", ".csv", ".tsv",
                 ".txt", ".tif", ".tiff", ".eps"}


def build_content_map(spec):
    """Bind public list/map contracts to the actual figure elements."""
    return {
        "entities": [{"id": x.get("id"), "label": x.get("label"),
                      "role": x.get("role") or x.get("category"),
                      "source": x.get("source") or None}
                     for x in spec.get("nodes", [])],
        "relations": [{"id": x.get("id"), "from": x.get("from"), "to": x.get("to"),
                       "type": x.get("kind"), "label": x.get("label"),
                       "source": x.get("source") or None}
                      for x in spec.get("edges", [])],
        "legend": list(spec.get("legend", []) or []),
        "data": list((spec.get("data") or {}).get("series", []) or []),
    }


def _contract_filename(value):
    if isinstance(value, dict):
        value = value.get("path") or value.get("filename") or value.get("name")
    if not isinstance(value, str) or not value.strip():
        return None
    # Contract paths are deliberately confined to one output-directory basename.
    name = Path(value.strip()).name
    return name if Path(name).suffix.lower() in CONTRACT_EXTS else None


def materialize_contract_artifacts(case, out, artifacts):
    """Materialize exact, key-aware contract filenames; never guess by substring."""
    contract = find_contract(case)
    resolved, unresolved = {}, []
    if not isinstance(contract, dict):
        return resolved, unresolved
    by_role = {a.get("role"): a for a in artifacts}
    role_by_key = {
        "editable_source": "editable_source", "source": "editable_source",
        "export_artifact": "render_pdf", "export": "render_pdf",
        "preview": "render_png", "figure_spec": "figure_spec", "spec": "figure_spec",
        "provenance": "provenance", "source_map": "provenance",
        "compliance_checks": "checks", "checks": "checks", "verification": "checks",
        "content_map": "content_map", "exceptions": "exceptions",
    }
    format_role = {"svg": "editable_source", "pdf": "render_pdf", "png": "render_png"}
    for key, value in contract.items():
        filename = _contract_filename(value)
        if not filename:
            continue
        if key == "result" or filename == "result.json":
            resolved[key] = "result.json"
            continue
        fmt = Path(filename).suffix.lstrip(".").lower()
        declared = value.get("format") if isinstance(value, dict) else None
        if declared and str(declared).lower().lstrip(".") != fmt:
            unresolved.append(key)
            continue
        role = role_by_key.get(key) or format_role.get(fmt)
        if key == "export_artifact":
            role = format_role.get(fmt)
        item = by_role.get(role or "")
        if not item and role == "editable_source":
            item = by_role.get("edited_source") or by_role.get("original_source")
        if not item:
            # A JSON alias may select a same-format artifact by exact role only;
            # never satisfy a TIFF/EPS/etc request with an SVG or PDF.
            candidates = [a for a in artifacts
                          if str(a.get("format") or Path(a.get("path", "")).suffix.lstrip(".")).lower() == fmt]
            item = candidates[0] if len(candidates) == 1 else None
        src = out / str((item or {}).get("path") or "")
        if item is None or not src.is_file():
            unresolved.append(key)
            continue
        dst = out / filename
        try:
            if src.resolve() != dst.resolve():
                shutil.copyfile(src, dst)
            resolved[key] = filename
            if filename != item.get("path"):
                artifacts.append({"role": "contract_alias", "path": filename,
                                  "source": item.get("path"), "format": fmt,
                                  "bytes": dst.stat().st_size, "sha256": sha256_file(dst)})
        except Exception:
            unresolved.append(key)
    return resolved, unresolved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--status", default="auto")
    ap.add_argument("--reason", default="")
    args = ap.parse_args()

    case = read_json(args.case)
    work = Path(args.work)
    out = ensure_dir(args.out)
    spec_path = work / "figure_spec.json"
    if not spec_path.is_file() and (work / "figure_spec.resolved.json").is_file():
        spec_path = work / "figure_spec.resolved.json"
    spec = read_json(spec_path) if spec_path.is_file() else {}
    checks = read_json(out / "checks.json") if (out / "checks.json").is_file() else {}
    render = read_json(out / "render_report.json") if (out / "render_report.json").is_file() else {}

    # copy the editable spec into the deliverable directory
    if spec_path.is_file():
        shutil.copyfile(spec_path, out / "figure_spec.json")
    if (work / "sources.json").is_file():
        # keep a compact source index beside the figure for review
        sources = read_json(work / "sources.json")
        compact = {
            "created_at": sources.get("created_at"),
            "materials": sources.get("materials", []),
            "documents": [{"name": d.get("name"), "kind": d.get("kind"),
                           "pages": len(d.get("pages", [])),
                           "blocks": len(d.get("blocks", [])),
                           "tables": len(d.get("tables", []))}
                          for d in sources.get("documents", [])],
            "warnings": sources.get("warnings", []),
        }
        write_json(out / "sources_index.json", compact)

    status = args.status
    if status == "auto":
        counts = (checks.get("counts") or {})
        if counts.get("fail") or counts.get("warn"):
            status = "partial"
        elif checks.get("overall") == "pass":
            status = "success"
        elif (out / "figure.svg").is_file():
            status = "partial"
        else:
            status = "failed"
    if status == "partial" and not args.reason:
        args.reason = "validation reported warnings or failures; see checks.json"

    pdf_fonts = False
    pdf_path = out / "figure.pdf"
    if pdf_path.is_file():
        try:
            data = pdf_path.read_bytes()
            pdf_fonts = any(t in data for t in (b"/FontFile", b"/FontFile2", b"/FontFile3"))
        except Exception:
            pdf_fonts = False
    artifacts = []
    roles = {
        "svg": ("editable_source", {"format": "svg", "editable": True}),
        "png": ("render_png", {"format": "png", "dpi": (render.get("png_dpi") or 300)}),
        "pdf": ("render_pdf", {"format": "pdf", "vector": True,
                               "fonts_embedded": pdf_fonts}),
    }
    for fmt, meta in roles.items():
        p = out / f"figure.{fmt}"
        if p.is_file():
            role, extra = meta
            art = {"role": role, "path": p.name, "bytes": p.stat().st_size,
                   "sha256": sha256_file(p)}
            art.update(extra)
            artifacts.append(art)
    for name, role in (("figure_spec.json", "figure_spec"),
                       ("provenance.json", "provenance"),
                       ("checks.json", "checks"),
                       ("render_report.json", "render_report")):
        p = out / name
        if p.is_file():
            artifacts.append({"role": role, "path": name, "bytes": p.stat().st_size})

    evidence = []
    uncertainty = []
    for k in ("nodes", "edges"):
        for el in spec.get(k, []):
            src = el.get("source") or {}
            if src:
                evidence.append({"element_id": el.get("id"),
                                 "doc": src.get("doc"), "page": src.get("page"),
                                 "block": src.get("block"), "quote": src.get("quote")})
            st = el.get("status", "reported")
            if st in ("inferred", "unknown"):
                uncertainty.append({"element_id": el.get("id"), "status": st,
                                    "reason": el.get("notes") or src.get("reason") or "not stated"})
    for w in (checks.get("checks") or []):
        if w.get("status") == "warn" and w.get("id", "").startswith(("evidence:", "pdf:", "png:")):
            uncertainty.append({"element_id": None, "status": "warning",
                                "reason": f"{w['id']}: {w['detail']}"})

    provenance = {
        "created_at": now_utc_iso(),
        "figure_id": spec.get("figure_id"),
        "case_id": case_id_of(case, args.case),
        "generator": "editable-research-schematics skill",
        "spec_version": spec.get("schema_version"),
        "renderer": render.get("renderer"),
        "source_documents": [m for m in (read_json(work / "sources.json").get("materials", [])
                                         if (work / "sources.json").is_file() else [])],
        "checks_overall": checks.get("overall"),
        "uncertainty": uncertainty,
        "changes": [
            {"action": "extracted sources with page/block locations"},
            {"action": "authored figure spec with per-element provenance"},
            {"action": "rendered editable SVG and exports"},
            {"action": "validated legend/data, provenance and export compliance"},
        ],
    }
    write_json(out / "provenance.json", provenance)
    if not any(a["role"] == "provenance" for a in artifacts):
        artifacts.append({"role": "provenance", "path": "provenance.json"})

    content_map = build_content_map(spec)
    compliance_checks = [{"id": c.get("id"), "status": c.get("status"),
                          "detail": c.get("detail"), "weight": c.get("weight")}
                         for c in (checks.get("checks") or [])]
    exceptions = [{"code": c.get("id"), "severity": c.get("status"),
                   "message": c.get("detail")}
                  for c in (checks.get("checks") or [])
                  if c.get("status") in ("warn", "fail")]
    write_json(out / "content_map.json", content_map)
    write_json(out / "exceptions.json", exceptions)
    artifacts.append({"role": "content_map", "path": "content_map.json", "format": "json",
                      "bytes": (out / "content_map.json").stat().st_size})
    artifacts.append({"role": "exceptions", "path": "exceptions.json", "format": "json",
                      "bytes": (out / "exceptions.json").stat().st_size})

    # Honour exact filenames named by a map contract and report anything unresolved.
    contract_map, contract_unresolved = materialize_contract_artifacts(case, out, artifacts)
    result_aliases = {"contract_resolved": contract_map,
                      "contract_unresolved": contract_unresolved}

    editable_source = contract_map.get("editable_source") or next(
        (a["path"] for a in artifacts if a.get("role") == "editable_source"), None)
    export_artifact = contract_map.get("export_artifact") or next(
        (a["path"] for a in artifacts if a.get("role") == "render_pdf"), None) or next(
        (a["path"] for a in artifacts if a.get("role") == "render_png"), None)
    result = {
        "case_id": case_id_of(case, args.case),
        "task_id": (case.get("task_id") if isinstance(case, dict) else None),
        "status": status,
        "editable_source": editable_source,
        "export_artifact": export_artifact,
        "content_map": content_map,
        "compliance_checks": compliance_checks,
        "exceptions": exceptions,
        "summary": (f"Generated {spec.get('figure_id', 'figure')} from "
                    f"{len(provenance['source_documents'])} source document(s); "
                    f"editable SVG plus PNG/PDF exports; validation {checks.get('overall', 'not run')}."),
        "reason": args.reason or None,
        "figure": {
            "figure_id": spec.get("figure_id"),
            "kind": spec.get("kind"),
            "title": spec.get("title"),
            "canvas": spec.get("canvas"),
        },
        "artifacts": artifacts,
        "evidence": evidence,
        "element_sources": [
            {"element_id": el.get("id"), "label": el.get("label"),
             "status": el.get("status", "reported"),
             "source": el.get("source") or None}
            for kind in ("nodes", "edges") for el in spec.get(kind, [])],
        "uncertainty": uncertainty,
        "changes": provenance["changes"],
        "checks": {"overall": checks.get("overall"), "counts": checks.get("counts")},
        "render": {"renderer": render.get("renderer"), "formats": render.get("formats"),
                   "png_dpi": render.get("png_dpi"),
                   "warnings": render.get("warnings", [])},
        "output_contract": find_contract(case),
        **result_aliases,
    }
    contract = find_contract(case)
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k not in result:
                result[k] = v
    required_missing = [k for k in contract_fields(case)
                        if k in ("case_id", "status", "editable_source", "export_artifact",
                                 "content_map", "compliance_checks", "exceptions")
                        and (result.get(k) is None or result.get(k) == "")]
    unresolved = list(dict.fromkeys(contract_unresolved + required_missing))
    result["contract_unresolved"] = unresolved
    if unresolved:
        for key in unresolved:
            exceptions.append({"code": "CONTRACT-UNRESOLVED", "severity": "fail",
                               "message": f"required output field/artifact unresolved: {key}"})
        write_json(out / "exceptions.json", exceptions)
    if status == "success" and (unresolved or (checks.get("counts") or {}).get("fail")
                                or (checks.get("counts") or {}).get("warn")):
        status = "partial"
        result["status"] = status
        result["reason"] = args.reason or "validation or required output contract fields remain unresolved"
    write_json(out / "result.json", result)
    print(json.dumps({"ok": True, "status": status, "artifacts": len(artifacts),
                      "result": str(out / "result.json")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
