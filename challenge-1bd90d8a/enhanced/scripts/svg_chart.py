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


def nice_log_ticks(lo, hi):
    """Decade ticks covering [lo, hi] for a log axis."""
    if lo <= 0 or hi <= 0 or not math.isfinite(lo) or not math.isfinite(hi):
        lo, hi = 0.1, 10.0
    e0 = math.floor(math.log10(lo))
    e1 = math.ceil(math.log10(hi))
    return [10.0 ** e for e in range(e0, e1 + 1)]


def _data_attrs(el, s, j, value=None, error=None, source=None, category=None):
    """Return SVG data-* attributes that make one graphical mark traceable to
    its source cell. Values are exact decimal strings (repr) so a validator can
    compare them numerically without rounding drift."""
    parts = [f'data-element="{esc(el)}"',
             f'data-series="{esc(s.get("_name", ""))}"',
             f'data-series-index="{j}"']
    if category is not None:
        parts.append(f'data-category="{esc(category)}"')
    if value is not None:
        parts.append(f'data-value="{value!r}"')
    if error is not None:
        parts.append(f'data-error="{error!r}"')
    if source:
        if source.get("doc") is not None:
            parts.append(f'data-source-doc="{esc(source.get("doc"))}"')
        if source.get("page") is not None:
            parts.append(f'data-source-page="{esc(source.get("page"))}"')
        if source.get("table") is not None:
            parts.append(f'data-source-table="{esc(source.get("table"))}"')
        if source.get("row") is not None:
            parts.append(f'data-source-row="{esc(source.get("row"))}"')
        if source.get("col") is not None:
            parts.append(f'data-source-col="{esc(source.get("col"))}"')
        if source.get("raw") is not None:
            parts.append(f'data-source-raw="{esc(source.get("raw"))}"')
    return " ".join(parts)


def _cell_source(s, j):
    srcs = s.get("cell_sources") or []
    return srcs[j] if j < len(srcs) else None


def _err_at(s, j):
    errs = s.get("errors") or []
    if j < len(errs) and errs[j] is not None:
        try:
            return float(errs[j])
        except Exception:
            return None
    return None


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

    # ---- data extents (values and error-bar ends) -------------------------
    numeric = []
    for s in series:
        vals = s.get("values") or []
        for j, v in enumerate(vals):
            if isinstance(v, (list, tuple)) and len(v) >= 2:
                try:
                    numeric.append(float(v[1]))
                except Exception:
                    pass
            elif isinstance(v, (int, float)) and math.isfinite(float(v)):
                numeric.append(float(v))
                e = _err_at(s, j)
                if e is not None:
                    numeric.extend([float(v) - e, float(v) + e])
    log_y = bool(ch.get("log_y"))
    show_n = bool(ch.get("show_n")) and (ch.get("sample_sizes") or
                                         any(s.get("sample_sizes") for s in series))
    if log_y:
        pos = [v for v in numeric if v > 0]
        y_lo = min(pos) if pos else 0.1
        y_hi = max(pos) if pos else 10.0
        y_lo = 10 ** math.floor(math.log10(y_lo))
        y_hi = 10 ** math.ceil(math.log10(y_hi))
        ticks = nice_log_ticks(y_lo, y_hi)
        step = 1.0
    else:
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
        v = float(v)
        if log_y:
            v = max(v, 1e-300)
            a, b = math.log10(y_lo), math.log10(y_hi)
            return py1 - (math.log10(v) - a) / (b - a) * ph
        return py1 - (v - y_lo) / (y_hi - y_lo) * ph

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
        n_s = max(1, len(series))
        group_w = pw / max(1, n_cat)
        base_y = sy(max(0.0, min(0.0, y_lo)))
        for si, s in enumerate(series):
            vals = s.get("values") or []
            g = [f'<g id="layer-main__series-{si}">']
            for j, v in enumerate(vals):
                if not isinstance(v, (int, float)):
                    continue
                xx = x_positions[j] if j < len(x_positions) else sx((j + 0.5) / max(1, n_cat))
                cat = cats[j] if j < len(cats) else str(j)
                if ctype == "bar_stacked":
                    bw = group_w * 0.62
                    bottom = sum(float(series[k]["values"][j]) for k in range(si)
                                 if j < len(series[k].get("values") or [])
                                 and isinstance(series[k]["values"][j], (int, float)))
                    top = bottom + float(v)
                    y_a, y_b = sy(bottom), sy(top)
                    x_ = xx - bw / 2
                    err = None
                else:
                    bw = group_w * 0.8 / n_s
                    x_ = xx - group_w * 0.4 + si * bw
                    y_a, y_b = base_y, sy(float(v))
                    err = _err_at(s, j) if ch.get("error_bars") else None
                y = min(y_a, y_b)
                h = max(0.5, abs(y_b - y_a))
                src = _cell_source(s, j)
                g.append(f'<rect id="layer-main__bar-{si}-{j}" x="{_px(x_)}" y="{_px(y)}" '
                         f'width="{_px(bw * 0.92)}" height="{_px(h)}" fill="{esc(s["_color"])}" '
                         f'stroke="none" {_data_attrs("bar", s, si, value=v, error=err, source=src, category=cat)}/>')
                if err is not None:
                    cx = x_ + bw * 0.46
                    yt, yb2 = sy(float(v) + err), sy(float(v) - err)
                    g.append(f'<g id="layer-main__errorbar-{si}-{j}">'
                             f'<line x1="{_px(cx)}" y1="{_px(yt)}" x2="{_px(cx)}" y2="{_px(yb2)}" '
                             f'stroke="#333333" stroke-width="1.4"/>'
                             f'<line x1="{_px(cx - 5)}" y1="{_px(yt)}" x2="{_px(cx + 5)}" '
                             f'y2="{_px(yt)}" stroke="#333333" stroke-width="1.4"/>'
                             f'<line x1="{_px(cx - 5)}" y1="{_px(yb2)}" x2="{_px(cx + 5)}" '
                             f'y2="{_px(yb2)}" stroke="#333333" stroke-width="1.4"/></g>')
                if ch.get("value_labels"):
                    g.append(f'<text id="layer-main__bar-label-{si}-{j}" x="{_px(x_ + bw * 0.46)}" '
                             f'y="{_px(y - 3)}" font-family="{fam}" font-size="{_px(fs * 0.62)}" '
                             f'text-anchor="middle" fill="#222222">{esc(_fmt_num(v))}</text>')
            g.append('</g>')
            parts.append("".join(g))
        # sample-size strip under the category labels (n from the source table)
        if show_n:
            ns = ch.get("sample_sizes") or next(
                (s.get("sample_sizes") for s in series if s.get("sample_sizes")), None)
            if ns:
                g = ['<g id="layer-main__sample-sizes">']
                for j, c in enumerate(cats):
                    if j >= len(ns) or ns[j] is None:
                        continue
                    xx = x_positions[j] if j < len(x_positions) else sx((j + 0.5) / max(1, n_cat))
                    g.append(f'<text id="layer-main__n-{j}" x="{_px(xx)}" '
                             f'y="{_px(py1 + 10 + fs * 1.85)}" font-family="{fam}" '
                             f'font-size="{_px(fs * 0.66)}" text-anchor="middle" '
                             f'fill="#555555">n={esc(_fmt_num(ns[j]))}</text>')
                g.append('</g>')
                parts.append("".join(g))
    elif ctype == "heatmap":
        rows = [(s.get("_name") or f"row {i + 1}",
                 [(v if isinstance(v, (int, float)) else None) for v in (s.get("values") or [])])
                for i, s in enumerate(series)]
        flat = [v for _, r in rows for v in r if v is not None]
        vmin = min(flat) if flat else 0.0
        vmax = max(flat) if flat else 1.0
        if ch.get("y_min") is not None:
            vmin = float(ch["y_min"])
        if ch.get("y_max") is not None:
            vmax = float(ch["y_max"])
        if vmax == vmin:
            vmax = vmin + 1.0
        nrow = max(1, len(rows))
        cell_h = ph / nrow
        cell_w = pw / max(1, n_cat)

        def heat_color(v):
            t = (float(v) - vmin) / (vmax - vmin)
            t = min(1.0, max(0.0, t))
            # blue -> white -> red diverging ramp, colour-blind distinguishable
            if t < 0.5:
                a = t * 2.0
                r = int(round(33 + (255 - 33) * a))
                gch = int(round(102 + (255 - 102) * a))
                b = int(round(172 + (255 - 172) * a))
            else:
                a = (t - 0.5) * 2.0
                r = int(round(255 + (178 - 255) * a))
                gch = int(round(255 + (24 - 255) * a))
                b = int(round(255 + (43 - 255) * a))
            return f"#{r:02x}{gch:02x}{b:02x}"

        g = ['<g id="layer-main__heatmap">']
        for ri, (rname, rvals) in enumerate(rows):
            for j in range(len(cats)):
                v = rvals[j] if j < len(rvals) else None
                x_ = px0 + j * cell_w
                y_ = py0 + ri * cell_h
                fill = heat_color(v) if v is not None else "#F2F2F2"
                src = _cell_source(series[ri], j) if ri < len(series) else None
                g.append(f'<rect id="layer-main__cell-{ri}-{j}" x="{_px(x_)}" y="{_px(y_)}" '
                         f'width="{_px(cell_w)}" height="{_px(cell_h)}" fill="{fill}" '
                         f'stroke="#FFFFFF" stroke-width="1.2" '
                         f'{_data_attrs("cell", series[ri], ri, value=v, source=src, category=cats[j] if j < len(cats) else j)}/>')
                if v is not None and ch.get("value_labels", True):
                    lum = 0.299 * int(fill[1:3], 16) + 0.587 * int(fill[3:5], 16) + \
                        0.114 * int(fill[5:7], 16)
                    g.append(f'<text id="layer-main__cell-label-{ri}-{j}" x="{_px(x_ + cell_w / 2)}" '
                             f'y="{_px(y_ + cell_h / 2)}" font-family="{fam}" '
                             f'font-size="{_px(fs * 0.55)}" text-anchor="middle" '
                             f'dominant-baseline="middle" fill="{"#111111" if lum > 140 else "#FFFFFF"}">'
                             f'{esc(_fmt_num(v))}</text>')
        g.append('</g>')
        parts.append("".join(g))
        # row labels on the right
        g = ['<g id="layer-main__heatmap-row-labels">']
        for ri, (rname, _) in enumerate(rows):
            g.append(f'<text id="layer-main__heatmap-row-label-{ri}" x="{_px(px1 + 8)}" '
                     f'y="{_px(py0 + (ri + 0.5) * cell_h)}" font-family="{fam}" '
                     f'font-size="{_px(fs * 0.72)}" dominant-baseline="middle" '
                     f'fill="#222222">{esc(rname)}</text>')
        g.append('</g>')
        parts.append("".join(g))
        # colour bar
        cbx, cby, cbw, cbh = px1 - 160, py0 - 34, 150, 14
        g = ['<g id="layer-legend__colorbar">']
        steps = 40
        for k in range(steps):
            v = vmin + (vmax - vmin) * k / (steps - 1)
            g.append(f'<rect x="{_px(cbx + cbw * k / steps)}" y="{_px(cby)}" '
                     f'width="{_px(cbw / steps + 0.5)}" height="{_px(cbh)}" fill="{heat_color(v)}" stroke="none"/>')
        g.append(f'<text x="{_px(cbx)}" y="{_px(cby + cbh + fs * 0.8)}" font-family="{fam}" '
                 f'font-size="{_px(fs * 0.62)}" text-anchor="middle" fill="#222222">{esc(_fmt_num(vmin))}</text>')
        g.append(f'<text x="{_px(cbx + cbw)}" y="{_px(cby + cbh + fs * 0.8)}" font-family="{fam}" '
                 f'font-size="{_px(fs * 0.62)}" text-anchor="middle" fill="#222222">{esc(_fmt_num(vmax))}</text>')
        g.append('</g>')
        parts.append("".join(g))
    elif ctype == "box":
        n_s = max(1, len(series))
        group_w = pw / max(1, n_cat)

        def quantile(sorted_v, q):
            if not sorted_v:
                return None
            pos = (len(sorted_v) - 1) * q
            lo = int(math.floor(pos))
            hi = int(math.ceil(pos))
            if lo == hi:
                return sorted_v[lo]
            return sorted_v[lo] * (hi - pos) + sorted_v[hi] * (pos - lo)

        for si, s in enumerate(series):
            reps = s.get("replicates") or s.get("raw") or []
            g = [f'<g id="layer-main__series-{si}">']
            for j in range(n_cat):
                rv = reps[j] if j < len(reps) else None
                vals_j = [float(x) for x in rv if isinstance(x, (int, float))] if rv else []
                if not vals_j:
                    v = s.get("values")[j] if j < len(s.get("values") or []) else None
                    if isinstance(v, (int, float)):
                        vals_j = [float(v)]
                if not vals_j:
                    continue
                vals_j.sort()
                q1, med, q3 = quantile(vals_j, 0.25), quantile(vals_j, 0.5), quantile(vals_j, 0.75)
                lo, hi = vals_j[0], vals_j[-1]
                xx = x_positions[j] if j < len(x_positions) else sx((j + 0.5) / max(1, n_cat))
                bw = group_w * 0.5 / n_s
                x_ = xx - group_w * 0.25 + si * bw
                y_q1, y_q3, y_med = sy(q1), sy(q3), sy(med)
                y_lo_w, y_hi_w = sy(lo), sy(hi)
                cat = cats[j] if j < len(cats) else str(j)
                g.append(f'<g id="layer-main__box-{si}-{j}" {_data_attrs("box", s, si, value=med, category=cat)}>'
                         f'<rect x="{_px(x_)}" y="{_px(y_q3)}" width="{_px(bw)}" height="{_px(max(1.0, y_q1 - y_q3))}" '
                         f'fill="{esc(s["_color"])}" fill-opacity="0.35" stroke="{esc(s["_color"])}" stroke-width="1.4"/>'
                         f'<line x1="{_px(x_)}" y1="{_px(y_med)}" x2="{_px(x_ + bw)}" y2="{_px(y_med)}" '
                         f'stroke="{esc(s["_color"])}" stroke-width="2.2"/>'
                         f'<line x1="{_px(x_ + bw / 2)}" y1="{_px(y_q3)}" x2="{_px(x_ + bw / 2)}" y2="{_px(y_hi_w)}" stroke="#333333" stroke-width="1.2"/>'
                         f'<line x1="{_px(x_ + bw / 2)}" y1="{_px(y_q1)}" x2="{_px(x_ + bw / 2)}" y2="{_px(y_lo_w)}" stroke="#333333" stroke-width="1.2"/>'
                         f'<line x1="{_px(x_ + bw * 0.25)}" y1="{_px(y_hi_w)}" x2="{_px(x_ + bw * 0.75)}" y2="{_px(y_hi_w)}" stroke="#333333" stroke-width="1.2"/>'
                         f'<line x1="{_px(x_ + bw * 0.25)}" y1="{_px(y_lo_w)}" x2="{_px(x_ + bw * 0.75)}" y2="{_px(y_lo_w)}" stroke="#333333" stroke-width="1.2"/></g>')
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
            want_err = bool(ch.get("error_bars")) and bool(s.get("errors"))
            if ctype == "scatter":
                for j, (xv, yv) in enumerate(pairs):
                    cat = cats[j] if j < len(cats) else _fmt_num(xv)
                    src = _cell_source(s, j)
                    err = _err_at(s, j) if want_err else None
                    g.append(f'<circle id="layer-main__point-{si}-{j}" cx="{_px(sxv(xv))}" '
                             f'cy="{_px(sy(yv))}" r="{_px(max(3.0, fs * 0.22))}" '
                             f'fill="{esc(s["_color"])}" {_data_attrs("point", s, si, value=yv, error=err, source=src, category=cat)}/>')
                    if err is not None:
                        g.append(f'<g id="layer-main__errorbar-{si}-{j}">'
                                 f'<line x1="{_px(sxv(xv))}" y1="{_px(sy(yv + err))}" x2="{_px(sxv(xv))}" y2="{_px(sy(yv - err))}" stroke="#333333" stroke-width="1.2"/>'
                                 f'<line x1="{_px(sxv(xv) - 4)}" y1="{_px(sy(yv + err))}" x2="{_px(sxv(xv) + 4)}" y2="{_px(sy(yv + err))}" stroke="#333333" stroke-width="1.2"/>'
                                 f'<line x1="{_px(sxv(xv) - 4)}" y1="{_px(sy(yv - err))}" x2="{_px(sxv(xv) + 4)}" y2="{_px(sy(yv - err))}" stroke="#333333" stroke-width="1.2"/></g>')
            elif pairs:
                d = " ".join(("M" if i == 0 else "L") + f" {_px(sxv(x))} {_px(sy(y))}"
                             for i, (x, y) in enumerate(pairs))
                g.append(f'<path id="layer-main__line-{si}" d="{d}" fill="none" '
                         f'stroke="{esc(s["_color"])}" stroke-width="2.4"/>')
                for j, (xv, yv) in enumerate(pairs):
                    cat = cats[j] if j < len(cats) else _fmt_num(xv)
                    src = _cell_source(s, j)
                    err = _err_at(s, j) if want_err else None
                    g.append(f'<circle id="layer-main__point-{si}-{j}" cx="{_px(sxv(xv))}" '
                             f'cy="{_px(sy(yv))}" r="{_px(max(2.5, fs * 0.17))}" '
                             f'fill="{esc(s["_color"])}" {_data_attrs("point", s, si, value=yv, error=err, source=src, category=cat)}/>')
                    if err is not None:
                        g.append(f'<g id="layer-main__errorbar-{si}-{j}">'
                                 f'<line x1="{_px(sxv(xv))}" y1="{_px(sy(yv + err))}" x2="{_px(sxv(xv))}" y2="{_px(sy(yv - err))}" stroke="#333333" stroke-width="1.2"/>'
                                 f'<line x1="{_px(sxv(xv) - 4)}" y1="{_px(sy(yv + err))}" x2="{_px(sxv(xv) + 4)}" y2="{_px(sy(yv + err))}" stroke="#333333" stroke-width="1.2"/>'
                                 f'<line x1="{_px(sxv(xv) - 4)}" y1="{_px(sy(yv - err))}" x2="{_px(sxv(xv) + 4)}" y2="{_px(sy(yv - err))}" stroke="#333333" stroke-width="1.2"/></g>')
            elif cats and s.get("values"):
                pairs = [(i, float(v)) for i, v in enumerate(s["values"])
                         if isinstance(v, (int, float))]
                if pairs:
                    d = " ".join(("M" if i == 0 else "L") + f" {_px(sx((x + 0.5) / len(cats)))} {_px(sy(y))}"
                                 for i, (x, y) in enumerate(pairs))
                    g.append(f'<path id="layer-main__line-{si}" d="{d}" fill="none" '
                             f'stroke="{esc(s["_color"])}" stroke-width="2.4"/>')
                    for j, (x, y) in enumerate(pairs):
                        cat = cats[x] if x < len(cats) else str(x)
                        src = _cell_source(s, x)
                        err = _err_at(s, x) if want_err else None
                        g.append(f'<circle id="layer-main__point-{si}-{j}" '
                                 f'cx="{_px(sx((x + 0.5) / len(cats)))}" cy="{_px(sy(y))}" '
                                 f'r="{_px(max(2.5, fs * 0.17))}" fill="{esc(s["_color"])}" '
                                 f'{_data_attrs("point", s, si, value=y, error=err, source=src, category=cat)}/>')
                        if err is not None:
                            g.append(f'<g id="layer-main__errorbar-{si}-{j}">'
                                     f'<line x1="{_px(sx((x + 0.5) / len(cats)))}" y1="{_px(sy(y + err))}" x2="{_px(sx((x + 0.5) / len(cats)))}" y2="{_px(sy(y - err))}" stroke="#333333" stroke-width="1.2"/>'
                                     f'<line x1="{_px(sx((x + 0.5) / len(cats)) - 4)}" y1="{_px(sy(y + err))}" x2="{_px(sx((x + 0.5) / len(cats)) + 4)}" y2="{_px(sy(y + err))}" stroke="#333333" stroke-width="1.2"/>'
                                     f'<line x1="{_px(sx((x + 0.5) / len(cats)) - 4)}" y1="{_px(sy(y - err))}" x2="{_px(sx((x + 0.5) / len(cats)) + 4)}" y2="{_px(sy(y - err))}" stroke="#333333" stroke-width="1.2"/></g>')
            g.append('</g>')
            parts.append("".join(g))

    # ---- significance brackets -------------------------------------------
    sig = ch.get("significance") or data.get("significance") or []
    if sig and cats:
        g = ['<g id="layer-main__significance">']
        level_counts = {}
        for k, item in enumerate(sig):
            try:
                g1, g2 = item.get("group1"), item.get("group2")
                i1 = int(g1) if isinstance(g1, int) or str(g1).isdigit() else cats.index(str(g1))
                i2 = int(g2) if isinstance(g2, int) or str(g2).isdigit() else cats.index(str(g2))
            except Exception:
                continue
            i1, i2 = min(i1, i2), max(i1, i2)
            tops = []
            for j in (i1, i2):
                col = [float(s["values"][j]) for s in series
                       if j < len(s.get("values") or [])
                       and isinstance(s["values"][j], (int, float))]
                if col:
                    tops.append(max(col))
            if not tops:
                continue
            base = max(tops)
            if item.get("y") is not None:
                yv = float(item["y"])
            else:
                lvl = level_counts.get(round(base, 6), 0)
                level_counts[round(base, 6)] = lvl + 1
                span = (y_hi - y_lo) if not log_y else (y_hi - y_lo)
                yv = base + span * (0.06 + 0.07 * lvl)
            yv = min(yv, y_hi - (y_hi - y_lo) * 0.01)
            x1 = x_positions[i1] if i1 < len(x_positions) else sx((i1 + 0.5) / max(1, n_cat))
            x2 = x_positions[i2] if i2 < len(x_positions) else sx((i2 + 0.5) / max(1, n_cat))
            yy, tick = sy(yv), (y_hi - y_lo) * 0.02
            label = str(item.get("label") or item.get("stars") or item.get("p") or "*")
            g.append(f'<g id="layer-main__sig-{k}" data-category-1="{esc(cats[i1])}" '
                     f'data-category-2="{esc(cats[i2])}" data-label="{esc(label)}">'
                     f'<path d="M {_px(x1)} {_px(yy)} L {_px(x1)} {_px(yy - tick)} L {_px(x2)} {_px(yy - tick)} L {_px(x2)} {_px(yy)}" '
                     f'fill="none" stroke="#333333" stroke-width="1.3"/>'
                     f'<text x="{_px((x1 + x2) / 2)}" y="{_px(yy - tick - 4)}" font-family="{fam}" '
                     f'font-size="{_px(fs * 0.78)}" text-anchor="middle" fill="#111111">{esc(label)}</text></g>')
        if ch.get("significance_note"):
            g.append(f'<text id="layer-main__sig-note" x="{_px(px0)}" y="{_px(H - 4)}" '
                     f'font-family="{fam}" font-size="{_px(fs * 0.58)}" fill="#444444">'
                     f'{esc(ch["significance_note"])}</text>')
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
