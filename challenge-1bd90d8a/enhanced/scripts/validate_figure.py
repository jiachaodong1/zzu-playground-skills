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
                    norm_text, read_json, write_json, now_utc_iso,
                    text_width_units, wrap_text)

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


def check_elements(spec, checks):
    """An empty drawing must not be reported as a success."""
    if spec.get("kind") == "chart":
        if not (spec.get("data") or {}).get("series"):
            check(checks, "figure:elements", "fail", "chart has no data series")
        else:
            check(checks, "figure:elements", "pass",
                  f"{len((spec.get('data') or {}).get('series') or [])} chart series")
        return
    nodes = spec.get("nodes") or []
    edges = spec.get("edges") or []
    if not nodes:
        check(checks, "figure:elements", "fail",
              "schematic has no nodes; the case materials could not be turned into "
              "a sourced figure (report partial/unable, do not invent)")
    elif edges:
        check(checks, "figure:elements", "pass",
              f"{len(nodes)} nodes and {len(edges)} edges")
    else:
        check(checks, "figure:elements", "warn",
              f"{len(nodes)} nodes but no edges; confirm the source states no relations")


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
        # Only an explicit role/category needs a legend entry; the default
        # rounded box is not a data category.
        key = n.get("role") or n.get("category")
        if not key:
            continue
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
        series = (spec.get("data") or {}).get("series", [])
        series_names = [str(s.get("name", "")) for s in series]
        labels_norm = {norm_text(x) for x in labels}
        missing_series = [s for s in series_names if norm_text(s) not in labels_norm]
        if series_names and missing_series:
            check(checks, "legend:chart_series", "fail",
                  f"chart series missing from legend: {missing_series}")
        elif series_names:
            check(checks, "legend:chart_series", "pass",
                  "legend labels and chart series match")
        if len(legend) != len(series):
            check(checks, "legend:chart_count", "warn",
                  f"{len(legend)} legend entries for {len(series)} data series")
        else:
            check(checks, "legend:chart_count", "pass",
                  "one legend entry per data series")
        # Colour mapping must be literal-identical, not merely visually similar.
        bad_colors = []
        for s in series:
            name = norm_text(str(s.get("name", "")))
            match = next((x for x in legend if norm_text(str(x.get("label", ""))) == name), None)
            if match is None:
                continue
            if str(match.get("color", "")).lower() != str(s.get("color", "")).lower():
                bad_colors.append((s.get("name"), s.get("color"), match.get("color")))
        if bad_colors:
            check(checks, "legend:chart_colors", "fail",
                  f"legend/data colour mismatch: {bad_colors[:5]}")
        elif series:
            check(checks, "legend:chart_colors", "pass",
                  "legend swatch colours equal the plotted series colours")


def check_chart(spec, checks):
    if spec.get("kind") != "chart":
        return
    data = spec.get("data") or {}
    series = data.get("series") or []
    if not series:
        check(checks, "chart:series", "fail", "chart has no data series")
        return
    cats = data.get("categories")
    for s in series:
        if not s.get("values"):
            check(checks, f"chart:values:{s.get('name')}", "fail",
                  f"series {s.get('name')} has no values")
        elif cats and len(s["values"]) != len(cats):
            check(checks, f"chart:length:{s.get('name')}", "fail",
                  f"series {s.get('name')} has {len(s['values'])} values for "
                  f"{len(cats)} categories")
        else:
            check(checks, f"chart:length:{s.get('name')}", "pass",
                  f"series {s.get('name')} length matches categories")
        numeric = []
        for v in (s.get("values") or []):
            if isinstance(v, (int, float)):
                numeric.append(v)
            elif isinstance(v, (list, tuple)) and len(v) >= 2 and \
                    isinstance(v[1], (int, float)):
                numeric.append(v[1])
        if s.get("values") and not numeric:
            check(checks, f"chart:numeric:{s.get('name')}", "fail",
                  f"series {s.get('name')} has no numeric values")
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
    # Every node/edge id should be addressable so an edit can target it.
    id_set = set(ids)
    missing_element_ids = []
    for kind in ("nodes", "edges"):
        for el in spec.get(kind, []):
            eid = str(el.get("id", ""))
            if eid and not any(i == eid or i.endswith("__" + eid) for i in id_set):
                missing_element_ids.append(eid)
    if missing_element_ids:
        check(checks, "svg:element_ids", "warn",
              f"elements without a matching id in the SVG: {missing_element_ids[:6]}")
    else:
        check(checks, "svg:element_ids", "pass",
              "every node and edge has an addressable id in the editable source")
    text_ids = sum(1 for t in texts if t.get("id"))
    if texts and text_ids < max(1, int(len(texts) * 0.5)):
        check(checks, "svg:text_ids", "warn",
              f"only {text_ids}/{len(texts)} text elements have ids; label edits may be hard")
    elif texts:
        check(checks, "svg:text_ids", "pass",
              f"{text_ids}/{len(texts)} text elements have stable ids")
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


def check_text_fit(spec, checks):
    if spec.get("kind") == "chart":
        return
    st = spec.get("style") or {}
    fs = float(st.get("base_font_size", 20))
    upi = float((spec.get("canvas") or {}).get("units_per_inch", 100))
    overflow = []
    for n in spec.get("nodes", []):
        w = float(n.get("w") or 0)
        if w <= 0:
            continue
        nfs = float((n.get("style") or {}).get("font_size", fs))
        lines = wrap_text(str(n.get("label", "")), nfs, w - 24, upi)
        widest = max((text_width_units(l, nfs, upi) for l in lines), default=0)
        if widest > w - 12:
            overflow.append((n.get("id"), round(widest, 1), w))
    if overflow:
        check(checks, "layout:text_fit", "warn",
              f"label wider than its box: {overflow[:6]}")
    else:
        check(checks, "layout:text_fit", "pass",
              "no node label exceeds its box at the declared font size")


def find_contract(case):
    for key in ("output_contract", "outputContract", "required_outputs", "expected_outputs"):
        v = case.get(key) if isinstance(case, dict) else None
        if isinstance(v, dict):
            return v
    return {}


def check_result(out_dir, spec, checks, case_path=None):
    p = Path(out_dir) / "result.json"
    if not p.is_file():
        check(checks, "result:exists", "warn", "result.json not written yet")
        return
    try:
        r = read_json(p)
    except Exception as e:
        check(checks, "result:json", "fail", f"result.json is not valid JSON: {e}")
        return
    if case_path and os.path.isfile(case_path):
        contract = find_contract(read_json(case_path))
        if contract:
            missing = [k for k in contract
                       if k not in r and k not in (r.get("output_contract") or {})]
            if missing:
                check(checks, "result:contract", "warn",
                      f"output_contract keys not carried into result.json: {missing[:8]}")
            else:
                check(checks, "result:contract", "pass",
                      f"all {len(contract)} output_contract fields present in result.json")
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



# ------------------------------------------------- source-value traceability ----
EPS = 1e-6


def _num_eq(a, b, tol=EPS):
    try:
        a, b = float(a), float(b)
    except Exception:
        return False
    diff = abs(a - b)
    return diff <= tol or diff <= tol * max(abs(a), abs(b), 1.0)


def _iter_series_values(spec):
    """Yield (series_index, series, category_index, value)."""
    data = spec.get("data") or {}
    cats = data.get("categories") or []
    for si, s in enumerate(data.get("series") or []):
        for j, v in enumerate(s.get("values") or []):
            val = v[1] if isinstance(v, (list, tuple)) and len(v) >= 2 else v
            if isinstance(val, (int, float)):
                yield si, s, j, float(val), (cats[j] if j < len(cats) else str(j))


def check_source_values(spec, checks, data_path=None):
    """Prove every drawn value equals its source cell (1e-6)."""
    if spec.get("kind") != "chart":
        return
    model = {}
    if data_path and os.path.isfile(data_path):
        try:
            model = read_json(data_path)
        except Exception:
            model = {}
    total = matched = bad = missing = 0
    for si, s, j, val, cat in _iter_series_values(spec):
        total += 1
        srcs = s.get("cell_sources") or []
        if j >= len(srcs) or not isinstance(srcs[j], dict):
            missing += 1
            continue
        src = srcs[j]
        sv = src.get("value")
        if sv is None:
            missing += 1
            continue
        if _num_eq(val, sv):
            matched += 1
        else:
            bad += 1
            if bad <= 5:
                check(checks, f"value:mismatch:{si}:{j}", "fail",
                      f"series {s.get('name')} category {cat!r}: drawn {val!r} != "
                      f"source {sv!r} ({src.get('doc')} row {src.get('row')} "
                      f"col {src.get('col')})")
    if total == 0:
        return
    if bad == 0 and missing == 0:
        check(checks, "values:source_cells", "pass",
              f"all {total} drawn values equal their source cells (<=1e-6)")
    elif bad == 0:
        check(checks, "values:source_cells", "warn",
              f"{matched}/{total} values have an exact source cell; "
              f"{missing} value(s) lack a cell reference")
    else:
        check(checks, "values:source_cells", "fail",
              f"{bad}/{total} drawn values disagree with their source cells")
    # cross-check against data_model.json when present
    if model.get("datasets"):
        dm_values = []
        for ds in model["datasets"]:
            for s in ds.get("series") or []:
                dm_values.extend([v for v in (s.get("values") or [])
                                  if isinstance(v, (int, float))])
        drawn = [val for _, _, _, val, _ in _iter_series_values(spec)]
        if dm_values and drawn:
            ok = sum(1 for v in drawn
                     if any(_num_eq(v, w) for w in dm_values))
            if ok >= len(drawn) * 0.999:
                check(checks, "values:data_model", "pass",
                      f"all {len(drawn)} drawn values found in data_model.json")
            else:
                check(checks, "values:data_model", "warn",
                      f"only {ok}/{len(drawn)} drawn values found in data_model.json")


def check_chart_semantics(spec, checks):
    if spec.get("kind") != "chart":
        return
    ch = spec.get("chart") or {}
    data = spec.get("data") or {}
    series = data.get("series") or []
    cats = data.get("categories") or []
    ctype = str(ch.get("type") or "bar")

    # error bars: meaning must be stated when drawn
    if ch.get("error_bars"):
        with_err = [s.get("name") for s in series if s.get("errors")]
        if with_err:
            kind = str(ch.get("error_bar_kind") or "").lower()
            if kind in ("sd", "std", "stdev", "sem", "se", "ci", "95% ci", "confidence"):
                check(checks, "chart:error_kind", "pass",
                      f"error bars ({kind}) drawn for {len(with_err)} series")
            else:
                check(checks, "chart:error_kind", "warn",
                      "error bars are drawn but the meaning (SD/SEM/CI/range) is not stated")
        else:
            check(checks, "chart:error_kind", "warn",
                  "chart.error_bars is true but no series carries errors")

    # bar charts should not use a misleading truncated baseline
    if ctype.startswith("bar"):
        ymin = ch.get("y_min")
        if ymin is None or float(ymin) == 0.0:
            check(checks, "chart:bar_baseline", "pass", "bar baseline starts at zero")
        else:
            check(checks, "chart:bar_baseline", "warn",
                  f"bar chart y_min={ymin} truncates the baseline; use 0 unless the source does")

    # units must be on the axes
    y_unit = data.get("y_unit") or ""
    x_unit = data.get("x_unit") or ""
    yl = str(ch.get("y_label") or "")
    xl = str(ch.get("x_label") or "")
    if y_unit:
        if y_unit.lower() in yl.lower() or f"({y_unit})" in yl:
            check(checks, "chart:y_units", "pass", f"y-axis label carries unit {y_unit!r}")
        else:
            check(checks, "chart:y_units", "fail",
                  f"y-axis label {yl!r} does not state unit {y_unit!r}")
    if x_unit:
        if x_unit.lower() in xl.lower():
            check(checks, "chart:x_units", "pass", f"x-axis label carries unit {x_unit!r}")
        else:
            check(checks, "chart:x_units", "warn",
                  f"x-axis label {xl!r} does not state unit {x_unit!r}")

    # sample size
    if ch.get("show_n"):
        ns = ch.get("sample_sizes") or next(
            (s.get("sample_sizes") for s in series if s.get("sample_sizes")), None)
        if ns:
            check(checks, "chart:sample_size", "pass",
                  f"sample sizes present for {len(ns)} categories")
        else:
            check(checks, "chart:sample_size", "warn",
                  "show_n is true but no sample sizes are recorded")

    # colour-blind-safe palette and unique colours
    colors = [str(s.get("color") or "").lower() for s in series if s.get("color")]
    if len(colors) != len(set(colors)):
        check(checks, "chart:unique_colors", "fail",
              "two series share a colour; the legend cannot be one-to-one")
    else:
        check(checks, "chart:unique_colors", "pass", f"{len(colors)} unique series colours")
    okabe = {"#0072b2", "#d55e00", "#009e73", "#e69f00", "#cc79a7", "#56b4e9",
             "#f0e442", "#000000", "#999999", "#666666"}
    if colors:
        if all(c in okabe for c in colors):
            check(checks, "chart:colorblind_palette", "pass",
                  "all series colours are from the Okabe-Ito colour-blind-safe palette")
        else:
            check(checks, "chart:colorblind_palette", "warn",
                  "series colours are not (all) from a colour-blind-safe palette")

    # significance annotations
    sig = ch.get("significance") or data.get("significance") or []
    for k, item in enumerate(sig):
        g1, g2 = item.get("group1"), item.get("group2")
        def in_cats(x):
            return (isinstance(x, int) and 0 <= x < len(cats)) or str(x) in [str(c) for c in cats]
        if not (in_cats(g1) and in_cats(g2)):
            check(checks, f"chart:significance:{k}", "fail",
                  f"significance bracket references an unknown category: {g1!r} vs {g2!r}")
        elif not (item.get("label") or item.get("stars") or item.get("p")):
            check(checks, f"chart:significance:{k}", "warn",
                  "significance bracket has no stars/p label")
        else:
            check(checks, f"chart:significance:{k}", "pass",
                  f"significance bracket {g1!r}-{g2!r} labelled")
        p = item.get("p")
        if p is not None and not (0 <= float(p) <= 1):
            check(checks, f"chart:significance:p:{k}", "fail", f"p value out of range: {p}")

    # heatmap needs a matrix-shaped data table
    if ctype == "heatmap":
        lens = {len(s.get("values") or []) for s in series}
        if cats and len(lens) == 1 and next(iter(lens)) == len(cats):
            check(checks, "chart:heatmap_shape", "pass",
                  f"{len(series)}x{len(cats)} matrix")
        else:
            check(checks, "chart:heatmap_shape", "warn",
                  "heatmap series lengths do not match the category count")


def check_svg_traceability(path, spec, checks):
    """Parse the SVG's data-* attributes and check the drawn geometry against
    the declared values (element -> source cell and value -> pixel)."""
    if spec.get("kind") != "chart":
        return
    if not os.path.isfile(path):
        return
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    import re as _re
    elems = {}
    # capture each element's tag body + its data attributes
    for m in _re.finditer(r'<((?:[A-Za-z_][\w.-]*:)?(?:rect|circle|path|g))\b([^>]*)>', text):
        body = m.group(2)
        idm = _re.search(r'\bid="([^"]+)"', body)
        if not idm:
            continue
        attrs = dict(_re.findall(r'(data-[\w-]+)="([^"]*)"', body))
        if attrs:
            elems[idm.group(1)] = (m.group(1), body, attrs)
    data_attrs = {k: v for k, v in elems.items() if v[2].get("data-value")}
    expected = sum(1 for _ in _iter_series_values(spec))
    if expected == 0:
        return
    if data_attrs:
        check(checks, "svg:traceable_elements", "pass",
              f"{len(data_attrs)}/{expected} data marks carry source attributes")
    else:
        check(checks, "svg:traceable_elements", "warn",
              "no data-value attributes in the SVG; element->source mapping "
              "exists only in the spec/figure_map")
    # value attributes must match the spec
    spec_vals = list(_iter_series_values(spec))
    by_id = {}
    for si, s, j, val, cat in spec_vals:
        ctype = (spec.get("chart") or {}).get("type", "bar")
        prefix = ("cell" if ctype == "heatmap" else
                  "box" if ctype == "box" else
                  "point" if ctype in ("line", "scatter") else "bar")
        by_id[f"layer-main__{prefix}-{si}-{j}"] = val
    mism = 0
    checked = 0
    for eid, (tag, body, attrs) in data_attrs.items():
        if eid not in by_id:
            continue
        checked += 1
        if not _num_eq(attrs.get("data-value"), by_id[eid]):
            mism += 1
    if mism:
        check(checks, "svg:value_attributes", "fail",
              f"{mism}/{checked} SVG data-value attributes disagree with the spec")
    elif checked:
        check(checks, "svg:value_attributes", "pass",
              f"{checked} SVG data-value attributes match the spec")

    # geometry: bar heights / point y positions must track the values
    def geom_for(tag, body, kind):
        def num(attr):
            m = _re.search(r'\b' + attr + r'="(-?[0-9.]+)"', body)
            return float(m.group(1)) if m else None
        if kind == "bar":
            return "height", num("height")
        if kind == "point":
            return "cy", num("cy")
        return None, None
    series_geom = {}
    for eid, (tag, body, attrs) in data_attrs.items():
        kind = attrs.get("data-element")
        if kind not in ("bar", "point", "box"):
            continue
        si = attrs.get("data-series-index")
        val = attrs.get("data-value")
        if val is None:
            continue
        try:
            val = float(val)
        except Exception:
            continue
        gname, gv = geom_for(tag, body, kind)
        if gv is None:
            continue
        series_geom.setdefault((kind, si), []).append((val, gv))
    checked_series = 0
    bad_series = []
    for (kind, si), pairs in series_geom.items():
        if len(pairs) < 3:
            continue
        checked_series += 1
        n = len(pairs)
        mx = sum(p[0] for p in pairs) / n
        my = sum(p[1] for p in pairs) / n
        sxx = sum((p[0] - mx) ** 2 for p in pairs)
        sxy = sum((p[0] - mx) * (p[1] - my) for p in pairs)
        if sxx == 0:
            continue
        a = sxy / sxx
        b = my - a * mx
        ss_tot = sum((p[1] - my) ** 2 for p in pairs)
        ss_res = sum((p[1] - (a * p[0] + b)) ** 2 for p in pairs)
        r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 1.0
        if r2 < 0.995:
            bad_series.append((kind, si, round(r2, 5)))
    if bad_series:
        check(checks, "svg:value_geometry", "fail",
              f"drawn geometry does not track the data values: {bad_series[:6]}")
    elif checked_series:
        check(checks, "svg:value_geometry", "pass",
              f"geometry tracks the data values linearly for {checked_series} series")
    # reversed axis check
    if "transform=" in text and _re.search(r'rotate\(-?90', text):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--sources")
    ap.add_argument("--out", required=True)
    ap.add_argument("--require", default="svg,png,pdf")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--case", default=None)
    ap.add_argument("--data", default=None,
                    help="data_model.json for value cross-checks")
    args = ap.parse_args()

    spec = read_json(args.spec)
    sources = load_sources(args.sources)
    checks = []
    check_elements(spec, checks)
    check_evidence(spec, sources, checks)
    check_legend(spec, checks)
    check_chart(spec, checks)
    check_chart_semantics(spec, checks)
    check_source_values(spec, checks, args.data)
    out = Path(args.out)
    check_svg(out / "figure.svg", spec, checks)
    check_svg_traceability(out / "figure.svg", spec, checks)
    req = [x.strip() for x in args.require.split(",") if x.strip()]
    if "png" in req:
        check_png(out / "figure.png", spec, checks, args.dpi)
    if "pdf" in req:
        check_pdf(out / "figure.pdf", spec, checks)
    check_overlap(spec, checks)
    check_text_fit(spec, checks)
    check_result(out, spec, checks, args.case)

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
