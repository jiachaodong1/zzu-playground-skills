#!/usr/bin/env python3
"""Build an editable academic deck (PPTX) plus previews from a deck spec.

Primary PPTX writer: minimal_pptx (stdlib only). If a template is given, its
theme colors, fonts and slide size are inherited. PDF/PNG previews are rendered
with matplotlib from the same slide model (LibreOffice is used when it works).

Usage:
  build_deck.py --spec deck_spec.json --out OUTDIR [--dpi 150] [--no-libreoffice]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, read_json, write_json, now_utc_iso, sha256_file,
                    wrap_text, text_width_units, hex_to_rgb)
import minimal_pptx as mpptx
try:
    import template_deck
except Exception:  # pragma: no cover - optional module
    template_deck = None

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"

DEFAULT_STYLE = {
    "font_family": "DejaVu Sans", "cjk_font_family": "Noto Sans CJK SC",
    "title_size": 28, "body_size": 18, "small_size": 12,
    "primary": "#1F3864", "accent": "#2E75B6", "text": "#222222",
    "background": "#FFFFFF", "footer": True, "slide_numbers": True,
}


def read_template(template_path):
    """Extract theme colors, fonts and slide size from a .pptx template."""
    info = {}
    try:
        with zipfile.ZipFile(template_path) as z:
            names = z.namelist()
            pres = [n for n in names if n == "ppt/presentation.xml"]
            if pres:
                root = ET.fromstring(z.read(pres[0]))
                sz = root.find(P + "sldSz")
                if sz is not None:
                    info["width_in"] = int(sz.get("cx", 12192000)) / 914400.0
                    info["height_in"] = int(sz.get("cy", 6858000)) / 914400.0
            themes = [n for n in names if n.startswith("ppt/theme/theme") and n.endswith(".xml")]
            if themes:
                t = ET.fromstring(z.read(sorted(themes)[0]))
                clr = t.find(".//" + A + "clrScheme")
                colors = {}
                if clr is not None:
                    for child in clr:
                        tag = child.tag.split("}")[-1]
                        c = child.find(".//" + A + "srgbClr")
                        if c is not None:
                            colors[tag] = c.get("val")
                info["colors"] = colors
                fs = t.find(".//" + A + "fontScheme")
                if fs is not None:
                    major = fs.find(".//" + A + "majorFont/" + A + "latin")
                    minor = fs.find(".//" + A + "minorFont/" + A + "latin")
                    info["major_font"] = major.get("typeface") if major is not None else None
                    info["minor_font"] = minor.get("typeface") if minor is not None else None
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def resolve_path(path, base):
    p = Path(path)
    if p.is_absolute():
        return str(p)
    return str((Path(base) / p).resolve())


def ensure_png(path, out_dir):
    """PPTX previews need a raster; convert SVG if needed."""
    if path.lower().endswith(".png"):
        return path
    if path.lower().endswith((".jpg", ".jpeg")):
        return path
    if path.lower().endswith(".svg"):
        png = Path(out_dir) / (Path(path).stem + ".png")
        try:
            import cairosvg  # type: ignore
            cairosvg.svg2png(url=path, write_to=str(png), scale=2.0)
            return str(png)
        except Exception:
            pass
        if shutil.which("rsvg-convert"):
            try:
                subprocess.run(["rsvg-convert", "-z", "2", "-o", str(png), path],
                               check=True, capture_output=True, timeout=120)
                return str(png)
            except Exception:
                pass
    return path


def fit_paragraphs(paragraphs, box_w, box_h, body_size, small_size, upi=1.0):
    """Reduce font size until wrapped text fits the box; return (size, para list)."""
    size = float(body_size)
    while size >= max(10.0, small_size * 0.75):
        total_h = 0.0
        wrapped = []
        for p in paragraphs:
            fs = float(size)
            if p.get("kind") == "small":
                fs = min(fs, small_size)
            indent = 0.0
            if p.get("bullet"):
                indent = 0.22 + 0.18 * int(p.get("level", 0))
            lines = wrap_text(p.get("text", ""), fs, max(2.0, box_w - 0.2 - indent), upi)
            total_h += len(lines) * fs * 1.28 * (upi / 72.0) / upi
            total_h += 0.06
            wrapped.append(dict(p, size=fs, lines=lines, indent=indent))
        if total_h <= box_h:
            return size, wrapped
        size -= 1.0
    return size, wrapped


def add_text_shape(shapes, x, y, w, h, paragraphs, anchor="t", fill=None, line=None,
                   name="Text", color="#222222", font=None):
    for p in paragraphs:
        p.setdefault("color", color)
        if font:
            p.setdefault("font", font)
    shapes.append({"kind": "text", "x": x, "y": y, "w": w, "h": h,
                   "paragraphs": paragraphs, "anchor": anchor,
                   "fill": fill, "line": line, "name": name,
                   "color": color, "font": font})


def slide_shapes(slide, spec, style, W, H, base_dir, out_dir, idx, total, warnings):
    shapes = []
    layout = slide.get("layout", "bullets")
    title = str(slide.get("title", ""))
    subtitle = str(slide.get("subtitle", ""))
    claim = str(slide.get("claim", ""))
    font = style.get("cjk_font_family") if any(
        "一" <= ch <= "鿿" for ch in title + subtitle + claim) else style["font_family"]
    primary = style["primary"]
    accent = style["accent"]
    text_color = style["text"]
    bg = style.get("background", "#FFFFFF")

    # top accent bar
    shapes.append({"kind": "rect", "x": 0, "y": 0, "w": W, "h": 0.10,
                   "fill": accent, "name": "Top accent"})
    if layout == "title":
        add_text_shape(shapes, 0.8, 1.8, W - 1.6, 1.6,
                       [{"text": title, "size": style["title_size"] * 1.55,
                         "bold": True, "color": primary, "align": "ctr"}],
                       anchor="ctr", name="Title", font=font)
        if subtitle:
            add_text_shape(shapes, 0.8, 3.5, W - 1.6, 0.9,
                           [{"text": subtitle, "size": style["body_size"] * 1.2,
                             "color": text_color, "align": "ctr"}],
                           anchor="t", name="Subtitle", font=font)
        meta = []
        if spec.get("audience"):
            meta.append(f"Audience: {spec['audience']}")
        if spec.get("duration_min"):
            meta.append(f"{spec['duration_min']} min")
        if meta:
            add_text_shape(shapes, 0.8, H - 1.6, W - 1.6, 0.5,
                           [{"text": "  ·  ".join(meta), "size": style["small_size"],
                             "color": "#666666", "align": "ctr"}],
                           name="Meta", font=font)
        return shapes, bg

    # meta slides carry one centred title, not a content header
    if layout == "section":
        add_text_shape(shapes, 0.8, H / 2 - 1.2, W - 1.6, 1.4,
                       [{"text": title, "size": style["title_size"] * 1.35,
                         "bold": True, "color": primary, "align": "ctr"}],
                       anchor="ctr", name="Section title", font=font)
        if subtitle:
            add_text_shape(shapes, 0.8, H / 2 + 0.3, W - 1.6, 0.8,
                           [{"text": subtitle, "size": style["body_size"],
                             "color": text_color, "align": "ctr"}],
                           name="Section subtitle", font=font)
        return shapes, bg
    if layout == "quote":
        add_text_shape(shapes, 1.0, 2.0, W - 2.0, 2.6,
                       [{"text": title, "size": style["title_size"] * 1.1,
                         "color": primary, "align": "ctr"}],
                       anchor="ctr", name="Quote", font=font)
        if subtitle:
            add_text_shape(shapes, 1.0, 4.9, W - 2.0, 0.6,
                           [{"text": f"— {subtitle}", "size": style["body_size"],
                             "color": "#666666", "align": "ctr"}],
                           name="Attribution", font=font)
        return shapes, bg
    if layout == "closing":
        add_text_shape(shapes, 1.0, 2.2, W - 2.0, 1.2,
                       [{"text": title or "Thank you", "size": style["title_size"] * 1.4,
                         "bold": True, "color": primary, "align": "ctr"}],
                       anchor="ctr", name="Closing", font=font)
        if subtitle:
            add_text_shape(shapes, 1.0, 3.6, W - 2.0, 1.0,
                           [{"text": subtitle, "size": style["body_size"],
                             "color": text_color, "align": "ctr"}],
                           name="Closing subtitle", font=font)
        return shapes, bg

    # content slide header
    add_text_shape(shapes, 0.55, 0.28, W - 1.1, 0.85,
                   [{"text": title, "size": style["title_size"], "bold": True,
                     "color": primary, "align": "l"}],
                   anchor="ctr", name="Title", font=font)
    y0 = 1.20
    if claim:
        add_text_shape(shapes, 0.6, y0, W - 1.2, 0.45,
                       [{"text": claim, "size": style["small_size"] * 1.25,
                         "bold": True, "color": accent, "align": "l"}],
                       name="Claim", font=font)
        y0 += 0.50

    body_y = y0 + 0.10
    body_h = H - body_y - 0.65

    def bullets_for(items, size):
        return [{"text": b, "size": size, "bullet": True, "color": text_color,
                 "align": "l"} for b in items if str(b).strip()]

    if layout == "two_column":
        left = slide.get("left_bullets") or slide.get("bullets") or []
        right = slide.get("right_bullets") or []
        colw = (W - 1.5) / 2
        size, paras = fit_paragraphs(bullets_for(left, style["body_size"]),
                                     colw, body_h, style["body_size"], style["small_size"])
        add_text_shape(shapes, 0.6, body_y, colw, body_h, paras,
                       name="Left column", font=font)
        size2, paras2 = fit_paragraphs(bullets_for(right, style["body_size"]),
                                       colw, body_h, style["body_size"], style["small_size"])
        add_text_shape(shapes, 0.6 + colw + 0.3, body_y, colw, body_h, paras2,
                       name="Right column", font=font)
        if size < style["body_size"] or size2 < style["body_size"]:
            warnings.append(f"slide {idx}: column text reduced to {min(size, size2):.0f} pt")
    else:
        has_fig = bool(slide.get("figures"))
        if has_fig and layout not in ("two_column",):
            text_w = 6.1 if layout != "figure" else 0.0
            fig_x = 0.6 + text_w + (0.25 if text_w else 0.0)
            fig_w = W - fig_x - 0.55
            fig_h = body_h - 0.55
        else:
            text_w = W - 1.2
            fig_x = None
        if layout != "figure":
            paras = bullets_for(slide.get("bullets") or [], style["body_size"])
            if paras:
                size, wrapped = fit_paragraphs(paras, text_w, body_h,
                                               style["body_size"], style["small_size"])
                add_text_shape(shapes, 0.6, body_y, text_w, body_h, wrapped,
                               name="Body", font=font)
                if size < style["body_size"] - 0.5:
                    warnings.append(f"slide {idx}: body text reduced to {size:.0f} pt")
            elif slide.get("notes"):
                warnings.append(f"slide {idx}: no bullets on a content slide")
        if has_fig and fig_x is not None:
            fig_y = body_y
            for j, fig in enumerate(slide["figures"]):
                src = resolve_path(fig["path"], base_dir)
                if not os.path.isfile(src):
                    warnings.append(f"slide {idx}: missing figure {fig['path']}")
                    continue
                src = ensure_png(src, out_dir)
                ph = fig_h if j == 0 else fig_h * 0.35
                py = fig_y if j == 0 else fig_y + fig_h * 0.62
                shapes.append({"kind": "image", "path": src, "x": fig_x, "y": py,
                               "w": fig_w, "h": ph, "name": f"Figure {j+1}",
                               "caption": fig.get("caption", "")})
                if fig.get("caption"):
                    add_text_shape(shapes, fig_x, py + ph + 0.02, fig_w, 0.45,
                                   [{"text": fig["caption"], "size": style["small_size"],
                                     "color": "#555555", "align": "l"}],
                                   name=f"Figure caption {j+1}", font=font)
            if layout == "figure":
                # title + full-width figure already placed; add source line
                pass
    # footer
    if style.get("footer", True):
        foot = str(spec.get("title", ""))[:90]
        add_text_shape(shapes, 0.55, H - 0.42, W - 1.1, 0.3,
                       [{"text": foot, "size": max(8, style["small_size"] - 2),
                         "color": "#888888", "align": "l"}],
                       name="Footer", font=font)
    if style.get("slide_numbers", True):
        add_text_shape(shapes, W - 1.0, H - 0.42, 0.55, 0.3,
                       [{"text": f"{idx}/{total}", "size": max(8, style["small_size"] - 2),
                         "color": "#888888", "align": "r"}],
                       name="Slide number", font=font)
    return shapes, bg


# ---------------------------------------------------------------- previews ----
FONT_CANDIDATES = {
    "cjk": ["/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"],
    "sans": ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
             "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
             "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"],
    "sans_bold": ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                  "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf"],
}


def _find_font(cjk=False, bold=False):
    for p in (FONT_CANDIDATES["cjk"] if cjk else
              (FONT_CANDIDATES["sans_bold"] if bold else FONT_CANDIDATES["sans"])):
        if os.path.isfile(p):
            return p
    return None


def _is_cjk_text(text):
    return any("一" <= ch <= "鿿" for ch in str(text or ""))


def _pil_font(text, size_pt, dpi, bold=False):
    from PIL import ImageFont
    px = max(6, int(round(float(size_pt) * dpi / 72.0)))
    path = _find_font(cjk=_is_cjk_text(text), bold=bold)
    try:
        return ImageFont.truetype(path, px) if path else ImageFont.load_default()
    except Exception:
        try:
            return ImageFont.load_default()
        except Exception:
            return None


def render_previews_pil(slides, out_dir, W, H, dpi=150, style=None, write_pdf=True):
    """Dependency-light PNG/PDF renderer used when LibreOffice is unavailable."""
    from PIL import Image, ImageDraw
    prev_dir = ensure_dir(Path(out_dir) / "previews")
    for old in prev_dir.glob("slide-*.png"):
        old.unlink()
    warnings = []
    frames = []
    scale = float(dpi)
    for i, slide in enumerate(slides, start=1):
        bg = slide.get("background") or "#FFFFFF"
        img = Image.new("RGB", (max(1, int(W * scale)), max(1, int(H * scale))), bg)
        draw = ImageDraw.Draw(img)
        def X(v):
            return int(round(float(v) * scale))
        for sh in slide.get("shapes", []):
            if sh["kind"] == "rect":
                box = [X(sh["x"]), X(sh["y"]), X(sh["x"] + sh["w"]), X(sh["y"] + sh["h"])]
                fill = sh.get("fill") or None
                draw.rectangle(box, fill=fill, outline=sh.get("line") or None)
            elif sh["kind"] == "image":
                try:
                    im = Image.open(sh["path"]).convert("RGB")
                    box_w, box_h = max(1, X(sh["w"])), max(1, X(sh["h"]))
                    # Contain rather than resize-to-box: the Pillow fallback
                    # must preserve figure aspect ratio just like the writers.
                    scale_img = min(box_w / im.width, box_h / im.height)
                    fit_w = max(1, min(box_w, int(round(im.width * scale_img))))
                    fit_h = max(1, min(box_h, int(round(im.height * scale_img))))
                    im = im.resize((fit_w, fit_h), Image.LANCZOS)
                    px = X(sh["x"]) + (box_w - fit_w) // 2
                    py = X(sh["y"]) + (box_h - fit_h) // 2
                    img.paste(im, (px, py))
                except Exception as e:
                    warnings.append(f"preview image failed: {sh.get('path')}: {e}")
            elif sh["kind"] == "text":
                cursor = float(sh["y"]) + 0.05
                for p in sh.get("paragraphs", []):
                    size = float(p.get("size") or 18)
                    line_h = size * 1.28 / 72.0
                    indent = float(p.get("indent") or 0.0)
                    lines = p.get("lines") or wrap_text(p.get("text", ""), size,
                                                        max(1.0, sh["w"] - 0.2), 1.0)
                    font = _pil_font(p.get("text", ""), size, scale, bold=bool(p.get("bold")))
                    color = p.get("color") or "#222222"
                    for line in lines:
                        txt = ("• " + line) if p.get("bullet") else line
                        y = X(cursor + line_h / 2)
                        if p.get("align") == "ctr":
                            draw.text((X(sh["x"] + sh["w"] / 2), y), txt, font=font,
                                      fill=color, anchor="mm")
                        elif p.get("align") == "r":
                            draw.text((X(sh["x"] + sh["w"] - 0.05), y), txt, font=font,
                                      fill=color, anchor="rm")
                        else:
                            draw.text((X(sh["x"] + 0.05 + indent), y), txt, font=font,
                                      fill=color, anchor="lm")
                        cursor += line_h
                    cursor += 0.06
        img.save(prev_dir / f"slide-{i:02d}.png")
        frames.append(img)
    pdf_path = Path(out_dir) / "deck.pdf"
    if frames and write_pdf:
        frames[0].save(pdf_path, "PDF", resolution=scale, save_all=True,
                       append_images=frames[1:])
    return {"pdf": str(pdf_path) if write_pdf else None,
            "previews": str(prev_dir), "warnings": warnings}


def pdf_to_previews(pdf_path, out_dir, dpi=150):
    """Rasterise an exported PDF one PNG per page (poppler)."""
    exe = shutil.which("pdftoppm")
    if not exe:
        return None
    prev_dir = ensure_dir(Path(out_dir) / "previews")
    for old in prev_dir.glob("slide-*.png"):
        old.unlink()
    prefix = str(prev_dir / "slide")
    try:
        r = subprocess.run([exe, "-png", "-r", str(int(dpi)), "-o", prefix, str(pdf_path)],
                           capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            return None
    except Exception:
        return None
    made = {}
    for p in prev_dir.glob("slide-*.png"):
        m = re.match(r"slide-(\d+)\.png$", p.name)
        if m:
            made[int(m.group(1))] = p
    for page, p in made.items():
        target = prev_dir / f"slide-{page:02d}.png"
        if p != target:
            try:
                p.replace(target)
            except Exception:
                pass
    final = sorted(prev_dir.glob("slide-[0-9][0-9].png"))
    return {"pdf": str(pdf_path), "previews": str(prev_dir),
            "pages": len(final), "warnings": []}


def try_libreoffice(pptx_path, out_dir):
    exe = shutil.which("libreoffice") or shutil.which("soffice")
    if not exe:
        return None
    try:
        env = dict(os.environ)
        env.setdefault("HOME", "/tmp")
        profile = f"file:///tmp/lo-profile-{os.getpid()}"
        r = subprocess.run([exe, f"-env:UserInstallation={profile}", "--headless",
                            "--norestore", "--convert-to", "pdf", "--outdir", str(out_dir),
                            str(pptx_path)], capture_output=True, text=True, timeout=180, env=env)
        pdf = Path(out_dir) / (Path(pptx_path).stem + ".pdf")
        if r.returncode == 0 and pdf.is_file() and pdf.stat().st_size > 1000:
            return str(pdf)
    except Exception:
        return None
    return None


def _pdf_previews_fitz(pdf_path, out_dir, dpi=150):
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(str(pdf_path))
    except Exception:
        return None
    prev_dir = ensure_dir(Path(out_dir) / "previews")
    for old in prev_dir.glob("slide-*.png"):
        old.unlink()
    try:
        for i, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=int(dpi), alpha=False)
            pix.save(str(prev_dir / f"slide-{i:02d}.png"))
        n = doc.page_count
    finally:
        doc.close()
    return {"pdf": str(pdf_path), "previews": str(prev_dir), "pages": n, "warnings": []}


def render_previews_fitz(slides, out_dir, W, H, dpi=150, style=None):
    """Vector PDF + PNG previews from the slide model using PyMuPDF.

    Text stays extractable in the PDF, so this fallback still satisfies the
    'open the exported PDF and read the titles' check when LibreOffice Impress
    is not installed in the image.
    """
    try:
        import fitz  # PyMuPDF
    except Exception as e:
        return None
    prev_dir = ensure_dir(Path(out_dir) / "previews")
    for old in prev_dir.glob("slide-*.png"):
        old.unlink()
    warnings = []
    doc = fitz.open()
    try:
        for slide in slides:
            page = doc.new_page(width=W * 72.0, height=H * 72.0)
            bg = (slide.get("background") or "#FFFFFF").lstrip("#")
            if bg and bg.upper() not in ("FFFFFF", "FFF"):
                page.draw_rect(page.rect, color=None, fill=hex_to_rgb("#" + bg))
            for sh in slide.get("shapes", []):
                if sh["kind"] == "rect":
                    rect = fitz.Rect(sh["x"] * 72.0, sh["y"] * 72.0,
                                     (sh["x"] + sh["w"]) * 72.0, (sh["y"] + sh["h"]) * 72.0)
                    fill = hex_to_rgb(sh["fill"]) if sh.get("fill") else None
                    line = hex_to_rgb(sh["line"]) if sh.get("line") else None
                    page.draw_rect(rect, color=line, fill=fill, width=1)
                elif sh["kind"] == "image":
                    rect = fitz.Rect(sh["x"] * 72.0, sh["y"] * 72.0,
                                     (sh["x"] + sh["w"]) * 72.0, (sh["y"] + sh["h"]) * 72.0)
                    try:
                        page.insert_image(rect, filename=sh["path"], keep_proportion=True)
                    except Exception as e:
                        warnings.append(f"preview image failed: {sh.get('path')}: {e}")
                elif sh["kind"] == "text":
                    cursor = float(sh["y"]) + 0.05
                    for p in sh.get("paragraphs", []):
                        size = float(p.get("size") or 18)
                        line_h = size * 1.28 / 72.0
                        indent = float(p.get("indent") or 0.0)
                        lines = p.get("lines") or wrap_text(p.get("text", ""), size,
                                                            max(1.0, sh["w"] - 0.2), 1.0)
                        color = hex_to_rgb(p.get("color") or "#222222")
                        cjk = _is_cjk_text(p.get("text", ""))
                        fname = "china-s" if cjk else ("hebo" if p.get("bold") else "helv")
                        for line in lines:
                            txt = ("• " + line) if p.get("bullet") else line
                            try:
                                tw = fitz.get_text_length(txt, fontname=fname, fontsize=size)
                            except Exception:
                                tw = 0.0
                            if p.get("align") == "ctr":
                                x = (sh["x"] + sh["w"] / 2.0) * 72.0 - tw / 2.0
                            elif p.get("align") == "r":
                                x = (sh["x"] + sh["w"] - 0.05) * 72.0 - tw
                            else:
                                x = (sh["x"] + 0.05 + indent) * 72.0
                            y = (cursor + line_h * 0.80) * 72.0
                            page.insert_text((x, y), txt, fontsize=size, fontname=fname,
                                             color=color)
                            cursor += line_h
                        cursor += 0.06
        pdf_path = Path(out_dir) / "deck.pdf"
        doc.save(str(pdf_path), deflate=True)
        for i, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=int(dpi), alpha=False)
            pix.save(str(prev_dir / f"slide-{i:02d}.png"))
        n_pages = doc.page_count
    finally:
        doc.close()
    return {"pdf": str(Path(out_dir) / "deck.pdf"), "previews": str(prev_dir),
            "pages": n_pages, "warnings": warnings}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--no-libreoffice", action="store_true")
    args = ap.parse_args()
    spec = read_json(args.spec)
    base = Path(args.spec).resolve().parent
    out = ensure_dir(args.out)
    style = dict(DEFAULT_STYLE)
    style.update(spec.get("style") or {})
    theme = {}
    W, H = 13.333, 7.5
    template_info = {}
    if (spec.get("template") or {}).get("path"):
        tp = resolve_path(spec["template"]["path"], base)
        template_info = read_template(tp)
        if template_info.get("error"):
            style.setdefault("warnings", []).append(f"template read: {template_info['error']}")
        W = template_info.get("width_in") or W
        H = template_info.get("height_in") or H
        colors = template_info.get("colors") or {}
        theme.update({k: v for k, v in colors.items() if v})
        if template_info.get("major_font"):
            theme["major"] = template_info["major_font"]
        if template_info.get("minor_font"):
            theme["minor"] = template_info["minor_font"]
        if spec.get("template", {}).get("inherit_theme", True):
            if colors.get("dk2"):
                style["primary"] = "#" + colors["dk2"]
            if colors.get("accent1"):
                style["accent"] = "#" + colors["accent1"]
            if template_info.get("minor_font"):
                style["font_family"] = template_info["minor_font"]
    warnings = style.pop("warnings", []) if isinstance(style.get("warnings"), list) else []
    slides_model = []
    for i, sl in enumerate(spec.get("slides", []), start=1):
        shapes, bg = slide_shapes(sl, spec, style, W, H, base, out, i,
                                  len(spec.get("slides", [])), warnings)
        slides_model.append({"shapes": shapes, "notes": sl.get("notes", ""),
                             "background": bg, "name": sl.get("id", f"slide-{i}")})
    pptx_path = Path(out) / "deck.pptx"
    tp = (spec.get("template") or {}).get("path")
    template_used = {}
    built_on_template = False
    if template_deck is not None:
        tp_abs = resolve_path(tp, base) if tp else None
        if tp and not os.path.isfile(tp_abs):
            warnings.append(f"template path not found: {tp_abs}")
        else:
            try:
                template_used = template_deck.write_template_pptx(
                    tp_abs, spec, slides_model, pptx_path, style, W, H, warnings) or {}
            except Exception as e:
                warnings.append(f"template builder failed: {type(e).__name__}: {e}")
                template_used = {}
            built_on_template = bool(template_used)
            if built_on_template:
                template_used["writer"] = "python-pptx"
                if not tp:
                    template_used["mode"] = "blank-default"
    if not built_on_template:
        info = mpptx.write_pptx(str(pptx_path), slides_model, theme=theme,
                                slide_w=W, slide_h=H, title=spec.get("title", ""))
        if tp:
            template_used = {"mode": "stdlib-theme-fallback"}
    renderer_parts = [("python-pptx-template" if tp else "python-pptx-blank")
                      if built_on_template else "minimal-pptx"]
    pdf_ok = None
    if not args.no_libreoffice:
        lo_pdf = try_libreoffice(pptx_path, out)
        if lo_pdf:
            dest = Path(out) / "deck.pdf"
            if Path(lo_pdf).resolve() != dest.resolve():
                shutil.copyfile(lo_pdf, dest)
            pdf_ok = str(dest)
            renderer_parts.append("libreoffice")
    if pdf_ok:
        prev = pdf_to_previews(pdf_ok, out, args.dpi)
        if prev:
            preview = prev
            renderer_parts.append("poppler")
        else:
            prev = _pdf_previews_fitz(pdf_ok, out, args.dpi)
            if prev:
                preview = prev
                renderer_parts.append("pymupdf")
            else:
                preview = render_previews_pil(slides_model, out, W, H, args.dpi, style,
                                              write_pdf=False)
                renderer_parts.append("pillow")
    else:
        preview = render_previews_fitz(slides_model, out, W, H, args.dpi, style)
        if preview:
            renderer_parts.append("pymupdf-pdf")
        else:
            preview = render_previews_pil(slides_model, out, W, H, args.dpi, style)
            renderer_parts.append("pillow")
    warnings.extend(preview.get("warnings", []))
    renderer = "+".join(renderer_parts)
    evidence = []
    for sl in spec.get("slides", []):
        src = sl.get("source") or {}
        if src:
            evidence.append({"slide_id": sl.get("id"), "claim": sl.get("claim"),
                             "doc": src.get("doc"), "page": src.get("page"),
                             "quote": src.get("quote")})
        for fig in sl.get("figures") or []:
            fsrc = fig.get("source") or {}
            evidence.append({"slide_id": sl.get("id"), "kind": "figure",
                             "path": fig.get("path"),
                             "label": fig.get("label") or fsrc.get("label"),
                             "caption": fig.get("caption") or fsrc.get("caption"),
                             "doc": fsrc.get("doc"), "page": fsrc.get("page"),
                             "block": fsrc.get("block")})
    write_json(Path(out) / "evidence_map.json", {"evidence": evidence})
    shutil.copyfile(args.spec, Path(out) / "deck_spec.json")
    report = {
        "created_at": now_utc_iso(), "spec": os.path.abspath(args.spec),
        "slides": len(slides_model), "slide_size_in": [W, H],
        "template": template_info, "template_used": template_used,
        "pptx": os.path.basename(pptx_path),
        "pptx_bytes": os.path.getsize(pptx_path),
        "pptx_sha256": sha256_file(pptx_path),
        "renderer": renderer, "pdf": "deck.pdf",
        "previews": sorted(os.listdir(Path(out) / "previews")),
        "warnings": warnings,
    }
    write_json(Path(out) / "render_report.json", report)
    print(json.dumps({"ok": True, "slides": len(slides_model), "pptx_bytes": report["pptx_bytes"],
                      "renderer": renderer, "warnings": warnings[:10]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
