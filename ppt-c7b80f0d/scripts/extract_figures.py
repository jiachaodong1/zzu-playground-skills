#!/usr/bin/env python3
"""Extract reusable figure assets from case materials.

Raster images are pulled from PDFs at full resolution with page/bbox locators;
figure captions are matched from the page text. Vector figures and detected
tables are rendered from the page as PNG crops so a deck can reuse them without
hand screenshots. Every asset records its document, page and caption so the
slide evidence map can cite it.

Usage:
  extract_figures.py --case /input/case.json --out /app/work/figures \
                     [--sources /app/work/sources.json] [--dpi 200]
  extract_figures.py --pdf paper.pdf --out figs [--dpi 200]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, guess_material_paths, norm_text, now_utc_iso,
                    read_json, write_json)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}


def safe_stem(s):
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(s)).strip("-")
    return s[:60] or "doc"


def caption_candidates(sources, doc_name, page):
    out = []
    for d in (sources or {}).get("documents", []):
        if d.get("name") != doc_name:
            continue
        for c in d.get("captions") or []:
            if int(c.get("page") or 0) == page:
                out.append(c)
    return out


def pick_caption(caps, bbox):
    """Prefer a caption below the image and horizontally overlapping it."""
    if not caps:
        return None
    if bbox is None:
        return caps[0]
    x0, y0, x1, y1 = bbox
    best = None
    best_score = -1e9
    for c in caps:
        # sources.json stores [x, y, w, h]
        cb = c.get("bbox") or [0, 0, 0, 0]
        cx0, cy0 = float(cb[0]), float(cb[1])
        cx1, cy1 = cx0 + float(cb[2]), cy0 + float(cb[3])
        overlap = max(0.0, min(x1, cx1) - max(x0, cx0))
        below = cy0 >= y1 - 5
        above = cy1 <= y0 + 5
        dist = abs(cy0 - y1) if below else (abs(y0 - cy1) if above else 1e6)
        score = overlap * 2.0 - min(dist, 500) + (300 if below else 0)
        if score > best_score:
            best_score = score
            best = c
    return best


def _xyxy(bbox):
    """Convert sources.json [x, y, w, h] to [x0, y0, x1, y1]."""
    if not bbox or len(bbox) < 4:
        return None
    x, y, w, h = [float(v) for v in bbox[:4]]
    return [round(x, 1), round(y, 1), round(x + w, 1), round(y + h, 1)]


def table_clip(cap, tables, page_width, page_height):
    """Return a crop containing both the table body and its caption.

    ``sources.json`` table bboxes are xyxy; caption bboxes are xywh.  Prefer
    the nearest horizontally overlapping detected table.  If table detection
    was unavailable, use a generous two-sided page region rather than cropping
    only the caption and silently omitting the data.
    """
    cb = cap.get("bbox") or [0, 0, 0, 0]
    cx0, cy0 = float(cb[0]), float(cb[1])
    cx1, cy1 = cx0 + float(cb[2]), cy0 + float(cb[3])
    best, best_score = None, -1e9
    for table in tables:
        tb = table.get("bbox") or []
        if len(tb) < 4:
            continue
        tx0, ty0, tx1, ty1 = [float(v) for v in tb[:4]]
        if tx1 <= tx0 or ty1 <= ty0:
            continue
        overlap = max(0.0, min(cx1, tx1) - max(cx0, tx0))
        gap = max(0.0, max(cy0, ty0) - min(cy1, ty1))
        adjacent = cy1 <= ty0 + 5 or ty1 <= cy0 + 5
        score = overlap * 2.0 - min(gap, 500.0) + (300.0 if adjacent else 0.0)
        if score > best_score:
            best, best_score = (tx0, ty0, tx1, ty1), score
    if best is not None:
        tx0, ty0, tx1, ty1 = best
        clip = [max(0.0, min(cx0, tx0) - 4), max(0.0, min(cy0, ty0) - 4),
                min(page_width, max(cx1, tx1) + 4),
                min(page_height, max(cy1, ty1) + 4)]
        return clip, True
    # Caption-only crops are never valid evidence for table contents.  Keep a
    # bounded region on both sides because table captions occur above or below.
    pad = MAX_FIG_HEIGHT / 2.0
    return ([0.0, max(0.0, cy0 - pad), float(page_width),
             min(float(page_height), cy1 + pad)], False)


def render_clip(doc, page, clip, out_path, dpi=200):
    import fitz  # PyMuPDF
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, clip=fitz.Rect(clip), alpha=False)
    pix.save(str(out_path))
    return pix.width, pix.height


def extract_pdf(pdf_path, out_dir, sources, dpi=200, min_px=90, max_figures=60):
    figures, warnings = [], []
    try:
        import fitz  # PyMuPDF
    except Exception as e:
        return [], [f"{os.path.basename(pdf_path)}: PyMuPDF unavailable ({e}); cannot extract figures"]
    try:
        doc = fitz.open(str(pdf_path))
    except Exception as e:
        return [], [f"{os.path.basename(pdf_path)}: cannot open PDF ({type(e).__name__}: {e})"]
    doc_name = os.path.basename(str(pdf_path))
    stem = safe_stem(Path(pdf_path).stem)
    page_count = doc.page_count
    for pno in range(page_count):
        if len(figures) >= max_figures:
            warnings.append(f"{doc_name}: figure limit {max_figures} reached at page {pno + 1}")
            break
        try:
            page = doc.load_page(pno)
        except Exception as e:
            warnings.append(f"{doc_name} p{pno + 1}: page load failed ({e})")
            continue
        page_rect = page.rect
        caps = caption_candidates(sources, doc_name, pno + 1)
        page_tables = []
        for source_doc in (sources or {}).get("documents", []):
            if source_doc.get("name") == doc_name:
                page_tables.extend(t for t in source_doc.get("tables") or []
                                   if int(t.get("page") or 0) == pno + 1)
        img_infos = []
        try:
            img_infos = page.get_images(full=True)
        except Exception:
            img_infos = []
        page_fig_count = 0
        for k, info in enumerate(img_infos, start=1):
            if len(figures) >= max_figures:
                break
            xref = info[0]
            try:
                base = doc.extract_image(xref)
                data = base.get("image")
                if not data:
                    continue
                wpx, hpx = int(base.get("width") or 0), int(base.get("height") or 0)
                if wpx < min_px or hpx < min_px:
                    continue
                rects = page.get_image_rects(xref)
                bbox = None
                if rects:
                    r = rects[0]
                    bbox = [round(float(r.x0), 1), round(float(r.y0), 1),
                            round(float(r.x1), 1), round(float(r.y1), 1)]
                cap = pick_caption(caps, bbox)
                ext = (base.get("ext") or "png").lower()
                if ext == "jpeg":
                    ext = "jpg"
                if ext not in {"png", "jpg", "jpeg", "gif", "bmp", "tiff", "webp"}:
                    ext = "png"
                fname = f"{stem}-p{pno + 1}-img{k}.{ext}"
                fpath = Path(out_dir) / fname
                fpath.write_bytes(data)
                page_fig_count += 1
                figures.append({
                    "id": f"{stem}-p{pno + 1}-img{k}",
                    "doc": doc_name, "doc_path": os.path.abspath(str(pdf_path)),
                    "page": pno + 1, "kind": "raster",
                    "path": fname, "width_px": wpx, "height_px": hpx,
                    "bbox": bbox,
                    "caption": (cap or {}).get("text"),
                    "label": (("Figure " + str(cap["number"])) if cap and cap.get("kind") == "figure"
                              else (("Table " + str(cap["number"])) if cap else None)),
                    "caption_id": (cap or {}).get("id"),
                    "caption_bbox": _xyxy((cap or {}).get("bbox")),
                })
            except Exception as e:
                warnings.append(f"{doc_name} p{pno + 1} image {k}: {type(e).__name__}: {e}")
        # vector figure / table fallbacks: render page regions when captions exist
        if page_fig_count == 0:
            for ci, cap in enumerate(caps):
                if len(figures) >= max_figures:
                    break
                cb = cap.get("bbox")
                if not cb:
                    continue
                x0, y0 = float(cb[0]), float(cb[1])
                x1, y1 = x0 + float(cb[2]), y0 + float(cb[3])
                # figure body is usually above the caption; keep a sane region
                top = max(0.0, y0 - MAX_FIG_HEIGHT)
                clip = [0.0, top, float(page_rect.width), min(float(page_rect.height), y1 + 4)]
                fname = f"{stem}-p{pno + 1}-region{ci + 1}.png"
                used_detected_table = None
                if cap.get("kind") == "table":
                    clip, used_detected_table = table_clip(
                        cap, page_tables, float(page_rect.width), float(page_rect.height))
                    fname = f"{stem}-p{pno + 1}-table{ci + 1}.png"
                try:
                    wpx, hpx = render_clip(doc, page, clip, Path(out_dir) / fname, dpi)
                except Exception as e:
                    warnings.append(f"{doc_name} p{pno + 1} region: {type(e).__name__}: {e}")
                    continue
                figures.append({
                    "id": f"{stem}-p{pno + 1}-region{ci + 1}",
                    "doc": doc_name, "doc_path": os.path.abspath(str(pdf_path)),
                    "page": pno + 1,
                    "kind": "page_region" if cap.get("kind") != "table" else "table_crop",
                    "path": fname, "width_px": wpx, "height_px": hpx,
                    "bbox": [round(v, 1) for v in clip],
                    "caption": cap.get("text"),
                    "label": ("Table " + str(cap.get("number"))) if cap.get("kind") == "table"
                             else ("Figure " + str(cap.get("number")) if cap.get("number") else None),
                    "caption_id": cap.get("id"), "caption_bbox": _xyxy(cb),
                    "table_bbox_used": used_detected_table,
                    "warning": (("rendered detected table and caption; inspect crop boundaries"
                                 if used_detected_table else
                                 "table bbox unavailable; rendered two-sided region for visual inspection")
                                if cap.get("kind") == "table" else
                                "rendered page region; inspect for surrounding body text"),
                })
    doc.close()
    return figures, warnings


MAX_FIG_HEIGHT = 620.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case")
    ap.add_argument("--sources")
    ap.add_argument("--pdf", action="append", default=[])
    ap.add_argument("--out", required=True)
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--min-px", type=int, default=90)
    ap.add_argument("--max-figures", type=int, default=60)
    args = ap.parse_args()

    out = ensure_dir(args.out)
    sources = read_json(args.sources) if args.sources and os.path.isfile(args.sources) else None
    pdfs = [str(Path(p).resolve()) for p in args.pdf]
    direct_images = []
    base = Path.cwd()
    if args.case and os.path.isfile(args.case):
        base = Path(args.case).resolve().parent
        case = read_json(args.case)
        for m in guess_material_paths(case, base):
            if m.lower().endswith(".pdf") and m not in pdfs:
                pdfs.append(m)
            elif Path(m).suffix.lower() in IMAGE_EXTS:
                direct_images.append(m)
    figures, warnings = [], []
    for pdf in pdfs:
        figs, warns = extract_pdf(pdf, out, sources, args.dpi, args.min_px, args.max_figures)
        figures.extend(figs)
        warnings.extend(warns)
    for i, img in enumerate(direct_images, start=1):
        try:
            dest = Path(out) / f"direct-{i}-{safe_stem(Path(img).stem)}{Path(img).suffix.lower()}"
            shutil.copyfile(img, dest)
            figures.append({"id": f"direct-{i}", "doc": os.path.basename(img),
                            "doc_path": os.path.abspath(img), "page": None, "kind": "provided_image",
                            "path": dest.name, "caption": None, "label": None})
        except Exception as e:
            warnings.append(f"cannot copy image {img}: {e}")
    index = {
        "created_at": now_utc_iso(),
        "out_dir": os.path.abspath(str(out)),
        "source_count": len(pdfs) + len(direct_images),
        "figure_count": len(figures),
        "figures": figures,
        "warnings": warnings,
        "notes": [
            "Raster images are the original embedded images (full resolution).",
            "page_region/table_crop assets are rendered page crops; inspect for stray body text before use.",
            "Every asset carries doc/page/caption so slides can cite the real figure; never relabel a schematic as data.",
        ],
    }
    write_json(Path(out) / "figures_index.json", index)
    print(json.dumps({"ok": True, "figures": len(figures), "out": str(out),
                      "warnings": warnings[:8]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
