#!/usr/bin/env python3
"""Render a graphical-abstract figure spec to a layered, editable SVG plus
300-DPI PNG and vector PDF exports.

Usage:
  ga_build.py --spec work/figure_spec.json --out output [--dpi 300]
              [--formats svg,png,pdf] [--prefix figure]
  ga_build.py --from-svg existing.svg --out output [--dpi 300]

The SVG keeps every label as a real <text> element (with per-script tspans),
stable semantic ids, named layers and data-provenance attributes. The report
records exactly which renderer produced each export and which checks ran.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (canonical_json, ensure_dir, escape_xml, hex_to_rgb, is_cjk,
                    lighten, darken, mix_color, now_utc_iso, read_json,
                    sha256_file, sha256_text, write_json)
from ga_draw import (ChartResult, draw_chart, fmt, has_cjk, icon_svg, line,
                     measure_mixed, nice_ticks, path, pill, polygon, rounded,
                     text_block, wrap_mixed, arrow_head, bezier_d, cubic_points)

SCHEMA_VERSION = "1.1"

ROLE_TITLES = {
    "problem": "The question", "method": "Approach", "result": "Key result",
    "conclusion": "Conclusion", "context": "Context", "extra": "Evidence",
    "problem_statement": "The question", "key_result": "Key result",
}
ROLE_ORDER = ["problem", "method", "result", "conclusion", "context", "extra"]
ROLE_COLORS = {
    "problem": "#D55E00", "method": "#0072B2", "result": "#009E73",
    "conclusion": "#CC79A7", "context": "#56B4E9", "extra": "#E69F00",
}
KIND_COLORS = {
    "activation": "#0072B2", "inhibition": "#D55E00", "flow": "#4D4D4D",
    "binding": "#7B52AB", "association": "#6B7480", "transport": "#009E73",
    "conversion": "#E69F00", "phosphorylation": "#AA4499",
    "containment": "#8C8C8C", "custom": "#4D4D4D",
}
KIND_LABELS = {
    "activation": "Activation / promotion", "inhibition": "Inhibition / block",
    "flow": "Flow / sequence", "binding": "Binding", "association": "Association",
    "transport": "Transport", "conversion": "Conversion", "phosphorylation": "Phosphorylation",
    "containment": "Containment", "custom": "Other relation",
}
BADGE_STYLE = {
    "activation": "filled", "flow": "filled", "transport": "filled",
    "conversion": "filled", "phosphorylation": "filled", "custom": "filled",
    "inhibition": "tbar", "binding": "open", "association": "none",
    "containment": "none",
}
FONT_STACKS = {
    "sans": ["DejaVu Sans", "Liberation Sans", "Nimbus Sans", "Arial", "Helvetica"],
    "serif": ["DejaVu Serif", "Liberation Serif", "Nimbus Roman", "Times New Roman"],
}
CJK_CANDIDATES = ["Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
                  "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "Droid Sans Fallback",
                  "Arial Unicode MS"]


# ----------------------------------------------------------------- utilities ----
def ensure_png_dpi(path, dpi):
    """Insert or replace the PNG pHYs chunk so the DPI survives converters."""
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


def png_size(path):
    try:
        data = path.read_bytes()[:33]
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        w, h = struct.unpack(">II", data[16:24])
        return [int(w), int(h)]
    except Exception:
        return None


def png_dpi(path):
    try:
        data = path.read_bytes()
        pos = 8
        while pos + 8 <= len(data):
            length = struct.unpack(">I", data[pos:pos + 4])[0]
            ctype = data[pos + 4:pos + 8]
            payload = data[pos + 8:pos + 8 + length]
            if ctype == b"pHYs" and len(payload) >= 9:
                ppu_x, ppu_y, unit = struct.unpack(">IIB", payload[:9])
                if unit == 1:
                    return round(ppu_x * 0.0254, 2)
            pos += 12 + length
            if ctype == b"IEND":
                break
    except Exception:
        pass
    return None


def run_cmd(cmd, timeout=180):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except Exception as e:
        return 127, "", f"{type(e).__name__}: {e}"


def which(name):
    return shutil.which(name)


def discover_fonts(style):
    """Resolve requested families through fontconfig and report substitutions."""
    requested = []
    fam = style.get("font_family")
    if isinstance(fam, list):
        requested.extend([str(x) for x in fam])
    elif fam:
        requested.append(str(fam))
    requested.extend([f for f in FONT_STACKS["sans"] if f not in requested])
    cjk_req = style.get("cjk_font_family")
    cjk = [str(cjk_req)] if cjk_req else []
    cjk.extend([c for c in CJK_CANDIDATES if c not in cjk])
    latin_family = requested[0]
    cjk_family = cjk[0]
    resolved = {}
    warnings = []
    if which("fc-match"):
        for family in dict.fromkeys(requested + cjk):
            rc, out, _ = run_cmd(["fc-match", "-f", "%{family}|%{file}", family], 10)
            if rc == 0 and out:
                name, _, file = out.partition("|")
                resolved[family] = {"matched_family": name, "file": file}
    latin_file = (resolved.get(latin_family) or {}).get("file")
    if not latin_file or not os.path.isfile(latin_file):
        warnings.append(f"Latin font {latin_family!r} not resolved; renderer fallback will be used")
    cjk_file = (resolved.get(cjk_family) or {}).get("file")
    if not cjk_file or not os.path.isfile(cjk_file):
        warnings.append(f"CJK font {cjk_family!r} not resolved; CJK text may render as boxes")
    return {"requested": requested, "cjk_requested": cjk,
            "latin_family": latin_family, "cjk_family": cjk_family,
            "resolved": resolved, "warnings": warnings}


def style_defaults(style):
    st = dict(style or {})
    st.setdefault("font_family", "DejaVu Sans")
    st.setdefault("cjk_font_family", "Droid Sans Fallback")
    st.setdefault("title_px", 58)
    st.setdefault("headline_px", 30)
    st.setdefault("panel_title_px", 36)
    st.setdefault("body_px", 32)
    st.setdefault("small_px", 24)
    st.setdefault("min_px", 21)
    pal = st.setdefault("palette", {})
    for role, color in ROLE_COLORS.items():
        pal.setdefault(role, color)
    return st


def spec_hash(spec):
    return sha256_text(canonical_json(spec))


# ------------------------------------------------------------------- layers ----
class Canvas:
    def __init__(self, width, height, bg="#FFFFFF"):
        self.width = float(width)
        self.height = float(height)
        self.bg = bg
        self.layers = {
            "layer-background": [], "layer-header": [], "layer-panels": [],
            "layer-relations": [], "layer-entities": [], "layer-charts": [],
            "layer-labels": [], "layer-legend": [], "layer-footer": [],
        }

    def add(self, layer, svg):
        self.layers.setdefault(layer, []).append(svg)

    def render(self, metadata, fonts):
        w, h = fmt(self.width), fmt(self.height)
        root = (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                f'width="{fmt(self.width / 300.0 * 25.4, 3)}mm" '
                f'height="{fmt(self.height / 300.0 * 25.4, 3)}mm" '
                f'viewBox="0 0 {w} {h}" version="1.1">')
        meta_json = escape_xml(json.dumps(metadata, ensure_ascii=False, separators=(",", ":")))
        head = [root, f"<title>{escape_xml(metadata.get('title') or 'Graphical abstract')}</title>",
                f"<desc>{escape_xml(metadata.get('description') or '')}</desc>",
                f"<metadata id=\"ga-metadata\">{meta_json}</metadata>"]
        defs = self._defs()
        parts = head + [defs]
        for layer, items in self.layers.items():
            if not items:
                continue
            parts.append(f'<g id="{layer}" data-layer="{layer}">' + "".join(items) + "</g>")
        parts.append("</svg>")
        return "\n".join(parts)

    def _defs(self):
        return (
            '<defs>'
            '<linearGradient id="ga-header-fade" x1="0" y1="0" x2="1" y2="0">'
            '<stop offset="0" stop-color="#F4F7FB"/><stop offset="1" stop-color="#FFFFFF"/>'
            '</linearGradient>'
            '<linearGradient id="ga-accent-fade" x1="0" y1="0" x2="1" y2="0">'
            '<stop offset="0" stop-color="#0072B2"/><stop offset="0.5" stop-color="#009E73"/>'
            '<stop offset="1" stop-color="#CC79A7"/></linearGradient>'
            '</defs>'
        )


def group(sid, body, kind="", source=None, extra=""):
    attrs = f'id="{escape_xml(sid)}"'
    if kind:
        attrs += f' data-element="{escape_xml(kind)}"'
    if source:
        src = source if isinstance(source, str) else canonical_json(source)
        attrs += f' data-source="{escape_xml(src[:900])}"'
    if extra:
        attrs += " " + extra
    return f"<g {attrs}>{body}</g>"


# ------------------------------------------------------------------- layout ----
def compute_header(spec, style):
    W = float(spec["canvas"]["width"])
    margin = float((spec.get("layout") or {}).get("margin_px", 46))
    latin = style["font_family"]
    cjk = style["cjk_font_family"]
    title = str(spec.get("title") or spec.get("figure_id") or "Graphical abstract")
    headline = str(spec.get("headline") or "").strip()
    max_w = W - 2 * margin - 210
    title_px = float(style["title_px"])
    lines = wrap_mixed(title, title_px, max_w, latin, cjk)
    while len(lines) > 2 and title_px > 34:
        title_px -= 4
        lines = wrap_mixed(title, title_px, max_w, latin, cjk)
    if len(lines) > 2:
        lines = lines[:2]
    hl_lines = []
    if headline:
        hl_px = float(style["headline_px"])
        hl_lines = wrap_mixed(headline, hl_px, max_w * 0.94, latin, cjk, max_lines=2)
    title_h = len(lines) * title_px * 1.16
    hl_h = len(hl_lines) * float(style["headline_px"]) * 1.22 if hl_lines else 0
    header_h = title_h + hl_h + (14 if hl_lines else 0) + 26
    return {"title_lines": lines, "title_px": title_px,
            "headline_lines": hl_lines, "headline_px": style["headline_px"],
            "height": max(120.0, header_h), "margin": margin}


def panel_template(spec, n):
    layout = spec.get("layout") or {}
    template = str(layout.get("template") or "auto")
    if template in ("linear", "linear4", "row"):
        return {"type": "linear", "cols": n, "rows": 1}
    if template in ("grid", "grid4", "grid2x2"):
        return {"type": "grid", "cols": 2, "rows": int(math.ceil(n / 2))}
    if template in ("stack", "column"):
        return {"type": "stack", "cols": 1, "rows": n}
    if template == "free":
        return {"type": "free", "cols": n, "rows": 1}
    # auto
    if n <= 3:
        return {"type": "linear", "cols": n, "rows": 1}
    if n == 4:
        aspect = float(spec["canvas"]["width"]) / float(spec["canvas"]["height"])
        return {"type": "linear", "cols": 4, "rows": 1} if aspect > 1.35 else {"type": "grid", "cols": 2, "rows": 2}
    return {"type": "grid", "cols": 2, "rows": int(math.ceil(n / 2))}


def compute_panels(spec, area):
    panels = spec.get("panels") or []
    n = len(panels)
    tpl = panel_template(spec, n)
    gutter = float((spec.get("layout") or {}).get("gutter_px", 26))
    ax, ay, aw, ah = area
    rects = []
    if tpl["type"] == "free":
        for i, p in enumerate(panels):
            box = p.get("box") or (spec.get("layout", {}).get("panel_boxes") or [])
            if isinstance(box, list) and len(box) == 4:
                fx, fy, fw, fh = [float(v) for v in box]
                rects.append([ax + fx * aw, ay + fy * ah, fw * aw, fh * ah])
            else:
                cw = (aw - gutter * (n - 1)) / n
                rects.append([ax + i * (cw + gutter), ay, cw, ah])
        return rects, tpl
    cols, rows = tpl["cols"], max(1, tpl["rows"])
    cw = (aw - gutter * (cols - 1)) / cols
    ch = (ah - gutter * (rows - 1)) / rows
    for i in range(n):
        r, c = divmod(i, cols)
        rects.append([ax + c * (cw + gutter), ay + r * (ch + gutter), cw, ch])
    return rects, tpl


def legend_items(spec, style):
    items = []
    seen = set()
    labels = ((spec.get("legend") or {}).get("labels") or {})
    panels = spec.get("panels") or []
    for p in panels:
        for e in p.get("entities") or []:
            key = e.get("color_key")
            if key and key not in seen:
                seen.add(key)
                items.append({"type": "swatch", "color": e.get("color") or (style.get("palette") or {}).get(key) or "#0072B2",
                              "label": labels.get(key) or str(key).replace("_", " ")})
        for r in p.get("relations") or []:
            kind = r.get("kind") or "flow"
            k = "rel:" + kind
            if k not in seen:
                seen.add(k)
                items.append({"type": "glyph", "kind": kind,
                              "color": r.get("color") or KIND_COLORS.get(kind, "#4D4D4D"),
                              "label": KIND_LABELS.get(kind, kind)})
        ch = p.get("chart") or {}
        for si, s in enumerate(((ch.get("data") or {}).get("series") or [])):
            name = s.get("name") or f"Series {si + 1}"
            if "series:" + name not in seen:
                seen.add("series:" + name)
                pal = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9"]
                items.append({"type": "line", "color": s.get("color") or pal[si % len(pal)], "label": name})
    manual = ((spec.get("legend") or {}).get("items") or [])
    if manual:
        items = manual
    return items


def legend_layout(items, W, margin, style):
    if not items:
        return {"height": 0.0, "rows": [], "font_px": style["small_px"]}
    font_px = float(style["small_px"]) * 0.96
    latin, cjk = style["font_family"], style["cjk_font_family"]
    avail = W - 2 * margin - 96
    rows, cur, cur_w = [], [], 0.0
    for it in items:
        w = 26 + measure_mixed(str(it.get("label") or ""), font_px, latin, cjk) + 24
        if cur and cur_w + w > avail:
            rows.append(cur)
            cur, cur_w = [], 0.0
        cur.append(it)
        cur_w += w
    if cur:
        rows.append(cur)
    height = 18 + max(1, len(rows)) * (font_px * 1.55)
    return {"height": height, "rows": rows, "font_px": font_px}


def render_legend(canvas, box, items, style):
    x, y, w, h = box
    font_px = float(style["small_px"]) * 0.96
    latin, cjk = style["font_family"], style["cjk_font_family"]
    canvas.add("layer-legend", rounded(x, y + 4, w, max(24, h - 8), "#FAFBFD", "#E3E8F0", 1.2, rx=12))
    canvas.add("layer-legend", text_block(["LEGEND"], x + 18, y + 14, font_px * 0.82, "#7A8896",
                                          "bold", "start", 1.0, latin, cjk,
                                          extra='letter-spacing="1.6"')[0])
    cursor_x = x + 18
    row_y = y + 12
    cols = legend_layout(items, w + 2 * (x - 46), (x - 46), style).get("rows") or []
    line_h = font_px * 1.55
    for ri, row in enumerate(cols):
        cursor_x = x + 92
        for it in row:
            color = it.get("color") or KIND_COLORS.get(it.get("kind"), "#4D4D4D")
            if it.get("type") == "glyph":
                kind = it.get("kind") or "flow"
                style_glyph = BADGE_STYLE.get(kind, "filled")
                canvas.add("layer-legend", line(cursor_x, row_y + 12, cursor_x + 30, row_y + 12, color, 3.0,
                                                dash="5 4" if it.get("dashed") else None))
                if style_glyph == "tbar":
                    canvas.add("layer-legend", line(cursor_x + 30, row_y + 5, cursor_x + 30, row_y + 19, color, 3.4))
                elif style_glyph == "open":
                    canvas.add("layer-legend", f'<circle cx="{fmt(cursor_x + 30)}" cy="{fmt(row_y + 12)}" r="4" fill="#FFFFFF" stroke="{color}" stroke-width="2.4"/>')
                elif style_glyph != "none":
                    canvas.add("layer-legend", arrow_head(cursor_x + 30, row_y + 12, 0, color, 9))
                sw = 118
            elif it.get("type") == "line":
                canvas.add("layer-legend", line(cursor_x, row_y + 12, cursor_x + 28, row_y + 12, color, 3.4))
                sw = 118
            elif it.get("type") == "gradient":
                for i in range(16):
                    from ga_draw import seq_color
                    canvas.add("layer-legend", rounded(cursor_x + i * 3.2, row_y + 5, 3.4, 14, seq_color(i / 15), "none", 0, rx=0))
                sw = 84
            else:
                canvas.add("layer-legend", rounded(cursor_x, row_y + 4, 20, 16, color, "none", 0, rx=5))
                sw = 32
            canvas.add("layer-legend", text_block([str(it.get("label") or "")], cursor_x + sw, row_y,
                                                  font_px, "#4A5562", "normal", "start", 1.0, latin, cjk)[0])
            cursor_x += sw + 26 + measure_mixed(str(it.get("label") or ""), font_px, latin, cjk)
        row_y += line_h


def render_header(canvas, spec, hdr, W):
    margin = hdr["margin"]
    canvas.add("layer-header", rounded(0, 0, W, hdr["height"] + margin - 6, "url(#ga-header-fade)", "none", 0, rx=0))
    y = margin - 8
    canvas.add("layer-header", text_block(hdr["title_lines"], margin, y, hdr["title_px"], "#17222E",
                                          "bold", "start", 1.14, None or "DejaVu Sans",
                                          "Droid Sans Fallback")[0])
    y += len(hdr["title_lines"]) * hdr["title_px"] * 1.16 + 10
    if hdr["headline_lines"]:
        canvas.add("layer-header", text_block(hdr["headline_lines"], margin, y, hdr["headline_px"],
                                              "#0B5E8A", "bold", "start", 1.2,
                                              "DejaVu Sans", "Droid Sans Fallback")[0])
    # top-right tag
    tag_x = W - margin
    canvas.add("layer-header", text_block(["GRAPHICAL ABSTRACT"], tag_x, margin - 10,
                                          18, "#8A97A6", "bold", "end", 1.0,
                                          "DejaVu Sans", "Droid Sans Fallback",
                                          extra='letter-spacing="2.2"')[0])
    canvas.add("layer-header", rounded(tag_x - 52, margin + 16, 52, 6, "#009E73", "none", 0, rx=3))
    canvas.add("layer-header", line(margin, hdr["height"] + margin, W - margin, hdr["height"] + margin,
                                    "#DCE3EC", 1.2))


def render_panel_shell(canvas, panel, rect, style, index):
    x, y, w, h = rect
    role = str(panel.get("role") or ("problem" if index == 0 else "extra")).lower()
    accent = panel.get("accent") or (style.get("palette") or {}).get(role) or ROLE_COLORS.get(role, "#4D4D4D")
    canvas.add("layer-panels", rounded(x, y, w, h, "#FFFFFF", "#DCE3EC", 1.4, rx=16))
    canvas.add("layer-panels", rounded(x, y + 14, 7, h - 28, accent, "none", 0, rx=3.5))
    # header tint band
    canvas.add("layer-panels", f'<path d="M{fmt(x + 16)},{fmt(y + 1)} H{fmt(x + w - 16)} '
                               f'Q{fmt(x + w - 1)},{fmt(y + 1)} {fmt(x + w - 1)},{fmt(y + 16)} '
                               f'V{fmt(y + 88)} H{fmt(x + 1)} V{fmt(y + 16)} '
                               f'Q{fmt(x + 1)},{fmt(y + 1)} {fmt(x + 16)},{fmt(y + 1)} Z" '
                               f'fill="{lighten(accent, 0.90)}" opacity="0.85"/>')
    # badge
    bx, by = x + 24, y + 22
    canvas.add("layer-panels", f'<circle cx="{fmt(bx + 18)}" cy="{fmt(by + 18)}" r="18" fill="{accent}"/>')
    canvas.add("layer-panels", text_block([str(index + 1)], bx + 18, by + 3, 24, "#FFFFFF",
                                          "bold", "middle", 1.0, "DejaVu Sans", "Droid Sans Fallback")[0])
    title = str(panel.get("title") or ROLE_TITLES.get(role) or role.replace("_", " ").title())
    title_px = float(style["panel_title_px"])
    lines = wrap_mixed(title, title_px, w - 92, style["font_family"], style["cjk_font_family"], max_lines=2)
    canvas.add("layer-panels", text_block(lines, bx + 44, by + 2, title_px, "#1B2733",
                                          "bold", "start", 1.12, style["font_family"],
                                          style["cjk_font_family"])[0])
    sub = str(panel.get("subtitle") or "").strip()
    if sub:
        sub_px = float(style["small_px"]) * 0.98
        sub_lines = wrap_mixed(sub, sub_px, w - 92, style["font_family"], style["cjk_font_family"], max_lines=2)
        canvas.add("layer-panels", text_block(sub_lines, bx + 44, by + 2 + len(lines) * title_px * 1.12 + 4,
                                              sub_px, "#68757F", "normal", "start", 1.12,
                                              style["font_family"], style["cjk_font_family"])[0])
    header_bottom = y + max(86.0, 24 + len(lines) * title_px * 1.12 + (30 if sub else 0))
    body = [x + 18, header_bottom + 8, w - 36, h - (header_bottom - y) - 26]
    if body[3] < 120:
        body[3] = max(80.0, h - 106)
        body[1] = y + h - body[3] - 18
    return {"role": role, "accent": accent, "body": body, "rect": [x, y, w, h],
            "header_bottom": header_bottom}


def auto_boxes(entities, area, layout_mode="auto", gap=14):
    """Place entities without explicit boxes. Returns {id: [x,y,w,h]} and notes."""
    ax, ay, aw, ah = area
    n = len(entities)
    if n == 0:
        return {}, []
    mode = layout_mode or "auto"
    if mode == "auto":
        mode = "stack" if n <= 2 else ("grid" if n <= 6 else "grid")
    if mode == "stack":
        cols = 1
    elif mode == "row":
        cols = n
    elif mode == "cascade":
        cols = 1
    else:
        cols = 1 if n <= 2 else (2 if n <= 6 else 3)
    rows = int(math.ceil(n / cols))
    cell_w = (aw - gap * (cols - 1)) / cols
    cell_h = (ah - gap * (rows - 1)) / rows
    boxes = {}
    notes = []
    for i, e in enumerate(entities):
        r, c = divmod(i, cols)
        cx = ax + c * (cell_w + gap) + cell_w / 2
        cy = ay + r * (cell_h + gap) + cell_h / 2
        kind = str(e.get("shape") or "card")
        if kind == "icon":
            size = min(cell_w * 0.46, cell_h * 0.62)
            w, h = size, size + 74
        elif kind == "stat":
            w, h = min(cell_w * 0.82, 260), min(cell_h * 0.66, 128)
        elif kind == "note":
            w, h = min(cell_w * 0.96, 470), min(cell_h * 0.88, 230)
        elif kind == "pill":
            w, h = min(cell_w * 0.90, 360), 60
        elif kind == "text":
            w, h = min(cell_w * 0.9, 340), min(cell_h * 0.5, 80)
        else:  # card / concept / note
            w = min(cell_w * 0.94, 360.0)
            h = min(cell_h * 0.66, 128.0)
        if mode == "cascade":
            w = min(cell_w * 0.8, 330.0)
            h = min(cell_h * 0.55, 120.0)
        w = max(70.0, w)
        h = max(48.0, h)
        x = cx - w / 2 + (28 * r if mode == "cascade" else 0)
        y = cy - h / 2 + (26 * r if mode == "cascade" else 0)
        boxes[e.get("id")] = [x, y, w, h]
        if x < ax - 1 or y < ay - 1 or x + w > ax + aw + 1 or y + h > ay + ah + 1:
            notes.append(f"entity {e.get('id')} placed outside its panel body")
    return boxes, notes


def fit_label(label, sublabel, w, h, style, has_icon):
    """Choose label font and lines so the text fits the card body."""
    base = float(style["body_px"])
    small = float(style["small_px"]) * 0.92
    min_px = float(style["min_px"])
    text_w = w - (has_icon and 96 or 34)
    text_h = h - 22
    latin, cjk = style["font_family"], style["cjk_font_family"]
    for px in [base, base - 1, base - 2, base - 3, base - 4]:
        px = max(min_px, px)
        lines = wrap_mixed(label, px, text_w, latin, cjk)
        sub_lines = wrap_mixed(sublabel, small, text_w, latin, cjk) if sublabel else []
        need = len(lines) * px * 1.16 + (len(sub_lines) * small * 1.12 + 5 if sub_lines else 0)
        if need <= text_h:
            return px, lines, small, sub_lines
    # final: keep first lines and ellipsize
    lines = wrap_mixed(label, min_px, text_w, latin, cjk)
    sub_lines = wrap_mixed(sublabel, small, text_w, latin, cjk) if sublabel else []
    max_l = max(1, int(text_h // (min_px * 1.16)))
    if len(lines) > max_l:
        lines = lines[:max_l]
        lines[-1] = lines[-1].rstrip() + "…"
    return min_px, lines, small, sub_lines


def render_entity(canvas, e, box, style):
    x, y, w, h = box
    eid = str(e.get("id") or "entity")
    kind = str(e.get("shape") or "card").lower()
    color_key = str(e.get("color_key") or "")
    palette = style.get("palette") or {}
    accent = e.get("color") or palette.get(color_key) or palette.get("entity") or "#4D6B8A"
    tint = lighten(accent, 0.90)
    ink = "#1B2733"
    latin, cjk = style["font_family"], style["cjk_font_family"]
    base = float(style["body_px"])
    small = float(style["small_px"]) * 0.9
    label = str(e.get("label") or "")
    sublabel = str(e.get("sublabel") or "")
    icon = e.get("icon")
    body = []
    if kind in ("card", "concept"):
        body.append(rounded(x, y, w, h, tint, mix_color(accent, "#FFFFFF", 0.45), 1.5, rx=12))
        if icon:
            tile = min(h - 22, 70)
            body.append(rounded(x + 12, y + (h - tile) / 2, tile, tile, "#FFFFFF", "none", 0, rx=10, opacity=0.86))
            body.append(icon_svg(icon, x + 12 + tile * 0.10, y + (h - tile) / 2 + tile * 0.10,
                                 tile * 0.80, accent, ink, "#FFFFFF"))
        px, lines, sub_px, sub_lines = fit_label(label, sublabel, w, h, style, bool(icon))
        tx = x + (96 if icon else 18)
        ty = y + (h - (len(lines) * px * 1.16 + (len(sub_lines) * sub_px * 1.12 + 5 if sub_lines else 0))) / 2
        body.append(text_block(lines, tx, ty, px, ink, "bold", "start", 1.16, latin, cjk)[0])
        if sub_lines:
            body.append(text_block(sub_lines, tx, ty + len(lines) * px * 1.16 + 5, sub_px,
                                   "#5A6672", "normal", "start", 1.12, latin, cjk)[0])
        if e.get("badge"):
            bx, by = x + w - 22, y + 18
            body.append(f'<circle cx="{fmt(bx)}" cy="{fmt(by)}" r="15" fill="{accent}"/>')
            body.append(text_block([str(e.get("badge"))], bx, by - 10, 17, "#FFFFFF", "bold",
                                   "middle", 1.0, latin, cjk)[0])
    elif kind == "icon":
        img = min(w, h - 62)
        body.append(icon_svg(icon or "protein", x + (w - img) / 2, y, img, accent, ink, tint))
        lines = wrap_mixed(label, base * 0.92, w, latin, cjk, max_lines=3)
        body.append(text_block(lines, x + w / 2, y + img + 8, base * 0.92, ink, "bold",
                               "middle", 1.14, latin, cjk)[0])
        if sublabel:
            sl = wrap_mixed(sublabel, small, w, latin, cjk, max_lines=2)
            body.append(text_block(sl, x + w / 2, y + img + 8 + len(lines) * base * 1.02,
                                   small, "#5A6672", "normal", "middle", 1.1, latin, cjk)[0])
    elif kind == "stat":
        body.append(rounded(x, y, w, h, lighten(accent, 0.86), accent, 2.0, rx=14))
        value = str(e.get("label") or "")
        vpx = min(48.0, h * 0.46)
        body.append(text_block([value], x + w / 2, y + 10, vpx, accent, "bold", "middle", 1.05, latin, cjk)[0])
        if sublabel:
            sl = wrap_mixed(sublabel, small, w - 16, latin, cjk, max_lines=2)
            body.append(text_block(sl, x + w / 2, y + 16 + vpx * 1.05, small, "#44505C",
                                   "normal", "middle", 1.1, latin, cjk)[0])
    elif kind == "pill":
        body.append(pill(x, y, w, h, tint, mix_color(accent, "#FFFFFF", 0.35), rx=h / 2))
        px = base * 0.94
        lines = wrap_mixed(label, px, w - 18, latin, cjk)
        while len(lines) > 1 and px > float(style["min_px"]):
            px -= 1.0
            lines = wrap_mixed(label, px, w - 18, latin, cjk)
        if len(lines) > 2:
            lines = lines[:2]
            lines[-1] = lines[-1].rstrip() + "…"
        ty = y + (h - len(lines) * px * 1.05) / 2
        body.append(text_block(lines, x + w / 2, ty, px, ink, "bold", "middle", 1.05,
                               latin, cjk)[0])
    elif kind == "note":
        body.append(rounded(x, y, w, h, "#FFFDF6", "#E7DFC8", 1.3, rx=10))
        body.append(rounded(x, y + 8, 5, h - 16, accent, "none", 0, rx=2.5))
        px = base * 0.82
        avail_w = w - 34
        avail_h = h - (40 if sublabel else 20)
        while px > float(style["min_px"]):
            lines = wrap_mixed(label, px, avail_w, latin, cjk)
            if len(lines) * px * 1.2 <= avail_h:
                break
            px -= 1.0
        max_l = max(1, int(avail_h // (px * 1.2)))
        lines = wrap_mixed(label, px, avail_w, latin, cjk, max_lines=max_l)
        if len(wrap_mixed(label, px, avail_w, latin, cjk)) > len(lines) and lines:
            lines[-1] = lines[-1].rstrip() + "…"
        body.append(text_block(lines, x + 18, y + 10, px, "#3A3A32", "normal", "start", 1.2, latin, cjk)[0])
        if sublabel:
            body.append(text_block([sublabel], x + 18, y + h - 28, small * 0.82, "#7A7565",
                                   "normal", "start", 1.0, latin, cjk)[0])
    else:  # text
        lines = wrap_mixed(label, base, w, latin, cjk, max_lines=3)
        body.append(text_block(lines, x, y, base, ink, "normal", "start", 1.18, latin, cjk)[0])
    canvas.add("layer-entities", group(f"entity-{eid}", "".join(body), "entity", e.get("source"),
                                       extra=f'data-role="{escape_xml(str(e.get("role") or "entity"))}"'))


def entity_boxes(panel, body, style):
    ents = panel.get("entities") or []
    boxes = {}
    explicit = any(e.get("box") for e in ents)
    if explicit:
        for e in ents:
            b = e.get("box")
            if isinstance(b, list) and len(b) == 4:
                fx, fy, fw, fh = [float(v) for v in b]
                boxes[e.get("id")] = [body[0] + fx * body[2], body[1] + fy * body[3],
                                      fw * body[2], fh * body[3]]
        rest = [e for e in ents if e.get("id") not in boxes]
        if rest:
            auto, notes = auto_boxes(rest, body, panel.get("layout") or "auto")
            boxes.update(auto)
        return boxes, []
    return auto_boxes(ents, body, panel.get("layout") or "auto")


# ---------------------------------------------------------------- relations ----
def _anchor(box, other):
    x, y, w, h = box
    ox, oy = other[0] + other[2] / 2, other[1] + other[3] / 2
    cx, cy = x + w / 2, y + h / 2
    dx, dy = ox - cx, oy - cy
    if abs(dx) > abs(dy) * 1.1:
        if dx >= 0:
            return (x + w, cy), (1.0, 0.0)
        return (x, cy), (-1.0, 0.0)
    if dy >= 0:
        return (cx, y + h), (0.0, 1.0)
    return (cx, y), (0.0, -1.0)


def route_relation(src_box, dst_box, src_id, dst_id, cross_area=None):
    """Return (d, end_point_angle, start_point_angle, label_point)."""
    if cross_area is not None:
        # Cross-panel relations leave the source through the nearest side gutter,
        # run below the panels, and enter the target from below. This keeps the
        # line out of unrelated cards and panel text.
        ax, ay, aw, ah = cross_area["area"]
        src_rect = cross_area.get("src_rect") or src_box
        dst_rect = cross_area.get("dst_rect") or dst_box
        yg = ay + ah + 6
        scx = src_box[0] + src_box[2] / 2
        scy = src_box[1] + src_box[3] / 2
        dcx = dst_box[0] + dst_box[2] / 2
        if scx < dst_rect[0]:
            gx = src_rect[0] + src_rect[2] + 13
            sx, sy = src_box[0] + src_box[2], scy
        else:
            gx = src_rect[0] - 13
            sx, sy = src_box[0], scy
        ex = dcx
        ey = dst_box[1] + dst_box[3]
        d = (f"M{fmt(sx)},{fmt(sy)} L{fmt(gx)},{fmt(sy)} L{fmt(gx)},{fmt(yg)} "
             f"L{fmt(ex)},{fmt(yg)} L{fmt(ex)},{fmt(ey)}")
        return d, (ex, ey, -math.pi / 2), None, ((gx + ex) / 2, yg - 2)
    (sx, sy), (sdx, sdy) = _anchor(src_box, dst_box)
    (ex, ey), (edx, edy) = _anchor(dst_box, src_box)
    # if target is above/left and boxes overlap in the other axis, route around
    vertical = abs(sdy) > 0 or abs(edy) > 0
    if src_id == dst_id:
        x, y, w, h = src_box
        p0 = (x + w, y + h * 0.30)
        p1 = (x + w + 70, y + h * 0.10)
        p2 = (x + w + 70, y + h * 0.90)
        p3 = (x + w, y + h * 0.70)
        pts = cubic_points(p0, p1, p2, p3)
        ang = math.atan2(pts[-1][1] - pts[-2][1], pts[-1][0] - pts[-2][0])
        return bezier_d(p0, p1, p2, p3), (pts[-1][0], pts[-1][1], ang), None, pts[len(pts) // 2]
    dist = math.hypot(ex - sx, ey - sy)
    k = min(90.0, max(24.0, dist * 0.38))
    p0 = (sx, sy)
    p3 = (ex, ey)
    p1 = (sx + sdx * k, sy + sdy * k)
    p2 = (ex + edx * k, ey + edy * k)
    pts = cubic_points(p0, p1, p2, p3)
    ang = math.atan2(pts[-1][1] - pts[-2][1], pts[-1][0] - pts[-2][0])
    mid = pts[len(pts) // 2]
    return bezier_d(p0, p1, p2, p3), (ex, ey, ang), (sx, sy, math.atan2(sy - p1[1], sx - p1[0])), mid


def render_relation(canvas, r, boxes, style, panel_id="", cross_area=None):
    rid = str(r.get("id") or "rel")
    a, b = r.get("from"), r.get("to")
    if a not in boxes or b not in boxes:
        return f"relation {rid}: endpoint {a!r}->{b!r} missing"
    kind = str(r.get("kind") or "flow").lower()
    color = r.get("color") or KIND_COLORS.get(kind, "#4D4D4D")
    dash = r.get("dash")
    if r.get("dashed") or dash is None and (r.get("style") == "dashed" or r.get("confidence") in ("low", "uncertain") or r.get("status") in ("inferred", "unknown")):
        dash = "7 6"
    width = float(r.get("width") or 3.0)
    d, end, start, label_pt = route_relation(boxes[a], boxes[b], a, b, cross_area)
    head = BADGE_STYLE.get(kind, "filled")
    if cross_area is not None and not dash:
        dash = "9 7"
    svg = [path(d, stroke=color, fill="none", sw=width, dash=dash, opacity=0.82)]
    if head != "none":
        svg.append(arrow_head(end[0], end[1], end[2], color, 13.5 if head == "filled" else 12, head))
    if kind == "phosphorylation":
        mx, my = label_pt
        svg.append(f'<circle cx="{fmt(mx)}" cy="{fmt(my)}" r="11" fill="#FFFFFF" stroke="{color}" stroke-width="2"/>')
        svg.append(text_block(["P"], mx, my - 9, 16, color, "bold", "middle", 1.0,
                              style["font_family"], style["cjk_font_family"])[0])
    label = str(r.get("label") or "").strip()
    standard_kinds = {"activation", "inhibition", "binding", "phosphorylation",
                      "ubiquitination", "transport", "conversion", "containment",
                      "association"}
    if label and (kind in standard_kinds) and not r.get("show_label"):
        label = ""  # the glyph + page legend carry standard semantics; avoids crowding
    if label:
        px = float(style["small_px"]) * 0.88
        lines = wrap_mixed(label, px, 220, style["font_family"], style["cjk_font_family"], max_lines=2)
        tw = max(measure_mixed(l, px, style["font_family"], style["cjk_font_family"]) for l in lines)
        th = len(lines) * px * 1.12
        mx, my = label_pt
        bx = mx - tw / 2 - 6
        by = my - th / 2 - 4

        def _hits(rect, box):
            x, y, w, h = box
            return not (rect[0] + rect[2] <= x or x + w <= rect[0]
                        or rect[1] + rect[3] <= y or y + h <= rect[1])

        placed = False
        for dx, dy in ((0, 0), (16, 0), (-16, 0), (0, -th - 16), (0, th + 16),
                       (tw / 2 + 18, -th / 2), (-tw / 2 - 18, -th / 2)):
            rect = [bx + dx, by + dy, tw + 12, th + 8]
            if not _hits(rect, boxes[a]) and not _hits(rect, boxes[b]):
                bx, by = bx + dx, by + dy
                placed = True
                break
        if placed:
            svg.append(rounded(bx, by, tw + 12, th + 8, "#FFFFFF", mix_color(color, "#FFFFFF", 0.62), 1.0, rx=6, opacity=0.96))
            svg.append(text_block(lines, bx + 6, by + 4, px, "#33404C", "bold", "start", 1.12,
                                  style["font_family"], style["cjk_font_family"])[0])
    if r.get("badge"):
        mx, my = label_pt
        svg.append(f'<circle cx="{fmt(mx + 30)}" cy="{fmt(my - 18)}" r="10" fill="{color}"/>')
        svg.append(text_block([str(r.get("badge"))], mx + 30, my - 27, 12, "#FFFFFF", "bold",
                              "middle", 1.0, style["font_family"], style["cjk_font_family"])[0])
    src = r.get("source") or {"status": r.get("status") or "reported"}
    canvas.add("layer-relations", group(f"rel-{rid}", "".join(svg), "relation", src,
                                        extra=f'data-kind="{escape_xml(kind)}"'))
    return None


# -------------------------------------------------------------------- footer ----
def collect_source_note(spec):
    docs = []
    def walk(obj):
        if isinstance(obj, dict):
            d = obj.get("doc")
            if isinstance(d, str) and d not in docs:
                docs.append(d)
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    walk(spec)
    return docs


def render_footer(canvas, spec, style, W, H, margin, hdr_hash):
    footer_h = float((spec.get("footer") or {}).get("height_px", 66))
    y = H - margin - footer_h
    latin, cjk = style["font_family"], style["cjk_font_family"]
    tiny = float(style["small_px"]) * 0.80
    canvas.add("layer-footer", line(margin, y, W - margin, y, "#DCE3EC", 1.2))
    docs = collect_source_note(spec)
    src = "Sources: " + (", ".join(docs[:4]) if docs else "see provenance.json")
    if len(docs) > 4:
        src += f" (+{len(docs) - 4} more)"
    canvas.add("layer-footer", text_block([src], margin, y + 12, tiny, "#68757F",
                                          "normal", "start", 1.1, latin, cjk)[0])
    note = (spec.get("footer") or {}).get("source_note")
    if note:
        canvas.add("layer-footer", text_block([str(note)], margin, y + 12 + tiny * 1.18,
                                              tiny * 0.94, "#8A97A6", "normal", "start", 1.1,
                                              latin, cjk)[0])
    scale = (spec.get("footer") or {}).get("scale_bar")
    rx = W - margin
    canvas.add("layer-footer", text_block([f"editable source: figure.svg · spec {hdr_hash[:10]}"],
                                          rx, y + 12, tiny, "#8A97A6", "normal", "end", 1.1,
                                          latin, cjk)[0])
    if isinstance(scale, dict):
        val = scale.get("value")
        unit = scale.get("unit") or ""
        bar_px = float(scale.get("px") or 110)
        bx0 = rx - bar_px
        by = y + 12 + tiny * 1.9
        canvas.add("layer-footer", line(bx0, by, bx0 + bar_px, by, "#4A5562", 3.0))
        for xx in (bx0, bx0 + bar_px / 2, bx0 + bar_px):
            canvas.add("layer-footer", line(xx, by - 5, xx, by + 5, "#4A5562", 2.2))
        canvas.add("layer-footer", text_block([f"{val} {unit}".strip()], bx0 + bar_px / 2,
                                              by + 7, tiny * 0.92, "#4A5562", "normal", "middle",
                                              1.0, latin, cjk)[0])
    if spec.get("caption", {}).get("text"):
        cap = str(spec["caption"]["text"])
        cap_px = float(style["small_px"]) * 0.86
        lines = wrap_mixed(cap, cap_px, W - 2 * margin, latin, cjk, max_lines=2)
        canvas.add("layer-footer", text_block(lines, margin, y + 12 + tiny * 1.18, cap_px,
                                              "#8A97A6", "normal", "start", 1.1, latin, cjk)[0])


def render_transitions(canvas, rects, spec, style):
    layout = spec.get("layout") or {}
    if layout.get("transitions") is False:
        return
    tr = spec.get("transitions") or []
    for i in range(len(rects) - 1):
        a, b = rects[i], rects[i + 1]
        if abs(a[1] - b[1]) > 4:  # only same-row panels
            continue
        gap = b[0] - (a[0] + a[2])
        if gap < 8:
            continue
        y = a[1] + a[3] * 0.42
        x0 = a[0] + a[2] + gap * 0.22
        x1 = b[0] - gap * 0.22
        color = "#9AA6B2"
        canvas.add("layer-relations", path(f"M{fmt(x0)},{fmt(y)} L{fmt(x1 - 2)},{fmt(y)}",
                                           stroke=color, fill="none", sw=3.0))
        canvas.add("layer-relations", arrow_head(x1, y, 0, color, 11))
        if i < len(tr) and isinstance(tr[i], dict) and tr[i].get("label"):
            lab = str(tr[i]["label"])
            px = float(style["small_px"]) * 0.8
            canvas.add("layer-relations", text_block([lab], (x0 + x1) / 2, y - px - 8, px,
                                                      "#8A97A6", "normal", "middle", 1.0,
                                                      style["font_family"], style["cjk_font_family"])[0])


# --------------------------------------------------------------- composition ----
def compose(spec, style, fonts):
    canvas_cfg = spec.get("canvas") or {}
    W = float(canvas_cfg.get("width") or 2100)
    H = float(canvas_cfg.get("height") or 1400)
    bg = canvas_cfg.get("background") or "#FFFFFF"
    canvas = Canvas(W, H, bg)
    canvas.add("layer-background", f'<rect x="0" y="0" width="{fmt(W)}" height="{fmt(H)}" fill="{bg}"/>')
    layout = spec.get("layout") or {}
    margin = float(layout.get("margin_px", 46))
    hdr = compute_header(spec, style)
    items = legend_items(spec, style)
    leg = legend_layout(items, W, margin, style)
    footer_h = float((spec.get("footer") or {}).get("height_px", 66))
    caption_h = 0.0
    if (spec.get("caption") or {}).get("text"):
        caption_h = float(style["small_px"]) * 1.1
    body_top = hdr["height"] + margin + 10
    body_bottom = H - margin - footer_h - leg["height"] - caption_h - 8
    body_h = max(180.0, body_bottom - body_top)
    area = [margin, body_top, W - 2 * margin, body_h]
    rects, tpl = compute_panels(spec, area)
    panels = spec.get("panels") or []
    render_header(canvas, spec, hdr, W)
    reports = {"text_overflow": [], "layout_issues": [], "panels": [], "entities": 0, "relations": 0}
    # ---- pass 1: panel shells, entity boxes and chart areas ----
    panel_meta = []
    all_boxes = {}
    for i, (panel, rect) in enumerate(zip(panels, rects)):
        meta = render_panel_shell(canvas, panel, rect, style, i)
        body = meta["body"]
        chart = panel.get("chart")
        if chart:
            chart_h = max(220.0, body[3] * (0.60 if panel.get("entities") else 0.98))
            ent_area = [body[0], body[1], body[2], max(80.0, body[3] - chart_h - 14)]
            chart_rect = [body[0], body[1] + body[3] - chart_h, body[2], chart_h]
            boxes, notes = entity_boxes(panel, ent_area, style) if panel.get("entities") else ({}, [])
        else:
            boxes, notes = entity_boxes(panel, body, style)
            chart_rect = None
        reports["layout_issues"].extend(notes)
        all_boxes.update(boxes)
        panel_meta.append({"panel": panel, "rect": rect, "meta": meta, "body": body,
                           "boxes": boxes, "chart_rect": chart_rect, "index": i})
    # ---- pass 2: relations (incl. cross-panel) then entities, notes and charts ----
    entity_panel = {}
    for pm in panel_meta:
        for e in pm["panel"].get("entities") or []:
            entity_panel[e.get("id")] = pm["panel"].get("id")
    for pm in panel_meta:
        panel, boxes = pm["panel"], pm["boxes"]
        for r in panel.get("relations") or []:
            src_pid = entity_panel.get(r.get("from"))
            dst_pid = entity_panel.get(r.get("to"))
            cross = None
            if src_pid != dst_pid:
                rect_of = {pm["panel"].get("id"): pm["rect"] for pm in panel_meta}
                cross = {"area": area, "src_rect": rect_of.get(src_pid), "dst_rect": rect_of.get(dst_pid)}
            err = render_relation(canvas, r, all_boxes, style, panel.get("id", ""), cross)
            if err:
                reports["layout_issues"].append(err)
            else:
                reports["relations"] += 1
    for pm in panel_meta:
        panel, body, boxes = pm["panel"], pm["body"], pm["boxes"]
        meta = pm["meta"]
        for e in panel.get("entities") or []:
            if e.get("id") not in boxes:
                continue
            render_entity(canvas, e, boxes[e.get("id")], style)
            reports["entities"] += 1
        for n in panel.get("notes") or []:
            nb = n.get("box")
            if isinstance(nb, list) and len(nb) == 4:
                nx = body[0] + float(nb[0]) * body[2]
                ny = body[1] + float(nb[1]) * body[3]
                nw = float(nb[2]) * body[2]
                nh = float(nb[3]) * body[3]
            else:
                nx, ny = body[0] + 6, body[1] + body[3] - 56
                nw, nh = body[2] - 12, 50
            render_entity(canvas, {"id": n.get("id") or f"note-{pm['index']}", "label": n.get("text") or "",
                                   "sublabel": n.get("sublabel") or "", "shape": "note",
                                   "color": meta["accent"], "source": n.get("source")}, [nx, ny, nw, nh], style)
        chart = panel.get("chart")
        if chart and pm["chart_rect"]:
            res = draw_chart(chart, pm["chart_rect"], style, f"chart-{panel.get('id') or pm['index']}")
            canvas.add("layer-charts", group(f"chart-{panel.get('id') or pm['index']}", "".join(res.svg),
                                             "chart", chart.get("source")))
            reports["text_overflow"].extend(f"{panel.get('id')}: {w}" for w in res.warnings)
    reports["panels"] = [{"id": p.get("id"), "role": p.get("role"),
                          "entities": len(p.get("entities") or []),
                          "relations": len(p.get("relations") or []),
                          "has_chart": bool(p.get("chart"))} for p in panels]
    render_transitions(canvas, rects, spec, style)
    # global legend
    if items:
        legend_y = H - margin - footer_h - leg["height"] + 2
        render_legend(canvas, [margin, legend_y, W - 2 * margin, leg["height"]], items, style)
    h = spec_hash(spec)
    render_footer(canvas, spec, style, W, H, margin, h)
    metadata = {
        "figure_id": spec.get("figure_id"), "kind": spec.get("kind") or "graphical_abstract",
        "case_id": spec.get("case_id"), "spec_sha256": h,
        "title": spec.get("title"), "headline": spec.get("headline"),
        "generator": "editable-graphical-abstract skill 1.0",
        "elements": [
            {"id": e.get("id"), "type": "entity", "role": e.get("role"), "source": e.get("source")}
            for p in panels for e in (p.get("entities") or [])
        ] + [
            {"id": r.get("id"), "type": "relation", "kind": r.get("kind"), "source": r.get("source")}
            for p in panels for r in (p.get("relations") or [])
        ],
    }
    svg = canvas.render(metadata, fonts)
    return svg, {"canvas": [W, H], "header_height": hdr["height"], "footer_height": footer_h,
                 "legend_height": leg["height"], "template": tpl, **reports,
                 "legend_items": len(items), "spec_sha256": h}


# -------------------------------------------------------------------- exports ----
def export_png(svg_path, png_path, W, H, dpi):
    attempts = []
    # cairosvg
    try:
        import cairosvg
        cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), dpi=dpi)
        attempts.append({"backend": "cairosvg", "ok": png_path.is_file()})
    except Exception as e:
        attempts.append({"backend": "cairosvg", "ok": False, "error": f"{type(e).__name__}: {e}"})
    if not (png_path.is_file() and png_size(png_path)):
        if which("rsvg-convert"):
            rc, out, err = run_cmd(["rsvg-convert", "-w", str(int(round(W))), "-h", str(int(round(H))),
                                    "-o", str(png_path), str(svg_path)])
            attempts.append({"backend": "rsvg-convert", "ok": rc == 0 and png_path.is_file(),
                             "error": err[-300:] if rc else ""})
        if not (png_path.is_file() and png_size(png_path)) and which("inkscape"):
            rc, out, err = run_cmd(["inkscape", str(svg_path), "--export-type=png",
                                    f"--export-filename={png_path}", f"--export-dpi={dpi}"])
            attempts.append({"backend": "inkscape", "ok": rc == 0 and png_path.is_file(),
                             "error": err[-300:] if rc else ""})
    if not (png_path.is_file() and png_size(png_path)):
        if which("soffice"):
            rc, out, err = run_cmd(["soffice", "-env:UserInstallation=file:///tmp/lo_profile_ga",
                                    "--headless", "--convert-to", "png",
                                    "--outdir", str(png_path.parent), str(svg_path)], 180)
            cand = png_path.parent / (svg_path.stem + ".png")
            if cand.is_file() and cand != png_path:
                shutil.move(str(cand), str(png_path))
            attempts.append({"backend": "libreoffice", "ok": rc == 0 and png_path.is_file(),
                             "error": err[-300:] if rc else ""})
    if not (png_path.is_file() and png_size(png_path)):
        try:
            import fitz  # PyMuPDF: native SVG renderer fallback
            doc = fitz.open(str(svg_path))
            page = doc[0]
            pix = page.get_pixmap(dpi=dpi)
            pix.save(str(png_path))
            doc.close()
            attempts.append({"backend": "pymupdf", "ok": png_path.is_file()})
        except Exception as e:
            attempts.append({"backend": "pymupdf", "ok": False,
                             "error": f"{type(e).__name__}: {e}"})
    if png_path.is_file():
        ensure_png_dpi(png_path, dpi)
    return attempts


def export_pdf(svg_path, pdf_path):
    attempts = []
    try:
        import cairosvg
        cairosvg.svg2pdf(url=str(svg_path), write_to=str(pdf_path))
        attempts.append({"backend": "cairosvg", "ok": pdf_path.is_file()})
    except Exception as e:
        attempts.append({"backend": "cairosvg", "ok": False, "error": f"{type(e).__name__}: {e}"})
    if not (pdf_path.is_file() and pdf_path.read_bytes()[:5] == b"%PDF-"):
        if which("rsvg-convert"):
            rc, out, err = run_cmd(["rsvg-convert", "-f", "pdf", "-o", str(pdf_path), str(svg_path)])
            attempts.append({"backend": "rsvg-convert", "ok": rc == 0 and pdf_path.is_file(),
                             "error": err[-300:] if rc else ""})
        if not (pdf_path.is_file() and pdf_path.read_bytes()[:5] == b"%PDF-") and which("inkscape"):
            rc, out, err = run_cmd(["inkscape", str(svg_path), "--export-type=pdf",
                                    f"--export-filename={pdf_path}"])
            attempts.append({"backend": "inkscape", "ok": rc == 0 and pdf_path.is_file(),
                             "error": err[-300:] if rc else ""})
        if not (pdf_path.is_file() and pdf_path.read_bytes()[:5] == b"%PDF-") and which("soffice"):
            rc, out, err = run_cmd(["soffice", "-env:UserInstallation=file:///tmp/lo_profile_ga",
                                    "--headless", "--convert-to", "pdf",
                                    "--outdir", str(pdf_path.parent), str(svg_path)], 180)
            cand = pdf_path.parent / (svg_path.stem + ".pdf")
            if cand.is_file() and cand != pdf_path:
                shutil.move(str(cand), str(pdf_path))
            attempts.append({"backend": "libreoffice", "ok": rc == 0 and pdf_path.is_file(),
                             "error": err[-300:] if rc else ""})
    if not (pdf_path.is_file() and pdf_path.read_bytes()[:5] == b"%PDF-"):
        try:
            import fitz  # PyMuPDF native SVG -> PDF fallback
            doc = fitz.open(str(svg_path))
            pdf_bytes = doc.convert_to_pdf()
            doc.close()
            pdf_path.write_bytes(pdf_bytes)
            attempts.append({"backend": "pymupdf", "ok": pdf_path.is_file()})
        except Exception as e:
            attempts.append({"backend": "pymupdf", "ok": False,
                             "error": f"{type(e).__name__}: {e}"})
    return attempts


def inspect_pdf(pdf_path):
    info = {"bytes": pdf_path.stat().st_size if pdf_path.is_file() else 0,
            "header_ok": False, "fonts_embedded": False, "text_extractable": False,
            "page_size_pt": None, "fonts": [], "text_chars": 0}
    if not pdf_path.is_file():
        return info
    data = pdf_path.read_bytes()
    info["header_ok"] = data[:5] == b"%PDF-"
    info["fonts_embedded"] = any(t in data for t in (b"/FontFile", b"/FontFile2", b"/FontFile3"))
    if which("pdfinfo"):
        rc, out, _ = run_cmd(["pdfinfo", str(pdf_path)], 30)
        if rc == 0:
            for ln in out.splitlines():
                if ln.lower().startswith("page size:"):
                    m = re.search(r"([\d.]+)\s*x\s*([\d.]+)", ln)
                    if m:
                        info["page_size_pt"] = [float(m.group(1)), float(m.group(2))]
    if which("pdffonts"):
        rc, out, _ = run_cmd(["pdffonts", str(pdf_path)], 30)
        if rc == 0:
            fonts = []
            for ln in out.splitlines()[2:]:
                parts = ln.split()
                if parts:
                    emb = parts[-5] if len(parts) >= 6 else ""
                    fonts.append({"name": parts[0], "embedded": emb == "yes"})
            info["fonts"] = fonts
    if which("pdftotext"):
        rc, out, _ = run_cmd(["pdftotext", str(pdf_path), "-"], 30)
        if rc == 0:
            info["text_chars"] = len(out.strip())
            info["text_extractable"] = len(out.strip()) > 0
    return info


def build_metadata_report(spec, style, fonts, layout, exports, out_dir, dpi):
    return {
        "created_at": now_utc_iso(),
        "schema_version": SCHEMA_VERSION,
        "figure_id": spec.get("figure_id"),
        "kind": spec.get("kind") or "graphical_abstract",
        "spec_sha256": layout.get("spec_sha256"),
        "canvas_px": layout.get("canvas"),
        "dpi": dpi,
        "template": layout.get("template"),
        "fonts": {"latin": fonts.get("latin_family"), "cjk": fonts.get("cjk_family"),
                  "resolved": fonts.get("resolved"), "warnings": fonts.get("warnings", [])},
        "style": {k: style.get(k) for k in ("title_px", "headline_px", "panel_title_px",
                                            "body_px", "small_px", "min_px")},
        "layout": {"header_height": layout.get("header_height"),
                   "footer_height": layout.get("footer_height"),
                   "legend_height": layout.get("legend_height"),
                   "panels": layout.get("panels")},
        "counts": {"panels": len(layout.get("panels") or []),
                   "entities": layout.get("entities"),
                   "relations": layout.get("relations"),
                   "legend_items": layout.get("legend_items")},
        "text_overflow": layout.get("text_overflow", []),
        "layout_issues": layout.get("layout_issues", []),
        "exports": exports,
    }


def build(spec_path, out_dir, dpi=300, formats=("svg", "png", "pdf"), prefix="figure"):
    spec = read_json(spec_path)
    style = style_defaults(spec.get("style") or {})
    fonts = discover_fonts(style)
    svg, layout = compose(spec, style, fonts)
    out = ensure_dir(out_dir)
    svg_path = out / f"{prefix}.svg"
    svg_path.write_text(svg, encoding="utf-8")
    exports = {"svg": {"path": svg_path.name, "bytes": svg_path.stat().st_size,
                       "sha256": sha256_file(svg_path), "text_elements": svg.count("<text")}}
    if "png" in formats:
        png_path = out / f"{prefix}.png"
        attempts = export_png(svg_path, png_path, layout["canvas"][0], layout["canvas"][1], dpi)
        size = png_size(png_path) if png_path.is_file() else None
        exports["png"] = {"path": png_path.name if png_path.is_file() else None,
                          "bytes": png_path.stat().st_size if png_path.is_file() else 0,
                          "dpi": png_dpi(png_path) if png_path.is_file() else None,
                          "pixels": size, "attempts": attempts,
                          "sha256": sha256_file(png_path) if png_path.is_file() else None,
                          "ok": bool(size and size[0] >= layout["canvas"][0] * 0.98)}
    if "pdf" in formats:
        pdf_path = out / f"{prefix}.pdf"
        attempts = export_pdf(svg_path, pdf_path)
        pdf_info = inspect_pdf(pdf_path)
        pdf_info["path"] = pdf_path.name if pdf_path.is_file() else None
        pdf_info["attempts"] = attempts
        pdf_info["sha256"] = sha256_file(pdf_path) if pdf_path.is_file() else None
        exports["pdf"] = pdf_info
    report = build_metadata_report(spec, style, fonts, layout, exports, out, dpi)
    report["files"] = {k: (v.get("path") if isinstance(v, dict) else v) for k, v in exports.items()}
    write_json(out / "render_report.json", report)
    return {"ok": True, "svg": str(svg_path), "report": str(out / "render_report.json"),
            "exports": exports, "layout": {k: layout.get(k) for k in
                                           ("entities", "relations", "text_overflow", "layout_issues")}}


def convert_existing(svg_path, out_dir, dpi=300, formats=("png", "pdf"), prefix="figure"):
    """Convert an existing (possibly edited) SVG without re-rendering it."""
    svg_path = Path(svg_path)
    out = ensure_dir(out_dir)
    exports = {"svg": {"path": svg_path.name, "bytes": svg_path.stat().st_size,
                       "sha256": sha256_file(svg_path), "text_elements": svg_path.read_text(errors="replace").count("<text")}}
    W, H = 2100, 1400
    try:
        svg_txt = svg_path.read_text(encoding="utf-8", errors="replace")[:4000]
        m = re.search(r'viewBox="[\d.\-]+[ ,]+[\d.\-]+[ ,]+([\d.]+)[ ,]+([\d.]+)"', svg_txt)
        if m:
            W, H = float(m.group(1)), float(m.group(2))
        else:
            mw = re.search(r'width="([\d.]+)', svg_txt)
            mh = re.search(r'height="([\d.]+)', svg_txt)
            if mw and mh:
                W, H = float(mw.group(1)), float(mh.group(1))
    except Exception:
        pass
    if "png" in formats:
        png_path = out / f"{prefix}.png"
        attempts = export_png(svg_path, png_path, W, H, dpi)
        size = png_size(png_path) if png_path.is_file() else None
        exports["png"] = {"path": png_path.name, "bytes": png_path.stat().st_size if png_path.is_file() else 0,
                          "dpi": png_dpi(png_path) if png_path.is_file() else None, "pixels": size,
                          "attempts": attempts, "ok": bool(size)}
    if "pdf" in formats:
        pdf_path = out / f"{prefix}.pdf"
        attempts = export_pdf(svg_path, pdf_path)
        info = inspect_pdf(pdf_path)
        info["attempts"] = attempts
        exports["pdf"] = info
    write_json(out / "render_report.json", {"created_at": now_utc_iso(), "mode": "convert-existing",
                                            "source_svg": str(svg_path), "dpi": dpi,
                                            "exports": exports})
    return {"ok": True, "exports": exports}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec")
    ap.add_argument("--from-svg")
    ap.add_argument("--out", required=True)
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--formats", default="svg,png,pdf")
    ap.add_argument("--prefix", default="figure")
    args = ap.parse_args()
    formats = tuple(f.strip().lower() for f in args.formats.split(",") if f.strip())
    if args.from_svg:
        res = convert_existing(Path(args.from_svg), args.out, args.dpi, formats, args.prefix)
    elif args.spec:
        res = build(Path(args.spec), args.out, args.dpi, formats, args.prefix)
    else:
        ap.error("one of --spec or --from-svg is required")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    exports = res.get("exports") or {}
    if "png" in formats and not (exports.get("png") or {}).get("ok"):
        return 3
    if "pdf" in formats and not (exports.get("pdf") or {}).get("header_ok"):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
