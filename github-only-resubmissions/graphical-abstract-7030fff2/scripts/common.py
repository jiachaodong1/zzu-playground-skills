"""Shared helpers for the editable-research-schematics skill.

Everything here is stdlib-only so the skill keeps working in a minimal
evaluation image. Optional PDF/render libraries are imported lazily where used.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import unicodedata
from pathlib import Path


def eprint(*args, **kwargs):
    print(*args, file=sys.stderr, **kwargs)


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")
    os.replace(tmp, path)


def ensure_dir(path):
    Path(path).mkdir(parents=True, exist_ok=True)
    return Path(path)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def norm_text(s):
    """Normalise text for evidence matching: unify unicode, whitespace,
    hyphenation across line breaks, and lower-case."""
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    s = s.replace("­", "")          # soft hyphen
    s = re.sub(r"-\s*\n\s*", "", s)       # hyphenated line break
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def contains_quote(haystack_norm, quote, min_chars=12):
    """True when the normalized quote (or a long-enough fragment) occurs."""
    q = norm_text(quote)
    if not q:
        return False
    if q in haystack_norm:
        return True
    # Try the longest sentence-ish fragment; extraction may add/remove spaces.
    frags = [f for f in re.split(r"[.;。；:：]\s*", q) if len(f) >= min_chars]
    for f in sorted(frags, key=len, reverse=True)[:6]:
        if f in haystack_norm:
            return True
    # Last resort: a compact prefix of the quote.
    if len(q) >= 40 and q[:40] in haystack_norm:
        return True
    return False


def is_cjk(ch):
    return "⺀" <= ch <= "鿿" or "豈" <= ch <= "﫿"


def text_width_units(text, font_size, units_per_inch=100.0):
    """Approximate rendered width in canvas units (1 inch = units_per_inch).
    Uses ~0.6em per Latin char and ~1.0em per CJK char; deliberately generous."""
    if not text:
        return 0.0
    em = font_size / 72.0 * units_per_inch
    w = 0.0
    for ch in text:
        if ch == "\n":
            continue
        w += (1.0 if is_cjk(ch) else (0.34 if ch in "ilI.,;:'|! " else 0.60)) * em
    return w


def wrap_text(text, font_size, max_width_units, units_per_inch=100.0, max_lines=None):
    """Word-wrap Latin/CJK text into lines that fit max_width_units."""
    text = str(text).replace("\r", "")
    if not text:
        return [""]
    em = font_size / 72.0 * units_per_inch
    max_chars = max(1, int(max_width_units / (0.60 * em)))
    lines = []
    for para in text.split("\n"):
        words = re.findall(r"\S+\s*", para)
        cur = ""
        for word in words:
            if not cur:
                cur = word
                continue
            if text_width_units(cur + word, font_size, units_per_inch) <= max_width_units:
                cur += word
            else:
                # Hard-break very long tokens, honouring CJK per character.
                if text_width_units(word, font_size, units_per_inch) > max_width_units:
                    if cur.strip():
                        lines.append(cur.rstrip())
                    cur = ""
                    for ch in word:
                        if text_width_units(cur + ch, font_size, units_per_inch) > max_width_units and cur:
                            lines.append(cur.rstrip())
                            cur = ""
                        cur += ch
                else:
                    lines.append(cur.rstrip())
                    cur = word
        if cur.strip() or not words:
            lines.append(cur.rstrip())
        if max_lines and len(lines) >= max_lines:
            return lines[:max_lines]
    return lines or [""]


def hex_to_rgb(color):
    color = (color or "#000000").strip()
    if color.startswith("#"):
        c = color[1:]
        if len(c) == 3:
            c = "".join(ch * 2 for ch in c)
        return tuple(int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    m = re.match(r"rgb\(([^)]+)\)", color)
    if m:
        parts = [p.strip() for p in m.group(1).split(",")]
        return tuple(float(p) / 255.0 for p in parts[:3])
    return (0.0, 0.0, 0.0)


def slug(s, default="item"):
    s = str(s or "").strip()
    s = re.sub(r"[^A-Za-z0-9_\-]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s or default


def deep_get(d, *keys, default=None):
    cur = d
    for k in keys:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        elif isinstance(cur, list) and isinstance(k, int) and 0 <= k < len(cur):
            cur = cur[k]
        else:
            return default
    return cur


def find_key_paths(obj, wanted, path=()):
    """Yield (path_tuple, value) for every dict key in `wanted` (case-insensitive)."""
    want = {w.lower() for w in wanted}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in want:
                yield path + (k,), v
            yield from find_key_paths(v, wanted, path + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from find_key_paths(v, wanted, path + (i,))


def guess_material_paths(case_obj, base_dir):
    """Best-effort list of existing files referenced by a case object."""
    exts = {".pdf", ".txt", ".md", ".json", ".csv", ".tsv", ".xml", ".svg",
            ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".docx", ".pptx",
            ".xlsx", ".tex"}
    found = []

    def add(p):
        if not isinstance(p, str):
            return
        p = p.strip()
        if not p or p.startswith("http://") or p.startswith("https://"):
            return
        cand = Path(p)
        if not cand.is_absolute():
            cand = Path(base_dir) / cand
        if cand.is_file() and cand.suffix.lower() in exts:
            rp = str(cand.resolve())
            if rp not in found:
                found.append(rp)

    def walk(o, depth=0):
        if depth > 8:
            return
        if isinstance(o, dict):
            for k, v in o.items():
                kl = str(k).lower()
                if isinstance(v, str) and ("path" in kl or "file" in kl or "material" in kl or "source" in kl or "document" in kl or "pdf" in kl or "data" in kl):
                    add(v)
                else:
                    walk(v, depth + 1)
        elif isinstance(o, list):
            for v in o:
                if isinstance(v, str):
                    add(v)
                else:
                    walk(v, depth + 1)

    walk(case_obj)
    return found


def csv_rows(path):
    import csv
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def safe_float(x, default=None):
    try:
        return float(x)
    except Exception:
        return default


def geometric_median(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    return vals[len(vals) // 2]


def bbox_intersection(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x = max(ax, bx)
    y = max(ay, by)
    r = min(ax + aw, bx + bw)
    b = min(ay + ah, by + bh)
    if r <= x or b <= y:
        return 0.0
    return (r - x) * (b - y)


def bbox_area(b):
    return max(0.0, b[2]) * max(0.0, b[3])


def pt_distance(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


def now_utc_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


# --------------------------------------------------------------- text metrics ----
_FONT_CACHE = {}
_FONT_FILE_CACHE = {}


def _font_file(family):
    """Locate a font file with fontconfig; cached. Returns None when unavailable."""
    key = str(family or "")
    if key in _FONT_FILE_CACHE:
        return _FONT_FILE_CACHE[key]
    path = None
    try:
        import subprocess
        out = subprocess.run(["fc-match", "-f", "%{file}", key],
                             capture_output=True, text=True, timeout=10)
        cand = (out.stdout or "").strip()
        if cand and os.path.isfile(cand):
            path = cand
    except Exception:
        path = None
    if path is None:
        for cand in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                     "/usr/share/fonts/dejavu/DejaVuSans.ttf"):
            if os.path.isfile(cand):
                path = cand
                break
    _FONT_FILE_CACHE[key] = path
    return path


def _pil_font(family, size_px):
    key = (str(family or ""), int(max(1, round(size_px))))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    font = None
    try:
        from PIL import ImageFont
        path = _font_file(family)
        if path:
            font = ImageFont.truetype(path, max(1, int(round(size_px))))
    except Exception:
        font = None
    _FONT_CACHE[key] = font
    return font


def measure_text_px(text, font_px, family="DejaVu Sans"):
    """Best-effort rendered width in canvas px. PIL + fontconfig when present,
    otherwise a conservative em-width estimate."""
    text = str(text or "")
    if not text:
        return 0.0
    font = _pil_font(family, font_px)
    if font is not None:
        try:
            return float(font.getlength(text))
        except Exception:
            pass
    w = 0.0
    for ch in text:
        w += (1.0 if is_cjk(ch) else (0.42 if ch in "ilI.,;:'|! " else 0.62)) * font_px
    return w


def wrap_text_px(text, font_px, max_width_px, family="DejaVu Sans", max_lines=None):
    """Wrap text to a pixel width using measured widths (CJK-aware)."""
    text = str(text or "").replace("\r", "")
    if not text:
        return [""]
    lines, cur = [], ""
    # Split Latin on spaces, CJK may break between characters.
    tokens = re.findall(r"[^\s]+|\s+", text)
    for tok in tokens:
        if tok.isspace():
            if cur and not cur.endswith(" "):
                cur += " "
            continue
        trial = cur + tok
        if not cur or measure_text_px(trial.strip(), font_px, family) <= max_width_px:
            cur = trial
            continue
        # flush current line
        if cur.strip():
            lines.append(cur.rstrip())
        cur = ""
        # hard-break long token
        if measure_text_px(tok, font_px, family) <= max_width_px:
            cur = tok
        else:
            piece = ""
            for ch in tok:
                if piece and measure_text_px(piece + ch, font_px, family) > max_width_px:
                    lines.append(piece)
                    piece = ""
                piece += ch
            cur = piece
        if max_lines and len(lines) >= max_lines:
            return lines[:max_lines]
    if cur.strip():
        lines.append(cur.rstrip())
    return lines or [""]


def text_block_height_px(n_lines, font_px, line_height=1.22):
    return max(1, int(n_lines)) * font_px * line_height


def px_to_pt(px, dpi=300.0):
    return float(px) * 72.0 / float(dpi)


def pt_to_px(pt, dpi=300.0):
    return float(pt) * float(dpi) / 72.0


# ------------------------------------------------------------------- colours ----
def _srgb_to_linear(c):
    c = max(0.0, min(1.0, c))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(color):
    r, g, b = hex_to_rgb(color)
    return 0.2126 * _srgb_to_linear(r) + 0.7152 * _srgb_to_linear(g) + 0.0722 * _srgb_to_linear(b)


def contrast_ratio(a, b):
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def grayscale_hex(color):
    r, g, b = hex_to_rgb(color)
    y = 0.2126 * _srgb_to_linear(r) + 0.7152 * _srgb_to_linear(g) + 0.0722 * _srgb_to_linear(b)
    v = 12.92 * y if y <= 0.0031308 else 1.055 * (y ** (1 / 2.4)) - 0.055
    v = int(round(max(0.0, min(1.0, v)) * 255))
    return f"#{v:02X}{v:02X}{v:02X}"


def mix_color(a, b, t=0.5):
    ra, ga, ba = hex_to_rgb(a)
    rb, gb, bb = hex_to_rgb(b)
    return "#%02X%02X%02X" % tuple(
        int(round(max(0.0, min(1.0, ca * (1 - t) + cb * t)) * 255))
        for ca, cb in ((ra, rb), (ga, gb), (ba, bb)))


def lighten(color, t=0.2):
    return mix_color(color, "#FFFFFF", t)


def darken(color, t=0.2):
    return mix_color(color, "#000000", t)


def escape_xml(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def canonical_json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()
