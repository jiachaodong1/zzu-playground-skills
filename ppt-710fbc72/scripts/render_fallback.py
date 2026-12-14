#!/usr/bin/env python3
"""Deterministic PPTX -> PDF/PNG preview renderer used when LibreOffice is absent.

This is *not* a PowerPoint layout engine.  It draws the real text, pictures and
tables from the saved PPTX at their saved geometry so a reviewer can still inspect
every page for gross overflow/clipping, and so the result is never silently
declared "rendered" when no office renderer exists.  Reports from this renderer are
marked ``degraded`` and carry ``renderer: pymupdf-fallback``.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deckkit as dk


def _rgb(color, default=(0.12, 0.12, 0.12)):
    try:
        if color is None:
            return default
        if color.type is None:
            return default
        rgb = color.rgb
        if rgb is None:
            return default
        return (rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    except Exception:
        return default


def _shape_fill(shape):
    try:
        f = shape.fill
        if f.type is not None and f.type == 1:  # solid
            return _rgb(f.fore_color, None)
    except Exception:
        return None
    return None


def _font_name(text, bold=False):
    cjk = any("⺀" <= ch <= "鿿" or "＀" <= ch <= "￯" for ch in text)
    if cjk:
        return "china-s"
    return "hebo" if bold else "helv"


def _paragraphs(shape):
    out = []
    if not shape.has_text_frame:
        return out
    base = 18
    try:
        if shape.is_placeholder:
            pt = dk.ph_type_name(shape)
            base = {"TITLE": 30, "CENTER_TITLE": 30, "SUBTITLE": 20,
                    "BODY": 18, "OBJECT": 18, "FOOTER": 10,
                    "SLIDE_NUMBER": 10, "DATE": 10}.get(pt, 18)
    except Exception:
        pass
    for p in shape.text_frame.paragraphs:
        text = p.text
        if not text.strip():
            continue
        sizes = [r.font.size.pt for r in p.runs if r.font.size is not None]
        size = max(sizes) if sizes else base
        bold = any(bool(r.font.bold) for r in p.runs)
        color = (_rgb(p.runs[0].font.color) if p.runs else (0.12, 0.12, 0.12))
        align = 0
        try:
            from pptx.enum.text import PP_ALIGN
            if p.alignment == PP_ALIGN.CENTER:
                align = 1
            elif p.alignment == PP_ALIGN.RIGHT:
                align = 2
        except Exception:
            pass
        out.append({"text": ("• " if int(p.level or 0) == 0 and
                             shape.is_placeholder and
                             dk.ph_type_name(shape) in dk.CONTENT_TYPES else "") + text,
                    "size": float(size), "bold": bold, "color": color,
                    "align": align})
    return out


def render(pptx_path, pdf_path, previews_dir, dpi=110):
    try:
        import pymupdf as fitz
    except ImportError:  # pragma: no cover - environment dependent
        import fitz  # type: ignore

    prs = dk.Presentation(pptx_path)
    W = prs.slide_width / dk.EMU_IN * 72.0
    H = prs.slide_height / dk.EMU_IN * 72.0
    doc = fitz.open()
    preview_dir = Path(previews_dir)
    preview_dir.mkdir(parents=True, exist_ok=True)
    per_slide = []
    for idx, slide in enumerate(prs.slides, start=1):
        page = doc.new_page(width=W, height=H)
        page.draw_rect(fitz.Rect(0, 0, W, H), color=None, fill=(1, 1, 1))
        overflow = []
        events = []
        for shape in slide.shapes:
            try:
                x = (shape.left or 0) / dk.EMU_IN * 72.0
                y = (shape.top or 0) / dk.EMU_IN * 72.0
                w = (shape.width or 0) / dk.EMU_IN * 72.0
                h = (shape.height or 0) / dk.EMU_IN * 72.0
            except Exception:
                continue
            if w <= 1 or h <= 1:
                continue
            rect = fitz.Rect(x, y, x + w, y + h)
            # picture
            try:
                if hasattr(shape, "image"):
                    blob = shape.image.blob
                    page.insert_image(rect, stream=blob, keep_proportion=True,
                                      overlay=True)
                    events.append({"type": "picture", "rect": list(rect)})
                    continue
            except Exception:
                pass
            # table
            if getattr(shape, "has_table", False):
                tbl = shape.table
                nrows, ncols = len(tbl.rows), len(tbl.columns)
                cw = w / max(1, ncols)
                ch = h / max(1, nrows)
                for ri in range(nrows):
                    for ci in range(ncols):
                        cell_rect = fitz.Rect(x + ci * cw, y + ri * ch,
                                              x + (ci + 1) * cw, y + (ri + 1) * ch)
                        page.draw_rect(cell_rect, color=(0.7, 0.7, 0.7), width=0.4)
                        txt = tbl.cell(ri, ci).text
                        if txt.strip():
                            try:
                                page.insert_textbox(
                                    cell_rect + (2, 1, -2, -1), txt, fontsize=8,
                                    fontname=_font_name(txt), color=(0.1, 0.1, 0.1))
                            except Exception:
                                pass
                events.append({"type": "table", "rect": list(rect)})
                continue
            # filled autoshape background (keep the page readable)
            if not shape.has_text_frame:
                fill = _shape_fill(shape)
                if fill:
                    page.draw_rect(rect, color=None, fill=fill)
                continue
            paras = _paragraphs(shape)
            if not paras:
                fill = _shape_fill(shape)
                if fill:
                    page.draw_rect(rect, color=None, fill=fill)
                continue
            fill = _shape_fill(shape)
            if fill:
                page.draw_rect(rect, color=None, fill=fill)
            cy = y + 2
            for para in paras:
                remaining = fitz.Rect(x + 3, cy, x + w - 3, y + h - 1)
                if remaining.height <= 4:
                    break
                try:
                    unused = page.insert_textbox(
                        remaining, para["text"], fontsize=para["size"],
                        fontname=_font_name(para["text"], para["bold"]),
                        color=para["color"], align=para["align"])
                except Exception as e:
                    overflow.append({"shape": shape.name,
                                     "error": f"text draw failed: {e}"})
                    break
                if unused is not None and unused < -0.5:
                    overflow.append({"shape": shape.name,
                                     "text": para["text"][:90],
                                     "unused_pt": round(float(unused), 1)})
                used = max(para["size"] * 1.2,
                           (h - 4) - (unused if unused is not None else h - 4))
                # insert_textbox consumed the whole rect when it fits; advance by
                # the measured line height instead of the unused value
                cy += para["size"] * 1.25 * max(
                    1, len(_wrap(para["text"], w - 6, para["size"])))
                if cy > y + h:
                    break
            events.append({"type": "text", "rect": list(rect),
                           "paragraphs": len(paras)})
        pix = page.get_pixmap(dpi=dpi)
        png = preview_dir / f"slide-{idx:02d}.png"
        pix.save(str(png))
        per_slide.append({"slide": idx, "preview": str(png),
                          "fallback_overflow": overflow,
                          "shapes": len(events)})
    doc.save(pdf_path, garbage=3, deflate=True)
    doc.close()
    return {"renderer": "pymupdf-fallback", "pdf": str(pdf_path),
            "page_count": len(per_slide),
            "page_size_pt": [round(W, 2), round(H, 2)],
            "previews_dir": str(preview_dir), "per_slide": per_slide,
            "fallback_overflow_count": sum(len(p["fallback_overflow"])
                                           for p in per_slide)}


def _wrap(text, width_pt, size):
    """Rough line count for advancing the text cursor."""
    approx = max(1.0, width_pt / max(4.0, size * 0.52))
    return [text[i:i + int(approx)] for i in range(0, max(1, len(text)),
                                                   max(1, int(approx)))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--previews", required=True)
    ap.add_argument("--dpi", type=int, default=110)
    args = ap.parse_args()
    info = render(args.pptx, args.pdf, args.previews, args.dpi)
    print(f"fallback render: {info['page_count']} pages -> {args.pdf}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
