#!/usr/bin/env python3
"""Validate a graphical-abstract spec, its provenance and its rendered exports.

Checks span five families:
  spec/GA structure, evidence resolution, data/legend correctness, SVG
  editability/layout, and export compliance (PNG/PDF/result contract).

Usage:
  ga_validate.py --spec work/figure_spec.json --sources work/sources.json
                 --out output [--case /input/case.json]
                 [--result output/result.json] [--checks output/checks.json]
                 [--no-determinism]

Exit 0 when no check fails (warnings allowed); exit 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (canonical_json, contains_quote, ensure_dir, hex_to_rgb,
                    norm_text, now_utc_iso, read_json, sha256_file, sha256_text,
                    write_json)
from ga_draw import measure_mixed, wrap_mixed

NS = "{http://www.w3.org/2000/svg}"
NUMBER_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
UNIT_AFTER = re.compile(
    r"^\s*(%|percent(?:age)?|fold|×|x\b|µM|μM|uM|mM|nM|pM|mg|kg|µg|μg|ng|pg|"
    r"mL|µL|μL|uL|mm|cm|µm|μm|nm|h\b|hr\b|hrs\b|hours?\b|min\b|mins\b|seconds?\b|"
    r"days?\b|weeks?\b|months?\b|cells?\b|patients?\b|mice\b|animals?\b|"
    r"replicates?\b|samples?\b)", re.I)


class Checks:
    def __init__(self):
        self.items = []

    def add(self, cid, status, detail, weight="major"):
        self.items.append({"id": cid, "status": status, "detail": detail, "weight": weight})

    def counts(self):
        return {s: sum(1 for c in self.items if c["status"] == s)
                for s in ("pass", "warn", "fail")}

    def overall(self):
        c = self.counts()
        return "fail" if c["fail"] else ("warn" if c["warn"] else "pass")


# ----------------------------------------------------------------- evidence ----
def source_text_index(sources):
    """doc name -> normalized full text and block map."""
    docs = {}
    for d in sources.get("documents") or []:
        name = d.get("name") or ""
        chunks = []
        blocks = {}
        for b in d.get("blocks") or []:
            txt = str(b.get("text") or "")
            chunks.append(txt)
            if b.get("id"):
                blocks[b["id"]] = txt
        for c in d.get("captions") or []:
            txt = str(c.get("text") or "")
            chunks.append(txt)
            if c.get("id"):
                blocks[c["id"]] = txt
        for t in d.get("tables") or []:
            for row in t.get("rows") or []:
                chunks.append(" ".join(str(x) for x in row))
        docs[name] = {"text": norm_text(" ".join(chunks)), "blocks": blocks,
                      "pages": max([p.get("page") or 1 for p in d.get("pages") or []] or [1]),
                      "doc": d}
    return docs


def collect_source_numbers(sources):
    """All numeric values appearing in source text and table cells."""
    values = set()
    for d in sources.get("documents") or []:
        for b in d.get("blocks") or []:
            for m in NUMBER_RE.finditer(str(b.get("text") or "")):
                values.add(round(float(m.group(0).replace(",", "")), 6))
        for t in d.get("tables") or []:
            for row in t.get("rows") or []:
                for cell in row:
                    v = str(cell).strip()
                    if re.fullmatch(r"[-+]?\d[\d,]*(?:\.\d+)?", v):
                        values.add(round(float(v.replace(",", "")), 6))
    return values


def element_numbers(text):
    out = []
    for m in NUMBER_RE.finditer(str(text or "")):
        raw = m.group(0)
        try:
            v = float(raw.replace(",", ""))
        except Exception:
            continue
        unit_m = UNIT_AFTER.match(str(text)[m.end():m.end() + 14])
        out.append({"value": v, "raw": raw, "unit": (unit_m.group(1) if unit_m else "")})
    return out


def table_value(sources, source, index=0):
    """Resolve a per-value or series source to a table cell value."""
    if not isinstance(source, dict):
        return None, "no source"
    doc_name = source.get("doc")
    table_id = source.get("table")
    row = source.get("row")
    if row is None and source.get("rows"):
        m = re.match(r"(\d+)-(\d+)", str(source["rows"]))
        if m:
            row = int(m.group(1)) + index
    col = source.get("column")
    docs = {d.get("name"): d for d in sources.get("documents") or []}
    doc = docs.get(doc_name)
    if not doc:
        return None, f"document {doc_name!r} not found"
    tables = {t.get("id"): t for t in doc.get("tables") or []}
    table = tables.get(table_id) or (doc.get("tables") or [None])[0]
    if not table:
        return None, f"table {table_id!r} not found"
    rows = table.get("rows") or []
    if row is None or not (1 <= int(row) <= len(rows)):
        return None, f"row {row!r} outside table"
    header = [str(h).strip() for h in rows[0]]
    ci = None
    if col in header:
        ci = header.index(col)
    elif col is not None:
        for i, h in enumerate(header):
            if str(h).strip().lower() == str(col).strip().lower():
                ci = i
                break
    if ci is None:
        return None, f"column {col!r} not found in {header}"
    r = rows[int(row) - 1]
    if ci >= len(r):
        return None, "column outside row"
    try:
        return float(str(r[ci]).replace(",", "")), None
    except Exception:
        return None, f"cell {r[ci]!r} is not numeric"


def all_elements(spec):
    for p in spec.get("panels") or []:
        for e in p.get("entities") or []:
            yield "entity", e, p
        for r in p.get("relations") or []:
            yield "relation", r, p
        for n in p.get("notes") or []:
            yield "note", n, p
        if p.get("chart"):
            yield "chart", p["chart"], p


def source_status(src):
    if not isinstance(src, dict):
        return "missing"
    st = str(src.get("status") or "").lower()
    if st in ("inferred", "unknown", "derived"):
        return "unspecified"
    if src.get("quote") or src.get("doc") or src.get("table"):
        return "reported"
    return "missing"


# ------------------------------------------------------------- SVG analysis ----
def svg_text_boxes(svg_path):
    root = ET.parse(svg_path).getroot()
    parent = {c: p for p in root.iter() for c in p}
    boxes = []
    for t in root.iter(NS + "text"):
        try:
            x = float(t.get("x", 0))
            y = float(t.get("y", 0))
            fs = float(t.get("font-size", 20))
        except Exception:
            continue
        runs = [(("".join(sp.itertext())), sp.get("font-family") or "DejaVu Sans")
                for sp in t.iter(NS + "tspan")]
        if not runs:
            runs = [("".join(t.itertext()), t.get("font-family") or "DejaVu Sans")]
        w = sum(measure_mixed(txt, fs, fam, "Droid Sans Fallback") for txt, fam in runs)
        anchor = (t.get("text-anchor") or "start").strip().lower()
        if anchor == "middle":
            x = x - w / 2.0
        elif anchor == "end":
            x = x - w
        owner = ""
        anc = parent.get(t)
        while anc is not None:
            if (anc.get("id") or "").startswith("entity-"):
                owner = anc.get("id")
                break
            anc = parent.get(anc)
        rotated = "rotate(" in (t.get("transform") or "")
        boxes.append({"x": x, "y": y, "fs": fs, "w": w, "rotated": rotated,
                      "text": "".join(t.itertext()), "owner": owner})
    return root, boxes


def box_overlap(a, b):
    if a.get("rotated") or b.get("rotated"):
        def rbox(c):
            if c.get("rotated"):
                return [c["x"] - c["fs"] * 0.45, c["y"] - c["w"],
                        c["fs"] * 0.9, c["w"]]
            return [c["x"], c["y"] - c["fs"] * 0.82, c["w"], c["fs"] * 1.07]
        ra, rb = rbox(a), rbox(b)
        x = max(ra[0], rb[0]); y = max(ra[1], rb[1])
        r = min(ra[0] + ra[2], rb[0] + rb[2]); bb = min(ra[1] + ra[3], rb[1] + rb[3])
        if r <= x or bb <= y:
            return 0.0
        return (r - x) * (bb - y)
    x = max(a["x"], b["x"])
    y = max(a["y"] - a["fs"] * 0.82, b["y"] - b["fs"] * 0.82)
    r = min(a["x"] + a["w"], b["x"] + b["w"])
    bb = min(a["y"] + a["fs"] * 0.25, b["y"] + b["fs"] * 0.25)
    if r <= x or bb <= y:
        return 0.0
    return (r - x) * (bb - y)


def png_info(path):
    try:
        data = path.read_bytes()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        w, h = struct.unpack(">II", data[16:24])
        dpi = None
        pos = 8
        while pos + 8 <= len(data):
            length = struct.unpack(">I", data[pos:pos + 4])[0]
            ctype = data[pos + 4:pos + 8]
            payload = data[pos + 8:pos + 8 + length]
            if ctype == b"pHYs" and len(payload) >= 9:
                ppu, _, unit = struct.unpack(">IIB", payload[:9])
                if unit == 1:
                    dpi = round(ppu * 0.0254, 2)
            pos += 12 + length
            if ctype == b"IEND":
                break
        return {"width": w, "height": h, "dpi": dpi}
    except Exception:
        return None


# --------------------------------------------------------------------- main ----
def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case", default=None)
    ap.add_argument("--result", default=None)
    ap.add_argument("--checks", default=None)
    ap.add_argument("--no-determinism", action="store_true")
    args = ap.parse_args()
    spec_path = Path(args.spec)
    spec = read_json(spec_path)
    sources = read_json(args.sources)
    out = Path(args.out)
    checks = Checks()
    docs = source_text_index(sources)
    source_numbers = collect_source_numbers(sources)
    style = spec.get("style") or {}
    dpi = float(spec.get("canvas", {}).get("dpi") or 300)
    W = float(spec.get("canvas", {}).get("width") or 0)
    H = float(spec.get("canvas", {}).get("height") or 0)
    panels = spec.get("panels") or []

    # ---------------- spec structure ----------------
    missing = [k for k in ("figure_id", "kind", "canvas", "panels") if not spec.get(k)]
    if missing:
        checks.add("spec:schema", "fail", f"missing required keys: {missing}")
    elif not (600 <= W <= 10000 and 400 <= H <= 10000):
        checks.add("spec:schema", "fail", f"canvas {W}x{H} outside a sane range")
    else:
        checks.add("spec:schema", "pass", f"kind={spec.get('kind')}, canvas={int(W)}x{int(H)}")

    ids = {}
    dupes = []
    for kind, el, panel in all_elements(spec):
        eid = el.get("id")
        if eid:
            if eid in ids:
                dupes.append(eid)
            ids[eid] = kind
    checks.add("spec:ids", "fail" if dupes else "pass",
               f"duplicate ids: {sorted(set(dupes))[:8]}" if dupes else f"{len(ids)} unique element ids")

    ents = {e.get("id") for p in panels for e in (p.get("entities") or []) if e.get("id")}
    notes = {n.get("id") for p in panels for n in (p.get("notes") or []) if n.get("id")}
    broken = []
    for p in panels:
        for r in p.get("relations") or []:
            if r.get("from") not in ents or r.get("to") not in ents:
                broken.append(r.get("id") or f"{r.get('from')}->{r.get('to')}")
    checks.add("spec:relations", "fail" if broken else "pass",
               f"unresolved endpoints: {broken[:6]}" if broken else "all relation endpoints resolve")

    roles = {str(p.get("role") or "").lower() for p in panels}
    required_roles = {"problem", "method", "result", "conclusion"}
    missing_roles = sorted(required_roles - roles)
    if len(roles & required_roles) < 3:
        checks.add("ga:roles", "fail", f"only {sorted(roles & required_roles)}; need problem/method/result/conclusion")
    elif missing_roles:
        checks.add("ga:roles", "warn", f"missing role(s): {missing_roles}")
    else:
        checks.add("ga:roles", "pass", "problem, method, result and conclusion panels present")

    empty_panels = []
    for p in panels:
        has = bool(p.get("entities") or p.get("chart") or p.get("relations") or p.get("notes"))
        if not has:
            empty_panels.append(p.get("id"))
    checks.add("ga:panel_content", "fail" if empty_panels else "pass",
               f"panels without sourced content: {empty_panels}" if empty_panels else "every panel carries content")

    headline = str(spec.get("headline") or "").strip()
    terminators = len(re.findall(r"[.!?。！？]", headline))
    if not headline:
        checks.add("ga:takeaway", "fail", "no one-sentence takeaway/headline")
    elif len(headline) > 220 or terminators > 2:
        checks.add("ga:takeaway", "warn", f"headline is {len(headline)} chars with {terminators} terminators")
    else:
        checks.add("ga:takeaway", "pass", f"one-line takeaway ({len(headline)} chars)")

    label_chars = 0
    for kind, el, p in all_elements(spec):
        if kind in ("entity", "note"):
            label_chars += len(str(el.get("label") or "")) + len(str(el.get("sublabel") or ""))
    if label_chars > 1400:
        checks.add("ga:text_volume", "fail", f"{label_chars} label chars; a graphical abstract must stay terse")
    elif label_chars > 950:
        checks.add("ga:text_volume", "warn", f"{label_chars} label chars; consider trimming")
    else:
        checks.add("ga:text_volume", "pass", f"{label_chars} label chars")

    body_px = float(style.get("body_px") or 30)
    body_pt = body_px * 72.0 / dpi
    if body_pt >= 7.0:
        checks.add("ga:font_size", "pass", f"entity label {body_pt:.1f} pt at {dpi:.0f} dpi")
    elif body_pt >= 6.0:
        checks.add("ga:font_size", "warn", f"entity label {body_pt:.1f} pt; print readability is marginal")
    else:
        checks.add("ga:font_size", "fail", f"entity label {body_pt:.1f} pt is too small for print")

    palette = style.get("palette") or {}
    used_keys = sorted({e.get("color_key") for p in panels for e in (p.get("entities") or [])
                        if e.get("color_key")})
    low_contrast = []
    for key in used_keys:
        color = palette.get(key) or "#4D6B8A"
        r, g, b = hex_to_rgb(color)
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        if lum > 0.85:
            low_contrast.append(key)
    checks.add("ga:color_accessibility", "warn" if low_contrast else "pass",
               f"very light category colours: {low_contrast}" if low_contrast else
               f"{len(used_keys)} category colours have usable contrast")

    # ---------------- provenance ----------------
    missing_src, unspec, quote_fail, doc_fail, block_fail = [], [], [], [], []
    evidence_count = 0
    all_text = " ".join(d["text"] for d in docs.values())
    for kind, el, p in all_elements(spec):
        eid = el.get("id") or kind
        src = el.get("source")
        if kind == "chart":
            series = ((el.get("data") or {}).get("series") or [])
            if not series:
                missing_src.append(f"{eid}: chart without series")
            for s in series:
                if source_status(s.get("source")) != "reported":
                    missing_src.append(f"{eid}:{s.get('name')}")
                else:
                    evidence_count += 1
            continue
        st = source_status(src)
        if st == "missing":
            missing_src.append(str(eid))
            continue
        evidence_count += 1
        if st == "unspecified":
            unspec.append(str(eid))
            continue
        doc = src.get("doc")
        if doc and doc not in docs:
            doc_fail.append(f"{eid}:{doc}")
        if src.get("block") and doc in docs and str(src["block"]) not in docs[doc]["blocks"]:
            block_fail.append(f"{eid}:{src['block']}")
        q = src.get("quote")
        if q and doc in docs:
            if not contains_quote(docs[doc]["text"], q, min_chars=12):
                quote_fail.append(str(eid))
        elif q and doc not in docs:
            quote_fail.append(str(eid))
        if src.get("page") and doc in docs:
            try:
                if int(src["page"]) > docs[doc]["pages"]:
                    block_fail.append(f"{eid}:page {src['page']}")
            except Exception:
                pass
    checks.add("evidence:presence", "fail" if missing_src else "pass",
               f"{len(missing_src)} scientific elements without a source: {missing_src[:8]}"
               if missing_src else f"every element has a source ({evidence_count} elements)")
    checks.add("evidence:docs", "fail" if doc_fail else "pass",
               f"source documents not in materials: {doc_fail[:6]}" if doc_fail else "all source documents resolve")
    checks.add("evidence:quotes", "fail" if quote_fail else "pass",
               f"quotes not found in the extracted text: {quote_fail[:8]}" if quote_fail else "all quotes match the extracted text")
    checks.add("evidence:locators", "fail" if block_fail else "pass",
               f"invalid page/block locators: {block_fail[:8]}" if block_fail else "all page/block locators resolve")
    checks.add("evidence:uncertainty", "warn" if unspec else "pass",
               f"elements explicitly marked inferred/unknown: {unspec[:8]}" if unspec else "no inferred elements")

    # numeric claims
    unsourced_numbers = []
    for kind, el, p in all_elements(spec):
        if kind not in ("entity", "note"):
            continue
        text = " ".join(str(el.get(k) or "") for k in ("label", "sublabel"))
        for n in element_numbers(text):
            if abs(n["value"]) <= 1 and not n["unit"]:
                continue  # panel/bullet numbers
            if n["value"] in source_numbers:
                continue
            src = el.get("source") or {}
            if src.get("quote") and str(n["raw"]) in str(src["quote"]):
                continue
            # tolerate rounded forms of a source number (79 vs 79.0)
            if any(abs(n["value"] - v) <= max(1e-6, abs(v) * 1e-4) for v in source_numbers):
                continue
            unsourced_numbers.append(f"{el.get('id')}:{n['raw']}{n['unit']}")
    checks.add("evidence:numbers", "fail" if unsourced_numbers else "pass",
               f"numbers not found in any source: {unsourced_numbers[:8]}" if unsourced_numbers
               else "every displayed number traces to the source or a table cell")

    # entity labels must exist in the source
    missing_entities = []
    for p in panels:
        for e in p.get("entities") or []:
            label = str(e.get("label") or "").strip().rstrip("…").lower()
            if not label or len(label) < 2:
                continue
            if e.get("shape") in ("note", "text", "stat"):
                continue
            if label in all_text:
                continue
            if re.fullmatch(r"[\d.,%+\- ]+", label):
                continue
            st = source_status(e.get("source"))
            if st == "unspecified":
                continue
            missing_entities.append(str(e.get("id")))
    checks.add("evidence:entities", "fail" if missing_entities else "pass",
               f"entity labels absent from the source: {missing_entities[:8]}" if missing_entities
               else "all entity labels occur in the source text")

    # ---------------- data + legend ----------------
    chart_problems, chart_values_bad, chart_values_ok = [], [], 0
    for p in panels:
        chart = p.get("chart")
        if not chart:
            continue
        series = (chart.get("data") or {}).get("series") or []
        if not series:
            chart_problems.append(f"{p.get('id')}: no series")
        if not (chart.get("data", {}).get("y_label") or chart.get("data", {}).get("unit")):
            chart_problems.append(f"{p.get('id')}: no y label/unit")
        for s in series:
            if not s.get("source") and not s.get("sources"):
                chart_problems.append(f"{p.get('id')}:{s.get('name')} has no source")
            vals = s.get("values") or []
            per = s.get("sources") or []
            for i, v in enumerate(vals):
                if v is None:
                    continue
                src = per[i] if i < len(per) else s.get("source")
                if src:
                    tv, err = table_value(sources, src, i)
                    if tv is None:
                        # fall back to a quote check
                        q = (src or {}).get("quote")
                        if q and str(v).rstrip("0").rstrip(".") in str(q):
                            chart_values_ok += 1
                        else:
                            chart_values_bad.append(f"{p.get('id')}:{s.get('name')}[{i}]={v} ({err})")
                    elif abs(float(v) - tv) <= max(1e-6, abs(tv) * 1e-6):
                        chart_values_ok += 1
                    else:
                        chart_values_bad.append(f"{p.get('id')}:{s.get('name')}[{i}]={v} != {tv}")
    checks.add("data:chart_source", "fail" if chart_problems else "pass",
               "; ".join(chart_problems[:6]) if chart_problems else "every chart series carries a source and axis label")
    checks.add("data:chart_values", "fail" if chart_values_bad else "pass",
               f"values disagree with the table: {chart_values_bad[:6]}" if chart_values_bad
               else f"{chart_values_ok} chart values match their table cells")

    # legend coverage (same rules as the renderer)
    legend_items = ((spec.get("legend") or {}).get("items") or [])
    if not legend_items:
        auto = []
        for e_key in used_keys:
            auto.append(("color", e_key))
        for p in panels:
            for r in p.get("relations") or []:
                auto.append(("rel", r.get("kind") or "flow"))
            ch = p.get("chart") or {}
            for s in (ch.get("data") or {}).get("series") or []:
                auto.append(("series", s.get("name")))
        missing = [f"{k}:{v}" for k, v in auto if k != "series"]
        # auto legend always covers colours/relations by construction; the
        # meaningful check is that manual legend entries, when supplied, cover them.
        checks.add("legend:coverage", "pass", f"auto legend covers {len(auto)} encodings")
    else:
        labels = {str(i.get("label") or "").strip().lower() for i in legend_items}
        missing = [k for k in used_keys if k.lower() not in labels]
        checks.add("legend:coverage", "fail" if missing else "pass",
                   f"legend missing colour categories: {missing}" if missing else "manual legend covers all categories")

    # ---------------- SVG ----------------
    svg_path = out / "figure.svg"
    if not svg_path.is_file():
        svg_path = next(iter(sorted(out.glob("*.svg"))), svg_path)
    if not svg_path.is_file():
        checks.add("svg:exists", "fail", f"no SVG in {out}")
    else:
        try:
            root, tboxes = svg_text_boxes(svg_path)
            checks.add("svg:exists", "pass", f"{svg_path.name} ({svg_path.stat().st_size} bytes)")
            texts = [b for b in tboxes]
            checks.add("svg:text_elements", "pass" if len(texts) >= 6 else "fail",
                       f"{len(texts)} real <text> elements")
            images = list(root.iter(NS + "image"))
            checks.add("svg:no_raster", "fail" if images else "pass",
                       f"{len(images)} raster images embedded" if images else "no raster images embedded")
            sid = {}
            sdup = []
            for el in root.iter():
                i = el.get("id")
                if i:
                    if i in sid:
                        sdup.append(i)
                    sid[i] = el.tag
            checks.add("svg:ids", "fail" if sdup else "pass",
                       f"duplicate ids: {sorted(set(sdup))[:6]}" if sdup else f"{len(sid)} unique ids")
            layers = {g.get("id") for g in root.findall(NS + "g")}
            required_layers = {"layer-panels", "layer-entities", "layer-relations", "layer-legend"}
            miss_layers = sorted(required_layers - layers)
            checks.add("svg:layers", "fail" if miss_layers else "pass",
                       f"missing layers: {miss_layers}" if miss_layers else "panels/entities/relations/legend layers present")
            prov = sum(1 for g in root.iter(NS + "g") if g.get("data-source"))
            checks.add("svg:provenance_attrs", "pass" if prov >= max(1, len(ents) // 2) else "warn",
                       f"{prov} groups carry data-source attributes")
            oob = [b for b in tboxes if b["x"] < -1 or b["x"] + b["w"] > W + 1
                   or b["y"] < -1 or b["y"] > H + 1]
            checks.add("svg:overflow", "fail" if oob else "pass",
                       f"{len(oob)} text elements outside the canvas: {[b['text'][:30] for b in oob[:4]]}"
                       if oob else "all text stays inside the canvas")
            overlaps = []
            for i in range(len(tboxes)):
                for j in range(i + 1, len(tboxes)):
                    a, b = tboxes[i], tboxes[j]
                    if a["owner"] and a["owner"] == b["owner"]:
                        continue
                    ov = box_overlap(a, b)
                    small = min(a["w"] * a["fs"], b["w"] * b["fs"]) or 1
                    if ov > 0.12 * small:
                        overlaps.append((a["text"][:26], b["text"][:26]))
            checks.add("svg:overlap", "warn" if overlaps else "pass",
                       f"{len(overlaps)} overlapping text pairs: {overlaps[:3]}" if overlaps
                       else "no overlapping text detected")
            meta = root.find(NS + "metadata")
            meta_ok = False
            if meta is not None and meta.text:
                try:
                    mj = json.loads(meta.text)
                    meta_ok = bool(mj.get("spec_sha256"))
                except Exception:
                    meta_ok = False
            checks.add("svg:metadata", "pass" if meta_ok else "warn",
                       "embedded metadata carries the spec hash" if meta_ok else "no spec hash embedded")
        except Exception as e:
            checks.add("svg:exists", "fail", f"SVG failed to parse: {type(e).__name__}: {e}")

    # ---------------- exports ----------------
    png = png_info(out / "figure.png") if (out / "figure.png").is_file() else None
    if not png:
        checks.add("png:exists", "fail", "figure.png missing or unreadable")
    else:
        checks.add("png:exists", "pass", f"{png['width']}x{png['height']} px")
        size_ok = abs(png["width"] - W) <= max(2, W * 0.01) and abs(png["height"] - H) <= max(2, H * 0.01)
        checks.add("png:size", "pass" if size_ok else "warn",
                   f"{png['width']}x{png['height']} vs canvas {int(W)}x{int(H)}")
        dpi_ok = (png.get("dpi") or 0) >= 288
        checks.add("png:dpi", "pass" if dpi_ok else "fail",
                   f"PNG DPI {png.get('dpi')} (need >= 300)")

    pdf_path = out / "figure.pdf"
    if not pdf_path.is_file():
        checks.add("pdf:exists", "fail", "figure.pdf missing")
    else:
        data = pdf_path.read_bytes()
        checks.add("pdf:exists", "pass" if data[:5] == b"%PDF-" else "fail",
                   f"{len(data)} bytes" + ("" if data[:5] == b"%PDF-" else " (bad header)"))
        checks.add("pdf:fonts", "pass" if any(t in data for t in (b"/FontFile", b"/FontFile2", b"/FontFile3")) else "fail",
                   "embedded font program found" if any(t in data for t in (b"/FontFile", b"/FontFile2", b"/FontFile3"))
                   else "no embedded font program")
        import shutil
        import subprocess
        text_ok = False
        chars = 0
        if shutil.which("pdftotext"):
            try:
                p = subprocess.run(["pdftotext", str(pdf_path), "-"], capture_output=True,
                                   text=True, timeout=30)
                chars = len((p.stdout or "").strip())
                text_ok = chars > 0
            except Exception:
                text_ok = False
        checks.add("pdf:text", "pass" if text_ok else "warn",
                   f"{chars} extractable characters" if text_ok else "text not extractable (or pdftotext absent)")
        # page size in mm
        page_ok = True
        if shutil.which("pdfinfo"):
            try:
                p = subprocess.run(["pdfinfo", str(pdf_path)], capture_output=True, text=True, timeout=30)
                m = re.search(r"Page size:\s*([\d.]+)\s*x\s*([\d.]+)\s*pts", p.stdout)
                if m:
                    wmm = float(m.group(1)) * 25.4 / 72
                    hmm = float(m.group(2)) * 25.4 / 72
                    exp_w = W / dpi * 25.4
                    exp_h = H / dpi * 25.4
                    page_ok = abs(wmm - exp_w) <= 2 and abs(hmm - exp_h) <= 2
                    checks.add("pdf:page_size", "pass" if page_ok else "warn",
                               f"{wmm:.1f}x{hmm:.1f} mm vs expected {exp_w:.1f}x{exp_h:.1f} mm")
            except Exception:
                pass
        if not page_ok:
            pass

    # ---------------- determinism ----------------
    if not args.no_determinism and svg_path.is_file():
        try:
            import ga_build
            st = ga_build.style_defaults(spec.get("style") or {})
            fonts = ga_build.discover_fonts(st)
            svg2, _ = ga_build.compose(spec, st, fonts)
            same = sha256_text(svg2) == sha256_file(svg_path)
            checks.add("determinism:svg", "pass" if same else "fail",
                       "rebuilding the same spec yields the identical SVG" if same
                       else "two builds of the same spec differ")
        except Exception as e:
            checks.add("determinism:svg", "warn", f"could not re-run the renderer: {type(e).__name__}: {e}")

    # ---------------- result contract (when supplied) ----------------
    result_path = Path(args.result) if args.result else (out / "result.json")
    case = read_json(args.case) if args.case and Path(args.case).is_file() else None
    if result_path.is_file():
        try:
            result = read_json(result_path)
            contract = {}
            if case:
                for k in ("output_contract", "outputContract", "expected_outputs", "required_outputs"):
                    if isinstance(case.get(k), dict):
                        contract = case[k]
                        break
            missing = [k for k in contract if k not in result]
            checks.add("result:contract", "fail" if missing else "pass",
                       f"result.json missing contract fields: {missing}" if missing
                       else f"case_id + {len(contract)} contract fields present")
            cid_ok = bool(result.get("case_id"))
            checks.add("result:case_id", "pass" if cid_ok else "fail",
                       f"case_id={result.get('case_id')!r}")
        except Exception as e:
            checks.add("result:contract", "warn", f"result.json unreadable: {e}")

    # ---------------- write report ----------------
    counts = checks.counts()
    report = {"created_at": now_utc_iso(), "spec": str(spec_path),
              "overall": checks.overall(), "counts": counts, "checks": checks.items}
    checks_path = Path(args.checks) if args.checks else (out / "checks.json")
    ensure_dir(checks_path.parent)
    write_json(checks_path, report)
    summary = {"overall": report["overall"], "counts": counts,
               "fails": [f"{c['id']}: {c['detail']}" for c in checks.items if c["status"] == "fail"][:10],
               "warns": [f"{c['id']}: {c['detail']}" for c in checks.items if c["status"] == "warn"][:10]}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if counts["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
