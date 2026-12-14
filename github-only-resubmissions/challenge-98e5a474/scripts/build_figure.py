#!/usr/bin/env python3
"""Render a figure spec to editable SVG, 300-DPI PNG and vector PDF.

Primary backend: matplotlib (SVG text kept as text, PDF fonts embedded).
Fallback: native SVG writer + cairosvg / rsvg-convert / inkscape / browser.

Usage:
  build_figure.py --spec figure_spec.json --out OUTDIR
                  [--formats svg,png,pdf] [--dpi 300] [--strict]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, hex_to_rgb, read_json, write_json, sha256_file,
                    wrap_text, text_width_units, slug, now_utc_iso)

def ensure_png_dpi(path, dpi):
    """Insert or replace the PNG pHYs chunk so the DPI survives converters
    (cairosvg and some browsers omit it)."""
    try:
        data = bytearray(Path(path).read_bytes())
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return False
        pos = 8
        chunks = []
        while pos + 8 <= len(data):
            length = struct.unpack(">I", data[pos:pos + 4])[0]
            ctype = bytes(data[pos + 4:pos + 8])
            payload = bytes(data[pos + 8:pos + 8 + length])
            chunks.append((ctype, payload))
            pos += 12 + length
            if ctype == b"IEND":
                break
        ppu = int(round(dpi / 0.0254))
        phys_payload = struct.pack(">IIB", ppu, ppu, 1)
        out = bytearray(b"\x89PNG\r\n\x1a\n")
        inserted = False
        for ctype, payload in chunks:
            if ctype == b"pHYs":
                payload = phys_payload
            out += struct.pack(">I", len(payload)) + ctype + payload
            out += struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)
            if ctype == b"IHDR" and not inserted:
                out += struct.pack(">I", len(phys_payload)) + b"pHYs" + phys_payload
                out += struct.pack(">I", zlib.crc32(b"pHYs" + phys_payload) & 0xFFFFFFFF)
                inserted = True
        Path(path).write_bytes(bytes(out))
        return True
    except Exception:
        return False


KIND_GLYPH = {
    "activation": "arrow", "inhibition": "tbar", "flow": "arrow",
    "containment": "line", "association": "line", "phosphorylation": "arrow",
    "transcription": "arrow", "translation": "arrow", "transport": "arrow",
    "binding": "line", "expression": "arrow", "catalysis": "arrow",
    "custom": "arrow",
}
DEFAULT_PALETTE = {
    "activation": "#2E7D32", "inhibition": "#C62828", "flow": "#1565C0",
    "containment": "#616161", "association": "#616161",
    "phosphorylation": "#6A1B9A", "transcription": "#00695C",
    "translation": "#00695C", "transport": "#0277BD", "catalysis": "#EF6C00",
    "binding": "#1565C0", "expression": "#00695C", "custom": "#424242",
}


# ---------------------------------------------------------------- geometry ----
def node_bbox(n):
    w = float(n.get("w") or 0)
    h = float(n.get("h") or 0)
    return [float(n.get("x", 0)), float(n.get("y", 0)), w, h]


def ensure_node_sizes(spec):
    st = spec.get("style") or {}
    fs = float(st.get("base_font_size", 20))
    upi = float((spec.get("canvas") or {}).get("units_per_inch", 100))
    for n in spec.get("nodes", []):
        label = str(n.get("label", ""))
        if not n.get("w"):
            n["w"] = max(120.0, text_width_units(label, fs, upi) + 48.0)
        if not n.get("h"):
            lines = wrap_text(label, fs, float(n["w"]) - 24, upi)
            n["h"] = max(58.0, len(lines) * fs * 1.35 * (upi / 72.0) + 26.0)


def layout_nodes(spec):
    """Layered LR/TB layout for nodes without explicit x/y."""
    canvas = spec.get("canvas") or {}
    W = float(canvas.get("width", 1200))
    H = float(canvas.get("height", 800))
    lay = spec.get("layout") or {}
    direction = lay.get("direction", "LR")
    rank_gap = float(lay.get("rank_gap", 120))
    node_gap = float(lay.get("node_gap", 40))
    margin = float(lay.get("margin", 60))
    nodes = spec.get("nodes", [])
    if not nodes:
        return
    ensure_node_sizes(spec)
    ids = {n["id"]: n for n in nodes}
    edges = [e for e in spec.get("edges", []) if e.get("from") in ids and e.get("to") in ids]
    # ranks: longest path on a DAG; cycles broken by first-seen order
    indeg = {i: 0 for i in ids}
    adj = {i: [] for i in ids}
    for e in edges:
        adj[e["from"]].append(e["to"])
        indeg[e["to"]] += 1
    rank = {i: 0 for i in ids}
    queue = [i for i, d in indeg.items() if d == 0]
    seen = set()
    while queue:
        cur = queue.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        for nxt in adj[cur]:
            rank[nxt] = max(rank[nxt], rank[cur] + 1)
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    for i in ids:
        if i not in seen:
            rank[i] = rank.get(i, 0)
    # group by rank, preserving spec order
    by_rank = {}
    for n in nodes:
        if n.get("x") is not None and n.get("y") is not None:
            continue
        by_rank.setdefault(rank[n["id"]], []).append(n)
    # rank extents
    rank_sizes = {}
    for r, group in by_rank.items():
        if direction == "LR":
            rank_sizes[r] = (max(float(n["w"]) for n in group),
                             sum(float(n["h"]) for n in group) + node_gap * (len(group) - 1))
        else:
            rank_sizes[r] = (sum(float(n["w"]) for n in group) + node_gap * (len(group) - 1),
                             max(float(n["h"]) for n in group))
    cursor = margin + 70.0  # title band
    for r in sorted(by_rank):
        group = by_rank[r]
        if direction == "LR":
            x = cursor
            total_h = rank_sizes[r][1]
            y = max(margin + 70.0, (H - total_h) / 2.0)
            for n in group:
                n["x"] = x
                n["y"] = y
                y += float(n["h"]) + node_gap
            cursor = x + rank_sizes[r][0] + rank_gap
        else:
            y = cursor
            total_w = rank_sizes[r][0]
            x = max(margin, (W - total_w) / 2.0)
            for n in group:
                n["x"] = x
                n["y"] = y
                x += float(n["w"]) + node_gap
            cursor = y + rank_sizes[r][1] + rank_gap
    # clamp inside canvas
    for n in nodes:
        if n.get("x") is not None:
            n["x"] = max(margin, min(float(n["x"]), W - float(n["w"]) - margin / 2))
        if n.get("y") is not None:
            n["y"] = max(margin + 50, min(float(n["y"]), H - float(n["h"]) - margin / 2))


def anchor_point(n, toward):
    x, y, w, h = node_bbox(n)
    cx, cy = x + w / 2.0, y + h / 2.0
    tx, ty = toward
    dx, dy = tx - cx, ty - cy
    if dx == 0 and dy == 0:
        return (cx, cy)
    shape = n.get("shape", "rounded")
    if shape in ("ellipse",):
        import math as _m
        denom = _m.hypot(dx / (w / 2.0), dy / (h / 2.0)) or 1.0
        return (cx + dx / denom, cy + dy / denom)
    # rectangle boundary intersection
    sx = (w / 2.0) / abs(dx) if dx else float("inf")
    sy = (h / 2.0) / abs(dy) if dy else float("inf")
    s = min(sx, sy)
    return (cx + dx * s, cy + dy * s)


def route_points(a, b, route):
    ax, ay = a
    bx, by = b
    if route == "straight" or route == "curve":
        return [(ax, ay), (bx, by)]
    if abs(bx - ax) >= abs(by - ay):
        mx = (ax + bx) / 2.0
        return [(ax, ay), (mx, ay), (mx, by), (bx, by)]
    my = (ay + by) / 2.0
    return [(ax, ay), (ax, my), (bx, my), (bx, by)]


def polyline_midpoint(pts):
    if len(pts) == 2:
        return ((pts[0][0] + pts[1][0]) / 2.0, (pts[0][1] + pts[1][1]) / 2.0)
    # sample a quadratic for 3 points, otherwise use the middle segment
    if len(pts) == 3:
        (x0, y0), (cx, cy), (x1, y1) = pts
        return (0.25 * x0 + 0.5 * cx + 0.25 * x1,
                0.25 * y0 + 0.5 * cy + 0.25 * y1)
    lengths = []
    total = 0.0
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        lengths.append(L)
        total += L
    if total == 0:
        return pts[0]
    half = total / 2.0
    acc = 0.0
    for (a, b), L in zip(zip(pts, pts[1:]), lengths):
        if acc + L >= half:
            t = (half - acc) / L if L else 0
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        acc += L
    return pts[-1]


def bbox_of_lines(lines, x, y, fs, upi, ha="center"):
    line_h = fs * 1.25 * (upi / 72.0)
    w = max((text_width_units(l, fs, upi) for l in lines), default=0)
    h = line_h * len(lines)
    if ha == "center":
        return [x - w / 2.0, y - h / 2.0, w, h], line_h
    return [x, y - h / 2.0, w, h], line_h


def edge_label_layout(pts, label, fs, upi, node_boxes, bg):
    """Place the label as a block just above the edge, away from node boxes.
    Returns (lines, x_center, y_top, line_height)."""
    mid = polyline_midpoint(pts)
    length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
    max_w = max(70.0, min(300.0, length * 0.72))
    lines = wrap_text(str(label), fs, max_w, upi)
    line_h = fs * 1.25 * (upi / 72.0)
    block_h = line_h * len(lines)
    w = max((text_width_units(l, fs, upi) for l in lines), default=0)
    gap = 10.0
    for y_top in (mid[1] - gap - block_h, mid[1] + gap,
                  mid[1] - gap - block_h - fs * 1.3, mid[1] + gap + fs * 1.3):
        box = [mid[0] - w / 2.0, y_top, w, block_h]
        if not any(bbox_intersect(box, nb) for nb in node_boxes):
            return lines, mid[0], y_top, line_h
    return lines, mid[0], mid[1] - gap - block_h, line_h


def bbox_intersect(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay)


def edge_route(spec, e):
    nodes = {n["id"]: n for n in spec.get("nodes", [])}
    a_n, b_n = nodes.get(e.get("from")), nodes.get(e.get("to"))
    if not a_n or not b_n:
        return None
    ac = (a_n["x"] + a_n["w"] / 2.0, a_n["y"] + a_n["h"] / 2.0)
    bc = (b_n["x"] + b_n["w"] / 2.0, b_n["y"] + b_n["h"] / 2.0)
    a = anchor_point(a_n, bc)
    b = anchor_point(b_n, ac)
    pts = route_points(a, b, e.get("route", "orthogonal"))
    if e.get("route") == "curve" and len(pts) == 2:
        (ax, ay), (bx, by) = pts
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        # quadratic-ish control point offset perpendicular
        dx, dy = bx - ax, by - ay
        L = math.hypot(dx, dy) or 1.0
        offset = min(40.0, L * 0.15)
        cx, cy = mx - dy / L * offset, my + dx / L * offset
        return [pts[0], (cx, cy), pts[1]]
    return pts


# -------------------------------------------------------------- matplotlib ----
def mpl_render(spec, out_dir, formats, dpi):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.figure import Figure
    from matplotlib.patches import (FancyBboxPatch, Rectangle, Ellipse, Polygon,
                                    FancyArrowPatch, Circle)
    from matplotlib.path import Path as MPath
    from matplotlib.lines import Line2D

    st = spec.get("style") or {}
    canvas = spec.get("canvas") or {}
    W = float(canvas.get("width", 1200))
    H = float(canvas.get("height", 800))
    upi = float(canvas.get("units_per_inch", 100))
    bg = canvas.get("background", "#FFFFFF")
    fs = float(st.get("base_font_size", 20))
    title_fs = float(st.get("title_font_size", 30))
    legend_fs = float(st.get("legend_font_size", 16))
    palette = dict(DEFAULT_PALETTE)
    palette.update(st.get("palette") or {})

    # font handling, including CJK fallback
    all_text = " ".join(str(n.get("label", "")) for n in spec.get("nodes", []))
    all_text += " ".join(str(e.get("label", "")) for e in spec.get("edges", []))
    cjk = any("一" <= ch <= "鿿" or "㐀" <= ch <= "䶿" for ch in all_text)
    wanted = [st.get("font_family") or "DejaVu Sans"]
    if cjk:
        wanted = [st.get("cjk_font_family") or "Noto Sans CJK SC",
                  "Noto Sans SC", "WenQuanYi Zen Hei", "SimHei", "DejaVu Sans"]
    family = "DejaVu Sans"
    for cand in wanted:
        try:
            path = font_manager.findfont(font_manager.FontProperties(family=cand),
                                         fallback_to_default=False)
            if path:
                family = cand
                break
        except Exception:
            continue
    plt.rcParams["svg.fonttype"] = "none"
    plt.rcParams["pdf.fonttype"] = 42
    plt.rcParams["ps.fonttype"] = 42
    plt.rcParams["font.family"] = family
    plt.rcParams["axes.unicode_minus"] = False

    fig = Figure(figsize=(W / upi, H / upi), dpi=100, facecolor=bg)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)
    ax.set_facecolor(bg)
    ax.axis("off")

    warnings = []
    if "title" in spec and spec["title"]:
        t = ax.text(W / 2.0, 34, str(spec["title"]), ha="center", va="center",
                    fontsize=title_fs, color="#111111", weight="bold")
        t.set_gid("layer-title__title")
        if spec.get("subtitle"):
            ax.text(W / 2.0, 34 + title_fs * 1.4, str(spec["subtitle"]), ha="center",
                    va="center", fontsize=title_fs * 0.62, color="#444444",
                    gid="layer-title__subtitle")

    layers = sorted(spec.get("layers") or [{"id": "layer-main", "z": 0}],
                    key=lambda x: float(x.get("z", 0)))
    layer_ids = {l["id"] for l in layers}
    nodes = spec.get("nodes", [])
    edges = spec.get("edges", [])
    node_map = {n["id"]: n for n in nodes}
    node_boxes = [[float(n["x"]), float(n["y"]), float(n["w"]), float(n["h"])]
                  for n in nodes if n.get("x") is not None and n.get("w")]

    # draw layers in z order; within a layer: groups, edges, nodes, labels
    for layer in layers:
        lid = layer["id"]
        lname = lid.replace("layer-", "")
        # groups
        for g in spec.get("groups", []):
            if g.get("layer") and g["layer"] != lid:
                continue
            members = [node_map[m] for m in g.get("members", []) if m in node_map]
            if not members:
                continue
            gx = min(m["x"] for m in members) - 18
            gy = min(m["y"] for m in members) - 18
            gw = max(m["x"] + m["w"] for m in members) + 18 - gx
            gh = max(m["y"] + m["h"] for m in members) + 18 - gy
            patch = Rectangle((gx, gy), gw, gh, fill=False, edgecolor="#9E9E9E",
                              linewidth=1.2, linestyle=(0, (4, 3)), zorder=2)
            patch.set_gid(f"{lid}__{g['id']}")
            ax.add_patch(patch)
            if g.get("label"):
                ax.text(gx + 6, gy - 6, str(g["label"]), fontsize=legend_fs * 0.9,
                        color="#616161", va="bottom", ha="left",
                        gid=f"{lid}__{g['id']}-label")
        # edges
        for e in edges:
            if e.get("layer") and e["layer"] != lid:
                continue
            pts = edge_route(spec, e)
            if not pts:
                warnings.append(f"edge {e.get('id')} references a missing node")
                continue
            glyph = KIND_GLYPH.get(e.get("kind", "activation"), "arrow")
            color = (e.get("style") or {}).get("color") or palette.get(e.get("kind", "activation"), "#424242")
            lw = float((e.get("style") or {}).get("line_width", st.get("line_width", 2.2)))
            dashed = bool((e.get("style") or {}).get("dashed"))
            style = "-" if glyph in ("line",) else ("-[" if glyph == "tbar" else "-|>")
            if e.get("route") == "curve" and len(pts) == 3:
                path = MPath(pts, [MPath.MOVETO, MPath.CURVE3, MPath.CURVE3])
                arr = FancyArrowPatch(path=path, arrowstyle=style, mutation_scale=18,
                                      color=color, linewidth=lw,
                                      linestyle="--" if dashed else "-", zorder=3)
            else:
                arr = FancyArrowPatch(pts[0], pts[-1], arrowstyle=style,
                                      connectionstyle=("angle,angleA=0,angleB=90,rad=0"
                                                       if len(pts) == 4 else "arc3"),
                                      mutation_scale=18, color=color, linewidth=lw,
                                      linestyle="--" if dashed else "-", zorder=3)
            arr.set_gid(f"{lid}__{e['id']}")
            ax.add_patch(arr)
            label = e.get("label")
            if label:
                lfs = fs * 0.68
                lines, lx, ly, line_h = edge_label_layout(pts, label, lfs, upi, node_boxes, bg)
                for i, line in enumerate(lines):
                    txt = ax.text(lx, ly + line_h * (i + 0.5),
                                  line, fontsize=lfs, color=color, ha="center",
                                  va="center", zorder=6,
                                  bbox=dict(boxstyle="round,pad=0.16", fc=bg,
                                            ec="none", alpha=0.95))
                    txt.set_gid(f"{lid}__{e['id']}-label" + (f"-{i}" if i else ""))
        # nodes
        for n in nodes:
            if n.get("layer") and n["layer"] != lid:
                continue
            x, y, w, h = n["x"], n["y"], n["w"], n["h"]
            nst = n.get("style") or {}
            fill = nst.get("fill") or "#F5F5F5"
            stroke = nst.get("stroke") or "#37474F"
            lw = float(nst.get("stroke_width", st.get("line_width", 2.0)))
            tcolor = nst.get("text_color", "#111111")
            nfs = float(nst.get("font_size", fs))
            shape = n.get("shape", "rounded")
            if shape == "ellipse":
                p = Ellipse((x + w / 2.0, y + h / 2.0), w, h, facecolor=fill,
                            edgecolor=stroke, linewidth=lw, zorder=4)
            elif shape == "diamond":
                p = Polygon([(x + w / 2, y), (x + w, y + h / 2), (x + w / 2, y + h),
                             (x, y + h / 2)], closed=True, facecolor=fill,
                            edgecolor=stroke, linewidth=lw, zorder=4)
            elif shape == "box":
                p = Rectangle((x, y), w, h, facecolor=fill, edgecolor=stroke,
                              linewidth=lw, zorder=4)
            elif shape == "note":
                fold = min(w, h) * 0.18
                p = Polygon([(x, y), (x + w - fold, y), (x + w, y + fold),
                             (x + w, y + h), (x, y + h)], closed=True, facecolor=fill,
                            edgecolor=stroke, linewidth=lw, zorder=4)
            else:
                p = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=8",
                                   facecolor=fill, edgecolor=stroke, linewidth=lw, zorder=4)
            p.set_gid(f"{lid}__{n['id']}")
            ax.add_patch(p)
            pad = 12
            lines = wrap_text(str(n.get("label", "")), nfs, w - 2 * pad, upi)
            line_h = nfs * 1.32 * (upi / 72.0)
            total_h = line_h * len(lines)
            ty = y + h / 2.0 - total_h / 2.0 + line_h / 2.0
            for i, line in enumerate(lines):
                txt = ax.text(x + w / 2.0, ty + i * line_h, line, ha="center",
                              va="center", fontsize=nfs, color=tcolor, zorder=5)
                txt.set_gid(f"{lid}__{n['id']}-label" + (f"-{i}" if i else ""))

    # legend (a real layer)
    legend = spec.get("legend") or []
    if legend:
        line_h = max(legend_fs * 1.75, 28.0)
        box_h = 22.0 + line_h * (len(legend) + 1)
        lx = 40
        ly = H - box_h - 30
        lw_box = max(200.0, text_width_units(max(str(x.get("label", "")) for x in legend),
                                             legend_fs, upi) + 100)
        ax.add_patch(Rectangle((lx, ly), lw_box, box_h,
                               facecolor="#FFFFFF", edgecolor="#BDBDBD", linewidth=1.0,
                               zorder=10, gid="layer-legend__box"))
        ax.text(lx + 12, ly + 14, "Legend", fontsize=legend_fs, weight="bold",
                color="#333333", va="center", zorder=11, gid="layer-legend__title")
        for i, item in enumerate(legend):
            yy = ly + 14 + line_h * (i + 1)
            color = item.get("color") or palette.get(item.get("kind") or item.get("key"), "#424242")
            shape = item.get("shape", "box")
            if shape == "tbar":
                ax.plot([lx + 14, lx + 48], [yy, yy], color=color, lw=2.2, zorder=11,
                        gid=f"layer-legend__{slug(item['key'])}-line")
                ax.plot([lx + 48, lx + 48], [yy - 6, yy + 6], color=color, lw=2.6, zorder=11,
                        gid=f"layer-legend__{slug(item['key'])}-bar")
            elif shape in ("arrow", "line"):
                ax.annotate("", xy=(lx + 48, yy), xytext=(lx + 14, yy),
                            arrowprops=dict(arrowstyle="-|>" if shape == "arrow" else "-",
                                            color=color, lw=2.0), zorder=11)
            else:
                patch = Rectangle((lx + 14, yy - 7), 26, 14, facecolor=color,
                                  edgecolor=color, zorder=11)
                patch.set_gid(f"layer-legend__{slug(item['key'])}-swatch")
                ax.add_patch(patch)
            ax.text(lx + 58, yy, str(item.get("label", item.get("key", ""))),
                    fontsize=legend_fs, va="center", ha="left", color="#222222",
                    zorder=11, gid=f"layer-legend__{slug(item['key'])}-label")

    texts = [str(n.get("label", "")) for n in nodes]
    if any(not t.strip() for t in texts):
        warnings.append("some nodes have empty labels")
    if cjk and family == "DejaVu Sans":
        warnings.append("CJK glyphs requested but no CJK font was found; labels may show boxes")

    written = {}
    if "svg" in formats:
        p = str(Path(out_dir) / "figure.svg")
        fig.savefig(p, format="svg", facecolor=bg)
        written["svg"] = p
    if "png" in formats:
        p = str(Path(out_dir) / "figure.png")
        fig.savefig(p, format="png", dpi=dpi, facecolor=bg)
        ensure_png_dpi(p, dpi)
        written["png"] = p
    if "pdf" in formats:
        p = str(Path(out_dir) / "figure.pdf")
        fig.savefig(p, format="pdf", facecolor=bg)
        written["pdf"] = p
    return {"renderer": "matplotlib", "font": family, "warnings": warnings,
            "files": written, "png_dpi": dpi}


# ---------------------------------------------------------------- SVG path ----
def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def svg_marker_defs():
    defs = ['<defs>']
    defs.append('<marker id="arrowhead" viewBox="0 0 10 10" refX="9" refY="5" '
                'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
                '<path d="M 0 0 L 10 5 L 0 10 z" fill="context-stroke"/></marker>')
    defs.append('<marker id="tbar" viewBox="0 0 10 10" refX="9" refY="5" '
                'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
                '<path d="M 9 1 L 9 9" stroke="context-stroke" stroke-width="2.4"/></marker>')
    defs.append('</defs>')
    return "".join(defs)


def path_d(pts):
    if not pts:
        return ""
    d = [f"M {pts[0][0]:.2f} {pts[0][1]:.2f}"]
    if len(pts) == 4:
        for p in pts[1:]:
            d.append(f"L {p[0]:.2f} {p[1]:.2f}")
    elif len(pts) == 3:
        d.append(f"Q {pts[1][0]:.2f} {pts[1][1]:.2f} {pts[2][0]:.2f} {pts[2][1]:.2f}")
    else:
        d.append(f"L {pts[-1][0]:.2f} {pts[-1][1]:.2f}")
    return " ".join(d)


def svg_render(spec, out_dir, formats, dpi):
    st = spec.get("style") or {}
    canvas = spec.get("canvas") or {}
    W = float(canvas.get("width", 1200))
    H = float(canvas.get("height", 800))
    upi = float(canvas.get("units_per_inch", 100))
    bg = canvas.get("background", "#FFFFFF")
    fs = float(st.get("base_font_size", 20))
    title_fs = float(st.get("title_font_size", 30))
    legend_fs = float(st.get("legend_font_size", 16))
    palette = dict(DEFAULT_PALETTE)
    palette.update(st.get("palette") or {})
    family = st.get("font_family") or "DejaVu Sans, Noto Sans CJK SC, sans-serif"
    nodes = spec.get("nodes", [])
    edges = spec.get("edges", [])
    node_map = {n["id"]: n for n in nodes}
    node_boxes = [[float(n["x"]), float(n["y"]), float(n["w"]), float(n["h"])]
                  for n in nodes if n.get("x") is not None and n.get("w")]
    layers = sorted(spec.get("layers") or [{"id": "layer-main", "z": 0}],
                    key=lambda x: float(x.get("z", 0)))

    parts = [f'<?xml version="1.0" encoding="UTF-8"?>',
             f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="{H:.0f}" '
             f'viewBox="0 0 {W:.0f} {H:.0f}" version="1.1">',
             svg_marker_defs(),
             f'<rect x="0" y="0" width="{W:.0f}" height="{H:.0f}" fill="{esc(bg)}"/>']
    if spec.get("title"):
        parts.append(f'<g id="layer-title"><text id="layer-title__title" '
                     f'x="{W/2:.1f}" y="34" '
                     f'font-family="{esc(family)}" font-size="{title_fs:.1f}" '
                     f'font-weight="bold" text-anchor="middle" fill="#111111">'
                     f'{esc(spec["title"])}</text></g>')
    warnings = []
    for layer in layers:
        lid = layer["id"]
        parts.append(f'<g id="{esc(lid)}">')
        pending_labels = []
        for g in spec.get("groups", []):
            if g.get("layer") and g["layer"] != lid:
                continue
            members = [node_map[m] for m in g.get("members", []) if m in node_map]
            if not members:
                continue
            gx = min(m["x"] for m in members) - 18
            gy = min(m["y"] for m in members) - 18
            gw = max(m["x"] + m["w"] for m in members) + 18 - gx
            gh = max(m["y"] + m["h"] for m in members) + 18 - gy
            parts.append(f'<g id="{esc(lid)}__{esc(g["id"])}">'
                         f'<rect x="{gx:.1f}" y="{gy:.1f}" width="{gw:.1f}" height="{gh:.1f}" '
                         f'fill="none" stroke="#9E9E9E" stroke-width="1.2" '
                         f'stroke-dasharray="4 3"/>')
            if g.get("label"):
                parts.append(f'<text id="{esc(lid)}__{esc(g["id"])}-label" '
                             f'x="{gx+6:.1f}" y="{gy-6:.1f}" font-family="{esc(family)}" '
                             f'font-size="{legend_fs*0.9:.1f}" fill="#616161">'
                             f'{esc(g["label"])}</text>')
            parts.append('</g>')
        for e in edges:
            if e.get("layer") and e["layer"] != lid:
                continue
            pts = edge_route(spec, e)
            if not pts:
                warnings.append(f"edge {e.get('id')} references a missing node")
                continue
            glyph = KIND_GLYPH.get(e.get("kind", "activation"), "arrow")
            color = (e.get("style") or {}).get("color") or palette.get(e.get("kind", "activation"), "#424242")
            lw = float((e.get("style") or {}).get("line_width", st.get("line_width", 2.2)))
            dash = ' stroke-dasharray="6 4"' if (e.get("style") or {}).get("dashed") else ""
            marker = ""
            if glyph == "arrow":
                marker = ' marker-end="url(#arrowhead)"'
            elif glyph == "tbar":
                marker = ' marker-end="url(#tbar)"'
            parts.append(f'<g id="{esc(lid)}__{esc(e["id"])}"><path d="{path_d(pts)}" '
                         f'fill="none" stroke="{esc(color)}" stroke-width="{lw:.2f}"{dash}{marker}/>')
            if e.get("label"):
                lfs = fs * 0.68
                lines, lx, ly, line_h = edge_label_layout(pts, e["label"], lfs, upi,
                                                          node_boxes, bg)
                for i, line in enumerate(lines):
                    pending_labels.append(
                        f'<text id="{esc(lid)}__{esc(e["id"])}-label{"" if len(lines) == 1 else "-" + str(i + 1)}" '
                        f'x="{lx:.1f}" y="{ly + line_h*(i+0.5):.1f}" '
                        f'font-family="{esc(family)}" font-size="{lfs:.1f}" '
                        f'text-anchor="middle" dominant-baseline="middle" '
                        f'fill="{esc(color)}" stroke="{esc(bg)}" stroke-width="3" '
                        f'paint-order="stroke">{esc(line)}</text>')
            parts.append('</g>')
        for n in nodes:
            if n.get("layer") and n["layer"] != lid:
                continue
            x, y, w, h = n["x"], n["y"], n["w"], n["h"]
            nst = n.get("style") or {}
            fill = nst.get("fill") or "#F5F5F5"
            stroke = nst.get("stroke") or "#37474F"
            lw = float(nst.get("stroke_width", st.get("line_width", 2.0)))
            tcolor = nst.get("text_color", "#111111")
            nfs = float(nst.get("font_size", fs))
            shape = n.get("shape", "rounded")
            parts.append(f'<g id="{esc(lid)}__{esc(n["id"])}">')
            if shape == "ellipse":
                parts.append(f'<ellipse cx="{x+w/2:.1f}" cy="{y+h/2:.1f}" rx="{w/2:.1f}" '
                             f'ry="{h/2:.1f}" fill="{esc(fill)}" stroke="{esc(stroke)}" '
                             f'stroke-width="{lw:.2f}"/>')
            elif shape == "diamond":
                parts.append(f'<polygon points="{x+w/2:.1f},{y:.1f} {x+w:.1f},{y+h/2:.1f} '
                             f'{x+w/2:.1f},{y+h:.1f} {x:.1f},{y+h/2:.1f}" fill="{esc(fill)}" '
                             f'stroke="{esc(stroke)}" stroke-width="{lw:.2f}"/>')
            else:
                rx = 8 if shape == "rounded" else 0
                parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" '
                             f'rx="{rx}" fill="{esc(fill)}" stroke="{esc(stroke)}" '
                             f'stroke-width="{lw:.2f}"/>')
            lines = wrap_text(str(n.get("label", "")), nfs, w - 24, upi)
            line_h = nfs * 1.32 * (upi / 72.0)
            total_h = line_h * len(lines)
            ty = y + h / 2.0 - total_h / 2.0 + line_h / 2.0
            for i, line in enumerate(lines):
                parts.append(f'<text id="{esc(lid)}__{esc(n["id"])}-label{"" if len(lines) == 1 else "-" + str(i + 1)}" '
                             f'x="{x+w/2:.1f}" y="{ty+i*line_h:.1f}" '
                             f'font-family="{esc(family)}" font-size="{nfs:.1f}" '
                             f'text-anchor="middle" dominant-baseline="middle" '
                             f'fill="{esc(tcolor)}">{esc(line)}</text>')
            parts.append('</g>')
        parts.extend(pending_labels)
        parts.append('</g>')
    # legend layer
    legend = spec.get("legend") or []
    if legend:
        line_h = max(legend_fs * 1.75, 28.0)
        box_h = 22.0 + line_h * (len(legend) + 1)
        lx = 40
        ly = H - box_h - 30
        lw_box = max(200.0, text_width_units(max(str(x.get("label", "")) for x in legend),
                                             legend_fs, upi) + 100)
        parts.append(f'<g id="layer-legend-content">'
                     f'<rect id="layer-legend__box" x="{lx:.1f}" y="{ly:.1f}" width="{lw_box:.1f}" '
                     f'height="{box_h:.1f}" fill="#FFFFFF" '
                     f'stroke="#BDBDBD" stroke-width="1"/>')
        parts.append(f'<text id="layer-legend__title" x="{lx+12:.1f}" y="{ly+14:.1f}" font-family="{esc(family)}" '
                     f'font-size="{legend_fs:.1f}" font-weight="bold" fill="#333333" '
                     f'dominant-baseline="middle">Legend</text>')
        for i, item in enumerate(legend):
            yy = ly + 14 + line_h * (i + 1)
            color = item.get("color") or palette.get(item.get("kind") or item.get("key"), "#424242")
            shape = item.get("shape", "box")
            if shape == "tbar":
                parts.append(f'<line id="layer-legend__swatch-{i}" x1="{lx+14:.1f}" y1="{yy:.1f}" x2="{lx+48:.1f}" y2="{yy:.1f}" stroke="{esc(color)}" stroke-width="2.2"/>')
                parts.append(f'<line id="layer-legend__swatch-{i}-bar" x1="{lx+48:.1f}" y1="{yy-6:.1f}" x2="{lx+48:.1f}" y2="{yy+6:.1f}" stroke="{esc(color)}" stroke-width="2.6"/>')
            elif shape in ("arrow", "line"):
                mk = ' marker-end="url(#arrowhead)"' if shape == "arrow" else ""
                parts.append(f'<line id="layer-legend__swatch-{i}" x1="{lx+14:.1f}" y1="{yy:.1f}" x2="{lx+48:.1f}" y2="{yy:.1f}" stroke="{esc(color)}" stroke-width="2"{mk}/>')
            else:
                parts.append(f'<rect id="layer-legend__swatch-{i}" x="{lx+14:.1f}" y="{yy-7:.1f}" width="26" height="14" fill="{esc(color)}"/>')
            parts.append(f'<text id="layer-legend__label-{i}" x="{lx+58:.1f}" y="{yy:.1f}" font-family="{esc(family)}" '
                         f'font-size="{legend_fs:.1f}" dominant-baseline="middle" '
                         f'fill="#222222">{esc(item.get("label", item.get("key", "")))}</text>')
        parts.append('</g>')
    parts.append('</svg>')
    svg = "\n".join(parts)
    written = {}
    svg_path = Path(out_dir) / "figure.svg"
    svg_path.write_text(svg, encoding="utf-8")
    written["svg"] = str(svg_path)

    def convert(cmd, target):
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=180)
            return os.path.isfile(target) and os.path.getsize(target) > 0
        except Exception:
            return False

    png_path = Path(out_dir) / "figure.png"
    pdf_path = Path(out_dir) / "figure.pdf"
    if "png" in formats:
        ok = False
        try:
            import cairosvg  # type: ignore
            cairosvg.svg2png(url=str(svg_path), write_to=str(png_path),
                             output_width=int(W / upi * dpi), output_height=int(H / upi * dpi))
            ok = png_path.exists()
        except Exception:
            ok = False
        if not ok and shutil.which("rsvg-convert"):
            ok = convert(["rsvg-convert", "-w", str(int(W / upi * dpi)), "-h",
                          str(int(H / upi * dpi)), "-o", str(png_path), str(svg_path)], str(png_path))
        if not ok and shutil.which("inkscape"):
            ok = convert(["inkscape", str(svg_path), "--export-type=png",
                          f"--export-filename={png_path}",
                          f"--export-width={int(W / upi * dpi)}"], str(png_path))
        if not ok and shutil.which("chromium"):
            ok = convert(["chromium", "--headless", "--disable-gpu", "--no-sandbox",
                          f"--screenshot={png_path}", f"--window-size={int(W)},{int(H)}",
                          f"file://{svg_path}"], str(png_path))
        if not ok:
            warnings.append("PNG conversion unavailable (no cairosvg/rsvg/inkscape/chromium)")
        else:
            ensure_png_dpi(png_path, dpi)
            written["png"] = str(png_path)
    if "pdf" in formats:
        ok = False
        try:
            import cairosvg  # type: ignore
            cairosvg.svg2pdf(url=str(svg_path), write_to=str(pdf_path))
            ok = pdf_path.exists()
        except Exception:
            ok = False
        if not ok and shutil.which("rsvg-convert"):
            ok = convert(["rsvg-convert", "-f", "pdf", "-o", str(pdf_path), str(svg_path)], str(pdf_path))
        if not ok and shutil.which("inkscape"):
            ok = convert(["inkscape", str(svg_path), "--export-type=pdf",
                          f"--export-filename={pdf_path}"], str(pdf_path))
        if not ok:
            warnings.append("PDF conversion unavailable (no cairosvg/rsvg/inkscape)")
        else:
            written["pdf"] = str(pdf_path)
        # PNG can be derived from PDF when direct SVG->PNG failed
        if "png" in formats and "png" not in written and shutil.which("pdftoppm") and pdf_path.exists():
            try:
                subprocess.run(["pdftoppm", "-png", "-r", str(int(dpi)), "-singlefile",
                                str(pdf_path), str(png_path.with_suffix(""))],
                               check=True, capture_output=True, timeout=180)
                if png_path.exists():
                    ensure_png_dpi(png_path, dpi)
                    written["png"] = str(png_path)
            except Exception:
                pass
    return {"renderer": "native-svg", "font": family, "warnings": warnings,
            "files": written, "png_dpi": dpi}


# ------------------------------------------------------------------- charts ----
def chart_render(spec, out_dir, formats, dpi):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    st = spec.get("style") or {}
    canvas = spec.get("canvas") or {}
    W = float(canvas.get("width", 1200))
    H = float(canvas.get("height", 800))
    upi = float(canvas.get("units_per_inch", 100))
    bg = canvas.get("background", "#FFFFFF")
    fs = float(st.get("base_font_size", 18))
    ch = spec.get("chart") or {}
    data = spec.get("data") or {}
    series = data.get("series") or []
    palette = dict(DEFAULT_PALETTE)
    palette.update(st.get("palette") or {})
    colors = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
              "#8c564b", "#e377c2", "#17becf", "#7f7f7f"]
    matplotlib.rcParams["svg.fonttype"] = "none"
    matplotlib.rcParams["pdf.fonttype"] = 42
    matplotlib.rcParams["font.family"] = st.get("font_family") or "DejaVu Sans"
    fig = Figure(figsize=(W / upi, H / upi), dpi=100, facecolor=bg)
    ax = fig.add_axes([0.12, 0.14, 0.82, 0.74])
    ax.set_facecolor(bg)
    try:
        ax.set_gid("layer-main__axes")
    except Exception:
        pass
    ctype = ch.get("type", "bar")
    cats = data.get("categories")
    warnings = []
    if not series:
        warnings.append("chart spec has no data series")
    for i, s in enumerate(series):
        name = s.get("name", f"series {i+1}")
        color = s.get("color") or colors[i % len(colors)]
        vals = s.get("values")
        marker = s.get("marker") or "o"
        if cats and isinstance(vals, list) and vals and isinstance(vals[0], (int, float)):
            xs = list(range(len(vals)))
            if ctype in ("bar", "bar_grouped", "bar_stacked"):
                width = 0.8 / max(1, len(series))
                offset = (i - (len(series) - 1) / 2.0) * width
                ax.bar([x + offset for x in xs], vals, width=width, label=name,
                       color=color, yerr=s.get("errors") if ch.get("error_bars") else None,
                       capsize=3)
            else:
                errs = s.get("errors") if ch.get("error_bars") else None
                if errs:
                    ax.errorbar(xs, vals, yerr=errs, marker=marker, label=name,
                                color=color, linewidth=2.0, markersize=5, capsize=3)
                else:
                    ax.plot(xs, vals, marker=marker, label=name, color=color,
                            linewidth=2.0, markersize=5)
            ax.set_xticks(xs)
            ax.set_xticklabels([str(c) for c in cats],
                               rotation=float(ch.get("x_tick_rotation", 0) or 0),
                               ha="right" if float(ch.get("x_tick_rotation", 0) or 0) else "center")
        else:
            pairs = [p for p in (vals or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
            xs = [p[0] for p in pairs]
            ys = [p[1] for p in pairs]
            if ctype in ("bar", "bar_grouped", "bar_stacked"):
                ax.bar([str(x) for x in xs], ys, label=name, color=color,
                       yerr=s.get("errors") if ch.get("error_bars") else None)
            elif ctype == "scatter":
                if s.get("errors") and ch.get("error_bars"):
                    ax.errorbar(xs, ys, yerr=s["errors"], fmt=marker, label=name,
                                color=color, markersize=5, capsize=3, linestyle="none")
                else:
                    ax.scatter(xs, ys, label=name, color=color, marker=marker)
            else:
                if s.get("errors") and ch.get("error_bars"):
                    ax.errorbar(xs, ys, yerr=s["errors"], marker=marker, label=name,
                                color=color, linewidth=2.0, markersize=5, capsize=3)
                else:
                    ax.plot(xs, ys, marker=marker, label=name, color=color, linewidth=2.0)
        for art in ax.get_children():
            try:
                if art.get_label() == name:
                    art.set_gid(f"layer-main__series-{i}")
            except Exception:
                pass
    if ch.get("log_x"):
        ax.set_xscale("log")
    if ch.get("log_y"):
        ax.set_yscale("log")
    ax.set_xlabel(ch.get("x_label", data.get("x", "")), fontsize=fs)
    ax.set_ylabel(ch.get("y_label", ""), fontsize=fs)
    ax.tick_params(labelsize=fs * 0.85)
    for ref in ch.get("reference_lines", []) or []:
        if ref.get("axis") == "x":
            ax.axvline(ref.get("value"), color=ref.get("style", "#888888"), linestyle="--",
                       linewidth=1.2, label=ref.get("label"))
        else:
            ax.axhline(ref.get("value"), color=ref.get("style", "#888888"), linestyle="--",
                       linewidth=1.2, label=ref.get("label"))
    if ch.get("show_legend", True) and series:
        leg = ax.legend(fontsize=fs * 0.8, frameon=True)
        try:
            leg.set_gid("layer-legend__legend")
        except Exception:
            pass
    if spec.get("title"):
        title_art = fig.suptitle(str(spec["title"]), fontsize=float(st.get("title_font_size", 26)),
                                 y=0.965)
        try:
            title_art.set_gid("layer-title__title")
        except Exception:
            pass
    grid = ch.get("grid", True)
    if grid:
        ax.grid(True, linewidth=0.4, color="#DDDDDD", alpha=0.8)
        ax.set_axisbelow(True)
    written = {}
    if "svg" in formats:
        p = str(Path(out_dir) / "figure.svg")
        fig.savefig(p, format="svg", facecolor=bg)
        written["svg"] = p
    if "png" in formats:
        p = str(Path(out_dir) / "figure.png")
        fig.savefig(p, format="png", dpi=dpi, facecolor=bg)
        ensure_png_dpi(p, dpi)
        written["png"] = p
    if "pdf" in formats:
        p = str(Path(out_dir) / "figure.pdf")
        fig.savefig(p, format="pdf", facecolor=bg)
        written["pdf"] = p
    return {"renderer": "matplotlib-chart", "font": st.get("font_family") or "DejaVu Sans",
            "warnings": warnings, "files": written, "png_dpi": dpi}


# --------------------------------------------------------------------- main ----
def validate_spec(spec):
    errs = []
    if spec.get("schema_version") != "1.0":
        errs.append("schema_version must be '1.0'")
    for k in ("figure_id", "kind", "canvas"):
        if k not in spec:
            errs.append(f"missing required field: {k}")
    if spec.get("kind") not in ("schematic", "chart", "composite"):
        errs.append("kind must be schematic|chart|composite")
    ids = [n.get("id") for n in spec.get("nodes", [])]
    if len(ids) != len(set(ids)):
        errs.append("duplicate node ids")
    for n in spec.get("nodes", []):
        if not n.get("id") or not n.get("label"):
            errs.append(f"node missing id/label: {n.get('id')}")
    node_ids = set(ids)
    for e in spec.get("edges", []):
        if e.get("from") not in node_ids or e.get("to") not in node_ids:
            errs.append(f"edge {e.get('id')} references a missing node")
        kind = str(e.get("kind", ""))
        if kind not in KIND_GLYPH and not kind.startswith("custom:"):
            errs.append(f"edge {e.get('id')} has unknown kind {e.get('kind')}")
    layer_ids = {l.get("id") for l in spec.get("layers", [])}
    for n in spec.get("nodes", []) + spec.get("edges", []):
        if n.get("layer") and n["layer"] not in layer_ids:
            errs.append(f"element {n.get('id')} uses unknown layer {n['layer']}")
    return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--formats", default="svg,png,pdf")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    spec = read_json(args.spec)
    errs = validate_spec(spec)
    if errs and args.strict:
        print(json.dumps({"ok": False, "errors": errs}, ensure_ascii=False, indent=2))
        sys.exit(2)
    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    ensure_dir(args.out)
    if spec.get("kind") == "chart" or (spec.get("data") and spec["kind"] != "schematic"):
        try:
            info = chart_render(spec, args.out, formats, args.dpi)
        except Exception as e:
            # No matplotlib (or it failed): use the dependency-free SVG chart
            # backend so a chart case still yields a real, editable chart.
            from svg_chart import render_chart_svg
            info = render_chart_svg(spec, args.out, formats, args.dpi)
            info["warnings"] = [f"matplotlib chart backend failed: {type(e).__name__}: {e}"] + \
                info.get("warnings", [])
    else:
        layout_nodes(spec)
        ensure_node_sizes(spec)
        try:
            info = mpl_render(spec, args.out, formats, args.dpi)
        except Exception as e:
            info = svg_render(spec, args.out, formats, args.dpi)
            info["warnings"].append(f"matplotlib backend failed: {type(e).__name__}: {e}")
    # write back resolved geometry so the spec stays the editable source
    write_json(Path(args.out) / "figure_spec.resolved.json", spec)
    report = {
        "created_at": now_utc_iso(),
        "spec": os.path.abspath(args.spec),
        "renderer": info.get("renderer"),
        "font": info.get("font"),
        "formats": formats,
        "png_dpi": info.get("png_dpi", args.dpi),
        "files": {},
        "warnings": info.get("warnings", []) + (["spec errors: " + "; ".join(errs)] if errs else []),
        "spec_errors": errs,
    }
    for fmt, path in (info.get("files") or {}).items():
        if os.path.isfile(path):
            report["files"][fmt] = {
                "path": os.path.basename(path), "bytes": os.path.getsize(path),
                "sha256": sha256_file(path),
            }
    write_json(Path(args.out) / "render_report.json", report)
    print(json.dumps({"ok": not errs, "renderer": report["renderer"],
                      "files": list(report["files"]), "warnings": report["warnings"][:10]},
                     ensure_ascii=False, indent=2))
    if errs and args.strict:
        sys.exit(2)


if __name__ == "__main__":
    main()
