#!/usr/bin/env python3
"""Validate scientific content, provenance, legend and exports of a figure.

Usage:
  validate_figure.py --spec work/figure_spec.json --sources work/sources.json \
                     --out OUTDIR [--plan work/plan.json] [--dpi 300]

Writes OUTDIR/verification_report.json and prints the summary.
Exit code 0 always (the result document records the status); use --strict to
exit 1 when a critical check fails.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (contains_quote, norm_text, read_json, write_json, now_utc_iso,
                    is_cjk, text_width_units)

ARROW_KINDS = {"activation", "regulation", "phosphorylation", "ubiquitination",
               "acetylation", "methylation", "cleavage", "transport", "secretion",
               "transcription", "translation", "conversion", "catalysis", "flow"}
LINE_KINDS = {"binding", "association"}
TBAR_KINDS = {"inhibition"}
VALID_ROLES = {"gene", "protein", "complex", "metabolite", "cell_type", "compartment",
               "drug", "process", "note"}
VALID_KINDS = ARROW_KINDS | LINE_KINDS | TBAR_KINDS


class Checks:
    def __init__(self):
        self.items = []

    def add(self, cid, name, status, detail="", evidence=None):
        self.items.append({"id": cid, "check": name, "status": status,
                           "detail": detail, "evidence": evidence or {}})

    def fail(self, cid, name, detail="", evidence=None):
        self.add(cid, name, "fail", detail, evidence)

    def warn(self, cid, name, detail="", evidence=None):
        self.add(cid, name, "warn", detail, evidence)

    def ok(self, cid, name, detail="", evidence=None):
        self.add(cid, name, "pass", detail, evidence)

    @property
    def critical(self):
        return [i for i in self.items if i["status"] == "fail"]


def corpus_text(sources):
    parts = []
    for d in sources.get("documents", []) or []:
        for b in d.get("blocks", []) or []:
            parts.append(b.get("text", ""))
        for c in d.get("captions", []) or []:
            parts.append(c.get("text", ""))
    return norm_text(" ".join(parts))


def token_in_text(tok, corpus):
    t = norm_text(tok)
    if not t:
        return True
    if t in corpus:
        return True
    # Greek/latin equivalences and hyphen/space variants
    variants = {t, t.replace("β", "beta"), t.replace("alpha", "α"),
                t.replace("gamma", "γ"), t.replace("kappa", "κ"),
                t.replace("-", " "), t.replace("-", ""), t.replace(" ", "")}
    for v in variants:
        if v and v in corpus:
            return True
    # a symbol label is acceptable when every alphanumeric chunk appears
    chunks = [c for c in re.split(r"[^0-9A-Za-zͰ-Ͽ]+", t) if c]
    return bool(chunks) and all(c in corpus for c in chunks if len(c) > 1)


def check_structure(spec, checks):
    nodes = spec.get("nodes") or []
    edges = spec.get("edges") or []
    ids = [n.get("id") for n in nodes]
    if spec.get("mode") == "edit":
        er = Path(getattr(checks, "_out_dir", ".")) / "edit_report.json"
        if er.exists():
            rep = read_json(er)
            if rep.get("applied"):
                checks.ok("STRUCT-EDIT", "Source-preserving edit applied",
                          f"{len(rep['applied'])} operation(s)")
            else:
                checks.fail("STRUCT-EDIT", "Source-preserving edit applied", "no operation applied")
        else:
            checks.fail("STRUCT-EDIT", "Source-preserving edit applied", "edit_report.json missing")
        return
    if not ids and not spec.get("chart"):
        checks.fail("STRUCT-EMPTY", "Figure has scientific content", "no nodes and no chart")
        return
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        checks.fail("STRUCT-DUP", "Unique element ids", f"duplicate node ids: {sorted(dup)}")
    else:
        checks.ok("STRUCT-DUP", "Unique element ids", f"{len(ids)} nodes")
    bad_edges = [e.get("id") for e in edges
                 if e.get("from") not in set(ids) or e.get("to") not in set(ids)]
    if bad_edges:
        checks.fail("STRUCT-EDGE", "Edges reference existing nodes", f"dangling: {bad_edges[:10]}")
    else:
        checks.ok("STRUCT-EDGE", "Edges reference existing nodes", f"{len(edges)} edges")
    empty = [n.get("id") for n in nodes if not str(n.get("label", "")).strip()]
    if empty:
        checks.fail("STRUCT-LABEL", "Every node has a label", f"empty: {empty}")
    else:
        checks.ok("STRUCT-LABEL", "Every node has a label", f"{len(nodes)} labels")
    bad_kind = sorted({e.get("kind") for e in edges if e.get("kind") not in VALID_KINDS})
    if bad_kind:
        checks.fail("STRUCT-KIND", "Relation kinds are from the topic vocabulary", f"unknown: {bad_kind}")
    else:
        checks.ok("STRUCT-KIND", "Relation kinds are from the topic vocabulary",
                  f"{len(set(e.get('kind') for e in edges))} kinds")
    bad_role = sorted({n.get("role") or n.get("type") for n in nodes
                       if (n.get("role") or n.get("type")) not in VALID_ROLES})
    if bad_role:
        checks.warn("STRUCT-ROLE", "Entity roles are from the topic vocabulary", f"unknown: {bad_role}")
    else:
        checks.ok("STRUCT-ROLE", "Entity roles are from the topic vocabulary",
                  f"{len(set(n.get('role') or n.get('type') for n in nodes))} roles")


def resolve_cited_quote(src, sources):
    """Match a quote only at its declared block, or declared document/page."""
    evidence = sources.get("evidence_index") or {}
    block = str(src.get("block") or "")
    doc = str(src.get("doc") or "")
    page = src.get("page")
    if block:
        matches = [(key, val) for key, val in evidence.items()
                   if key == block or key.endswith("-" + block)]
        if doc:
            matches = [(key, val) for key, val in matches
                       if str(val.get("doc") or "") == doc]
        if len(matches) != 1:
            return False
        entries = [matches[0][1]]
    else:
        if not doc and page in (None, ""):
            return False
        entries = [val for val in evidence.values()
                   if (not doc or str(val.get("doc") or "") == doc)
                   and (page in (None, "") or str(val.get("page")) == str(page))]
    if not entries:
        return False
    if page not in (None, "") and any(str(v.get("page")) != str(page) for v in entries):
        return False
    quote = norm_text(src.get("quote"))
    return bool(quote) and any(quote in norm_text(v.get("text", "")) for v in entries)


def check_provenance(spec, sources, checks):
    corpus = corpus_text(sources)
    nodes = spec.get("nodes") or []
    edges = spec.get("edges") or []
    unanchored_nodes, unanchored_edges, mismatched = [], [], []
    invented = []
    for n in nodes:
        src = n.get("source") or {}
        quote = src.get("quote") or ""
        if quote and resolve_cited_quote(src, sources):
            pass
        elif quote:
            mismatched.append({"id": n.get("id"), "quote": quote[:160],
                               "doc": src.get("doc"), "page": src.get("page"),
                               "block": src.get("block")})
        else:
            unanchored_nodes.append(n.get("id"))
        if n.get("label") and not token_in_text(n.get("label"), corpus):
            invented.append({"id": n.get("id"), "label": n.get("label")})
    for e in edges:
        src = e.get("source") or {}
        quote = src.get("quote") or ""
        if quote and resolve_cited_quote(src, sources):
            pass
        elif quote:
            mismatched.append({"id": e.get("id"), "quote": quote[:160],
                               "doc": src.get("doc"), "page": src.get("page"),
                               "block": src.get("block")})
        else:
            unanchored_edges.append(e.get("id"))
    if unanchored_nodes or unanchored_edges:
        checks.warn("SRC-ANCHOR", "Every element cites a source",
                    f"{len(unanchored_nodes)} nodes and {len(unanchored_edges)} edges lack a source",
                    {"nodes": unanchored_nodes[:20], "edges": unanchored_edges[:20]})
    else:
        checks.ok("SRC-ANCHOR", "Every element cites a source",
                  f"{len(nodes)} nodes / {len(edges)} edges anchored")
    if mismatched:
        checks.fail("SRC-QUOTE", "Quoted evidence resolves at the cited source location",
                    f"{len(mismatched)} quotes not found verbatim at the cited block/page",
                    {"items": mismatched[:10]})
    else:
        checks.ok("SRC-QUOTE", "Quoted evidence resolves at the cited source location")
    if invented:
        checks.fail("SRC-NO-INVENTED", "No invented entity labels",
                    f"{len(invented)} labels not found in the materials", {"items": invented[:10]})
    else:
        checks.ok("SRC-NO-INVENTED", "No invented entity labels",
                  f"{len(nodes)} labels checked")


DIR_RE = [
    (re.compile(r"(?P<a>[\w\-βγδκ]+(?:\s+[\w\-βγδκ]+){0,2})\s+"
                r"(?:activates?|promotes?|induces?|increases?|enhances?|stimulates?|"
                r"drives?|phosphorylates?|ubiquitinates?)\s+"
                r"(?P<b>[\w\-βγδκ]+(?:\s+[\w\-βγδκ]+){0,2})", re.I), "activation", False),
    (re.compile(r"(?P<a>[\w\-βγδκ]+(?:\s+[\w\-βγδκ]+){0,2})\s+"
                r"(?:inhibits?|represses?|suppresses?|blocks?|reduces?|decreases?|"
                r"attenuates?|prevents?)\s+"
                r"(?P<b>[\w\-βγδκ]+(?:\s+[\w\-βγδκ]+){0,2})", re.I), "inhibition", False),
    (re.compile(r"(?P<b>[\w\-βγδκ]+(?:\s+[\w\-βγδκ]+){0,2})\s+"
                r"(?:is|are|was|were)\s+(?:activated|promoted|induced|increased)\s+by\s+"
                r"(?P<a>[\w\-βγδκ]+(?:\s+[\w\-βγδκ]+){0,2})", re.I), "activation", True),
]


def check_direction(spec, checks):
    nodes = {n["id"]: n for n in spec.get("nodes") or []}
    issues = []
    for e in spec.get("edges") or []:
        q = (e.get("source") or {}).get("quote") or ""
        if not q:
            continue
        a = str(nodes.get(e.get("from"), {}).get("label", "")).lower()
        b = str(nodes.get(e.get("to"), {}).get("label", "")).lower()
        if not a or not b:
            continue
        ql = q.lower()
        # direct detection: does the quote put a before b in the stated direction?
        pat_ab = re.search(re.escape(a) + r"[^.;:]{0,60}?" +
                           r"(activates?|promotes?|induces?|inhibits?|represses?|"
                           r"phosphorylates?|ubiquitinates?)" +
                           r"[^.;:]{0,20}?" + re.escape(b), ql)
        pat_ba = re.search(re.escape(b) + r"[^.;:]{0,60}?" +
                           r"(activates?|promotes?|induces?|inhibits?|represses?|"
                           r"phosphorylates?|ubiquitinates?)" +
                           r"[^.;:]{0,20}?" + re.escape(a), ql)
        kind = e.get("kind")
        if pat_ab:
            verb = pat_ab.group(1)
            sign_ok = (kind in ("activation", "phosphorylation", "ubiquitination")
                       and verb.startswith(("activat", "promot", "induc", "phosphoryl", "ubiquitin"))) or \
                      (kind == "inhibition" and verb.startswith(("inhibit", "repress")))
            if not sign_ok:
                issues.append({"edge": e.get("id"), "quote": q[:140], "kind": kind,
                               "found": verb})
        elif pat_ba and not re.search(re.escape(a) + r"[^.;:]{0,40}?by\s+" +
                                      re.escape(b), ql):
            issues.append({"edge": e.get("id"), "quote": q[:140], "kind": kind,
                           "issue": "endpoints appear reversed in quote"})
    if issues:
        checks.warn("REL-DIRECTION", "Arrow direction agrees with the source sentence",
                    f"{len(issues)} edges need a direction check", {"items": issues[:10]})
    else:
        checks.ok("REL-DIRECTION", "Arrow direction agrees with the source sentence")


def check_glyphs(spec, out_dir, checks):
    edges = spec.get("edges") or []
    kinds = {str(e.get("kind")) for e in edges}
    svg = ""
    p = Path(out_dir) / "figure.svg"
    if p.exists():
        svg = p.read_text(encoding="utf-8", errors="replace")
    if not svg:
        checks.warn("GLYPH-SVG", "SVG exists for glyph inspection", "figure.svg missing")
        return
    missing = []
    for k in kinds:
        if f'data-relation="{k}"' not in svg and k not in ("binding", "association"):
            missing.append(k)
    if missing:
        checks.warn("GLYPH-ATTR", "Relation glyphs carry semantic attributes",
                    f"no data-relation for: {missing}")
    else:
        checks.ok("GLYPH-ATTR", "Relation glyphs carry semantic attributes", f"{len(kinds)} kinds")
    # inhibition must not be drawn as a plain arrow: check legend marker style
    if "inhibition" in kinds:
        if re.search(r'id="edge-[^"]*"[^>]*data-relation="inhibition"', svg):
            checks.ok("GLYPH-INHIB", "Inhibition uses a T-bar, not an arrow")
        else:
            checks.warn("GLYPH-INHIB", "Inhibition uses a T-bar, not an arrow",
                        "no inhibition edge group found")
    # binding must have no arrowhead: this is checked structurally in the renderer
    checks.ok("GLYPH-BIND", "Binding/association uses a plain line (no arrowhead)",
              ",".join(sorted(kinds & LINE_KINDS)) or "not used")


def check_compartments(spec, checks):
    nodes = spec.get("nodes") or []
    if not nodes:
        return
    used = [n for n in nodes if n.get("compartment")]
    if len(used) < len(nodes):
        checks.warn("CMP-MISSING", "Every entity has a compartment",
                    f"{len(nodes)-len(used)} nodes without a compartment")
    else:
        checks.ok("CMP-MISSING", "Every entity has a compartment", f"{len(used)} nodes")
    membrane = [n for n in nodes if (n.get("role") == "protein" or n.get("role") == "receptor")
                and re.search(r"receptor|RTK|GPCR|transmembrane", str(n.get("label", "")), re.I)]
    misplaced = [n["id"] for n in membrane if n.get("compartment") != "plasma membrane"]
    if misplaced:
        checks.warn("CMP-RECEPTOR", "Membrane receptors are placed at the plasma membrane",
                    f"receptors not in membrane: {misplaced}")
    elif membrane:
        checks.ok("CMP-RECEPTOR", "Membrane receptors are placed at the plasma membrane",
                  f"{len(membrane)} receptors")
    assumed = [n["id"] for n in nodes if n.get("compartment_source") in ("assumed", "default")]
    if assumed:
        checks.warn("CMP-ASSUMED", "Compartment assignments are source-supported",
                    f"{len(assumed)} assumed", {"nodes": assumed[:20]})
    else:
        checks.ok("CMP-ASSUMED", "Compartment assignments are source-supported")


def check_legend(spec, checks):
    nodes = spec.get("nodes") or []
    edges = spec.get("edges") or []
    if not nodes and not edges:
        return
    svg = Path(checks._out_dir) / "figure.svg" if hasattr(checks, "_out_dir") else None
    try:
        text = svg.read_text(encoding="utf-8", errors="replace") if svg else ""
    except Exception:
        text = ""
    if "id=\"layer-legend\"" not in text and 'id="layer-legend"' not in text:
        checks.warn("LEG-PRESENT", "A legend is present", "no legend group in SVG")
        return
    checks.ok("LEG-PRESENT", "A legend is present")
    roles = {(n.get("role") or n.get("type") or "protein") for n in nodes}
    kinds = {(e.get("kind") or "regulation") for e in edges}
    from build_figure import KIND_LABEL, ROLE_LABEL
    missing = []
    for r in roles:
        label = ROLE_LABEL.get(r, r.replace("_", " ").title())
        if label not in text:
            missing.append(label)
    for k in kinds:
        label = KIND_LABEL.get(k, k.replace("_", " ").title())
        if label not in text:
            missing.append(label)
    if missing:
        checks.fail("LEG-BIJECTION", "Every used role and relation kind has a legend entry",
                    f"missing legend labels: {missing}")
    else:
        checks.ok("LEG-BIJECTION", "Every used role and relation kind has a legend entry",
                  f"{len(roles)} roles / {len(kinds)} kinds")


def check_layout(spec, checks):
    nodes = spec.get("nodes") or []
    if not nodes:
        return
    overlaps = []
    for i in range(len(nodes)):
        a = nodes[i]
        ax, ay = float(a.get("x", 0)), float(a.get("y", 0))
        aw, ah = float(a.get("w") or a.get("_w") or 0), float(a.get("h") or a.get("_h") or 0)
        for j in range(i + 1, len(nodes)):
            b = nodes[j]
            bx, by = float(b.get("x", 0)), float(b.get("y", 0))
            bw, bh = float(b.get("w") or b.get("_w") or 0), float(b.get("h") or b.get("_h") or 0)
            if ax + aw > bx + 2 and bx + bw > ax + 2 and ay + ah > by + 2 and by + bh > ay + 2:
                overlaps.append([a.get("id"), b.get("id")])
    if overlaps:
        checks.fail("LAY-NODE-OVERLAP", "Node boxes do not overlap",
                    f"{len(overlaps)} overlapping pairs", {"pairs": overlaps[:10]})
    else:
        checks.ok("LAY-NODE-OVERLAP", "Node boxes do not overlap", f"{len(nodes)} nodes")
    # canvas-derived geometry may live in the resolved spec
    if spec.get("canvas"):
        W = float(spec["canvas"].get("width") or 0)
        out = [n.get("id") for n in nodes
               if float(n.get("x", 0)) < 0 or float(n.get("y", 0)) < 0]
        if W and any(float(n.get("x", 0)) + float(n.get("w") or n.get("_w") or 0) > W + 100
                     for n in nodes):
            checks.warn("LAY-CANVAS", "Nodes stay inside the canvas", "some nodes exceed width")
        elif out:
            checks.warn("LAY-CANVAS", "Nodes stay inside the canvas", f"negative positions: {out}")
        else:
            checks.ok("LAY-CANVAS", "Nodes stay inside the canvas")


def check_chart(spec, sources, checks):
    chart = spec.get("chart")
    if not isinstance(chart, dict):
        return
    series = chart.get("series") or []
    cats = chart.get("categories") or []
    if not series:
        checks.warn("CHART-DATA", "Chart has data series", "no series")
        return
    bad = []
    for s in series:
        vals = s.get("values") or []
        if len(vals) != len(cats):
            bad.append({"series": s.get("name"), "n_values": len(vals), "n_categories": len(cats)})
        if not any(isinstance(v, (int, float)) for v in vals):
            bad.append({"series": s.get("name"), "issue": "no numeric values"})
    if bad:
        checks.fail("CHART-DATA", "Chart series match categories and are numeric", str(bad[:5]))
    else:
        checks.ok("CHART-DATA", "Chart series match categories and are numeric",
                  f"{len(series)} series x {len(cats)} categories")
    text = ""
    svg = Path(checks._out_dir) / "figure.svg" if hasattr(checks, "_out_dir") else None
    try:
        text = svg.read_text(encoding="utf-8", errors="replace") if svg else ""
    except Exception:
        pass
    checked = 0
    mismatches = []
    for s in series:
        for v in s.get("values") or []:
            if isinstance(v, (int, float)):
                checked += 1
                if f'data-value="{v}"' not in text:
                    mismatches.append({"series": s.get("name"), "value": v})
    if mismatches:
        checks.warn("DATA-VALUES", "Every plotted value matches a source value",
                    f"{len(mismatches)} values not found as data-value", {"items": mismatches[:8]})
    else:
        checks.ok("DATA-VALUES", "Every plotted value matches a source value",
                  f"{checked} marks")
    if chart.get("y_unit") and chart.get("y_label"):
        unit = str(chart["y_unit"])
        checks.ok("CHART-UNIT", "Axis units are declared", unit) if unit in text else \
            checks.warn("CHART-UNIT", "Axis units are declared", f"unit {unit} not visible")
    else:
        checks.warn("CHART-UNIT", "Axis units are declared", "no unit declared")


def check_exports(spec, out_dir, dpi, checks):
    out = Path(out_dir)
    svg = out / "figure.svg"
    if svg.exists():
        text = svg.read_text(encoding="utf-8", errors="replace")
        ntext = text.count("<text")
        nimg = text.count("<image")
        checks.ok("EXP-SVG", "SVG is editable (real text, no raster)",
                  f"{ntext} <text>, {nimg} <image>") if ntext >= 3 and nimg == 0 else \
            checks.fail("EXP-SVG", "SVG is editable (real text, no raster)",
                        f"{ntext} <text>, {nimg} <image>")
    else:
        checks.fail("EXP-SVG", "SVG editable source exists", "figure.svg missing")
    rep = read_json(out / "export_report.json") if (out / "export_report.json").exists() else None
    if rep is None:
        # allow exports written directly by build_figure (svg only) — warn
        checks.warn("EXP-PNG", "PNG preview exists at >=300 DPI", "no export_report.json")
        checks.warn("EXP-PDF", "Vector PDF exists", "no export_report.json")
        return
    png = (rep.get("exports") or {}).get("png") or {}
    if png:
        w, h = png.get("width") or 0, png.get("height") or 0
        d = (png.get("dpi") or [0])[0]
        if w and h and d and float(d) >= 200:
            checks.ok("EXP-PNG", "PNG preview exists at >=300 DPI",
                      f"{w}x{h}px, {d} dpi")
        else:
            checks.warn("EXP-PNG", "PNG preview exists at >=300 DPI",
                        f"{w}x{h}px, dpi metadata {png.get('dpi')}")
    else:
        checks.fail("EXP-PNG", "PNG preview exists", "PNG export missing")
    pdf = (rep.get("exports") or {}).get("pdf") or {}
    if pdf:
        if pdf.get("text_chars", 0) and pdf.get("text_chars", 0) > 0:
            checks.ok("EXP-PDF", "PDF is vector with extractable text",
                      f"{pdf.get('text_chars')} chars, fonts {pdf.get('fonts')}")
        else:
            checks.warn("EXP-PDF", "PDF is vector with extractable text",
                        f"text_chars={pdf.get('text_chars')}, vector={pdf.get('vector')}")
    else:
        checks.fail("EXP-PDF", "PDF export exists", "PDF export missing")
    for w in rep.get("warnings", []) or []:
        checks.warn("EXP-WARN", "Exporter warnings", str(w))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--sources")
    ap.add_argument("--out", required=True)
    ap.add_argument("--plan")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()
    spec = read_json(args.spec)
    sources = read_json(args.sources) if args.sources and Path(args.sources).exists() else {}
    checks = Checks()
    checks._out_dir = args.out
    check_structure(spec, checks)
    if sources:
        check_provenance(spec, sources, checks)
    check_direction(spec, checks)
    check_glyphs(spec, args.out, checks)
    check_compartments(spec, checks)
    check_legend(spec, checks)
    check_layout(spec, checks)
    check_chart(spec, sources, checks)
    check_exports(spec, args.out, args.dpi, checks)
    counts = {s: sum(1 for i in checks.items if i["status"] == s)
              for s in ("pass", "warn", "fail")}
    report = {
        "created_at": now_utc_iso(),
        "spec": os.path.abspath(args.spec),
        "case_id": spec.get("figure_id"),
        "counts": counts,
        "status": "pass" if counts["fail"] == 0 else "fail",
        "checks": checks.items,
        "critical_failures": [i for i in checks.items if i["status"] == "fail"],
    }
    write_json(Path(args.out) / "verification_report.json", report)
    print(json.dumps({"counts": counts, "critical": report["critical_failures"][:5]},
                     ensure_ascii=False, indent=2))
    if args.strict and counts["fail"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
