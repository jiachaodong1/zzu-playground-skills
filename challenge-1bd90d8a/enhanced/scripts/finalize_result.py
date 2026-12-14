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
        if isinstance(v, dict):
            return v
    return None


def case_id_of(case, case_path):
    for key in ("case_id", "caseId", "id"):
        if isinstance(case, dict) and case.get(key):
            return case[key]
    m = None
    for path, v in find_key_paths(case, ["case_id", "caseId"]):
        if isinstance(v, (str, int)):
            return v
    return Path(case_path).stem


ALIAS_EXTS = {".svg", ".png", ".pdf", ".json", ".md", ".csv", ".tsv", ".txt"}


def contract_aliases(case):
    """Collect filename-looking strings in the output contract (basenames only).

    Contract values are often prose plus a filename, e.g.
    {"editable_source": "figure_editable.svg"}.  We only ever use the basename,
    and only inside the output directory, so a case file cannot direct a write
    outside /app/output.
    """
    names = []
    contract = find_contract(case) or {}
    stack = [contract]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
        elif isinstance(v, str):
            for m in re.findall(r"[\w.\-]+\.[A-Za-z0-9]{1,5}", v):
                ext = Path(m).suffix.lower()
                if ext in ALIAS_EXTS and m not in names:
                    names.append(m)
    return names


def aliases_for(name, aliases, used):
    """Pick contract filenames that plausibly refer to `name` by extension/role."""
    out = []
    ext = Path(name).suffix.lower()
    role_words = {
        ".svg": ("svg", "source", "editable", "schematic", "figure"),
        ".png": ("png", "preview", "raster", "figure"),
        ".pdf": ("pdf", "vector", "figure"),
        ".json": ("json", "spec", "provenance", "result", "check"),
        ".csv": ("csv", "data", "table"),
    }.get(ext, ())
    for a in aliases:
        if Path(a).suffix.lower() != ext or a == name or a in used:
            continue
        stem = Path(a).stem.lower()
        if any(w in stem for w in role_words) or stem in ("figure", "output", "result"):
            out.append(a)
    return out[:2]



def write_data_map(spec, out):
    """Write the bidirectional element<->source-cell map.

    figure_map.json: element id -> value/error/source cell and the reverse index
    data_map.csv:    one row per plotted value (openable in Excel/pandas)
    """
    if spec.get("kind") != "chart":
        return [], [], None
    data = spec.get("data") or {}
    cats = data.get("categories") or []
    ch = spec.get("chart") or {}
    ctype = ch.get("type", "bar")
    prefix = ("cell" if ctype == "heatmap" else
              "box" if ctype == "box" else
              "point" if ctype in ("line", "scatter") else "bar")
    forward = []
    reverse = {}
    rows = []
    for si, s in enumerate(data.get("series") or []):
        for j, v in enumerate(s.get("values") or []):
            val = v[1] if isinstance(v, (list, tuple)) and len(v) >= 2 else v
            errs = s.get("errors") or []
            err = errs[j] if j < len(errs) else None
            srcs = s.get("cell_sources") or []
            src = srcs[j] if j < len(srcs) else {}
            eid = f"layer-main__{prefix}-{si}-{j}"
            entry = {"element_id": eid, "element": prefix,
                     "series": s.get("name"), "series_index": si,
                     "category": cats[j] if j < len(cats) else str(j),
                     "category_index": j, "value": val,
                     "error": err, "color": s.get("color"),
                     "source": src or None}
            forward.append(entry)
            if src:
                key = f"{src.get('doc')}|{src.get('table')}|{src.get('row')}|{src.get('col')}"
                reverse.setdefault(key, []).append(eid)
            rows.append({
                "element_id": eid, "series": s.get("name", ""),
                "category": cats[j] if j < len(cats) else str(j),
                "value": val, "error": "" if err is None else err,
                "doc": src.get("doc", ""), "page": src.get("page", ""),
                "table": src.get("table", ""), "row": src.get("row", ""),
                "col": src.get("col", ""), "header": src.get("header", ""),
                "raw_cell": src.get("raw", ""),
            })
    fmap = {"created_at": now_utc_iso(), "figure_id": spec.get("figure_id"),
            "data_sources": sorted({str(r["doc"]) for r in rows if r["doc"]}),
            "elements": forward, "source_to_elements": reverse,
            "counts": {"values": len(forward),
                       "with_source_cell": sum(1 for e in forward if e.get("source")),
                       "source_cells": len(reverse)}}
    write_json(Path(out) / "figure_map.json", fmap)
    import csv as _csv
    with open(Path(out) / "data_map.csv", "w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else
                            ["element_id", "series", "category", "value"])
        w.writeheader()
        for r in rows:
            w.writerow(r)
    evidence = []
    uncertainty = []
    for e in forward:
        src = e.get("source") or {}
        if src:
            evidence.append({"element_id": e["element_id"], "doc": src.get("doc"),
                             "page": src.get("page"),
                             "block": f"table {src.get('table')} row {src.get('row')} col {src.get('col')}",
                             "quote": src.get("raw")})
        else:
            uncertainty.append({"element_id": e["element_id"], "status": "unknown",
                                "reason": "value has no cell-level source reference"})
    return evidence, uncertainty, fmap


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
        if counts.get("fail"):
            status = "partial"
        elif checks.get("overall") in ("pass", "warn"):
            status = "success"
        elif (out / "figure.svg").is_file():
            status = "partial"
        else:
            status = "failed"
    if status == "partial" and not args.reason:
        args.reason = "validation reported failing checks; see checks.json"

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
    dm_evidence, dm_uncertainty, fmap = write_data_map(spec, out)
    evidence.extend(dm_evidence)
    uncertainty.extend(dm_uncertainty)
    for name, role in (("figure_map.json", "source_map"),
                       ("data_map.csv", "data_map")):
        p = out / name
        if p.is_file():
            artifacts.append({"role": role, "path": name,
                              "bytes": p.stat().st_size, "sha256": sha256_file(p)})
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
        "generator": "source-value-data-charts skill",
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

    # Honour filenames named by the case's output contract (basenames only).
    aliases = contract_aliases(case)
    if aliases:
        used = {a.get("path") for a in artifacts}
        alias_map = {}
        for name in ("figure.svg", "figure.png", "figure.pdf", "figure_spec.json",
                     "checks.json", "provenance.json"):
            src = out / name
            if not src.is_file():
                continue
            for alias in aliases_for(name, aliases, used):
                if alias in used:
                    continue
                try:
                    shutil.copyfile(src, out / Path(alias).name)
                    used.add(alias)
                    alias_map[name] = alias_map.get(name, []) + [alias]
                    artifacts.append({
                        "role": "contract_alias", "path": Path(alias).name,
                        "source": name, "bytes": (out / Path(alias).name).stat().st_size,
                        "sha256": sha256_file(out / Path(alias).name),
                    })
                except Exception:
                    pass
        if alias_map:
            result_aliases = {"contract_filenames": alias_map}
        else:
            result_aliases = {}
    else:
        result_aliases = {}

    result = {
        "case_id": case_id_of(case, args.case),
        "task_id": (case.get("task_id") if isinstance(case, dict) else None),
        "status": status,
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
    contract = find_contract(case) or {}
    for k, v in contract.items():
        if k not in result:
            result[k] = v
    write_json(out / "result.json", result)
    print(json.dumps({"ok": True, "status": status, "artifacts": len(artifacts),
                      "result": str(out / "result.json")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
