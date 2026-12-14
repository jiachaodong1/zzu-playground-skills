#!/usr/bin/env python3
"""Validate a rendered research schematic against its spec and sources.

Checks: structure/ids, provenance and quote matching, edge semantics, legend
one-to-one and colors, chart series/legend, SVG text/editability, PNG DPI,
PDF font embedding and text extraction, label overlap, result.json contract.

Usage:
  validate_figure.py --spec figure_spec.json --out OUTDIR
                     [--sources sources.json] [--require png,pdf]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (bbox_area, bbox_intersection, contains_quote, ensure_dir,
                    norm_text, read_json, write_json, now_utc_iso)

SVG_NS = "{http://www.w3.org/2000/svg}"


def check(checks, cid, status, detail, weight="major"):
    checks.append({"id": cid, "status": status, "detail": detail, "weight": weight})


def png_info(path):
    info = {"width": None, "height": None, "dpi": None}
    with open(path, "rb") as f:
        sig = f.read(8)
        if sig != b"\x89PNG\r\n\x1a\n":
            return info
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            length = struct.unpack(">I", hdr[:4])[0]
            ctype = hdr[4:8]
            data = f.read(length)
            f.read(4)  # crc
            if ctype == b"IHDR":
                info["width"], info["height"] = struct.unpack(">II", data[:8])
            elif ctype == b"pHYs":
                ppux, ppuy, unit = struct.unpack(">IIB", data[:9])
                if unit == 1:
                    info["dpi"] = round(ppux * 0.0254, 1)
            elif ctype == b"IEND":
                break
    return info


def pdf_text(path):
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, path, "-"], capture_output=True, text=True, timeout=90)
        if r.returncode == 0:
            return r.stdout
    except Exception:
        pass
    return None


def load_sources(path):
    if not path or not os.path.isfile(path):
        return None
    return read_json(path)


def source_haystack(sources):
    if not sources:
        return ""
    chunks = []
    for key, val in (sources.get("normalized_text_by_page") or {}).items():
        chunks.append(val)
    if not chunks:
        for b in (sources.get("evidence_index") or {}).values():
            chunks.append(norm_text(b.get("text", "")))
    return " ".join(chunks)


def check_evidence(spec, sources, checks):
    hay = source_haystack(sources)
    have_sources = bool(hay)
    missing = 0
    unmatched = 0
    for kind in ("nodes", "edges"):
        for el in spec.get(kind, []):
            eid = el.get("id")
            status = el.get("status", "reported")
            src = el.get("source") or {}
            if status in ("inferred", "unknown"):
                if not (el.get("notes") or src.get("reason")):
                    check(checks, f"evidence:{eid}", "warn",
                          f"{kind[:-1]} {eid} is {status} but has no reason/notes")
                continue
            if not src:
                missing += 1
                check(checks, f"evidence:{eid}", "fail",
                      f"{kind[:-1]} {eid} has no source and is not marked inferred/unknown")
                continue
            if not src.get("quote"):
                check(checks, f"evidence:{eid}", "warn",
                      f"{kind[:-1]} {eid} has a source without a quote")
                continue
            if have_sources and not contains_quote(hay, src["quote"]):
                unmatched += 1
                check(checks, f"evidence:{eid}", "warn",
                      f"{kind[:-1]} {eid} quote was not found verbatim in extracted sources: "
                      f"{str(src['quote'])[:80]!r}")
    if missing == 0:
        check(checks, "evidence:presence", "pass", "every reported element has a source")
    if unmatched and have_sources:
        check(checks, "evidence:quotes", "warn",
              f"{unmatched} quote(s) did not match the extracted text exactly; review before submission")
    elif have_sources:
        check(checks, "evidence:quotes", "pass", "all quoted evidence matched extracted text")


def check_legend(spec, checks):
    nodes = spec.get("nodes", [])
    edges = spec.get("edges", [])
    categories = {}
    for n in nodes:
        key = n.get("role") or n.get("shape") or "entity"
        categories.setdefault(key, 0)
        categories[key] += 1
    for e in edges:
        key = e.get("kind") or "activation"
        categories.setdefault(key, 0)
        categories[key] += 1
    legend = spec.get("legend") or []
    keys = [str(x.get("key", "")) for x in legend]
    labels = [str(x.get("label", "")) for x in legend]
    if len(keys) != len(set(keys)):
        check(checks, "legend:unique_keys", "fail", "legend keys are not unique")
    else:
        check(checks, "legend:unique_keys", "pass", "legend keys are unique")
    if len(labels) != len(set(labels)):
        check(checks, "legend:unique_labels", "warn", "legend labels are not unique")
    colors = [str(x.get("color", "")).lower() for x in legend if x.get("color")]
    if len(colors) != len(set(colors)):
        check(checks, "legend:unique_colors", "warn",
              "two legend entries share a color; check category mapping")
    key_set = set(keys)
    missing = [k for k in categories if k not in key_set]
    if missing:
        check(checks, "legend:coverage", "warn",
              f"categories missing from legend: {missing}")
    else:
        check(checks, "legend:coverage", "pass",
              "every node role and edge kind appears in the legend")
    if spec.get("kind") == "chart":
        series_names = [str(s.get("name", "")) for s in (spec.get("data") or {}).get("series", [])]
        labels_norm = {norm_text(x) for x in labels}
        missing_series = [s for s in series_names if norm_text(s) not in labels_norm]
        if series_names and missing_series:
            check(checks, "legend:chart_series", "fail",
                  f"chart series missing from legend: {missing_series}")
        elif series_names:
            check(checks, "legend:chart_series", "pass",
                  "legend labels and chart series match")


def check_chart(spec, checks):
    if spec.get("kind") != "chart":
        return
    data = spec.get("data") or {}
    series = data.get("series") or []
    if not series:
        check(checks, "chart:series", "fail", "chart has no data series")
        return
    for s in series:
        if not s.get("values"):
            check(checks, f"chart:values:{s.get('name')}", "fail",
                  f"series {s.get('name')} has no values")
        if not s.get("source"):
            check(checks, f"chart:source:{s.get('name')}", "warn",
                  f"series {s.get('name')} has no source pointer")
    ch = spec.get("chart") or {}
    if not ch.get("x_label") and not data.get("x"):
        check(checks, "chart:x_label", "warn", "chart has no x-axis label")
    if not ch.get("y_label"):
        check(checks, "chart:y_label", "warn", "chart has no y-axis label")
    units_ok = ("unit" in json.dumps(data, ensure_ascii=False).lower()
                or "(" in str(ch.get("x_label", "")) + str(ch.get("y_label", "")))
    if not units_ok:
        check(checks, "chart:units", "warn", "axis units are not stated")
    else:
        check(checks, "chart:units", "pass", "axis units are present")


def check_svg(path, spec, checks):
    if not os.path.isfile(path):
        check(checks, "svg:exists", "fail", f"missing {path}")
        return
    try:
        tree = ET.parse(path)
    except Exception as e:
        check(checks, "svg:parse", "fail", f"SVG is not well-formed XML: {e}")
        return
    root = tree.getroot()
    texts = [el for el in root.iter() if el.tag == SVG_NS + "text"]
    images = [el for el in root.iter() if el.tag == SVG_NS + "image"]
    paths = [el for el in root.iter() if el.tag == SVG_NS + "path"]
    ids = [el.get("id") for el in root.iter() if el.get("id")]
    expected_labels = sum(1 for n in spec.get("nodes", []) if n.get("label"))
    expected_labels += sum(1 for e in spec.get("edges", []) if e.get("label"))
    if len(texts) >= max(1, expected_labels * 0.6):
        check(checks, "svg:text_elements", "pass",
              f"{len(texts)} real <text> elements for {expected_labels} labels (text is editable)")
    else:
        check(checks, "svg:text_elements", "fail",
              f"only {len(texts)} <text> elements for ~{expected_labels} labels; text may be outlined")
    if images:
        check(checks, "svg:no_raster", "fail", f"SVG embeds {len(images)} raster image(s)")
    else:
        check(checks, "svg:no_raster", "pass", "no raster images embedded in the editable source")
    if len(ids) != len(set(ids)):
        check(checks, "svg:unique_ids", "fail", "duplicate element ids in SVG")
    else:
        check(checks, "svg:unique_ids", "pass", f"{len(ids)} unique element ids")
    layer_ids = [l.get("id") for l in spec.get("layers", [])]
    missing_layers = [l for l in layer_ids if not any(i and i.startswith(l) for i in ids)]
    if missing_layers:
        check(checks, "svg:layers", "warn", f"layers without any id-tagged element: {missing_layers}")
    else:
        check(checks, "svg:layers", "pass", "every declared layer has id-tagged elements")


def check_png(path, spec, checks, dpi_req=300):
    if not os.path.isfile(path):
        check(checks, "png:exists", "warn", f"missing {path}")
        return
    info = png_info(path)
    check(checks, "png:size", "pass" if info["width"] else "fail",
          f"{info['width']}x{info['height']} px")
    if info["dpi"] is None:
        check(checks, "png:dpi", "warn",
              "PNG has no pHYs DPI metadata; check the exporter")
    elif info["dpi"] + 1 < dpi_req:
        check(checks, "png:dpi", "fail", f"PNG DPI is {info['dpi']}, required >= {dpi_req}")
    else:
        check(checks, "png:dpi", "pass", f"PNG DPI is {info['dpi']}")


def check_pdf(path, spec, checks):
    if not os.path.isfile(path):
        check(checks, "pdf:exists", "warn", f"missing {path}")
        return
    data = Path(path).read_bytes()
    if not data.startswith(b"%PDF"):
        check(checks, "pdf:header", "fail", "file is not a PDF")
        return
    check(checks, "pdf:header", "pass", f"valid PDF header ({len(data)} bytes)")
    embedded = any(tag in data for tag in (b"/FontFile", b"/FontFile2", b"/FontFile3"))
    if embedded:
        check(checks, "pdf:fonts", "pass", "embedded font program found")
    else:
        check(checks, "pdf:fonts", "warn",
              "no /FontFile stream found; fonts may not be embedded")
    text = pdf_text(path)
    if text is None:
        check(checks, "pdf:text", "warn", "pdftotext unavailable; could not confirm text layer")
        return
    labels = [norm_text(n.get("label", "")) for n in spec.get("nodes", []) if n.get("label")]
    labels = [l for l in labels if len(l) >= 4][:8]
    hay = norm_text(text)
    hits = sum(1 for l in labels if l and l in hay)
    if not labels:
        check(checks, "pdf:text", "pass", "PDF text layer extracted (no labels to compare)")
    elif hits >= max(1, len(labels) // 2):
        check(checks, "pdf:text", "pass",
              f"PDF text is extractable; {hits}/{len(labels)} sampled labels found")
    else:
        check(checks, "pdf:text", "warn",
              f"only {hits}/{len(labels)} sampled labels found in extracted PDF text; "
              "text may be outlined or clipped")


def check_overlap(spec, checks):
    nodes = spec.get("nodes", [])
    bad = []
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            a = [nodes[i].get("x", 0), nodes[i].get("y", 0), nodes[i].get("w", 0), nodes[i].get("h", 0)]
            b = [nodes[j].get("x", 0), nodes[j].get("y", 0), nodes[j].get("w", 0), nodes[j].get("h", 0)]
            inter = bbox_intersection(a, b)
            if inter <= 0:
                continue
            ratio = inter / max(1.0, min(bbox_area(a), bbox_area(b)))
            if ratio > 0.25:
                bad.append((nodes[i].get("id"), nodes[j].get("id"), round(ratio, 2)))
    if bad:
        check(checks, "layout:overlap", "warn", f"overlapping node boxes: {bad[:8]}")
    else:
        check(checks, "layout:overlap", "pass", "no heavy node-box overlap detected")


def check_result(out_dir, spec, checks):
    p = Path(out_dir) / "result.json"
    if not p.is_file():
        check(checks, "result:exists", "warn", "result.json not written yet")
        return
    try:
        r = read_json(p)
    except Exception as e:
        check(checks, "result:json", "fail", f"result.json is not valid JSON: {e}")
        return
    if r.get("case_id"):
        check(checks, "result:case_id", "pass", f"case_id={r['case_id']}")
    else:
        check(checks, "result:case_id", "fail", "result.json has no case_id")
    status = r.get("status")
    if status in ("success", "partial", "unable", "failed"):
        check(checks, "result:status", "pass", f"status={status}")
    else:
        check(checks, "result:status", "fail", f"invalid status: {status!r}")
    if r.get("artifacts"):
        check(checks, "result:artifacts", "pass", f"{len(r['artifacts'])} artifacts listed")
    else:
        check(checks, "result:artifacts", "warn", "result.json lists no artifacts")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--sources")
    ap.add_argument("--out", required=True)
    ap.add_argument("--require", default="svg,png,pdf")
    ap.add_argument("--dpi", type=int, default=300)
    args = ap.parse_args()

    spec = read_json(args.spec)
    sources = load_sources(args.sources)
    checks = []
    check_evidence(spec, sources, checks)
    check_legend(spec, checks)
    check_chart(spec, checks)
    out = Path(args.out)
    check_svg(out / "figure.svg", spec, checks)
    req = [x.strip() for x in args.require.split(",") if x.strip()]
    if "png" in req:
        check_png(out / "figure.png", spec, checks, args.dpi)
    if "pdf" in req:
        check_pdf(out / "figure.pdf", spec, checks)
    check_overlap(spec, checks)
    check_result(out, spec, checks)

    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    overall = "fail" if fails else ("warn" if warns else "pass")
    report = {
        "created_at": now_utc_iso(),
        "spec": os.path.abspath(args.spec),
        "overall": overall,
        "counts": {"pass": len(checks) - len(fails) - len(warns),
                   "warn": len(warns), "fail": len(fails)},
        "checks": checks,
    }
    ensure_dir(out)
    write_json(out / "checks.json", report)
    print(json.dumps({"overall": overall, "counts": report["counts"],
                      "fails": [c["id"] + ": " + c["detail"] for c in fails],
                      "warns": [c["id"] + ": " + c["detail"] for c in warns]},
                     ensure_ascii=False, indent=2))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
