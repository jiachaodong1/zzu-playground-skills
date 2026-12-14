"""Low-level SVG drawing helpers for the graphical-abstract renderer.

Everything here is stdlib-only (PIL is optional for text metrics). The helpers
return SVG fragments as strings so the composition layer can place them into
named layers without a DOM dependency. Text is always emitted as real <text>
elements with per-script <tspan> runs (Latin vs CJK fonts), never as paths.
"""
from __future__ import annotations

import math
import re

from common import (escape_xml, hex_to_rgb, is_cjk, lighten, darken, mix_color,
                    measure_text_px, wrap_text_px)


# ------------------------------------------------------------------ numbers ----
def fmt(v, nd=2):
    try:
        s = f"{float(v):.{nd}f}"
    except Exception:
        return str(v)
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def nice_ticks(vmin, vmax, n=5):
    """Return a list of visually nice tick values covering [vmin, vmax]."""
    if not math.isfinite(vmin) or not math.isfinite(vmax):
        return [0, 1]
    if vmax == vmin:
        vmax = vmin + 1.0
    span = vmax - vmin
    raw = span / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * mag
        if span / step <= n + 1:
            break
    lo = math.floor(vmin / step) * step
    hi = math.ceil(vmax / step) * step
    ticks = []
    v = lo
    while v <= hi + step * 0.25 and len(ticks) < 40:
        ticks.append(round(v, 10))
        v += step
    return ticks


def signif_label(v, source_label=None):
    """Format a data value for a chart label without inventing precision."""
    if source_label is not None and str(source_label).strip():
        return str(source_label).strip()
    try:
        f = float(v)
    except Exception:
        return str(v)
    if abs(f) >= 1000:
        return f"{f:,.0f}"
    if abs(f) >= 100:
        return f"{f:.0f}"
    if abs(f) >= 10:
        return f"{f:.1f}".rstrip("0").rstrip(".")
    return f"{f:.2f}".rstrip("0").rstrip(".")


# -------------------------------------------------------------------- text ----
CJK_FALLBACK = ("Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
                "WenQuanYi Zen Hei", "Droid Sans Fallback", "Arial Unicode MS")


def has_cjk(s):
    return any(is_cjk(ch) for ch in str(s or ""))


def script_runs(s):
    """Split a string into (text, is_cjk) runs so each run can use a font that
    actually has glyphs for it."""
    runs = []
    cur = ""
    cur_cjk = None
    for ch in str(s or ""):
        c = is_cjk(ch)
        if cur and c != cur_cjk:
            runs.append((cur, bool(cur_cjk)))
            cur = ""
        cur += ch
        cur_cjk = c
    if cur:
        runs.append((cur, bool(cur_cjk)))
    return runs


def measure_mixed(s, font_px, latin_family, cjk_family):
    total = 0.0
    for run, cjk in script_runs(s):
        fam = cjk_family if cjk else latin_family
        total += measure_text_px(run, font_px, fam)
    return total


def wrap_mixed(text, font_px, max_width_px, latin_family, cjk_family, max_lines=None):
    """Greedy wrap that measures each script run with its own font."""
    text = str(text or "").replace("\r", "").strip()
    if not text:
        return [""]
    # Tokens: CJK chars break individually; Latin breaks at spaces/hyphens.
    tokens = []
    for run, cjk in script_runs(text):
        if cjk:
            tokens.extend(list(run))
        else:
            tokens.extend(re.findall(r"\S+\s*|\s+", run))
    lines, cur = [], ""
    for tok in tokens:
        if tok.isspace():
            if cur and not cur.endswith(" "):
                cur += " "
            continue
        trial = cur + tok
        if not cur or measure_mixed(trial.rstrip(), font_px, latin_family, cjk_family) <= max_width_px:
            cur = trial
            continue
        if cur.strip():
            lines.append(cur.rstrip())
        cur = ""
        if measure_mixed(tok, font_px, latin_family, cjk_family) <= max_width_px:
            cur = tok
        else:
            piece = ""
            for ch in tok:
                if piece and measure_mixed(piece + ch, font_px, latin_family, cjk_family) > max_width_px:
                    lines.append(piece)
                    piece = ""
                piece += ch
            cur = piece
        if max_lines and len(lines) >= max_lines:
            return lines[:max_lines]
    if cur.strip():
        lines.append(cur.rstrip())
    return lines or [""]


def text_block(svg_lines, x, y_top, font_px, fill="#1A1A1A", weight="normal",
               anchor="start", line_height=1.24, latin_family="DejaVu Sans",
               cjk_family="Droid Sans Fallback", opacity=None, extra=""):
    """Emit one <text> element per line, with per-script tspans.

    y_top is the top of the text block; baselines are computed from font size.
    anchor: start|middle|end (computed from the measured line width, so mixed
    script tspans stay correctly aligned).
    Returns (svg, bbox) where bbox = [x, y_top, width, height].
    """
    svg = []
    max_w = 0.0
    for i, line in enumerate(svg_lines):
        w = measure_mixed(line, font_px, latin_family, cjk_family)
        max_w = max(max_w, w)
        if anchor == "middle":
            x0 = x - w / 2.0
        elif anchor == "end":
            x0 = x - w
        else:
            x0 = x
        base = y_top + font_px * 0.82 + i * font_px * line_height
        tspans = []
        for run, cjk in script_runs(line):
            fam = cjk_family if cjk else latin_family
            tspans.append(
                f'<tspan font-family="{escape_xml(fam)}">{escape_xml(run)}</tspan>')
        attrs = (f'x="{fmt(x0)}" y="{fmt(base)}" font-size="{fmt(font_px)}" '
                 f'font-weight="{weight}" fill="{fill}"')
        if opacity is not None:
            attrs += f' opacity="{fmt(opacity)}"'
        if extra:
            attrs += " " + extra
        svg.append(f"<text {attrs}>{''.join(tspans)}</text>")
    h = font_px * (1.0 + (len(svg_lines) - 1) * line_height) * 1.02
    return "".join(svg), [x, y_top, max_w, h]


def pill(x, y, w, h, fill, stroke="none", rx=None, opacity=None, extra=""):
    rx = h / 2.0 if rx is None else rx
    op = f' opacity="{fmt(opacity)}"' if opacity is not None else ""
    return (f'<rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w)}" height="{fmt(h)}" '
            f'rx="{fmt(rx)}" fill="{fill}" stroke="{stroke}"{op} {extra}/>')


def rounded(x, y, w, h, fill, stroke="none", sw=1.5, rx=12, opacity=None, extra=""):
    op = f' opacity="{fmt(opacity)}"' if opacity is not None else ""
    return (f'<rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w)}" height="{fmt(h)}" '
            f'rx="{fmt(rx)}" fill="{fill}" stroke="{stroke}" stroke-width="{fmt(sw)}"{op} {extra}/>')


def line(x1, y1, x2, y2, stroke, sw=2.0, dash=None, cap="round", opacity=None, extra=""):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    op = f' opacity="{fmt(opacity)}"' if opacity is not None else ""
    return (f'<line x1="{fmt(x1)}" y1="{fmt(y1)}" x2="{fmt(x2)}" y2="{fmt(y2)}" '
            f'stroke="{stroke}" stroke-width="{fmt(sw)}" stroke-linecap="{cap}"{d}{op} {extra}/>')


def path(d, stroke="none", fill="none", sw=2.0, dash=None, cap="round", join="round",
         opacity=None, extra=""):
    attrs = f'd="{d}" stroke="{stroke}" fill="{fill}" stroke-width="{fmt(sw)}" ' \
            f'stroke-linecap="{cap}" stroke-linejoin="{join}"'
    if dash:
        attrs += f' stroke-dasharray="{dash}"'
    if opacity is not None:
        attrs += f' opacity="{fmt(opacity)}"'
    return f"<path {attrs} {extra}/>"


def circle(cx, cy, r, fill, stroke="none", sw=1.5, opacity=None, extra=""):
    op = f' opacity="{fmt(opacity)}"' if opacity is not None else ""
    return (f'<circle cx="{fmt(cx)}" cy="{fmt(cy)}" r="{fmt(r)}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{fmt(sw)}"{op} {extra}/>')


def polygon(points, fill, stroke="none", sw=1.0, opacity=None):
    pts = " ".join(f"{fmt(p[0])},{fmt(p[1])}" for p in points)
    op = f' opacity="{fmt(opacity)}"' if opacity is not None else ""
    return f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{fmt(sw)}"{op}/>'


# -------------------------------------------------------------------- icons ----
# Each icon is drawn in a 100x100 coordinate box and scaled by the caller.
# accent = semantic colour, ink = dark neutral, tint = light fill.

def _face(tint):
    return f'fill="{tint}" stroke-width="5" stroke-linejoin="round"'


def icon_protein(accent, ink, tint):
    return (
        f'<path d="M50 11 C71 9 89 26 89 48 C89 71 71 89 49 89 C28 89 11 71 11 49 '
        f'C11 29 29 12 50 11 Z" fill="{tint}" stroke="{accent}" stroke-width="5"/>'
        f'<path d="M32 47 C40 36 58 33 67 44 C76 55 67 69 54 71" fill="none" '
        f'stroke="{accent}" stroke-width="4.5" stroke-linecap="round"/>'
        f'<circle cx="38" cy="59" r="5.5" fill="{accent}"/>'
        f'<circle cx="61" cy="30" r="3.5" fill="{accent}" opacity="0.7"/>'
    )


def icon_receptor(accent, ink, tint):
    return (
        f'<rect x="6" y="42" width="88" height="7" rx="3.5" fill="{ink}" opacity="0.16"/>'
        f'<rect x="6" y="53" width="88" height="7" rx="3.5" fill="{ink}" opacity="0.16"/>'
        f'<rect x="38" y="24" width="11" height="54" rx="5.5" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
        f'<rect x="53" y="24" width="11" height="54" rx="5.5" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
        f'<circle cx="51" cy="14" r="9" fill="{accent}" opacity="0.85"/>'
        f'<path d="M42 80 L38 92 M60 80 L64 92" stroke="{accent}" stroke-width="4" stroke-linecap="round"/>'
    )


def icon_cell(accent, ink, tint):
    return (
        f'<circle cx="50" cy="50" r="40" fill="{tint}" stroke="{accent}" stroke-width="5"/>'
        f'<circle cx="50" cy="50" r="33" fill="none" stroke="{accent}" stroke-width="2" opacity="0.55"/>'
        f'<circle cx="62" cy="56" r="13" fill="{accent}" opacity="0.30"/>'
        f'<circle cx="62" cy="56" r="5" fill="{accent}" opacity="0.65"/>'
        f'<circle cx="37" cy="34" r="4" fill="{accent}" opacity="0.5"/>'
    )


def icon_nucleus(accent, ink, tint):
    return (
        f'<circle cx="50" cy="50" r="36" fill="{tint}" stroke="{accent}" stroke-width="5"/>'
        f'<circle cx="50" cy="50" r="33" fill="none" stroke="{accent}" stroke-width="2" opacity="0.45"/>'
        f'<circle cx="58" cy="45" r="10" fill="{accent}" opacity="0.4"/>'
        f'<path d="M28 38 Q38 30 48 38 M58 66 Q68 72 76 64" fill="none" stroke="{accent}" stroke-width="3" opacity="0.6"/>'
        f'<circle cx="30" cy="58" r="3.5" fill="{accent}" opacity="0.6"/>'
    )


def icon_dna(accent, ink, tint):
    d1 = "M35 8 C65 22 65 36 35 50 C5 64 5 78 35 92"
    d2 = "M65 8 C35 22 35 36 65 50 C95 64 95 78 65 92"
    rungs = "".join(
        f'<path d="M{fmt(50 - 13 * math.cos(t))} {fmt(9 + t * 13.5)} L{fmt(50 + 13 * math.cos(t))} {fmt(9 + t * 13.5)}" '
        f'stroke="{accent}" stroke-width="3" opacity="0.55"/>'
        for t in (0.35, 0.8, 1.25, 1.7, 2.15, 2.6))
    return (f'<path d="{d1}" fill="none" stroke="{accent}" stroke-width="5" stroke-linecap="round"/>'
            f'<path d="{d2}" fill="none" stroke="{accent}" stroke-width="5" stroke-linecap="round"/>'
            f'{rungs}')


def icon_rna(accent, ink, tint):
    return (
        f'<path d="M30 10 C70 24 20 40 60 54 C85 63 55 78 70 90" fill="none" '
        f'stroke="{accent}" stroke-width="5" stroke-linecap="round"/>'
        + "".join(f'<path d="M{fmt(x)} {fmt(y)} L{fmt(x + 12)} {fmt(y - 4)}" stroke="{accent}" '
                  f'stroke-width="3" opacity="0.6"/>' for x, y in ((38, 22), (28, 36), (52, 49), (48, 66), (62, 80)))
    )


def icon_virus(accent, ink, tint):
    spikes = []
    for i in range(12):
        a = i * math.pi / 6
        x1, y1 = 50 + 28 * math.cos(a), 50 + 28 * math.sin(a)
        x2, y2 = 50 + 40 * math.cos(a), 50 + 40 * math.sin(a)
        spikes.append(line(x1, y1, x2, y2, accent, 4, cap="round"))
        spikes.append(circle(x2, y2, 4.2, accent))
    return (f'<circle cx="50" cy="50" r="28" fill="{tint}" stroke="{accent}" stroke-width="5"/>'
            f'<circle cx="50" cy="50" r="18" fill="none" stroke="{accent}" stroke-width="2.5" opacity="0.6"/>'
            + "".join(spikes))


def icon_bacterium(accent, ink, tint):
    return (
        f'<rect x="14" y="30" width="66" height="40" rx="20" fill="{tint}" stroke="{accent}" stroke-width="5"/>'
        f'<path d="M80 50 C88 44 94 52 88 58 C82 64 90 70 96 66" fill="none" stroke="{accent}" stroke-width="4" stroke-linecap="round"/>'
        f'<circle cx="36" cy="48" r="4" fill="{accent}" opacity="0.6"/>'
        f'<circle cx="52" cy="56" r="3" fill="{accent}" opacity="0.6"/>'
        f'<path d="M26 38 Q40 34 54 40" fill="none" stroke="{accent}" stroke-width="2.5" opacity="0.5"/>'
    )


def icon_molecule(accent, ink, tint):
    nodes = [(50, 14), (81, 32), (81, 68), (50, 86), (19, 68), (19, 32)]
    body = "M" + " L".join(f"{x},{y}" for x, y in nodes) + " Z"
    links = "".join(line(50, 50, x, y, accent, 3, opacity=0.45) for x, y in nodes)
    dots = "".join(circle(x, y, 9, tint, accent, 4) for x, y in nodes)
    return f'<path d="{body}" fill="none" stroke="{accent}" stroke-width="2" opacity="0.4"/>{links}{dots}' + circle(50, 50, 8, accent, opacity=0.8)


def icon_nanoparticle(accent, ink, tint):
    return (
        f'<circle cx="50" cy="50" r="38" fill="{tint}" stroke="{accent}" stroke-width="5"/>'
        f'<circle cx="50" cy="50" r="29" fill="none" stroke="{accent}" stroke-width="2.5" opacity="0.55"/>'
        f'<circle cx="50" cy="50" r="16" fill="{accent}" opacity="0.55"/>'
        + "".join(circle(50 + 29 * math.cos(i * math.pi / 3), 50 + 29 * math.sin(i * math.pi / 3), 3.2, accent)
                  for i in range(6))
    )


def icon_tissue(accent, ink, tint):
    cells = []
    for j in range(3):
        for i in range(3):
            cx, cy = 22 + i * 28, 22 + j * 28
            cells.append(circle(cx, cy, 11.5, tint, accent, 3.5))
            cells.append(circle(cx, cy, 3.5, accent, opacity=0.5))
    return "".join(cells)


def icon_mouse(accent, ink, tint):
    return (
        f'<ellipse cx="44" cy="60" rx="27" ry="20" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
        f'<circle cx="72" cy="44" r="14" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
        f'<circle cx="64" cy="31" r="7" fill="{tint}" stroke="{accent}" stroke-width="3.5"/>'
        f'<circle cx="80" cy="31" r="7" fill="{tint}" stroke="{accent}" stroke-width="3.5"/>'
        f'<circle cx="77" cy="42" r="2.6" fill="{ink}"/>'
        f'<path d="M18 62 C6 68 4 82 14 86 C22 89 26 82 20 78" fill="none" stroke="{accent}" stroke-width="3.5" stroke-linecap="round"/>'
        f'<path d="M32 78 L30 90 M48 78 L50 90" stroke="{accent}" stroke-width="3.5" stroke-linecap="round"/>'
    )


def icon_human(accent, ink, tint):
    return (
        f'<circle cx="50" cy="24" r="13" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
        f'<path d="M50 38 C36 38 28 48 27 62 L27 86 L35 86 L37 64 L38 92 L47 92 L49 66 L51 66 L53 92 L62 92 L63 64 L65 86 L73 86 L73 62 C72 48 64 38 50 38 Z" '
        f'fill="{tint}" stroke="{accent}" stroke-width="4" stroke-linejoin="round"/>'
    )


def icon_flask(accent, ink, tint):
    return (
        f'<path d="M40 10 L40 40 L18 80 C14 88 20 92 28 92 L72 92 C80 92 86 88 82 80 L60 40 L60 10 Z" '
        f'fill="{tint}" stroke="{accent}" stroke-width="4.5" stroke-linejoin="round"/>'
        f'<path d="M26 66 L74 66 L82 80 C86 88 80 92 72 92 L28 92 C20 92 14 88 18 80 Z" fill="{accent}" opacity="0.35"/>'
        f'<line x1="34" y1="10" x2="66" y2="10" stroke="{accent}" stroke-width="5" stroke-linecap="round"/>'
        f'<circle cx="45" cy="78" r="3.5" fill="{accent}" opacity="0.7"/>'
        f'<circle cx="58" cy="74" r="2.5" fill="{accent}" opacity="0.7"/>'
    )


def icon_device(accent, ink, tint):
    return (
        f'<rect x="12" y="22" width="76" height="58" rx="8" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
        f'<rect x="21" y="31" width="42" height="30" rx="3" fill="#FFFFFF" stroke="{accent}" stroke-width="2.5"/>'
        f'<path d="M26 38 L36 48 L30 48 L40 58" fill="none" stroke="{accent}" stroke-width="2.5"/>'
        f'<circle cx="74" cy="38" r="4" fill="{accent}" opacity="0.65"/>'
        f'<circle cx="74" cy="52" r="4" fill="{accent}" opacity="0.4"/>'
        f'<rect x="68" y="62" width="9" height="9" rx="2" fill="none" stroke="{accent}" stroke-width="2"/>'
        f'<path d="M24 89 L76 89" stroke="{accent}" stroke-width="3" stroke-linecap="round" opacity="0.5"/>'
    )


def icon_database(accent, ink, tint):
    return (
        f'<ellipse cx="50" cy="24" rx="30" ry="11" fill="{tint}" stroke="{accent}" stroke-width="4"/>'
        f'<path d="M20 24 L20 76 C20 83 33 89 50 89 C67 89 80 83 80 76 L80 24" fill="{tint}" stroke="{accent}" stroke-width="4"/>'
        f'<path d="M20 44 C20 51 33 57 50 57 C67 57 80 51 80 44" fill="none" stroke="{accent}" stroke-width="3" opacity="0.6"/>'
        f'<path d="M20 62 C20 69 33 75 50 75 C67 75 80 69 80 62" fill="none" stroke="{accent}" stroke-width="3" opacity="0.6"/>'
    )


def icon_document(accent, ink, tint):
    return (
        f'<path d="M24 10 L62 10 L80 28 L80 90 L24 90 Z" fill="{tint}" stroke="{accent}" stroke-width="4.5" stroke-linejoin="round"/>'
        f'<path d="M62 10 L62 28 L80 28" fill="none" stroke="{accent}" stroke-width="4"/>'
        f'<path d="M33 40 L70 40 M33 52 L70 52 M33 64 L58 64" stroke="{accent}" stroke-width="3" opacity="0.6" stroke-linecap="round"/>'
    )


def icon_antibody(accent, ink, tint):
    return (
        f'<path d="M28 14 L44 44 L50 50 L56 44 L72 14" fill="none" stroke="{accent}" stroke-width="6" stroke-linecap="round"/>'
        f'<path d="M50 50 L50 88" stroke="{accent}" stroke-width="6" stroke-linecap="round"/>'
        f'<circle cx="28" cy="14" r="6.5" fill="{tint}" stroke="{accent}" stroke-width="3.5"/>'
        f'<circle cx="72" cy="14" r="6.5" fill="{tint}" stroke="{accent}" stroke-width="3.5"/>'
    )


def icon_inhibitor(accent, ink, tint):
    return (
        f'<g transform="rotate(-35 50 50)"><rect x="18" y="38" width="64" height="24" rx="12" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
        f'<path d="M50 38 L50 62" stroke="{accent}" stroke-width="3.5" opacity="0.6"/></g>'
    )


def icon_membrane(accent, ink, tint):
    heads = []
    for i in range(5):
        x = 12 + i * 19
        heads.append(circle(x, 30, 5, accent, opacity=0.75))
        heads.append(circle(x, 66, 5, accent, opacity=0.75))
        heads.append(line(x, 35, x, 44, accent, 2.5, opacity=0.45))
        heads.append(line(x, 61, x, 52, accent, 2.5, opacity=0.45))
    return "".join(heads) + f'<rect x="4" y="45" width="92" height="8" fill="{tint}" opacity="0.5"/>'


def icon_mitochondrion(accent, ink, tint):
    return (
        f'<ellipse cx="50" cy="50" rx="40" ry="24" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
        f'<path d="M18 50 C28 34 38 64 48 48 C58 32 68 64 80 46" fill="none" stroke="{accent}" stroke-width="3.5" stroke-linecap="round"/>'
        f'<path d="M18 58 C28 44 38 70 48 56" fill="none" stroke="{accent}" stroke-width="2.5" opacity="0.6"/>'
    )


def icon_chip(accent, ink, tint):
    pins = []
    for i in range(4):
        off = 26 + i * 12
        pins.append(line(off, 8, off, 22, accent, 3))
        pins.append(line(off, 78, off, 92, accent, 3))
        pins.append(line(8, off, 22, off, accent, 3))
        pins.append(line(78, off, 92, off, accent, 3))
    return ("".join(pins) +
            f'<rect x="22" y="22" width="56" height="56" rx="6" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
            f'<rect x="34" y="34" width="32" height="32" rx="3" fill="none" stroke="{accent}" stroke-width="2.5" opacity="0.65"/>'
            f'<circle cx="50" cy="50" r="5" fill="{accent}" opacity="0.7"/>')


def icon_petri(accent, ink, tint):
    dots = "".join(circle(50 + 24 * math.cos(i * 1.4), 50 + 24 * math.sin(i * 1.4), 3.5, accent, opacity=0.65)
                   for i in range(7))
    return (f'<circle cx="50" cy="50" r="38" fill="{tint}" stroke="{accent}" stroke-width="4.5"/>'
            f'<circle cx="50" cy="50" r="32" fill="none" stroke="{accent}" stroke-width="2" opacity="0.45"/>{dots}')


def icon_brain(accent, ink, tint):
    return (
        f'<path d="M50 12 C30 8 18 22 20 36 C10 42 12 58 22 62 C20 76 34 88 48 82 C50 88 56 88 58 82 C74 88 86 74 82 60 C92 54 90 38 80 34 C82 20 68 8 50 12 Z" '
        f'fill="{tint}" stroke="{accent}" stroke-width="4.5" stroke-linejoin="round"/>'
        f'<path d="M50 14 L50 82 M34 26 C40 32 40 40 34 46 M66 26 C60 32 60 40 66 46 M30 58 C38 54 42 62 38 70 M70 58 C62 54 58 62 62 70" '
        f'fill="none" stroke="{accent}" stroke-width="2.8" opacity="0.6" stroke-linecap="round"/>'
    )


def icon_question(accent, ink, tint):
    return (circle(50, 50, 38, tint, accent, 4.5) +
            f'<text x="50" y="68" font-size="52" font-weight="bold" text-anchor="middle" fill="{accent}">?</text>')


def icon_check(accent, ink, tint):
    return (circle(50, 50, 38, tint, accent, 4.5) +
            f'<path d="M30 52 L44 66 L72 36" fill="none" stroke="{accent}" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>')


def icon_cross(accent, ink, tint):
    return (circle(50, 50, 38, tint, accent, 4.5) +
            f'<path d="M34 34 L66 66 M66 34 L34 66" stroke="{accent}" stroke-width="7" stroke-linecap="round"/>')


def icon_arrow(accent, ink, tint):
    return (f'<path d="M12 50 L70 50 M52 30 L74 50 L52 70" fill="none" stroke="{accent}" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>')


ICONS = {
    "protein": icon_protein, "receptor": icon_receptor, "cell": icon_cell,
    "nucleus": icon_nucleus, "dna": icon_dna, "rna": icon_rna, "virus": icon_virus,
    "bacterium": icon_bacterium, "molecule": icon_molecule,
    "nanoparticle": icon_nanoparticle, "tissue": icon_tissue, "mouse": icon_mouse,
    "human": icon_human, "flask": icon_flask, "device": icon_device,
    "database": icon_database, "document": icon_document, "antibody": icon_antibody,
    "inhibitor": icon_inhibitor, "membrane": icon_membrane,
    "mitochondrion": icon_mitochondrion, "chip": icon_chip, "petri": icon_petri,
    "brain": icon_brain, "question": icon_question, "check": icon_check,
    "cross": icon_cross, "arrow": icon_arrow,
}


def icon_svg(name, x, y, size, accent, ink="#333333", tint="#EEF3F8"):
    fn = ICONS.get(str(name or "").strip().lower())
    if fn is None:
        fn = icon_protein
    body = fn(accent, ink, tint)
    return (f'<g transform="translate({fmt(x)},{fmt(y)}) scale({fmt(size / 100.0, 4)})">'
            f'<g>{body}</g></g>')


# ------------------------------------------------------------------ arrows ----
def arrow_head(x, y, angle, color, size=12.0, style="filled"):
    """Arrowhead at (x,y) pointing along angle radians."""
    if style == "tbar":
        # perpendicular bar centred on the endpoint
        dx, dy = math.cos(angle), math.sin(angle)
        px, py = -dy, dx
        return line(x - px * size * 0.8, y - py * size * 0.8,
                    x + px * size * 0.8, y + py * size * 0.8, color, 4.0)
    if style == "open":
        return circle(x, y, size * 0.45, "#FFFFFF", color, 2.5)
    p1 = (x, y)
    p2 = (x - size * math.cos(angle - 0.42), y - size * math.sin(angle - 0.42))
    p3 = (x - size * math.cos(angle + 0.42), y - size * math.sin(angle + 0.42))
    return polygon([p1, p2, p3], color)


def arrow_path(d, color, end=None, start=None, width=3.0, dash=None, head_size=13.0,
               head_style="filled", start_head=False, extra=""):
    svg = path(d, stroke=color, fill="none", sw=width, dash=dash, extra=extra)
    if end is not None:
        ex, ey, ang = end
        svg += arrow_head(ex, ey, ang, color, head_size, head_style)
    if start is not None and start_head:
        sx, sy, ang = start
        svg += arrow_head(sx, sy, ang + math.pi, color, head_size, head_style)
    return svg


def cubic_points(p0, p1, p2, p3, n=24):
    pts = []
    for i in range(n + 1):
        t = i / n
        mt = 1 - t
        x = mt ** 3 * p0[0] + 3 * mt ** 2 * t * p1[0] + 3 * mt * t ** 2 * p2[0] + t ** 3 * p3[0]
        y = mt ** 3 * p0[1] + 3 * mt ** 2 * t * p1[1] + 3 * mt * t ** 2 * p2[1] + t ** 3 * p3[1]
        pts.append((x, y))
    return pts


def bezier_d(p0, p1, p2, p3):
    return (f"M{fmt(p0[0])},{fmt(p0[1])} C{fmt(p1[0])},{fmt(p1[1])} "
            f"{fmt(p2[0])},{fmt(p2[1])} {fmt(p3[0])},{fmt(p3[1])}")


def polyline_d(pts):
    if not pts:
        return ""
    return "M" + " L".join(f"{fmt(x)},{fmt(y)}" for x, y in pts)


# ------------------------------------------------------------------- charts ----
SEQUENTIAL = ["#F7FBFF", "#DEEBF7", "#C6DBEF", "#9ECAE1", "#6BAED6",
              "#4292C6", "#2171B5", "#08519C", "#08306B"]


def seq_color(t, palette=None):
    pal = palette or SEQUENTIAL
    t = clamp(float(t), 0.0, 1.0)
    idx = t * (len(pal) - 1)
    i = int(math.floor(idx))
    j = min(len(pal) - 1, i + 1)
    return mix_color(pal[i], pal[j], idx - i)


class ChartResult:
    def __init__(self):
        self.svg = []
        self.legend = []
        self.warnings = []
        self.value_elements = []   # (element_id, raw_value, label, source)


def _series_values(series):
    out = []
    for v in series.get("values") or []:
        try:
            out.append(float(v))
        except Exception:
            out.append(None)
    return out


def draw_chart(chart, rect, style, chart_id="chart"):
    """Draw a chart inside rect [x,y,w,h]. Returns ChartResult."""
    res = ChartResult()
    x, y, w, h = rect
    if w < 160 or h < 140:
        res.warnings.append(f"{chart_id}: area too small ({fmt(w)}x{fmt(h)})")
        return res
    latin = style.get("font_family") or "DejaVu Sans"
    cjk = style.get("cjk_font_family") or "Droid Sans Fallback"
    base = float(style.get("body_px") or 26)
    small = float(style.get("small_px") or 21)
    ink = "#222222"
    muted = "#5A6672"
    grid = "#E4E8EE"
    axis = "#6B7480"
    ctype = str(chart.get("type") or "bar").lower()
    data = chart.get("data") or {}
    categories = [str(c) for c in (data.get("categories") or [])]
    series = data.get("series") or []
    if not series and isinstance(data.get("values"), list):
        series = [{"name": data.get("series_name") or chart.get("value_label") or "Value",
                   "values": data.get("values")}]
    if not series and isinstance(chart.get("values"), list):
        categories = [str(c) for c in (chart.get("categories") or [])]
        series = [{"name": chart.get("series_name") or "Value",
                   "values": chart.get("values")}]
    for s in series:
        vals = _series_values(s)
        if not categories and s.get("labels"):
            categories = [str(c) for c in s.get("labels")]
        if not categories and vals:
            categories = [str(i + 1) for i in range(len(vals))]
    if not series or not categories:
        res.warnings.append(f"{chart_id}: no chart series/categories")
        return res

    # limits
    flat = []
    for s in series:
        for v in _series_values(s):
            if v is not None and math.isfinite(v):
                flat.append(v)
    if not flat:
        res.warnings.append(f"{chart_id}: no numeric values")
        return res
    y_min = chart.get("y_min")
    y_max = chart.get("y_max")
    y_min = float(y_min) if y_min is not None else None
    y_max = float(y_max) if y_max is not None else None
    if y_min is None:
        y_min = 0.0 if (ctype in ("bar", "grouped_bar", "stacked_bar") or min(flat) >= 0) else min(flat)
    if y_max is None:
        y_max = max(flat)
    if y_max <= y_min:
        y_max = y_min + 1.0
    if y_max == y_min:
        y_max = y_min + 1.0
    pad = (y_max - y_min) * 0.12
    if chart.get("y_max") is None:
        y_max += pad
    if chart.get("y_min") is None and y_min < 0:
        y_min -= pad

    # layout
    title = str(chart.get("title") or "").strip()
    y_label = str(data.get("y_label") or chart.get("y_label") or "").strip()
    x_label = str(data.get("x_label") or chart.get("x_label") or "").strip()
    unit = str(data.get("unit") or chart.get("unit") or "").strip()
    if unit and y_label and unit.lower() not in y_label.lower():
        y_label = f"{y_label} ({unit})"
    if unit and not y_label:
        y_label = unit
    title_h = 0.0
    if title:
        title_px = base * 1.06
        title_lines = wrap_mixed(title, title_px, w * 0.94, latin, cjk)
        while len(title_lines) > 2 and title_px > base * 0.78:
            title_px -= 2.0
            title_lines = wrap_mixed(title, title_px, w * 0.94, latin, cjk)
        title_lines = title_lines[:2]
        if title_lines and title_lines[-1] != title and len(wrap_mixed(title, title_px, w * 0.94, latin, cjk)) > 2:
            title_lines[-1] = title_lines[-1].rstrip() + "…"
        title_h = len(title_lines) * title_px * 1.2
        res.svg.append(text_block(title_lines, x + w * 0.02, y, title_px, ink, "bold",
                                  "start", 1.15, latin, cjk)[0])
    top_pad = title_h + 18
    left = 0.0
    if y_label:
        left = base * 4.2
    right = w * 0.02 + (base * 1.6 if len(series) > 1 else 0.0)
    bottom = base * 2.9 if x_label else base * 1.9
    plot = [x + left, y + top_pad, max(20.0, w - left - right), max(20.0, h - top_pad - bottom)]
    px, py, pw, ph = plot

    def yscale(v):
        return py + ph - (float(v) - y_min) / (y_max - y_min) * ph

    # grid + y ticks
    ticks = nice_ticks(y_min, y_max, 5)
    for tv in ticks:
        yy = yscale(tv)
        if py - 1 <= yy <= py + ph + 1:
            res.svg.append(line(px, yy, px + pw, yy, grid, 1.2, dash="4 6"))
            label = signif_label(tv)
            res.svg.append(text_block([label], px - 10, yy - small * 0.6, small, muted, "normal",
                                      "end", 1.1, latin, cjk)[0])
    res.svg.append(line(px, py, px, py + ph, axis, 1.6))
    res.svg.append(line(px, py + ph, px + pw, py + ph, axis, 1.6))
    if y_label:
        # rotated label
        res.svg.append(
            f'<text x="{fmt(x + base * 0.85)}" y="{fmt(py + ph / 2)}" font-size="{fmt(small)}" '
            f'fill="{muted}" text-anchor="middle" transform="rotate(-90 {fmt(x + base * 0.85)} {fmt(py + ph / 2)})">'
            f'<tspan font-family="{escape_xml(latin if not has_cjk(y_label) else cjk)}">{escape_xml(y_label)}</tspan></text>')
        res.svg.append("")

    n = len(categories)
    cat_centers = []
    if ctype in ("line", "dot"):
        cat_centers = [px + pw * (i + 0.5) / n for i in range(n)]
    else:
        cat_centers = [px + pw * (i + 0.5) / n for i in range(n)]

    def draw_category_labels(labels, positions=None):
        pos = positions or cat_centers
        for i, c in enumerate(labels[:len(pos)]):
            lines = wrap_mixed(c, small * 0.98, (pw / max(1, n)) * 1.15, latin, cjk, max_lines=2)
            res.svg.append(text_block(lines, pos[i], py + ph + 10, small * 0.98, muted,
                                      "normal", "middle", 1.12, latin, cjk)[0])

    # draw by type
    if ctype in ("bar", "grouped_bar", "stacked_bar"):
        s_count = max(1, len(series))
        group_w = pw / max(1, n)
        gap = min(group_w * 0.18, 14)
        bar_w = max(6.0, (group_w - gap * 2) / s_count * 0.78)
        if ctype == "stacked_bar":
            bar_w = max(8.0, group_w * 0.52)
        for i, cat in enumerate(categories):
            cx = cat_centers[i]
            if ctype == "stacked_bar":
                acc = 0.0
                for si, s in enumerate(series):
                    vals = _series_values(s)
                    v = vals[i] if i < len(vals) else None
                    if v is None:
                        continue
                    y0, y1 = yscale(acc), yscale(acc + v)
                    res.svg.append(rounded(cx - bar_w / 2, min(y0, y1), bar_w, max(1, abs(y1 - y0)),
                                           _series_color(s, si, style), "none", 0, rx=3))
                    if abs(y1 - y0) > 16:
                        res.svg.append(text_block([signif_label(v)], cx, min(y0, y1) + 4,
                                                  small * 0.86, "#FFFFFF", "bold", "middle",
                                                  1.0, latin, cjk)[0])
                    acc += v
            else:
                for si, s in enumerate(series):
                    vals = _series_values(s)
                    v = vals[i] if i < len(vals) else None
                    if v is None:
                        continue
                    offset = (si - (s_count - 1) / 2) * (bar_w + gap * 0.35)
                    bx = cx + offset - bar_w / 2
                    y0, y1 = yscale(0), yscale(v)
                    color = _series_color(s, si, style)
                    res.svg.append(rounded(bx, min(y0, y1), bar_w, max(1.0, abs(y1 - y0)),
                                           color, "none", 0, rx=min(4.0, bar_w / 3)))
                    label = signif_label(v, (s.get("value_labels") or [None] * (i + 1))[i]
                                         if isinstance(s.get("value_labels"), list) and i < len(s.get("value_labels")) else None)
                    # only draw a value label when it fits above the bar without
                    # colliding with a neighbour or the category labels
                    bar_h = abs(y1 - y0)
                    pitch = (bar_w + gap * 0.35) if s_count > 1 else group_w
                    lab_fs = small * 0.92
                    lab_w = measure_mixed(str(label), lab_fs, latin, cjk)
                    if s_count > 1 and lab_w > pitch * 0.98:
                        lab_fs = small * 0.72
                        lab_w = measure_mixed(str(label), lab_fs, latin, cjk)
                    if bar_h >= small * 0.75 and (s_count == 1 or lab_w <= pitch * 1.02):
                        ly = min(y0, y1) - 6
                        if ly < py + small:
                            ly = max(y0, y1) + small * 0.95
                        res.svg.append(text_block([label], bx + bar_w / 2, ly - small * 0.55,
                                                  lab_fs, ink, "bold", "middle", 1.0, latin, cjk)[0])
                    errs = s.get("errors") or []
                    if i < len(errs) and errs[i] is not None:
                        try:
                            ev = float(errs[i])
                        except Exception:
                            ev = None
                        if ev is not None:
                            et = yscale(v + ev)
                            eb = yscale(max(y_min, v - ev))
                            res.svg.append(line(bx + bar_w / 2, et, bx + bar_w / 2, eb, ink, 2))
                            for yy in (et, eb):
                                res.svg.append(line(bx + bar_w / 2 - 5, yy, bx + bar_w / 2 + 5, yy, ink, 2))
                    res.value_elements.append({
                        "id": f"{chart_id}-s{si}-v{i}", "value": v,
                        "label": label, "category": cat,
                        "series": s.get("name") or f"series {si + 1}",
                        "source": s.get("source") or (s.get("sources") or [None] * (i + 1))[i]
                        if isinstance(s.get("sources"), list) and i < len(s.get("sources")) else s.get("source")})
    elif ctype in ("line", "scatter"):
        cat_pos = _category_x(categories, px, pw)
        for si, s in enumerate(series):
            vals = _series_values(s)
            pts = [(cat_pos[i], yscale(v)) for i, v in enumerate(vals) if v is not None]
            color = _series_color(s, si, style)
            if len(pts) > 1 and ctype == "line":
                res.svg.append(path(polyline_d(pts), stroke=color, fill="none", sw=3.0))
            for i, (xx, yy) in enumerate(pts):
                res.svg.append(circle(xx, yy, 6.5, "#FFFFFF", color, 3.0))
            res.legend.append({"type": "line", "color": color, "label": s.get("name") or f"Series {si + 1}"})
    elif ctype in ("dot", "forest"):
        cat_pos = _category_x(categories, px, pw)
        for si, s in enumerate(series):
            vals = _series_values(s)
            color = _series_color(s, si, style)
            for i, v in enumerate(vals):
                if v is None:
                    continue
                xx = cat_pos[i] + (si - (len(series) - 1) / 2) * 10
                yy = yscale(v)
                res.svg.append(circle(xx, yy, 7.5, color, "none"))
                lows = s.get("ci_low") or s.get("errors") or []
                highs = s.get("ci_high") or s.get("errors") or []
                if i < len(lows) and i < len(highs) and lows[i] is not None and highs[i] is not None:
                    try:
                        lo, hi = (float(lows[i]), float(highs[i])) if s.get("ci_low") else (
                            v - float(lows[i]), v + float(highs[i]))
                    except Exception:
                        lo = hi = None
                    if lo is not None and hi is not None:
                        ylo, yhi = yscale(lo), yscale(hi)
                        res.svg.append(line(xx, yhi, xx, ylo, color, 2.2))
                        for yy in (ylo, yhi):
                            res.svg.append(line(xx - 5, yy, xx + 5, yy, color, 2.2))
                res.value_elements.append({
                    "id": f"{chart_id}-s{si}-v{i}", "value": v,
                    "label": signif_label(v), "category": categories[i],
                    "series": s.get("name") or f"series {si + 1}",
                    "source": (s.get("source") or (s.get("sources") or [None] * (i + 1))[i]
                               if isinstance(s.get("sources"), list) and i < len(s.get("sources")) else s.get("source"))})
            res.legend.append({"type": "line", "color": color, "label": s.get("name") or f"Series {si + 1}"})
    elif ctype == "heatmap":
        matrix = data.get("matrix") or []
        rows = [str(r) for r in (data.get("rows") or chart.get("rows") or [])]
        cols = categories or [str(c) for c in (data.get("columns") or [])]
        if not matrix and series:
            matrix = [_series_values(s) for s in series]
            rows = [s.get("name") or f"row {i + 1}" for i, s in enumerate(series)]
        if not matrix:
            res.warnings.append(f"{chart_id}: heatmap has no matrix")
            return res
        flat_m = [v for row in matrix for v in row if v is not None]
        if not flat_m:
            return res
        vmin, vmax = min(flat_m), max(flat_m)
        if vmax == vmin:
            vmax = vmin + 1
        left_hm = base * 2.2
        top_hm = 6
        bottom_hm = base * 2.6
        lm = [px + left_hm, py + top_hm, pw - left_hm - 8, ph - top_hm - bottom_hm]
        cw = lm[2] / max(1, len(cols))
        chh = lm[3] / max(1, len(rows))
        for ri, row in enumerate(matrix):
            for ci, v in enumerate(row):
                if ci >= len(cols):
                    continue
                t = (float(v) - vmin) / (vmax - vmin) if v is not None else 0.0
                res.svg.append(rounded(lm[0] + ci * cw + 2, lm[1] + ri * chh + 2, cw - 4, chh - 4,
                                       seq_color(t), "none", 0, rx=3))
                if v is not None and cw > 34 and chh > 20:
                    tc = "#FFFFFF" if t > 0.55 else "#10243A"
                    res.svg.append(text_block([signif_label(v)], lm[0] + ci * cw + cw / 2,
                                              lm[1] + ri * chh + chh / 2 - small * 0.45,
                                              small * 0.86, tc, "bold", "middle", 1.0, latin, cjk)[0])
        for ri, row in enumerate(rows):
            res.svg.append(text_block([row], lm[0] - 8, lm[1] + ri * chh + chh / 2 - small * 0.45,
                                      small * 0.9, muted, "normal", "end", 1.0, latin, cjk)[0])
        for ci, col in enumerate(cols):
            res.svg.append(text_block([col], lm[0] + ci * cw + cw / 2, lm[1] + lm[3] + 8,
                                      small * 0.9, muted, "normal", "middle", 1.05, latin, cjk)[0])
        # colorbar
        cbx = lm[0] + lm[2] - 120
        cby = lm[1] + lm[3] + base * 1.5
        res.svg.append(text_block([signif_label(vmin)], cbx - 6, cby - small * 0.5, small * 0.8,
                                  muted, "normal", "end", 1.0, latin, cjk)[0])
        res.svg.append(text_block([signif_label(vmax)], cbx + 126, cby - small * 0.5, small * 0.8,
                                  muted, "normal", "start", 1.0, latin, cjk)[0])
        for i in range(40):
            res.svg.append(rounded(cbx + i * 3, cby - 5, 3.2, 10, seq_color(i / 39), "none", 0, rx=0))
        res.legend.append({"type": "gradient", "label": chart.get("scale_label") or "low → high"})
    else:
        res.warnings.append(f"{chart_id}: unsupported chart type {ctype}")
        return res

    if ctype in ("bar", "grouped_bar", "stacked_bar", "heatmap") and not res.legend:
        for si, s in enumerate(series):
            res.legend.append({"type": "swatch", "color": _series_color(s, si, style),
                               "label": s.get("name") or f"Series {si + 1}"})
    draw_category_labels(categories)
    # significance annotations: just above the tallest bar of the category,
    # clamped inside the plot so they never collide with the panel subtitle
    for item in chart.get("significance") or []:
        if not isinstance(item, dict):
            continue
        g1 = str(item.get("group1") or item.get("group") or "")
        idx = next((i for i, c in enumerate(categories) if str(c).strip() == g1.strip()), None)
        if idx is None:
            continue
        tops = []
        for s in series:
            vals = _series_values(s)
            if idx < len(vals) and vals[idx] is not None:
                tops.append(yscale(vals[idx]))
        yy = max(py + small * 1.15, (min(tops) if tops else py + small * 1.15) - small * 1.75)
        xx = cat_centers[idx]
        res.svg.append(line(xx - 14, yy, xx + 14, yy, ink, 1.6))
        res.svg.append(text_block([str(item.get("label") or "*")], xx, yy - small * 0.95,
                                  small * 0.9, ink, "bold", "middle", 1.0, latin, cjk)[0])
    if x_label:
        res.svg.append(text_block([x_label], px + pw / 2, py + ph + base * 2.15, base * 0.92,
                                  muted, "normal", "middle", 1.1, latin, cjk)[0])
    # optional in-chart legend (off by default: the page legend carries every
    # series once, which also avoids collisions with significance marks)
    if chart.get("inline_legend") and len(res.legend) > 1 and ctype != "heatmap":
        lx = px + pw - 4
        ly = py - base * 0.1
        for item in reversed(res.legend):
            txt = str(item.get("label") or "")
            tw = measure_mixed(txt, small * 0.85, latin, cjk)
            lx -= tw + 34
            res.svg.append(line(lx, ly, lx + 18, ly, item.get("color") or muted, 3.5))
            res.svg.append(text_block([txt], lx + 24, ly - small * 0.42, small * 0.85, muted,
                                      "normal", "start", 1.0, latin, cjk)[0])
        res.legend = []  # avoid duplication in the global legend
    # n / error-bar note is carried by the panel subtitle (chart["note"]);
    # draw it inline only when explicitly requested.
    note = chart.get("note")
    if note and chart.get("inline_note"):
        res.svg.append(text_block([str(note)], px + pw, py - small * 0.55, small * 0.8,
                                  muted, "normal", "end", 1.05, latin, cjk)[0])
    return res


def _series_color(series, idx, style):
    c = series.get("color")
    if c:
        return c
    pal = style.get("series_palette") or ["#0072B2", "#E69F00", "#009E73", "#D55E00",
                                          "#CC79A7", "#56B4E9", "#666666", "#F0E442"]
    return pal[idx % len(pal)]


def _category_x(categories, px, pw):
    n = max(1, len(categories))
    return [px + pw * (i + 0.5) / n for i in range(n)]
