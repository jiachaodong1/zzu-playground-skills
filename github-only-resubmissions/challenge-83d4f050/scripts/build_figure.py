#!/usr/bin/env python3
"""Render a biological mechanism/pathway spec to an editable layered SVG.

Design rules:
  * every node and edge is a named <g> with stable id and provenance attributes;
  * all text is real <text> (never outlines, never raster);
  * compartments are explicit background bands; membrane receptors straddle the
    plasma-membrane band;
  * activation -> arrowhead, inhibition -> flat T-bar, binding -> plain line,
    modification -> arrow + P/Ub badge, transport -> dashed arrow;
  * the legend is generated from the kinds/roles actually used, so it can never
    drift from the drawing.

PNG/PDF conversion lives in export_figure.py.

Usage:
  build_figure.py --spec figure_spec.json --out OUTDIR [--formats svg]
"""
from __future__ import annotations

import argparse
import math
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (ensure_dir, hex_to_rgb, read_json, write_json, wrap_text,
                    text_width_units, slug, now_utc_iso, sha256_file)

# ---------------------------------------------------------------- vocabulary
ROLE_STYLE = {
    "gene":        {"fill": "#E3F2FD", "stroke": "#1565C0", "shape": "round"},
    "protein":     {"fill": "#FFF3E0", "stroke": "#EF6C00", "shape": "round"},
    "receptor":    {"fill": "#E8F5E9", "stroke": "#2E7D32", "shape": "membrane"},
    "complex":     {"fill": "#EDE7F6", "stroke": "#5E35B1", "shape": "hex"},
    "metabolite":  {"fill": "#FFFDE7", "stroke": "#F9A825", "shape": "ellipse"},
    "cell_type":   {"fill": "#FCE4EC", "stroke": "#AD1457", "shape": "double"},
    "drug":        {"fill": "#F3E5F5", "stroke": "#8E24AA", "shape": "diamond"},
    "process":     {"fill": "#ECEFF1", "stroke": "#546E7A", "shape": "dashed"},
    "note":        {"fill": "#FAFAFA", "stroke": "#9E9E9E", "shape": "note"},
    "compartment": {"fill": "#F5F5F5", "stroke": "#9E9E9E", "shape": "round"},
}
ROLE_LABEL = {
    "gene": "Gene", "protein": "Protein", "receptor": "Membrane receptor",
    "complex": "Complex", "metabolite": "Metabolite", "cell_type": "Cell type",
    "drug": "Drug / inhibitor", "process": "Process", "note": "Note",
    "compartment": "Compartment",
}
KIND_GLYPH = {
    "activation": "arrow", "inhibition": "tbar", "regulation": "arrow",
    "binding": "line", "association": "line",
    "phosphorylation": "arrowP", "ubiquitination": "arrowUb",
    "acetylation": "arrowAc", "methylation": "arrowMe", "cleavage": "arrow",
    "transport": "dashed-arrow", "secretion": "dashed-arrow",
    "transcription": "arrow", "translation": "arrow",
    "conversion": "arrow", "catalysis": "arrow", "flow": "arrow",
}
KIND_LABEL = {
    "activation": "Activation / promotion", "inhibition": "Inhibition / repression",
    "regulation": "Regulation", "binding": "Binding / interaction",
    "association": "Association", "phosphorylation": "Phosphorylation",
    "ubiquitination": "Ubiquitination", "acetylation": "Acetylation",
    "methylation": "Methylation", "cleavage": "Cleavage",
    "transport": "Transport / translocation", "secretion": "Secretion",
    "transcription": "Transcription", "translation": "Translation",
    "conversion": "Conversion", "catalysis": "Catalysis", "flow": "Flow",
}
KIND_COLOR = {
    "activation": "#2E7D32", "inhibition": "#C62828", "regulation": "#37474F",
    "binding": "#455A64", "association": "#455A64", "phosphorylation": "#6A1B9A",
    "ubiquitination": "#8E24AA", "acetylation": "#00838F", "methylation": "#00695C",
    "cleavage": "#EF6C00", "transport": "#0277BD", "secretion": "#00838F",
    "transcription": "#00695C", "translation": "#00695C", "conversion": "#5D4037",
    "catalysis": "#EF6C00", "flow": "#1565C0",
}
COMPARTMENT_STYLE = {
    "extracellular": ("#FFFDE7", "#F9A825"),
    "plasma membrane": ("#FFF8E1", "#F57F17"),
    "cytoplasm": ("#F3F8FF", "#90CAF9"),
    "nucleus": ("#F7F0FA", "#B39DDB"),
    "mitochondrion": ("#F1F8E9", "#8BC34A"),
    "endoplasmic reticulum": ("#FFF3E0", "#FFB74D"),
    "golgi": ("#FCE4EC", "#F06292"),
    "endosome": ("#E0F7FA", "#4DD0E1"),
    "lysosome": ("#F3E5F5", "#BA68C8"),
    "other": ("#FAFAFA", "#BDBDBD"),
}
COMPARTMENT_ORDER = ["extracellular", "plasma membrane", "cytoplasm", "nucleus",
                     "mitochondrion", "endoplasmic reticulum", "golgi",
                     "endosome", "lysosome", "other"]
COMPARTMENT_LABEL = {
    "extracellular": "Extracellular space", "plasma membrane": "Plasma membrane",
    "cytoplasm": "Cytoplasm", "nucleus": "Nucleus",
    "mitochondrion": "Mitochondrion", "endoplasmic reticulum": "Endoplasmic reticulum",
    "golgi": "Golgi apparatus", "endosome": "Endosome", "lysosome": "Lysosome",
    "other": "Other",
}
CHART_COLORS = ["#1B5E20", "#B71C1C", "#0D47A1", "#E65100", "#4A148C",
                "#006064", "#33691E", "#880E4F", "#3E2723", "#01579B"]


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def fnum(v):
    return f"{float(v):.2f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- node sizes
def choose_shape(n):
    role = (n.get("role") or n.get("type") or "protein").lower()
    if n.get("shape"):
        return n["shape"]
    if role == "protein" and re.search(r"receptor|transmembrane|RTK|GPCR",
                                       f"{n.get('label','')} {n.get('role_detail','')}", re.I):
        return "membrane"
    return ROLE_STYLE.get(role, ROLE_STYLE["protein"])["shape"]


def role_style(n):
    role = (n.get("role") or n.get("type") or "protein").lower()
    st = dict(ROLE_STYLE.get(role, ROLE_STYLE["protein"]))
    st.update(n.get("style") or {})
    return st


def node_size(n, fs, upi):
    label = str(n.get("label", ""))
    if n.get("w") and n.get("h"):
        return float(n["w"]), float(n["h"])
    w = n.get("w") or max(112.0, text_width_units(label, fs, upi) + 46.0)
    w = min(max(float(w), 100.0), 320.0)
    lines = wrap_text(label, fs, float(w) - 24, upi)
    h = n.get("h") or max(54.0, len(lines) * fs * 1.32 * (upi / 72.0) + 24.0)
    return float(w), float(h)


def estimate_text_lines(n, fs, upi):
    w, _ = node_size(n, fs, upi)
    return wrap_text(str(n.get("label", "")), fs, w - 24, upi)


# ---------------------------------------------------------------- layout
def topo_levels(nodes, edges):
    ids = [n["id"] for n in nodes]
    idx = {i: k for k, i in enumerate(ids)}
    adj = {i: [] for i in ids}
    back = set()
    for e in edges:
        a, b = e.get("from"), e.get("to")
        if a not in adj or b not in adj:
            continue
        adj[a].append(b)
    # iterative DFS to find back edges (cycles)
    color = {i: 0 for i in ids}

    def dfs(u):
        color[u] = 1
        for v in adj[u]:
            if color[v] == 1:
                back.add((u, v))
            elif color[v] == 0:
                dfs(v)
        color[u] = 2

    for i in ids:
        if color[i] == 0:
            dfs(i)
    indeg = {i: 0 for i in ids}
    dag = {i: [] for i in ids}
    for e in edges:
        a, b = e.get("from"), e.get("to")
        if a not in dag or b not in dag or (a, b) in back:
            continue
        dag[a].append(b)
        indeg[b] += 1
    level = {i: 0 for i in ids}
    queue = [i for i in ids if indeg[i] == 0]
    order = []
    while queue:
        u = queue.pop(0)
        order.append(u)
        for v in dag[u]:
            level[v] = max(level[v], level[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    for i in ids:
        if i not in order:
            level[i] = max(level.values() or [0])
    return level, back


def assign_bands(nodes, spec):
    """Return ordered list of (compartment, [nodes]) and node->band index."""
    declared = {}
    for c in spec.get("compartments", []) or []:
        for m in c.get("members", []) or []:
            declared[m] = c.get("compartment") or c.get("id", "").replace("cmp-", "")
    for g in spec.get("groups", []) or []:
        if g.get("kind") == "compartment":
            for m in g.get("members", []) or []:
                declared.setdefault(m, g.get("compartment") or g.get("label", "").lower())
    used = {}
    for n in nodes:
        c = n.get("compartment") or declared.get(n["id"]) or "cytoplasm"
        c = normalize_comp(c)
        n["compartment"] = c
        used.setdefault(c, []).append(n)
    order = [c for c in COMPARTMENT_ORDER if c in used] + \
            [c for c in used if c not in COMPARTMENT_ORDER]
    bands = [(c, used[c]) for c in order]
    band_of = {}
    for bi, (c, ns) in enumerate(bands):
        for n in ns:
            band_of[n["id"]] = bi
    return bands, band_of


def normalize_comp(c):
    s = str(c or "").lower()
    for key in COMPARTMENT_ORDER:
        if key in s:
            return key
    table = {"secreted": "extracellular", "membrane": "plasma membrane",
             "cytosol": "cytoplasm", "cytosolic": "cytoplasm", "nuclear": "nucleus",
             "mitochondria": "mitochondrion", "er": "endoplasmic reticulum"}
    for k, v in table.items():
        if k in s:
            return v
    return "other"


def layout_schematic(spec, region=None):
    """Compute node/band geometry; returns layout dict."""
    fs = float((spec.get("style") or {}).get("base_font_size", 18))
    upi = float((spec.get("canvas") or {}).get("units_per_inch", 100))
    nodes = spec.get("nodes", [])
    edges = [e for e in spec.get("edges", [])
             if e.get("from") and e.get("to")]
    for n in nodes:
        n["_w"], n["_h"] = node_size(n, fs, upi)
        n["_lines"] = estimate_text_lines(n, fs, upi)
    bands, band_of = assign_bands(nodes, spec)
    level, back = topo_levels(nodes, edges)
    margin = 48.0
    gap = 34.0
    title_h = 46.0 if (spec.get("title") or "").strip() else 0.0
    # band row geometry
    band_geo = {}
    y = margin + title_h
    width_need = 900.0
    for bi, (c, ns) in enumerate(bands):
        if c == "plasma membrane":
            if not ns:
                continue
            row_h = 84.0
            band_geo[c] = {"y": y, "h": row_h, "bi": bi}
            y += row_h + 8
            width_need = max(width_need, sum(n["_w"] for n in ns) + gap * max(0, len(ns) - 1))
        else:
            if not ns:
                continue
            row_h = max(n["_h"] for n in ns) + 44.0
            band_geo[c] = {"y": y, "h": row_h, "bi": bi}
            y += row_h
            width_need = max(width_need, sum(n["_w"] for n in ns) + gap * max(0, len(ns) - 1))
        y += 10.0
    W = max(float((spec.get("canvas") or {}).get("width", 0)) or 0,
            width_need + 2 * margin + 120.0, 1080.0)
    H_content = y + 16
    return {"bands": bands, "band_geo": band_geo, "band_of": band_of,
            "level": level, "back": back, "W": W, "H_content": H_content,
            "margin": margin, "gap": gap, "fs": fs, "upi": upi,
            "title_h": title_h, "edges": edges, "nodes": nodes}


def place_nodes(spec, lay):
    """Place nodes inside their band, ordered by level then declaration order."""
    bands = lay["bands"]
    band_geo = lay["band_geo"]
    margin = lay["margin"]
    gap = lay["gap"]
    W = lay["W"]
    order_index = {n["id"]: i for i, n in enumerate(lay["nodes"])}
    for c, ns in bands:
        geo = band_geo.get(c)
        if not geo:
            continue
        ns_sorted = sorted(ns, key=lambda n: (lay["level"].get(n["id"], 0),
                                             order_index[n["id"]]))
        total = sum(n["_w"] for n in ns_sorted) + gap * max(0, len(ns_sorted) - 1)
        x = max(margin + 40.0, (W - total) / 2.0)
        for n in ns_sorted:
            if c == "plasma membrane":
                n["x"] = x
                n["y"] = geo["y"] + (geo["h"] - n["_h"]) / 2.0
            else:
                n["x"] = x
                n["y"] = geo["y"] + (geo["h"] - n["_h"]) / 2.0
            x += n["_w"] + gap


def node_bbox(n):
    return [float(n["x"]), float(n["y"]), float(n["_w"]), float(n["_h"])]


def center(n):
    return (n["x"] + n["_w"] / 2.0, n["y"] + n["_h"] / 2.0)


def boundary_point(n, toward):
    x, y, w, h = node_bbox(n)
    cx, cy = x + w / 2.0, y + h / 2.0
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return (cx, cy)
    shape = choose_shape(n)
    if shape in ("ellipse", "diamond"):
        k = 2.0 if shape == "ellipse" else 1.0
        denom = math.hypot(dx / (w / 2.0 * k), dy / (h / 2.0 * k)) or 1.0
        return (cx + dx / denom * (1.0 if shape == "ellipse" else 0.8),
                cy + dy / denom * (1.0 if shape == "ellipse" else 0.8))
    sx = (w / 2.0) / abs(dx) if dx else float("inf")
    sy = (h / 2.0) / abs(dy) if dy else float("inf")
    s = min(sx, sy)
    return (cx + dx * s, cy + dy * s)


def route_edge(a, b, lay, idx=0):
    """Orthogonal route with retrograde / same-band handling."""
    a_c, b_c = center(a), center(b)
    ba, bb = lay["band_of"].get(a["id"], 0), lay["band_of"].get(b["id"], 0)
    W = lay["W"]
    margin = lay["margin"]
    a_band_y = a["y"] + a["_h"] / 2.0
    b_band_y = b["y"] + b["_h"] / 2.0
    if ba == bb:
        if abs(b_c[0] - a_c[0]) < 2:
            p1 = (a_c[0], a["y"] + a["_h"])
            p2 = (b_c[0], b["y"])
        elif b_c[0] > a_c[0]:
            p1 = (a["x"] + a["_w"], a_c[1])
            p2 = (b["x"], b_c[1])
        else:
            p1 = (a["x"], a_c[1])
            p2 = (b["x"] + b["_w"], b_c[1])
        if abs(p1[1] - p2[1]) < 1.0:
            return [p1, p2]
        midx = (p1[0] + p2[0]) / 2.0
        return [p1, (midx, p1[1]), (midx, p2[1]), p2]
    if bb > ba:
        p1 = (a_c[0], a["y"] + a["_h"])
        p2 = (b_c[0], b["y"])
        if abs(p1[0] - p2[0]) < 3.0:
            return [p1, p2]
        midy = (p1[1] + p2[1]) / 2.0
        # if another band sits between, route through its gap at the same x
        return [p1, (p1[0], midy), (p2[0], midy), p2]
    # retrograde (target above source): route around the right/left margin
    lane_x = W - margin - 10.0 - (idx % 3) * 16.0
    p1 = (a["x"] + a["_w"], a_c[1])
    p2 = (b["x"] + b["_w"], b_c[1])
    return [p1, (lane_x, p1[1]), (lane_x, p2[1]), p2]


def polyline_midpoint(pts):
    total = 0.0
    segs = []
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        segs.append((a, b, L))
        total += L
    if total == 0:
        return pts[0], 0.0
    half = total / 2.0
    acc = 0.0
    for a, b, L in segs:
        if acc + L >= half:
            t = (half - acc) / L if L else 0
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), total
        acc += L
    return pts[-1], total


def point_along(pts, frac):
    total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
    target = total * frac
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if acc + L >= target and L:
            t = (target - acc) / L
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), \
                   math.atan2(b[1] - a[1], b[0] - a[0])
        acc += L
    a, b = pts[-2], pts[-1]
    return b, math.atan2(b[1] - a[1], b[0] - a[0])


def path_d(pts):
    d = [f"M {fnum(pts[0][0])} {fnum(pts[0][1])}"]
    for p in pts[1:]:
        d.append(f"L {fnum(p[0])} {fnum(p[1])}")
    return " ".join(d)


# ---------------------------------------------------------------- draw helpers
def draw_node(n, parts, fs, upi):
    x, y = n["x"], n["y"]
    w, h = n["_w"], n["_h"]
    st = role_style(n)
    fill, stroke = st["fill"], st["stroke"]
    shape = choose_shape(n)
    lines = n["_lines"]
    nfs = float(st.get("font_size", fs))
    line_h = nfs * 1.28 * (upi / 72.0)
    src = n.get("source") or {}
    attrs = (f'data-element-id="{esc(n["id"])}" data-role="{esc(n.get("role") or "protein")}" '
             f'data-compartment="{esc(n.get("compartment") or "")}" '
             f'data-source-span="{esc(src.get("span") or "")}" '
             f'data-source-doc="{esc(src.get("doc") or "")}" '
             f'data-source-block="{esc(src.get("block") or "")}"')
    parts.append(f'<g id="node-{esc(n["id"])}" class="node" {attrs}>')
    if src.get("quote"):
        parts.append(f'<title>{esc(src.get("quote"))}</title>')
    if shape == "ellipse":
        parts.append(f'<ellipse cx="{fnum(x+w/2)}" cy="{fnum(y+h/2)}" rx="{fnum(w/2)}" '
                     f'ry="{fnum(h/2)}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    elif shape == "diamond":
        parts.append(f'<polygon points="{fnum(x+w/2)},{fnum(y)} {fnum(x+w)},{fnum(y+h/2)} '
                     f'{fnum(x+w/2)},{fnum(y+h)} {fnum(x)},{fnum(y+h/2)}" '
                     f'fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    elif shape == "hex":
        cut = min(h * 0.28, w * 0.18)
        parts.append(f'<polygon points="{fnum(x+cut)},{fnum(y)} {fnum(x+w-cut)},{fnum(y)} '
                     f'{fnum(x+w)},{fnum(y+h/2)} {fnum(x+w-cut)},{fnum(y+h)} '
                     f'{fnum(x+cut)},{fnum(y+h)} {fnum(x)},{fnum(y+h/2)}" '
                     f'fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    elif shape == "double":
        parts.append(f'<rect x="{fnum(x)}" y="{fnum(y)}" width="{fnum(w)}" height="{fnum(h)}" '
                     f'rx="18" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        parts.append(f'<rect x="{fnum(x+5)}" y="{fnum(y+5)}" width="{fnum(w-10)}" '
                     f'height="{fnum(h-10)}" rx="14" fill="none" stroke="{stroke}" '
                     f'stroke-width="1" opacity="0.55"/>')
    elif shape == "dashed":
        parts.append(f'<rect x="{fnum(x)}" y="{fnum(y)}" width="{fnum(w)}" height="{fnum(h)}" '
                     f'rx="12" fill="{fill}" stroke="{stroke}" stroke-width="1.6" '
                     f'stroke-dasharray="6 4"/>')
    elif shape == "note":
        fold = min(w, h) * 0.2
        parts.append(f'<polygon points="{fnum(x)},{fnum(y)} {fnum(x+w-fold)},{fnum(y)} '
                     f'{fnum(x+w)},{fnum(y+fold)} {fnum(x+w)},{fnum(y+h)} {fnum(x)},{fnum(y+h)}" '
                     f'fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>')
    elif shape == "membrane":
        # receptor straddling the membrane: rounded body with two extra lobes
        body_h = h * 0.46
        by = y + (h - body_h) / 2.0
        parts.append(f'<rect x="{fnum(x)}" y="{fnum(by)}" width="{fnum(w)}" height="{fnum(body_h)}" '
                     f'rx="16" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        for fx in (0.24, 0.76):
            cx = x + w * fx
            parts.append(f'<circle cx="{fnum(cx)}" cy="{fnum(by-6)}" r="9" '
                         f'fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
            parts.append(f'<circle cx="{fnum(cx)}" cy="{fnum(by+body_h+6)}" r="9" '
                         f'fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
    else:  # round
        rx = 12
        parts.append(f'<rect x="{fnum(x)}" y="{fnum(y)}" width="{fnum(w)}" height="{fnum(h)}" '
                     f'rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    total_h = line_h * len(lines)
    ty = y + h / 2.0 - total_h / 2.0 + line_h / 2.0
    for i, line in enumerate(lines):
        parts.append(f'<text x="{fnum(x+w/2)}" y="{fnum(ty+i*line_h)}" '
                     f'font-family="{{FONT}}" font-size="{fnum(nfs)}" '
                     f'text-anchor="middle" dominant-baseline="middle" fill="#111111">'
                     f'{esc(line)}</text>')
    if n.get("confidence") == "low" or n.get("inferred"):
        parts.append(f'<text x="{fnum(x+w-6)}" y="{fnum(y+12)}" font-size="11" '
                     f'text-anchor="end" fill="#757575">?</text>')
    parts.append('</g>')


def arrow_head(tip, angle, color, size=11.0):
    # triangle at tip pointing along angle
    a1 = angle + math.pi
    p1 = (tip[0] + size * math.cos(a1 + 0.42), tip[1] + size * math.sin(a1 + 0.42))
    p2 = (tip[0] + size * math.cos(a1 - 0.42), tip[1] + size * math.sin(a1 - 0.42))
    return (f'<polygon points="{fnum(tip[0])},{fnum(tip[1])} {fnum(p1[0])},{fnum(p1[1])} '
            f'{fnum(p2[0])},{fnum(p2[1])}" fill="{color}"/>')


def tbar(tip, angle, color, half=8.0):
    nx, ny = math.cos(angle), math.sin(angle)
    px, py = -ny, nx
    a = (tip[0] + px * half, tip[1] + py * half)
    b = (tip[0] - px * half, tip[1] - py * half)
    return (f'<line x1="{fnum(a[0])}" y1="{fnum(a[1])}" x2="{fnum(b[0])}" '
            f'y2="{fnum(b[1])}" stroke="{color}" stroke-width="3.4" stroke-linecap="round"/>')


def badge(pts, text, color):
    (cx, cy), _ = point_along(pts, 0.72)
    r = 9.0
    return (f'<circle cx="{fnum(cx)}" cy="{fnum(cy)}" r="{r}" fill="#FFFFFF" '
            f'stroke="{color}" stroke-width="1.6"/>'
            f'<text x="{fnum(cx)}" y="{fnum(cy+3.4)}" font-family="{{FONT}}" '
            f'font-size="10" text-anchor="middle" fill="{color}">{esc(text)}</text>')


def draw_edge(e, a, b, lay, parts, idx):
    pts = route_edge(a, b, lay, idx)
    kind = str(e.get("kind") or "regulation").lower()
    glyph = KIND_GLYPH.get(kind, "arrow")
    color = (e.get("style") or {}).get("color") or KIND_COLOR.get(kind, "#424242")
    stroke_w = float((e.get("style") or {}).get("line_width", 2.2))
    dash = ""
    if glyph == "dashed-arrow" or (e.get("style") or {}).get("dashed"):
        dash = ' stroke-dasharray="7 5"'
    src = e.get("source") or {}
    attrs = (f'data-element-id="{esc(e.get("id",""))}" data-relation="{esc(kind)}" '
             f'data-from="{esc(e.get("from",""))}" data-to="{esc(e.get("to",""))}" '
             f'data-source-span="{esc(src.get("span") or "")}" '
             f'data-source-doc="{esc(src.get("doc") or "")}" '
             f'data-source-block="{esc(src.get("block") or "")}"')
    parts.append(f'<g id="edge-{esc(e.get("id",""))}" class="edge {esc(kind)}" {attrs}>')
    if src.get("quote"):
        parts.append(f'<title>{esc(src.get("quote"))}</title>')
    parts.append(f'<path d="{path_d(pts)}" fill="none" stroke="{color}" '
                 f'stroke-width="{fnum(stroke_w)}"{dash} stroke-linejoin="round"/>')
    # endpoint decoration: trim the line slightly so the glyph sits at the boundary
    tip, angle = pts[-1], 0.0
    a2 = pts[-2]
    angle = math.atan2(tip[1] - a2[1], tip[0] - a2[0])
    if glyph in ("arrow", "dashed-arrow", "arrowP", "arrowUb", "arrowAc", "arrowMe"):
        parts.append(arrow_head(tip, angle, color))
    elif glyph == "tbar":
        parts.append(tbar(tip, angle, color))
    if glyph == "arrowP":
        parts.append(badge(pts, "P", color))
    elif glyph == "arrowUb":
        parts.append(badge(pts, "Ub", color))
    elif glyph == "arrowAc":
        parts.append(badge(pts, "Ac", color))
    elif glyph == "arrowMe":
        parts.append(badge(pts, "Me", color))
    # semantic label
    label = e.get("label") or ""
    if label and norm_kind_word(label, kind):
        (mx, my), _ = polyline_midpoint(pts)
        lfs = lay["fs"] * 0.66
        parts.append(f'<text x="{fnum(mx)}" y="{fnum(my-8)}" font-family="{{FONT}}" '
                     f'font-size="{fnum(lfs)}" text-anchor="middle" fill="{color}" '
                     f'stroke="#FFFFFF" stroke-width="3" paint-order="stroke">'
                     f'{esc(label)}</text>')
    parts.append('</g>')
    return pts


def norm_kind_word(label, kind):
    low = str(label).lower().strip()
    generic = {kind, kind + "s", kind.replace("ion", "es"), "activation", "inhibition",
               "binding", "regulation", "interaction", "promotes", "promotion"}
    return low not in generic


# ---------------------------------------------------------------- chart
def nice_ticks(vmin, vmax, n=6):
    if vmin is None or vmax is None:
        return [0, 1]
    if vmax == vmin:
        vmax = vmin + 1.0
    span = vmax - vmin
    step = 10 ** math.floor(math.log10(span / n)) if span > 0 else 1
    for mult in (1, 2, 2.5, 5, 10):
        s = step * mult
        if span / s <= n * 1.6:
            step = s
            break
    lo = math.floor(vmin / step) * step
    hi = math.ceil(vmax / step) * step
    ticks = []
    v = lo
    while v <= hi + step * 1e-6:
        ticks.append(round(v, 10))
        v += step
    return ticks


def fmt_num(v):
    if v is None:
        return ""
    if abs(v) >= 10000 or (abs(v) < 0.01 and v != 0):
        return f"{v:.2e}"
    return f"{v:g}"


def draw_chart(chart, parts, region, fs=18, upi=100.0):
    """Native SVG chart renderer. region = (x, y, w, h)."""
    x0, y0, w, h = region
    cats = [str(c) for c in (chart.get("categories") or [])]
    series = chart.get("series") or []
    ctype = str(chart.get("type") or "bar_grouped").lower()
    if not series:
        parts.append(f'<text x="{fnum(x0+w/2)}" y="{fnum(y0+h/2)}" font-size="18" '
                     f'text-anchor="middle" fill="#B71C1C">No chart data</text>')
        return
    pad_l, pad_r, pad_t, pad_b = 110.0, 40.0, 70.0, 110.0
    px, py = x0 + pad_l, y0 + pad_t
    pw, ph = w - pad_l - pad_r, h - pad_t - pad_b
    all_vals = []
    for s in series:
        all_vals.extend([v for v in (s.get("values") or []) if isinstance(v, (int, float))])
        errs = s.get("errors") or []
        for v, e in zip(s.get("values") or [], errs):
            if isinstance(v, (int, float)) and isinstance(e, (int, float)):
                all_vals.extend([v - e, v + e])
    vmax = max(all_vals) if all_vals else 1.0
    vmin = min(0.0, min(all_vals)) if all_vals else 0.0
    if ctype in ("bar", "bar_grouped", "bar_stacked"):
        vmin = min(0.0, min(all_vals or [0]))
    ticks = nice_ticks(vmin, vmax)
    tmin, tmax = ticks[0], ticks[-1]
    span = (tmax - tmin) or 1.0

    def sy(v):
        return py + ph - (v - tmin) / span * ph

    def sx_cat(i):
        return px + (i + 0.5) / max(1, len(cats)) * pw

    # grid + y axis
    parts.append(f'<g id="chart-axes" class="chart-axes">')
    for t in ticks:
        y = sy(t)
        parts.append(f'<line x1="{fnum(px)}" y1="{fnum(y)}" x2="{fnum(px+pw)}" '
                     f'y2="{fnum(y)}" stroke="#E0E0E0" stroke-width="1"/>')
        parts.append(f'<text x="{fnum(px-10)}" y="{fnum(y+4)}" font-family="{{FONT}}" '
                     f'font-size="{fnum(fs*0.72)}" text-anchor="end" fill="#424242">'
                     f'{fmt_num(t)}</text>')
    parts.append(f'<line x1="{fnum(px)}" y1="{fnum(py)}" x2="{fnum(px)}" '
                 f'y2="{fnum(py+ph)}" stroke="#424242" stroke-width="1.4"/>')
    parts.append(f'<line x1="{fnum(px)}" y1="{fnum(py+ph)}" x2="{fnum(px+pw)}" '
                 f'y2="{fnum(py+ph)}" stroke="#424242" stroke-width="1.4"/>')
    for i, c in enumerate(cats):
        x = sx_cat(i)
        parts.append(f'<text x="{fnum(x)}" y="{fnum(py+ph+24)}" font-family="{{FONT}}" '
                     f'font-size="{fnum(fs*0.74)}" text-anchor="middle" fill="#212121">'
                     f'{esc(c)}</text>')
    ylab = str(chart.get("y_label") or "")
    unit = str(chart.get("y_unit") or "")
    if unit and unit.lower() not in ylab.lower():
        ylab = f"{ylab} ({unit})" if ylab else unit
    if ylab:
        parts.append(f'<text x="{fnum(x0+22)}" y="{fnum(py+ph/2)}" font-family="{{FONT}}" '
                     f'font-size="{fnum(fs*0.82)}" text-anchor="middle" fill="#212121" '
                     f'transform="rotate(-90 {fnum(x0+22)} {fnum(py+ph/2)})">{esc(ylab)}</text>')
    xlab = str(chart.get("x_label") or "")
    if xlab:
        parts.append(f'<text x="{fnum(px+pw/2)}" y="{fnum(py+ph+66)}" font-family="{{FONT}}" '
                     f'font-size="{fnum(fs*0.82)}" text-anchor="middle" fill="#212121">'
                     f'{esc(xlab)}</text>')
    parts.append('</g>')
    # marks
    parts.append(f'<g id="chart-marks" class="chart-marks">')
    ncats = max(1, len(cats))
    if ctype in ("bar", "bar_grouped", "bar_stacked"):
        group_w = pw / ncats * 0.78
        bar_w = group_w / max(1, len(series)) if ctype != "bar_stacked" else group_w
        for si, s in enumerate(series):
            color = s.get("color") or CHART_COLORS[si % len(CHART_COLORS)]
            vals = s.get("values") or []
            for i, v in enumerate(vals):
                if not isinstance(v, (int, float)):
                    continue
                cx = sx_cat(i)
                if ctype == "bar_stacked":
                    base = 0.0
                    for sj in range(si):
                        bv = (series[sj].get("values") or [])[i]
                        if isinstance(bv, (int, float)):
                            base += bv
                    y = sy(base + v); yb = sy(base)
                    bx = cx - group_w / 2; bw = group_w; by = y; bh = abs(yb - y)
                else:
                    bx = cx - group_w / 2 + si * bar_w
                    y = sy(max(0, v)); yb = sy(min(0, v))
                    bw = bar_w * 0.92
                    by = y; bh = abs(yb - y)
                parts.append(f'<rect x="{fnum(bx)}" y="{fnum(by)}" width="{fnum(bw)}" '
                             f'height="{fnum(bh)}" fill="{color}" '
                             f'data-element-id="bar-{si+1}-{i+1}" data-series="{esc(s.get("name",""))}" '
                             f'data-category="{esc(cats[i] if i < len(cats) else "")}" '
                             f'data-value="{v}" data-source-table="{esc(chart.get("table",""))}" '
                             f'data-source-row="{i+2}" data-source-col="{esc(s.get("name",""))}">'
                             f'<title>{esc(s.get("name",""))} {esc(cats[i] if i < len(cats) else "")}: {v}</title></rect>')
                errs = s.get("errors") or []
                if i < len(errs) and isinstance(errs[i], (int, float)) and errs[i] >= 0:
                    ex = bx + bw / 2
                    top = sy(v + errs[i]); bot = sy(v - errs[i])
                    parts.append(f'<line x1="{fnum(ex)}" y1="{fnum(top)}" x2="{fnum(ex)}" '
                                 f'y2="{fnum(bot)}" stroke="#212121" stroke-width="1.3"/>')
                    for yy in (top, bot):
                        parts.append(f'<line x1="{fnum(ex-6)}" y1="{fnum(yy)}" '
                                     f'x2="{fnum(ex+6)}" y2="{fnum(yy)}" stroke="#212121" stroke-width="1.3"/>')
                if chart.get("show_n") and chart.get("n") and i < len(chart["n"]):
                    parts.append(f'<text x="{fnum(bx+bw/2)}" y="{fnum(by-6)}" '
                                 f'font-family="{{FONT}}" font-size="11" text-anchor="middle" '
                                 f'fill="#424242">n={esc(chart["n"][i])}</text>')
    else:
        for si, s in enumerate(series):
            color = s.get("color") or CHART_COLORS[si % len(CHART_COLORS)]
            vals = s.get("values") or []
            pts = []
            for i, v in enumerate(vals):
                if not isinstance(v, (int, float)):
                    continue
                x = sx_cat(i); y = sy(v)
                pts.append((x, y))
                if ctype == "scatter":
                    parts.append(f'<circle cx="{fnum(x)}" cy="{fnum(y)}" r="5" fill="{color}" '
                                 f'data-element-id="pt-{si+1}-{i+1}" data-series="{esc(s.get("name",""))}" '
                                 f'data-category="{esc(cats[i] if i < len(cats) else "")}" '
                                 f'data-value="{v}" data-source-row="{i+2}"><title>{esc(s.get("name",""))} '
                                 f'{v}</title></circle>')
                errs = s.get("errors") or []
                if i < len(errs) and isinstance(errs[i], (int, float)) and errs[i] >= 0:
                    top = sy(v + errs[i]); bot = sy(v - errs[i])
                    parts.append(f'<line x1="{fnum(x)}" y1="{fnum(top)}" x2="{fnum(x)}" '
                                 f'y2="{fnum(bot)}" stroke="{color}" stroke-width="1.3"/>')
                    for yy in (top, bot):
                        parts.append(f'<line x1="{fnum(x-5)}" y1="{fnum(yy)}" '
                                     f'x2="{fnum(x+5)}" y2="{fnum(yy)}" stroke="{color}" stroke-width="1.3"/>')
            if ctype != "scatter" and len(pts) > 1:
                d = " ".join(("M" if k == 0 else "L") + f" {fnum(p[0])} {fnum(p[1])}"
                             for k, p in enumerate(pts))
                parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2.2" '
                             f'data-element-id="line-{si+1}" data-series="{esc(s.get("name",""))}"/>')
            if ctype != "scatter":
                for i, (x, y) in enumerate(pts):
                    parts.append(f'<circle cx="{fnum(x)}" cy="{fnum(y)}" r="4.2" fill="{color}" '
                                 f'data-element-id="pt-{si+1}-{i+1}" data-series="{esc(s.get("name",""))}" '
                                 f'data-category="{esc(cats[i] if i < len(cats) else "")}" '
                                 f'data-value="{series[si].get("values")[i]}" data-source-row="{i+2}"/>')
    # significance brackets
    for sig in chart.get("significance") or []:
        try:
            g1 = cats.index(str(sig.get("group1"))) if str(sig.get("group1")) in cats else int(sig.get("group1")) - 1
            g2 = cats.index(str(sig.get("group2"))) if str(sig.get("group2")) in cats else int(sig.get("group2")) - 1
        except Exception:
            continue
        vals = [v for s in series for v in (s.get("values") or []) if isinstance(v, (int, float))]
        top_v = max(vals or [1.0])
        y = sy(top_v) - 18
        x1, x2 = sx_cat(g1), sx_cat(g2)
        parts.append(f'<path d="M {fnum(x1)} {fnum(y+8)} L {fnum(x1)} {fnum(y)} '
                     f'L {fnum(x2)} {fnum(y)} L {fnum(x2)} {fnum(y+8)}" fill="none" '
                     f'stroke="#212121" stroke-width="1.3"/>')
        parts.append(f'<text x="{fnum((x1+x2)/2)}" y="{fnum(y-5)}" font-family="{{FONT}}" '
                     f'font-size="16" text-anchor="middle" fill="#212121">'
                     f'{esc(sig.get("label",""))}</text>')
    parts.append('</g>')
    # chart legend
    if chart.get("show_legend", True) and series:
        lx = px + pw - 10
        ly = y0 + 20
        entries = []
        for si, s in enumerate(series):
            color = s.get("color") or CHART_COLORS[si % len(CHART_COLORS)]
            entries.append((s.get("name", f"series {si+1}"), color))
        wbox = max(160.0, max(text_width_units(n, fs * 0.78, upi) for n, _ in entries) + 60)
        parts.append(f'<g id="chart-legend"><rect x="{fnum(lx-wbox)}" y="{fnum(ly-14)}" '
                     f'width="{fnum(wbox)}" height="{fnum(26*len(entries)+12)}" rx="6" '
                     f'fill="#FFFFFF" stroke="#BDBDBD" stroke-width="1"/>')
        for k, (name, color) in enumerate(entries):
            yy = ly + 12 + 26 * k
            parts.append(f'<rect x="{fnum(lx-wbox+12)}" y="{fnum(yy-9)}" width="24" height="16" '
                         f'fill="{color}"/>')
            parts.append(f'<text x="{fnum(lx-wbox+44)}" y="{fnum(yy+4)}" font-family="{{FONT}}" '
                         f'font-size="{fnum(fs*0.76)}" fill="#212121">{esc(name)}</text>')
        parts.append('</g>')


# ---------------------------------------------------------------- legend
def build_legend(spec, lay):
    """Legend entries derived from used roles and edge kinds."""
    used_roles = []
    for n in spec.get("nodes", []):
        r = (n.get("role") or "protein").lower()
        if choose_shape(n) == "membrane":
            r = "receptor"
        if r not in used_roles:
            used_roles.append(r)
    used_kinds = []
    for e in spec.get("edges", []):
        k = str(e.get("kind") or "regulation").lower()
        if k not in used_kinds:
            used_kinds.append(k)
    comps = [c for c in (spec.get("compartments") or [])
             if c.get("members") and any(m in {n["id"] for n in spec.get("nodes", [])}
                                         for m in c["members"])]
    return {"roles": used_roles, "kinds": used_kinds,
            "compartments": [c.get("compartment") for c in comps]}


def legend_size(legend, fs, upi, W):
    n_rows = len(legend["roles"]) + len(legend["kinds"])
    if len(legend["compartments"]) > 1:
        n_rows += len(legend["compartments"])
    rows_per_col = min(10, max(1, n_rows))
    n_cols = max(1, math.ceil(n_rows / rows_per_col))
    row_h = fs * 1.55
    w = 250.0
    return w * n_cols + 30, row_h * rows_per_col + 46, row_h, n_cols, rows_per_col


def draw_legend(legend, parts, x, y, fs, upi, W):
    roles, kinds, comps = legend["roles"], legend["kinds"], legend["compartments"]
    lw, lh, row_h, n_cols, rows_per_col = legend_size(legend, fs, upi, W)
    x = min(max(20.0, x), W - lw - 20.0)
    parts.append(f'<g id="layer-legend" class="legend">')
    parts.append(f'<rect x="{fnum(x)}" y="{fnum(y)}" width="{fnum(lw)}" height="{fnum(lh)}" '
                 f'rx="8" fill="#FFFFFF" stroke="#9E9E9E" stroke-width="1.2"/>')
    parts.append(f'<text x="{fnum(x+16)}" y="{fnum(y+20)}" font-family="{{FONT}}" '
                 f'font-size="{fnum(fs)}" font-weight="bold" fill="#212121">Legend</text>')
    entries = [("role", r) for r in roles] + [("kind", k) for k in kinds]
    if len(comps) > 1:
        entries += [("comp", c) for c in comps]
    col = 0
    row = 0
    for typ, key in entries:
        if row >= rows_per_col:
            row = 0
            col += 1
        ex = x + 16 + col * (lw - 12) / max(1, n_cols)
        ey = y + 30 + row * row_h + row_h / 2
        if typ == "role":
            st = ROLE_STYLE.get(key, ROLE_STYLE["protein"])
            shape = st["shape"]
            if shape == "ellipse":
                parts.append(f'<ellipse cx="{fnum(ex+14)}" cy="{fnum(ey)}" rx="13" ry="8" '
                             f'fill="{st["fill"]}" stroke="{st["stroke"]}" stroke-width="1.8"/>')
            elif shape == "diamond":
                parts.append(f'<polygon points="{fnum(ex+14)},{fnum(ey-8)} {fnum(ex+27)},{fnum(ey)} '
                             f'{fnum(ex+14)},{fnum(ey+8)} {fnum(ex+1)},{fnum(ey)}" '
                             f'fill="{st["fill"]}" stroke="{st["stroke"]}" stroke-width="1.6"/>')
            elif shape == "hex":
                parts.append(f'<polygon points="{fnum(ex+5)},{fnum(ey-7)} {fnum(ex+23)},{fnum(ey-7)} '
                             f'{fnum(ex+28)},{fnum(ey)} {fnum(ex+23)},{fnum(ey+7)} '
                             f'{fnum(ex+5)},{fnum(ey+7)} {fnum(ex)},{fnum(ey)}" '
                             f'fill="{st["fill"]}" stroke="{st["stroke"]}" stroke-width="1.6"/>')
            elif shape == "membrane":
                parts.append(f'<rect x="{fnum(ex)}" y="{fnum(ey-5)}" width="28" height="10" rx="4" '
                             f'fill="{st["fill"]}" stroke="{st["stroke"]}" stroke-width="1.5"/>')
                parts.append(f'<circle cx="{fnum(ex+7)}" cy="{fnum(ey-7)}" r="3" fill="{st["fill"]}" stroke="{st["stroke"]}"/>')
                parts.append(f'<circle cx="{fnum(ex+21)}" cy="{fnum(ey-7)}" r="3" fill="{st["fill"]}" stroke="{st["stroke"]}"/>')
            else:
                parts.append(f'<rect x="{fnum(ex)}" y="{fnum(ey-7)}" width="28" height="14" rx="4" '
                             f'fill="{st["fill"]}" stroke="{st["stroke"]}" stroke-width="1.6"/>')
            label = ROLE_LABEL.get(key, key.replace("_", " ").title())
        elif typ == "kind":
            color = KIND_COLOR.get(key, "#424242")
            glyph = KIND_GLYPH.get(key, "arrow")
            parts.append(f'<line x1="{fnum(ex)}" y1="{fnum(ey)}" x2="{fnum(ex+30)}" '
                         f'y2="{fnum(ey)}" stroke="{color}" stroke-width="2.2"'
                         f'{" stroke-dasharray=\"6 4\"" if glyph == "dashed-arrow" else ""}/>')
            if glyph in ("arrow", "dashed-arrow"):
                parts.append(arrow_head((ex + 31, ey), 0, color, 9))
            elif glyph == "tbar":
                parts.append(tbar((ex + 31, ey), 0, color, 7))
            elif glyph == "arrowP":
                parts.append(arrow_head((ex + 31, ey), 0, color, 9))
                parts.append(f'<circle cx="{fnum(ex+20)}" cy="{fnum(ey)}" r="6" fill="#FFF" stroke="{color}"/>'
                             f'<text x="{fnum(ex+20)}" y="{fnum(ey+3)}" font-size="8" text-anchor="middle" fill="{color}">P</text>')
            elif glyph == "arrowUb":
                parts.append(arrow_head((ex + 31, ey), 0, color, 9))
                parts.append(f'<circle cx="{fnum(ex+20)}" cy="{fnum(ey)}" r="7" fill="#FFF" stroke="{color}"/>'
                             f'<text x="{fnum(ex+20)}" y="{fnum(ey+3)}" font-size="7" text-anchor="middle" fill="{color}">Ub</text>')
            label = KIND_LABEL.get(key, key.replace("_", " ").title())
        else:
            fill, stroke = COMPARTMENT_STYLE.get(key, COMPARTMENT_STYLE["other"])
            parts.append(f'<rect x="{fnum(ex)}" y="{fnum(ey-7)}" width="28" height="14" '
                         f'fill="{fill}" stroke="{stroke}" stroke-width="1.2" stroke-dasharray="4 2"/>')
            label = COMPARTMENT_LABEL.get(key, str(key).title())
        parts.append(f'<text x="{fnum(ex+40)}" y="{fnum(ey+4)}" font-family="{{FONT}}" '
                     f'font-size="{fnum(fs*0.86)}" fill="#212121">{esc(label)}</text>')
        row += 1
    parts.append('</g>')


# ---------------------------------------------------------------- compartments
def draw_compartments(spec, lay, parts):
    x_left = lay["margin"]
    x_right = lay["W"] - lay["margin"]
    used = {n.get("compartment") for n in spec.get("nodes", [])}
    for c, ns in lay["bands"]:
        geo = lay["band_geo"].get(c)
        if not geo:
            continue
        fill, stroke = COMPARTMENT_STYLE.get(c, COMPARTMENT_STYLE["other"])
        y, h = geo["y"], geo["h"]
        if c == "plasma membrane":
            parts.append(f'<g id="compartment-{slug(c)}" class="compartment" '
                         f'data-compartment="{esc(c)}">')
            parts.append(f'<rect x="{fnum(x_left)}" y="{fnum(y)}" width="{fnum(x_right-x_left)}" '
                         f'height="{fnum(h)}" fill="{fill}" opacity="0.85"/>')
            parts.append(f'<line x1="{fnum(x_left)}" y1="{fnum(y)}" x2="{fnum(x_right)}" '
                         f'y2="{fnum(y)}" stroke="{stroke}" stroke-width="2"/>')
            parts.append(f'<line x1="{fnum(x_left)}" y1="{fnum(y+h)}" x2="{fnum(x_right)}" '
                         f'y2="{fnum(y+h)}" stroke="{stroke}" stroke-width="2"/>')
            parts.append(f'<text x="{fnum(x_left+10)}" y="{fnum(y+h-8)}" font-family="{{FONT}}" '
                         f'font-size="13" fill="{stroke}">Plasma membrane</text>')
            parts.append('</g>')
        else:
            parts.append(f'<g id="compartment-{slug(c)}" class="compartment" '
                         f'data-compartment="{esc(c)}">')
            parts.append(f'<rect x="{fnum(x_left)}" y="{fnum(y)}" width="{fnum(x_right-x_left)}" '
                         f'height="{fnum(h)}" rx="10" fill="{fill}" stroke="{stroke}" '
                         f'stroke-width="1.2" stroke-dasharray="6 4"/>')
            parts.append(f'<text x="{fnum(x_left+12)}" y="{fnum(y+17)}" font-family="{{FONT}}" '
                         f'font-size="13" fill="{stroke}" font-weight="bold">'
                         f'{esc(COMPARTMENT_LABEL.get(c, c.title()))}</text>')
            parts.append('</g>')


def draw_groups(spec, lay, parts):
    nodes = {n["id"]: n for n in spec.get("nodes", [])}
    for g in spec.get("groups", []) or []:
        if g.get("kind") == "compartment":
            continue
        members = [nodes[m] for m in g.get("members", []) if m in nodes]
        if len(members) < 2:
            continue
        x = min(n["x"] for n in members) - 16
        y = min(n["y"] for n in members) - 16
        x2 = max(n["x"] + n["_w"] for n in members) + 16
        y2 = max(n["y"] + n["_h"] for n in members) + 14
        parts.append(f'<g id="group-{slug(g.get("id","group"))}" class="complex-group">')
        parts.append(f'<rect x="{fnum(x)}" y="{fnum(y)}" width="{fnum(x2-x)}" height="{fnum(y2-y)}" '
                     f'rx="10" fill="none" stroke="#5E35B1" stroke-width="1.4" stroke-dasharray="5 3"/>')
        parts.append(f'<text x="{fnum(x+8)}" y="{fnum(y-4)}" font-family="{{FONT}}" font-size="13" '
                     f'fill="#5E35B1">{esc(g.get("label",""))}</text>')
        parts.append('</g>')


# ---------------------------------------------------------------- main render
def render(spec, out_dir):
    ensure_dir(out_dir)
    W_spec = float((spec.get("canvas") or {}).get("width", 0) or 0)
    H_spec = float((spec.get("canvas") or {}).get("height", 0) or 0)
    fs = float((spec.get("style") or {}).get("base_font_size", 18))
    upi = float((spec.get("canvas") or {}).get("units_per_inch", 100))
    kind = spec.get("kind", "schematic")
    parts = ['<?xml version="1.0" encoding="UTF-8"?>']
    title = str(spec.get("title") or "")
    nodes = spec.get("nodes") or []
    edges = spec.get("edges") or []
    chart = spec.get("chart") if isinstance(spec.get("chart"), dict) else None

    if kind == "chart" or (chart and not nodes):
        W = W_spec or 1400.0
        H = H_spec or 900.0
        parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{fnum(W)}" '
                     f'height="{fnum(H)}" viewBox="0 0 {fnum(W)} {fnum(H)}" version="1.1" '
                     f'font-family="{esc((spec.get("style") or {}).get("font_family","DejaVu Sans"))}">')
        parts.append(f'<rect width="{fnum(W)}" height="{fnum(H)}" fill="#FFFFFF"/>')
        if title:
            parts.append(f'<text x="{fnum(W/2)}" y="42" font-size="26" font-weight="bold" '
                         f'text-anchor="middle" fill="#111111">{esc(title)}</text>')
        draw_chart(chart or {}, parts, (30, 64, W - 60, H - 100), fs, upi)
        parts.append('</svg>')
        svg = "\n".join(parts).replace("{FONT}", esc((spec.get("style") or {}).get("font_family", "DejaVu Sans")))
        Path(out_dir, "figure.svg").write_text(svg, encoding="utf-8")
        return {"files": {"svg": str(Path(out_dir, "figure.svg"))},
                "width": W, "height": H, "warnings": []}

    lay = layout_schematic(spec, None)
    place_nodes(spec, lay)
    legend = build_legend(spec, lay)
    lw, lh, row_h, n_cols, rows_per_col = legend_size(legend, fs, upi, lay["W"])
    # reserve legend strip at the bottom
    legend_y = lay["H_content"] + 8
    H = max(H_spec, legend_y + lh + 24)
    W = lay["W"]
    font = (spec.get("style") or {}).get("font_family", "DejaVu Sans")
    parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{fnum(W)}" '
                 f'height="{fnum(H)}" viewBox="0 0 {fnum(W)} {fnum(H)}" version="1.1" '
                 f'font-family="{esc(font)}">')
    parts.append(f'<rect width="{fnum(W)}" height="{fnum(H)}" fill="#FFFFFF"/>')
    if title:
        parts.append(f'<text id="figure-title" x="{fnum(W/2)}" y="32" font-size="24" '
                     f'font-weight="bold" text-anchor="middle" fill="#111111">{esc(title)}</text>')
    parts.append('<g id="layer-compartments">')
    draw_compartments(spec, lay, parts)
    parts.append('</g>')
    parts.append('<g id="layer-groups">')
    draw_groups(spec, lay, parts)
    parts.append('</g>')
    parts.append('<g id="layer-edges">')
    node_map = {n["id"]: n for n in nodes}
    for i, e in enumerate(edges):
        a, b = node_map.get(e.get("from")), node_map.get(e.get("to"))
        if not a or not b:
            continue
        draw_edge(e, a, b, lay, parts, i)
    parts.append('</g>')
    parts.append('<g id="layer-nodes">')
    for n in nodes:
        draw_node(n, parts, fs, upi)
    parts.append('</g>')
    draw_legend(legend, parts, lay["margin"], legend_y, fs, upi, W)
    # chart panel for composite
    if chart:
        chart_top = lay["H_content"] + lh + 30
        chart_h = 480.0
        H = max(H, chart_top + chart_h + 30)
        # rewrite svg opening with the final height
        parts[1] = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{fnum(W)}" '
                    f'height="{fnum(H)}" viewBox="0 0 {fnum(W)} {fnum(H)}" version="1.1" '
                    f'font-family="{esc(font)}">')
        parts.insert(-1, f'<g id="layer-chart">')
        parts.insert(-1, f'<text x="{fnum(W/2)}" y="{fnum(chart_top-6)}" font-size="18" '
                         f'font-weight="bold" text-anchor="middle" fill="#111111">b  '
                         f'{esc(chart.get("y_label","Data"))}</text>')
        draw_chart(chart, parts, (40, chart_top + 8, W - 80, chart_h - 10), fs, upi)
        parts.insert(-1, '</g>')
    parts.append('</svg>')
    svg = "\n".join(parts).replace("{FONT}", esc(font))
    p = Path(out_dir, "figure.svg")
    p.write_text(svg, encoding="utf-8")
    # resolved spec (editable geometry source)
    write_json(Path(out_dir, "figure_spec.resolved.json"), spec)
    return {"files": {"svg": str(p)}, "width": W, "height": H,
            "warnings": [], "legend": legend}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    spec = read_json(args.spec)
    info = render(spec, args.out)
    report = {
        "created_at": now_utc_iso(), "spec": os.path.abspath(args.spec),
        "renderer": "native-svg", "width": info["width"], "height": info["height"],
        "files": {k: {"path": os.path.basename(v), "bytes": os.path.getsize(v),
                      "sha256": sha256_file(v)} for k, v in info["files"].items()},
        "warnings": info.get("warnings", []),
    }
    write_json(Path(args.out, "render_report.json"), report)
    print(json.dumps({"ok": True, "renderer": "native-svg",
                      "files": list(info["files"]), "warnings": report["warnings"]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
