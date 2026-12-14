"""svgkit.py - deterministic, dependency-light SVG construction for scientific figures.

All geometry is in millimetres (the SVG user unit == 1 mm).  Text is measured with
Pillow using the actual font files that will be used for rendering, and every text
string is emitted as one <text> element per script run (Latin / CJK) with an explicit
font-family, so no glyph is ever left to an unreliable fallback chain.

Only stdlib + Pillow are required.  PyMuPDF (`pymupdf`/`fitz`) is used when present
to check real glyph coverage; otherwise a Unicode-range heuristic is used.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import subprocess

MM_PER_PT = 25.4 / 72.0
PT_PER_MM = 72.0 / 25.4
PX = 200.0  # font size used for measuring (pixels per em)

# --------------------------------------------------------------------------- #
# fonts
# --------------------------------------------------------------------------- #

LATIN_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]
CJK_CANDIDATES = [
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansSC-Regular.otf",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
]

CJK_RANGES = (
    (0x2E80, 0x2EFF), (0x2F00, 0x2FDF), (0x3000, 0x303F), (0x3040, 0x30FF),
    (0x3100, 0x312F), (0x3200, 0x33FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF), (0xFE30, 0xFE4F), (0xFF00, 0xFFEF), (0x20000, 0x2FA1F),
)

_FC_CACHE: dict = {}


def _in_cjk(cp: int) -> bool:
    return any(a <= cp <= b for a, b in CJK_RANGES)


def _fc_files(pattern: str) -> list:
    try:
        out = subprocess.run(["fc-list", ":file", "file"], capture_output=True,
                             text=True, timeout=10).stdout
    except Exception:
        return []
    files = [ln.strip() for ln in out.splitlines() if ln.strip()]
    return [f for f in files if re.search(pattern, f, re.I)]


def _discover(kind: str) -> list:
    if kind in _FC_CACHE:
        return _FC_CACHE[kind]
    found = []
    if kind == "cjk":
        found += _fc_files(r"(cjk|sourcehan|source-han|notosanssc|droid.*fallback|wqy|uming|ukai)")
        found += CJK_CANDIDATES
    else:
        found += _fc_files(r"/(dejavusans|liberationsans-regular|notosans-regular|ubuntu-r)\.ttf$")
        found += LATIN_CANDIDATES
    seen, out = set(), []
    for f in found:
        if f not in seen and os.path.exists(f):
            seen.add(f)
            out.append(f)
    _FC_CACHE[kind] = out
    return out


FAMILY_BY_FILE = {
    "DejaVuSans.ttf": "DejaVu Sans",
    "DejaVuSans-Bold.ttf": "DejaVu Sans",
    "LiberationSans-Regular.ttf": "Liberation Sans",
    "NotoSans-Regular.ttf": "Noto Sans",
    "Ubuntu-R.ttf": "Ubuntu",
    "DroidSansFallbackFull.ttf": "Droid Sans Fallback",
}


def _real_family(path: str) -> str:
    base = os.path.basename(path)
    if base in FAMILY_BY_FILE:
        return FAMILY_BY_FILE[base]
    m = re.match(r"(NotoSansCJK[^-]*|NotoSerifCJK[^-]*|SourceHanSans[^-]*|NotoSansSC|wqy-zenhei|uming)", base, re.I)
    if m:
        return {"NotoSansSC": "Noto Sans SC", "uming": "AR PL UMing CN",
                "wqy-zenhei": "WenQuanYi Zen Hei"}.get(m.group(1), m.group(1))
    try:
        out = subprocess.run(["fc-match", "-f", "%{family}", path], capture_output=True,
                             text=True, timeout=5).stdout.strip()
        if out:
            return out.split(",")[0]
    except Exception:
        pass
    return os.path.splitext(base)[0]


class FontFace:
    def __init__(self, family: str, path: str):
        from PIL import ImageFont
        self.family = _real_family(path)
        self.path = path
        self._font = ImageFont.truetype(path, int(PX))
        self._metrics = self._font.getmetrics()
        self._fitz = None
        self._glyph: dict = {}
        try:  # optional, for true cmap coverage
            import pymupdf
            self._fitz = pymupdf.Font(fontfile=path)
        except Exception:
            try:
                import fitz
                self._fitz = fitz.Font(fontfile=path)
            except Exception:
                self._fitz = None

    # -- measurement ------------------------------------------------------- #
    def width_px(self, s: str) -> float:
        return float(self._font.getlength(s))

    def width_mm(self, s: str, size_pt: float) -> float:
        return self.width_px(s) * (size_pt * MM_PER_PT) / PX

    def has(self, ch: str) -> bool:
        if ch in self._glyph:
            return self._glyph[ch]
        cp = ord(ch)
        if ch in ("\n", "\t", "​"):
            res = True
        elif self._fitz is not None:
            try:
                res = self._fitz.has_glyph(cp) > 0
            except Exception:
                res = _in_cjk(cp) if self.family.startswith("CJK") else not _in_cjk(cp)
        else:
            res = _in_cjk(cp) if self.family.startswith("CJK") else not _in_cjk(cp)
        self._glyph[ch] = res
        return res

    def metrics(self):
        return self._metrics  # (ascent_px, descent_px)


_FONTS: dict = {}


def init_fonts(prefer: str | None = None) -> dict:
    """Locate a Latin and a CJK face.  Returns a diagnostics dict."""
    if _FONTS:
        return _FONTS.setdefault("diag", {})
    latin_paths = _discover("latin")
    cjk_paths = _discover("cjk")
    latin = FontFace("Latin", latin_paths[0]) if latin_paths else None
    cjk = FontFace("CJK", cjk_paths[0]) if cjk_paths else None
    _FONTS["latin"] = latin
    _FONTS["cjk"] = cjk
    diag = {
        "latin_family": latin.family if latin else None,
        "latin_file": latin.path if latin else None,
        "cjk_family": cjk.family if cjk else None,
        "cjk_file": cjk.path if cjk else None,
        "cjk_available": cjk is not None,
        "glyph_check": "pymupdf-cmap" if (latin and latin._fitz) else "unicode-range",
    }
    _FONTS["diag"] = diag
    return diag


def font_diag() -> dict:
    return init_fonts()


def font_for(ch: str) -> FontFace:
    latin, cjk = _FONTS.get("latin"), _FONTS.get("cjk")
    if ch.isspace():
        return latin or cjk
    if latin and latin.has(ch):
        return latin
    if cjk and cjk.has(ch):
        return cjk
    return latin or cjk


def runs_for(s: str) -> list:
    """Split a string into [(FontFace, text)] runs of uniform font."""
    out: list = []
    for ch in s:
        f = font_for(ch)
        if out and out[-1][0] is f:
            out[-1][1].append(ch)
        else:
            out.append((f, [ch]))
    return [(f, "".join(chars)) for f, chars in out]


def measure(s: str, size_pt: float) -> float:
    if not s:
        return 0.0
    total = 0.0
    for f, t in runs_for(s):
        total += f.width_mm(t, size_pt)
    return total


def dominant_face(s: str) -> FontFace:
    for ch in s:
        if not ch.isspace():
            return font_for(ch)
    return _FONTS.get("latin") or _FONTS.get("cjk")


def vmetrics(s: str, size_pt: float):
    """(ascent_mm, descent_mm) for the dominant face of s."""
    f = dominant_face(s)
    asc, desc = f.metrics()
    k = size_pt * MM_PER_PT / PX
    return asc * k, desc * k


def baseline_offset(s: str, size_pt: float) -> float:
    """Offset from a line's vertical centre to its baseline."""
    asc, desc = vmetrics(s, size_pt)
    return (asc - desc) / 2.0


def text_width(s: str, size_pt: float) -> float:
    return measure(s, size_pt)


# --------------------------------------------------------------------------- #
# wrapping
# --------------------------------------------------------------------------- #

_TOKEN = re.compile(r"[A-Za-z0-9_@#&%\.\,\;\:\!\?\'\"\+\-\*/\\<>=\(\)\[\]\{\}\|\~\^\$°µ±×÷≈≤≥→←↑↓↔]+|\s+|.")


def wrap(text: str, max_w: float, size_pt: float) -> list:
    """Greedy wrap that keeps Latin words whole and breaks CJK per character."""
    if not text:
        return []
    out = []
    for para in str(text).split("\n"):
        if measure(para, size_pt) <= max_w:
            out.append(para)
            continue
        units = _TOKEN.findall(para)
        cur = ""
        for u in units:
            if u == "\n":
                out.append(cur.rstrip())
                cur = ""
                continue
            trial = cur + u
            if not cur or measure(trial, size_pt) <= max_w:
                cur = trial
            elif u.isspace():
                out.append(cur.rstrip())
                cur = ""
            else:
                out.append(cur.rstrip())
                cur = u.lstrip() if u.isspace() else u
                # hard-break a single over-long token
                while measure(cur, size_pt) > max_w and len(cur) > 1:
                    lo = 1
                    while lo < len(cur) and measure(cur[:lo + 1], size_pt) <= max_w:
                        lo += 1
                    out.append(cur[:lo])
                    cur = cur[lo:]
        if cur.strip() or not out:
            out.append(cur.rstrip())
    return [l for l in out if l != ""] or [""]


def wrap_height(text: str, max_w: float, size_pt: float, lh_factor: float = 1.32) -> float:
    return len(wrap(text, max_w, size_pt)) * size_pt * MM_PER_PT * lh_factor


# --------------------------------------------------------------------------- #
# SVG document
# --------------------------------------------------------------------------- #

def esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def attr(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _num(v: float) -> str:
    s = f"{float(v):.3f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


class SVG:
    """Layered SVG document.  1 user unit == 1 mm."""

    def __init__(self, width_mm: float, height_mm: float, title: str = "",
                 creator: str = "labfig"):
        self.w = float(width_mm)
        self.h = float(height_mm)
        self.title = title
        self.creator = creator
        self.layers: list = []
        self.defs: list = []
        self.meta: dict = {}
        self._depth = 0
        self.cur: list | None = None
        self._markers: dict = {}
        self._ids: set = set()
        self.font_log: dict = {}
        self.layer("00_background", "00 Background")

    # -- layers / groups --------------------------------------------------- #
    def layer(self, key: str, label: str):
        if self._depth:
            raise RuntimeError("cannot switch layer inside an open group")
        self.layers.append({"key": key, "label": label, "items": []})
        self.cur = self.layers[-1]["items"]

    def add(self, s: str):
        if self.cur is None:
            raise RuntimeError("no active layer")
        self.cur.append(s)

    def group(self, gid: str, label: str | None = None, title: str | None = None,
              desc: str | None = None, extra: str = ""):
        gid = self._uniq_id(gid)
        bits = [f'<g id="{attr(gid)}"']
        if label:
            bits.append(f' inkscape:label="{attr(label)}"')
        if extra:
            bits.append(" " + extra)
        bits.append(">")
        if title:
            bits.append(f"<title>{esc(title)}</title>")
        if desc:
            bits.append(f"<desc>{esc(desc)}</desc>")
        self.add("".join(bits))
        self._depth += 1

    def end(self):
        if self._depth <= 0:
            raise RuntimeError("unbalanced group end")
        self.add("</g>")
        self._depth -= 1

    def _uniq_id(self, gid: str) -> str:
        base = re.sub(r"[^A-Za-z0-9_.\-]", "-", str(gid))
        cand, i = base, 1
        while cand in self._ids:
            i += 1
            cand = f"{base}-{i}"
        self._ids.add(cand)
        return cand

    # -- defs -------------------------------------------------------------- #
    def marker(self, color: str, size: float = 3.0, shape: str = "triangle") -> str:
        key = "ar-%s-%s-%s" % (re.sub(r"[^0-9a-zA-Z]", "", color or "000"),
                               _num(size).replace(".", "p"), shape)
        if key in self._markers:
            return key
        self._markers[key] = True
        if shape == "open":
            body = (f'<path d="M0.6,0.8 L9.6,5 L0.6,9.2" fill="none" stroke="{color}" '
                    f'stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>')
        else:
            body = f'<path d="M0.2,0.4 L9.6,5 L0.2,9.6 z" fill="{color}"/>'
        self.defs.append(
            f'<marker id="{key}" viewBox="0 0 10 10" refX="9.6" refY="5" '
            f'markerWidth="{_num(size)}" markerHeight="{_num(size)}" '
            f'markerUnits="userSpaceOnUse" orient="auto-start-reverse">{body}</marker>')
        return key

    def clip_rect(self, cid: str, x, y, w, h) -> str:
        cid = self._uniq_id(cid)
        self.defs.append(f'<clipPath id="{cid}"><rect x="{_num(x)}" y="{_num(y)}" '
                         f'width="{_num(w)}" height="{_num(h)}"/></clipPath>')
        return cid

    # -- primitives -------------------------------------------------------- #
    def rect(self, x, y, w, h, fill="none", stroke="none", sw=0.3, rx=0.0,
             dash=None, opacity=None, extra=""):
        a = [f'x="{_num(x)}"', f'y="{_num(y)}"', f'width="{_num(w)}"',
             f'height="{_num(h)}"', f'fill="{fill}"']
        if stroke and stroke != "none":
            a += [f'stroke="{stroke}"', f'stroke-width="{_num(sw)}"']
        if rx:
            a.append(f'rx="{_num(rx)}"')
        if dash:
            a.append(f'stroke-dasharray="{dash}"')
        if opacity is not None:
            a.append(f'opacity="{_num(opacity)}"')
        if extra:
            a.append(extra)
        self.add(f'<rect {" ".join(a)}/>')

    def line(self, x1, y1, x2, y2, stroke="#333", sw=0.35, dash=None,
             linecap="round", extra=""):
        a = [f'x1="{_num(x1)}"', f'y1="{_num(y1)}"', f'x2="{_num(x2)}"',
             f'y2="{_num(y2)}"', f'stroke="{stroke}"', f'stroke-width="{_num(sw)}"',
             f'stroke-linecap="{linecap}"']
        if dash:
            a.append(f'stroke-dasharray="{dash}"')
        if extra:
            a.append(extra)
        self.add(f'<line {" ".join(a)}/>')

    def polyline(self, pts, stroke="#333", sw=0.35, fill="none", dash=None,
                 marker_end=None, marker_start=None, linejoin="round", opacity=None):
        p = " ".join(f"{_num(x)},{_num(y)}" for x, y in pts)
        a = [f'points="{p}"', f'fill="{fill}"', f'stroke="{stroke}"',
             f'stroke-width="{_num(sw)}"', f'stroke-linejoin="{linejoin}"',
             'stroke-linecap="round"']
        if dash:
            a.append(f'stroke-dasharray="{dash}"')
        if marker_end:
            a.append(f'marker-end="url(#{marker_end})"')
        if marker_start:
            a.append(f'marker-start="url(#{marker_start})"')
        if opacity is not None:
            a.append(f'opacity="{_num(opacity)}"')
        self.add(f'<polyline {" ".join(a)}/>')

    def path(self, d, stroke="#333", sw=0.35, fill="none", dash=None,
             marker_end=None, marker_start=None, opacity=None):
        a = [f'd="{d}"', f'fill="{fill}"', f'stroke="{stroke}"',
             f'stroke-width="{_num(sw)}"', 'stroke-linejoin="round"',
             'stroke-linecap="round"']
        if dash:
            a.append(f'stroke-dasharray="{dash}"')
        if marker_end:
            a.append(f'marker-end="url(#{marker_end})"')
        if marker_start:
            a.append(f'marker-start="url(#{marker_start})"')
        if opacity is not None:
            a.append(f'opacity="{_num(opacity)}"')
        self.add(f'<path {" ".join(a)}/>')

    def circle(self, cx, cy, r, fill="none", stroke="none", sw=0.3, dash=None):
        a = [f'cx="{_num(cx)}"', f'cy="{_num(cy)}"', f'r="{_num(r)}"',
             f'fill="{fill}"']
        if stroke and stroke != "none":
            a += [f'stroke="{stroke}"', f'stroke-width="{_num(sw)}"']
        if dash:
            a.append(f'stroke-dasharray="{dash}"')
        self.add(f'<circle {" ".join(a)}/>')

    def ellipse(self, cx, cy, rx, ry, fill="none", stroke="none", sw=0.3, dash=None):
        a = [f'cx="{_num(cx)}"', f'cy="{_num(cy)}"', f'rx="{_num(rx)}"',
             f'ry="{_num(ry)}"', f'fill="{fill}"']
        if stroke and stroke != "none":
            a += [f'stroke="{stroke}"', f'stroke-width="{_num(sw)}"']
        if dash:
            a.append(f'stroke-dasharray="{dash}"')
        self.add(f'<ellipse {" ".join(a)}/>')

    def polygon(self, pts, fill="none", stroke="none", sw=0.3, dash=None):
        p = " ".join(f"{_num(x)},{_num(y)}" for x, y in pts)
        a = [f'points="{p}"', f'fill="{fill}"']
        if stroke and stroke != "none":
            a += [f'stroke="{stroke}"', f'stroke-width="{_num(sw)}"']
        if dash:
            a.append(f'stroke-dasharray="{dash}"')
        self.add(f'<polygon {" ".join(a)}/>')

    # -- text -------------------------------------------------------------- #
    def text(self, x, y, s, size_pt=7.0, anchor="start", fill="#1a1a1a",
             weight="normal", style="normal", rotate=None, role=None,
             halo=False, halo_pad=0.55, opacity=None, family=None):
        """Draw text; (x, y) is the baseline origin (before rotation)."""
        s = "" if s is None else str(s)
        if not s.strip():
            return 0.0
        total = measure(s, size_pt)
        x0 = x - total / 2.0 if anchor == "middle" else (x - total if anchor == "end" else x)
        base = baseline_offset(s, size_pt)
        yb = y + base
        if halo:
            asc, desc = vmetrics(s, size_pt)
            self.rect(x0 - halo_pad, yb - asc - halo_pad * 0.4,
                      total + 2 * halo_pad, asc + desc + halo_pad * 0.8,
                      fill=halo if isinstance(halo, str) else "#ffffff",
                      stroke="none", rx=0.5)
        rot = f' transform="rotate({_num(rotate)} {_num(x)} {_num(yb)})"' if rotate else ""
        common = f'font-size="{_num(size_pt * MM_PER_PT)}"'
        if weight and weight != "normal":
            common += f' font-weight="{weight}"'
        if style and style != "normal":
            common += f' font-style="{style}"'
        if opacity is not None:
            common += f' opacity="{_num(opacity)}"'
        if role:
            common += f' data-role="{attr(role)}"'
        cx = x0
        for face, run in runs_for(s):
            if not run:
                continue
            fam = family or face.family
            common_f = common + f' font-family="{attr(fam)}"'
            self.add(f'<text x="{_num(cx)}" y="{_num(yb)}" {common_f} '
                     f'fill="{fill}" xml:space="preserve"{rot}>{esc(run)}</text>')
            cx += face.width_mm(run, size_pt)
            self.font_log[face.family] = self.font_log.get(face.family, 0) + 1
        return total

    def text_block(self, x, top, lines, size_pt=6.6, anchor="start", fill="#1a1a1a",
                   weight="normal", lh=1.32, role=None, style="normal"):
        """Draw pre-wrapped lines starting at the top of the first line."""
        asc, _ = vmetrics("Ag中", size_pt)
        y = top + asc
        step = size_pt * MM_PER_PT * lh
        for ln in lines:
            self.text(x, y, ln, size_pt=size_pt, anchor=anchor, fill=fill,
                      weight=weight, role=role, style=style)
            y += step
        return y

    def block_height(self, lines, size_pt, lh=1.32) -> float:
        return len(lines) * size_pt * MM_PER_PT * lh

    # -- composite shapes -------------------------------------------------- #
    def cylinder(self, x, y, w, h, fill="#eef4fb", stroke="#2c5f8a", sw=0.35,
                 ellipse_h=2.2):
        """Vessel / tank symbol: body with elliptical top and bottom."""
        eh = min(ellipse_h, h * 0.4)
        self.path(
            f"M {_num(x)} {_num(y + eh / 2)} "
            f"L {_num(x)} {_num(y + h - eh / 2)} "
            f"A {_num(w / 2)} {_num(eh / 2)} 0 0 0 {_num(x + w)} {_num(y + h - eh / 2)} "
            f"L {_num(x + w)} {_num(y + eh / 2)} Z",
            fill=fill, stroke=stroke, sw=sw)
        self.ellipse(x + w / 2, y + eh / 2, w / 2, eh / 2, fill=fill, stroke=stroke, sw=sw)

    def diamond(self, cx, cy, w, h, fill="#fff8e8", stroke="#8a6d3b", sw=0.35):
        self.polygon([(cx, cy - h / 2), (cx + w / 2, cy), (cx, cy + h / 2),
                      (cx - w / 2, cy)], fill=fill, stroke=stroke, sw=sw)

    def badge(self, cx, cy, r, label, fill="#c0392b", color="#ffffff", size_pt=6.0):
        self.circle(cx, cy, r, fill=fill, stroke="#ffffff", sw=0.35)
        self.text(cx, cy, str(label), size_pt=size_pt, anchor="middle", fill=color,
                  weight="bold")

    # -- serialisation ----------------------------------------------------- #
    def tostring(self) -> str:
        while self._depth > 0:
            self.end()
        head = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
            f'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{_num(self.w)}mm" height="{_num(self.h)}mm" '
            f'viewBox="0 0 {_num(self.w)} {_num(self.h)}" version="1.1">',
        ]
        if self.title:
            head.append(f"<title>{esc(self.title)}</title>")
        if self.meta:
            import json as _json
            head.append('<metadata id="labfig-meta">%s</metadata>'
                        % esc(_json.dumps(self.meta, ensure_ascii=False, sort_keys=True)))
        if self.defs:
            head.append("<defs>" + "".join(self.defs) + "</defs>")
        body = []
        for layer in self.layers:
            body.append(f'<g id="layer-{attr(layer["key"])}" '
                        f'inkscape:groupmode="layer" '
                        f'inkscape:label="{attr(layer["label"])}">')
            body.extend(layer["items"])
            body.append("</g>")
        return "\n".join(head + body + ["</svg>", ""])

    def save(self, path: str) -> int:
        data = self.tostring()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(data)
        return len(data.encode("utf-8"))


# --------------------------------------------------------------------------- #
# colour helpers
# --------------------------------------------------------------------------- #

def hex_to_rgb(h: str):
    h = (h or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in rgb)


def mix(c1: str, c2: str, t: float) -> str:
    a, b = hex_to_rgb(c1), hex_to_rgb(c2)
    return rgb_to_hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))


def lighten(c: str, t: float) -> str:
    return mix(c, "#ffffff", t)


def darken(c: str, t: float) -> str:
    return mix(c, "#000000", t)


def contrast_text(c: str) -> str:
    r, g, b = hex_to_rgb(c)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#111111" if lum > 150 else "#ffffff"


def nice_ticks(vmin: float, vmax: float, target: int = 6):
    """Return (ticks, step) for a linear axis."""
    if not math.isfinite(vmin) or not math.isfinite(vmax):
        vmin, vmax = 0.0, 1.0
    if vmax < vmin:
        vmin, vmax = vmax, vmin
    if vmax == vmin:
        vmax = vmin + 1.0
    span = vmax - vmin
    raw = span / max(1, target)
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if span / step <= target * 1.35:
            break
    lo = math.floor(vmin / step) * step
    hi = math.ceil(vmax / step) * step
    n = int(round((hi - lo) / step))
    if n > 24:
        step *= 2
        lo = math.floor(vmin / step) * step
        hi = math.ceil(vmax / step) * step
        n = int(round((hi - lo) / step))
    ticks = [lo + i * step for i in range(n + 1)]
    return ticks, step


def fmt_tick(v: float, step: float) -> str:
    if abs(v) < 1e-12:
        return "0"
    if step >= 1:
        return f"{v:,.0f}" if abs(v) >= 10000 else f"{v:g}"
    dec = max(0, min(6, int(-math.floor(math.log10(step))) + 1))
    return f"{v:.{dec}f}".rstrip("0").rstrip(".")
