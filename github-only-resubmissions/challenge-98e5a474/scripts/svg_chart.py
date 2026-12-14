#!/usr/bin/env python3
"""Dependency-free native SVG chart renderer (fallback when matplotlib is absent).

Produces a real data chart - axes with ticks, gridlines, bars/lines/scatter,
legend generated from the same series list as the data, axis units, and
optional value labels - as layered SVG with stable ids and selectable text.
PNG (>= requested DPI) and PDF are produced through cairosvg when available.

The renderer never invents data: every series comes from the spec, and every
series carries its own colour so the legend and the plot cannot drift apart.

Entry point: render_chart_svg(spec, out_dir, formats=("svg","png","pdf"), dpi=300)
"""
from __future__ import annotations

import math
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ensure_dir, now_utc_iso, text_width_units

DEFAULT_COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
                  "#8c564b", "#e377c2", "#17becf", "#7f7f7f", "#bcbd22"]


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _px(v):
    return f"{float(v):.2f}".rstrip("0").rstrip(".")


def _fmt_num(v):
    if v is None:
        return ""
    if abs(v) >= 1000:
        return f"{v:.4g}"
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.4g}"


def nice_ticks(lo, hi, target=6):
    """Return (tick_values, step) covering [lo, hi] with a 1/2/5*10^k step."""
    if not math.isfinite(lo) or not math.isfinite(hi):
        return [0.0, 1.0], 1.0
    if hi < lo:
        lo, hi = hi, lo
    if hi == lo:
        pad = abs(hi) * 0.1 or 1.0
        lo, hi = lo - pad, hi + pad
    raw = (hi - lo) / max(1, target)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    norm = raw / mag
    if norm <= 1:
        step = 1 * mag
    elif norm <= 2:
        step = 2 * mag
    elif norm <= 2.5:
        step = 2.5 * mag
    elif norm <= 5:
        step = 5 * mag
    else:
        step = 10 * mag
    start = math.floor(lo / step) * step
    end = math.ceil(hi / step) * step
    vals = []
    v = start
    for _ in range(1000):
        if v > end + step * 0.5:
            break
        vals.append(round(v, 12))
        v += step
    return vals, step


def ensure_png_dpi(path, dpi):
    """Insert or replace the PNG pHYs chunk so converters keep the DPI metadata."""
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


def render_chart_svg(spec, out_dir, formats=("svg", "png", "pdf"), dpi=300):
    """Render a chart spec to figure.svg / figure.png / figure.pdf."""
    ensure_dir(out_dir)
    st = spec.get("style") or {}
    canvas = spec.get("canvas") or {}
    data = spec.get("data") or {}
    ch = spec.get("chart") or {}
    series = list(data.get("series") or [])
    cats = list(data.get("categories") or [])
    title = str(spec.get("title") or "")
    warnings = []
    if not series:
        warnings.append("chart spec has no data series")
    # Normalise colours so legend and plot use the same literal.
    for i, s in enumerate(series):
        s["_color"] = s.get("color") or DEFAULT_COLORS[i % len(DEFAULT_COLORS)]
        s["_name"] = str(s.get("name") or f"series {i + 1}")

    W = float(canvas.get("width", 1200))
    H = float(canvas.get("height", 800))
    upi = float(canvas.get("units_per_inch", 100))
    bg = canvas.get("background", "#FFFFFF")
    fs = float(st.get("base_font_size", 18))
    title_fs = float(st.get("title_font_size", 26))
    legend_fs = float(st.get("legend_font_size", fs * 0.85))
    fam = esc(st.get("font_family") or "DejaVu Sans, Noto Sans CJK SC, sans-serif")
    ctype = str(ch.get("type") or "bar")

    # ---- data extents -----------------------------------------------------
    numeric = []
    for s in series:
        for v in (s.get("values") or []):
            if isinstance(v, (list, tuple)) and len(v) >= 2:
                try:
                    numeric.append(float(v[1]))
                except Exception:
                    pass
            elif isinstance(v, (int, float)) and math.isfinite(float(v)):
                numeric.append(float(v))
    y_lo = min(numeric) if numeric else 0.0
    y_hi = max(numeric) if numeric else 1.0
    if ctype.startswith("bar") and y_lo > 0:
        y_lo = 0.0
    if y_hi == y_lo:
        y_hi = y_lo + (abs(y_lo) * 0.2 or 1.0)
    pad = (y_hi - y_lo) * 0.08
    y_lo -= pad
    y_hi += pad
    if ch.get("y_min") is not None:
        y_lo = float(ch["y_min"])
    if ch.get("y_max") is not None:
        y_hi = float(ch["y_max"])
    ticks, step = nice_ticks(y_lo, y_hi, int(ch.get("y_ticks") or 6))
    y_lo = min(y_lo, ticks[0])
    y_hi = max(y_hi, ticks[-1])

    # ---- margins ----------------------------------------------------------
    m_l = max(96.0, fs * 4.6)
    m_r = 40.0
    m_t = (title_fs * 2.2 if title else 28.0)
    m_b = max(96.0, fs * 3.4)
    px0, py0 = m_l, m_t
    px1, py1 = W - m_r, H - m_b
    pw, ph = max(10.0, px1 - px0), max(10.0, py1 - py0)

    def sx(fx):
        return px0 + fx * pw

    def sy(v):
        return py1 - (float(v) - y_lo) / (y_hi - y_lo) * ph

    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<svg xmlns="http://www.w3.org/2000/svg" width="{_px(W)}" height="{_px(H)}" '
             f'viewBox="0 0 {_px(W)} {_px(H)}" version="1.1">',
             f'<rect x="0" y="0" width="{_px(W)}" height="{_px(H)}" fill="{esc(bg)}"/>']

    if title:
        parts.append(f'<g id="layer-title"><text id="layer-title__title" x="{_px(W / 2)}" '
                     f'y="{_px(title_fs * 1.25)}" font-family="{fam}" '
                     f'font-size="{_px(title_fs)}" font-weight="bold" text-anchor="middle" '
                     f'fill="#111111">{esc(title)}</text></g>')

    # ---- axes and grid ----------------------------------------------------
    ax = ['<g id="layer-main__axes">']
    ax.append(f'<rect id="layer-main__plot-area" x="{_px(px0)}" y="{_px(py0)}" '
              f'width="{_px(pw)}" height="{_px(ph)}" fill="none" stroke="#333333" stroke-width="1.2"/>')
    if ch.get("grid", True):
        for i, tv in enumerate(ticks):
            yy = sy(tv)
            ax.append(f'<line id="layer-main__gridline-{i}" x1="{_px(px0)}" y1="{_px(yy)}" '
                      f'x2="{_px(px1)}" y2="{_px(yy)}" stroke="#E3E3E3" stroke-width="0.8"/>')
    for i, tv in enumerate(ticks):
        yy = sy(tv)
        ax.append(f'<line id="layer-main__ytick-{i}" x1="{_px(px0 - 6)}" y1="{_px(yy)}" '
                  f'x2="{_px(px0)}" y2="{_px(yy)}" stroke="#333333" stroke-width="1"/>')
        ax.append(f'<text id="layer-main__ytick-label-{i}" x="{_px(px0 - 10)}" y="{_px(yy)}" '
                  f'font-family="{fam}" font-size="{_px(fs * 0.8)}" text-anchor="end" '
                  f'dominant-baseline="middle" fill="#222222">{esc(_fmt_num(tv))}</text>')
    # x tick positions
    n_cat = len(cats) if cats else max((len(s.get("values") or []) for s in series), default=0)
    x_positions = []
    has_pairs = any(isinstance(v, (list, tuple))
                    for s in series for v in (s.get("values") or []))
    if cats and not has_pairs:
        x_positions = [sx((i + 0.5) / len(cats)) for i in range(len(cats))]
        rot = float(ch.get("x_tick_rotation", 0) or 0)
        for i, c in enumerate(cats):
            xx = x_positions[i]
            ax.append(f'<line id="layer-main__xtick-{i}" x1="{_px(xx)}" y1="{_px(py1)}" '
                      f'x2="{_px(xx)}" y2="{_px(py1 + 6)}" stroke="#333333" stroke-width="1"/>')
            label = str(c)
            if rot:
                tx, ty = xx, py1 + 10
                ax.append(f'<text id="layer-main__xtick-label-{i}" x="0" y="0" '
                          f'transform="translate({_px(tx)},{_px(ty)}) rotate({_px(rot)})" '
                          f'font-family="{fam}" font-size="{_px(fs * 0.8)}" '
                          f'text-anchor="end" fill="#222222">{esc(label)}</text>')
            else:
                ax.append(f'<text id="layer-main__xtick-label-{i}" x="{_px(xx)}" '
                          f'y="{_px(py1 + 10 + fs * 0.9)}" font-family="{fam}" '
                          f'font-size="{_px(fs * 0.8)}" text-anchor="middle" '
                          f'fill="#222222">{esc(label)}</text>')
    else:
        # numeric x pairs
        xs = []
        for s in series:
            for v in (s.get("values") or []):
                if isinstance(v, (list, tuple)) and len(v) >= 2:
                    try:
                        xs.append(float(v[0]))
                    except Exception:
                        pass
        if xs:
            xticks, _ = nice_ticks(min(xs), max(xs), int(ch.get("x_ticks") or 6))
            xlo, xhi = min(xs), max(xs)
            if xhi == xlo:
                xhi = xlo + 1

            def sxv(v):
                return px0 + (float(v) - xlo) / (xhi - xlo) * pw
            for i, tv in enumerate(xticks):
                xx = sxv(tv)
                ax.append(f'<line id="layer-main__xtick-{i}" x1="{_px(xx)}" y1="{_px(py1)}" '
                          f'x2="{_px(xx)}" y2="{_px(py1 + 6)}" stroke="#333333" stroke-width="1"/>')
                ax.append(f'<text id="layer-main__xtick-label-{i}" x="{_px(xx)}" '
                          f'y="{_px(py1 + 10 + fs * 0.9)}" font-family="{fam}" '
                          f'font-size="{_px(fs * 0.8)}" text-anchor="middle" fill="#222222">'
                          f'{esc(_fmt_num(tv))}</text>')
    # axis titles
    xlab = str(ch.get("x_label") or data.get("x") or "")
    ylab = str(ch.get("y_label") or data.get("y") or "")
    if xlab:
        ax.append(f'<text id="layer-main__xlabel" x="{_px(px0 + pw / 2)}" y="{_px(H - 14)}" '
                  f'font-family="{fam}" font-size="{_px(fs)}" text-anchor="middle" '
                  f'fill="#111111">{esc(xlab)}</text>')
    if ylab:
        cy = py0 + ph / 2
        ax.append(f'<text id="layer-main__ylabel" x="0" y="0" '
                  f'transform="translate({_px(18)},{_px(cy)}) rotate(-90)" '
                  f'font-family="{fam}" font-size="{_px(fs)}" text-anchor="middle" '
                  f'fill="#111111">{esc(ylab)}</text>')
    ax.append('</g>')
    parts.append("".join(ax))

    # ---- data geometry ----------------------------------------------------
    def bar_width():
        n = max(1, len(series))
        group_w = pw / max(1, n_cat)
        return group_w * 0.78 / n

    if ctype in ("bar", "bar_grouped", "bar_stacked"):
        bw = bar_width()
        base_y = sy(max(0.0, min(0.0, y_lo)))
        for si, s in enumerate(series):
            vals = s.get("values") or []
            g = [f'<g id="layer-main__series-{si}">']
            for j, v in enumerate(vals):
                if not isinstance(v, (int, float)):
                    continue
                if ctype == "bar_stacked":
                    bottom = sum(float(series[k]["values"][j]) for k in range(si)
                                 if j < len(series[k].get("values") or [])
                                 and isinstance(series[k]["values"][j], (int, float)))
                    top = bottom + float(v)
                    y_a, y_b = sy(bottom), sy(top)
                    xx = x_positions[j] if j < len(x_positions) else sx((j + 0.5) / max(1, n_cat))
                    x_ = xx - bw * len(series) / 2
                else:
                    xx = x_positions[j] if j < len(x_positions) else sx((j + 0.5) / max(1, n_cat))
                    x_ = xx - bw * len(series) / 2 + si * bw
                    y_a, y_b = base_y, sy(float(v))
                y = min(y_a, y_b)
                h = max(0.5, abs(y_b - y_a))
                g.append(f'<rect id="layer-main__bar-{si}-{j}" x="{_px(x_)}" y="{_px(y)}" '
                         f'width="{_px(bw * 0.92)}" height="{_px(h)}" fill="{esc(s["_color"])}" '
                         f'stroke="none"/>')
                if ch.get("value_labels"):
                    g.append(f'<text id="layer-main__bar-label-{si}-{j}" x="{_px(x_ + bw * 0.46)}" '
                             f'y="{_px(y - 3)}" font-family="{fam}" font-size="{_px(fs * 0.62)}" '
                             f'text-anchor="middle" fill="#222222">{esc(_fmt_num(v))}</text>')
            g.append('</g>')
            parts.append("".join(g))
    else:
        xs_by_series = []
        for s in series:
            pairs = [(float(v[0]), float(v[1])) for v in (s.get("values") or [])
                     if isinstance(v, (list, tuple)) and len(v) >= 2]
            if pairs:
                xs_by_series.append(pairs)
        xlo = min((p[0] for pairs in xs_by_series for p in pairs), default=0.0)
        xhi = max((p[0] for pairs in xs_by_series for p in pairs), default=1.0)
        if xhi == xlo:
            xhi = xlo + 1

        def sxv(v):
            return px0 + (float(v) - xlo) / (xhi - xlo) * pw

        for si, s in enumerate(series):
            g = [f'<g id="layer-main__series-{si}">']
            pairs = [(float(v[0]), float(v[1])) for v in (s.get("values") or [])
                     if isinstance(v, (list, tuple)) and len(v) >= 2]
            if ctype == "scatter":
                for j, (xv, yv) in enumerate(pairs):
                    g.append(f'<circle id="layer-main__point-{si}-{j}" cx="{_px(sxv(xv))}" '
                             f'cy="{_px(sy(yv))}" r="{_px(max(3.0, fs * 0.22))}" '
                             f'fill="{esc(s["_color"])}"/>')
            elif pairs:
                d = " ".join(("M" if i == 0 else "L") + f" {_px(sxv(x))} {_px(sy(y))}"
                             for i, (x, y) in enumerate(pairs))
                g.append(f'<path id="layer-main__line-{si}" d="{d}" fill="none" '
                         f'stroke="{esc(s["_color"])}" stroke-width="2.4"/>')
                for j, (xv, yv) in enumerate(pairs):
                    g.append(f'<circle id="layer-main__point-{si}-{j}" cx="{_px(sxv(xv))}" '
                             f'cy="{_px(sy(yv))}" r="{_px(max(2.5, fs * 0.17))}" '
                             f'fill="{esc(s["_color"])}"/>')
            elif cats and s.get("values"):
                pairs = [(i, float(v)) for i, v in enumerate(s["values"])
                         if isinstance(v, (int, float))]
                if pairs:
                    d = " ".join(("M" if i == 0 else "L") + f" {_px(sx((x + 0.5) / len(cats)))} {_px(sy(y))}"
                                 for i, (x, y) in enumerate(pairs))
                    g.append(f'<path id="layer-main__line-{si}" d="{d}" fill="none" '
                             f'stroke="{esc(s["_color"])}" stroke-width="2.4"/>')
                    for j, (x, y) in enumerate(pairs):
                        g.append(f'<circle id="layer-main__point-{si}-{j}" '
                                 f'cx="{_px(sx((x + 0.5) / len(cats)))}" cy="{_px(sy(y))}" '
                                 f'r="{_px(max(2.5, fs * 0.17))}" fill="{esc(s["_color"])}"/>')
            g.append('</g>')
            parts.append("".join(g))

    # ---- reference lines --------------------------------------------------
    refs = ch.get("reference_lines") or []
    if refs:
        g = ['<g id="layer-main__reference-lines">']
        for i, ref in enumerate(refs):
            try:
                val = float(ref.get("value"))
            except Exception:
                continue
            color = ref.get("style") or "#888888"
            if ref.get("axis") == "x":
                g.append(f'<line id="layer-main__ref-{i}" x1="{_px(px1)}" y1="{_px(py0)}" '
                         f'x2="{_px(px1)}" y2="{_px(py1)}" stroke="{esc(color)}" '
                         f'stroke-dasharray="6 4" stroke-width="1.2"/>')
            else:
                yy = sy(val)
                g.append(f'<line id="layer-main__ref-{i}" x1="{_px(px0)}" y1="{_px(yy)}" '
                         f'x2="{_px(px1)}" y2="{_px(yy)}" stroke="{esc(color)}" '
                         f'stroke-dasharray="6 4" stroke-width="1.2"/>')
            if ref.get("label"):
                g.append(f'<text id="layer-main__ref-label-{i}" x="{_px(px1 - 6)}" '
                         f'y="{_px(sy(val) - 5)}" font-family="{fam}" '
                         f'font-size="{_px(fs * 0.7)}" text-anchor="end" fill="{esc(color)}">'
                         f'{esc(ref["label"])}</text>')
        g.append('</g>')
        parts.append("".join(g))

    # ---- legend (generated from the same series list as the plot) ---------
    legend_items = spec.get("legend") or []
    if not legend_items and series and ch.get("show_legend", True):
        legend_items = [{"key": s["_name"], "label": s["_name"], "color": s["_color"],
                         "shape": "box"} for s in series]
    if legend_items:
        widths = [text_width_units(str(it.get("label", it.get("key", ""))), legend_fs, upi)
                  for it in legend_items]
        box_w = max(widths + [60.0]) + 64.0
        line_h = max(legend_fs * 1.7, 24.0)
        box_h = line_h * len(legend_items) + 16.0
        lx = px1 - box_w - 12.0
        ly = py0 + 12.0
        if lx < px0 + 8:
            lx = px0 + 8
            ly = py1 - box_h - 12.0
        g = [f'<g id="layer-legend__legend">',
             f'<rect id="layer-legend__box" x="{_px(lx)}" y="{_px(ly)}" width="{_px(box_w)}" '
             f'height="{_px(box_h)}" fill="#FFFFFF" fill-opacity="0.94" stroke="#BDBDBD" '
             f'stroke-width="1"/>']
        for i, it in enumerate(legend_items):
            yy = ly + 8.0 + line_h * (i + 0.5)
            color = it.get("color") or DEFAULT_COLORS[i % len(DEFAULT_COLORS)]
            shape = it.get("shape", "box")
            if shape == "line":
                g.append(f'<line id="layer-legend__swatch-{i}" x1="{_px(lx + 12)}" y1="{_px(yy)}" '
                         f'x2="{_px(lx + 42)}" y2="{_px(yy)}" stroke="{esc(color)}" stroke-width="2.4"/>')
            elif shape == "tbar":
                g.append(f'<line id="layer-legend__swatch-{i}" x1="{_px(lx + 12)}" y1="{_px(yy)}" '
                         f'x2="{_px(lx + 42)}" y2="{_px(yy)}" stroke="{esc(color)}" stroke-width="2.2"/>')
                g.append(f'<line id="layer-legend__swatch-{i}-bar" x1="{_px(lx + 42)}" y1="{_px(yy - 6)}" '
                         f'x2="{_px(lx + 42)}" y2="{_px(yy + 6)}" stroke="{esc(color)}" stroke-width="2.6"/>')
            else:
                g.append(f'<rect id="layer-legend__swatch-{i}" x="{_px(lx + 12)}" y="{_px(yy - 6)}" '
                         f'width="26" height="13" fill="{esc(color)}" stroke="none"/>')
            g.append(f'<text id="layer-legend__label-{i}" x="{_px(lx + 52)}" y="{_px(yy)}" '
                     f'font-family="{fam}" font-size="{_px(legend_fs)}" '
                     f'dominant-baseline="middle" fill="#222222">'
                     f'{esc(it.get("label", it.get("key", "")))}</text>')
        g.append('</g>')
        parts.append("".join(g))

    parts.append('</svg>')
    svg_path = Path(out_dir) / "figure.svg"
    svg_path.write_text("\n".join(parts), encoding="utf-8")
    written = {"svg": str(svg_path)}

    # ---- raster / vector conversion --------------------------------------
    png_path = Path(out_dir) / "figure.png"
    pdf_path = Path(out_dir) / "figure.pdf"
    out_w = int(round(W / upi * dpi))
    out_h = int(round(H / upi * dpi))
    if "png" in formats:
        ok = False
        try:
            import cairosvg
            cairosvg.svg2png(url=str(svg_path), write_to=str(png_path),
                             output_width=out_w, output_height=out_h, background_color=bg)
            ok = png_path.exists()
        except Exception as e:
            warnings.append(f"cairosvg PNG failed: {type(e).__name__}: {e}")
        if not ok:
            for cmd in (["rsvg-convert", "-w", str(out_w), "-h", str(out_h),
                         "-o", str(png_path), str(svg_path)],
                        ["inkscape", str(svg_path), "--export-type=png",
                         f"--export-filename={png_path}", f"--export-width={out_w}"]):
                try:
                    subprocess.run(cmd, check=True, capture_output=True, timeout=180)
                    ok = png_path.exists()
                    if ok:
                        break
                except Exception:
                    continue
        if ok:
            ensure_png_dpi(png_path, dpi)
            written["png"] = str(png_path)
        else:
            warnings.append("PNG conversion unavailable (no cairosvg/rsvg/inkscape)")
    if "pdf" in formats:
        ok = False
        try:
            import cairosvg
            cairosvg.svg2pdf(url=str(svg_path), write_to=str(pdf_path))
            ok = pdf_path.exists()
        except Exception as e:
            warnings.append(f"cairosvg PDF failed: {type(e).__name__}: {e}")
        if not ok:
            for cmd in (["rsvg-convert", "-f", "pdf", "-o", str(pdf_path), str(svg_path)],
                        ["inkscape", str(svg_path), "--export-type=pdf",
                         f"--export-filename={pdf_path}"]):
                try:
                    subprocess.run(cmd, check=True, capture_output=True, timeout=180)
                    ok = pdf_path.exists()
                    if ok:
                        break
                except Exception:
                    continue
        if ok:
            written["pdf"] = str(pdf_path)
        else:
            warnings.append("PDF conversion unavailable (no cairosvg/rsvg/inkscape)")
    return {"renderer": "native-svg-chart", "font": st.get("font_family") or "DejaVu Sans",
            "warnings": warnings, "files": written, "png_dpi": dpi,
            "created_at": now_utc_iso()}


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--formats", default="svg,png,pdf")
    ap.add_argument("--dpi", type=int, default=300)
    a = ap.parse_args()
    sp = json.load(open(a.spec, encoding="utf-8"))
    info = render_chart_svg(sp, a.out, [x.strip() for x in a.formats.split(",") if x.strip()], a.dpi)
    print(json.dumps(info, ensure_ascii=False, indent=2))
