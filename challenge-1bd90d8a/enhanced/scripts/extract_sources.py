#!/usr/bin/env python3
"""Extract source text, layout, tables, captions, formulas and references.

Primary backend: PyMuPDF (fitz/pymupdf). Fallbacks: pdftotext CLI, plain text,
JSON and CSV. OCR is attempted for image-only PDF pages when available.

Usage:
  extract_sources.py --case /input/case.json --out work/sources.json
  extract_sources.py --input paper.pdf data.csv --out work/sources.json
                     [--ocr auto|never|force] [--max-pages N]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, guess_material_paths, norm_text, read_json,
                    write_json, now_utc_iso)

GREEK = set("αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ")
MATH_FONT_HINTS = ("cm", "math", "symbol", "stix", "mtmi", "mtsy", "msbm", "rsfs", "euler")
HEADING_NAMES = (
    "abstract", "introduction", "background", "related work", "methods",
    "method", "materials and methods", "results", "results and discussion",
    "discussion", "conclusion", "conclusions", "acknowledgements",
    "acknowledgments", "references", "bibliography", "supplementary",
    "附录", "摘要", "引言", "前言", "背景", "方法", "材料与方法", "结果",
    "结果与讨论", "讨论", "结论", "致谢", "参考文献",
)


def open_pdf(path):
    try:
        import pymupdf as fitz  # type: ignore
        return fitz, fitz.open(path)
    except Exception:
        try:
            import fitz  # type: ignore
            return fitz, fitz.open(path)
        except Exception:
            return None, None


def span_is_bold(span):
    try:
        return bool(int(span.get("flags", 0)) & 16)
    except Exception:
        return False


def block_from_dict(b, page_no, doc_name, page_w, page_h):
    lines = b.get("lines") or []
    parts = []
    sizes = []
    fonts = []
    bold_chars = 0
    total_chars = 0
    for ln in lines:
        for sp in ln.get("spans") or []:
            t = sp.get("text", "")
            if t:
                parts.append(t)
                total_chars += len(t)
                if span_is_bold(sp):
                    bold_chars += len(t)
            try:
                sizes.append(float(sp.get("size", 0)))
            except Exception:
                pass
            fonts.append(str(sp.get("font", "")))
    text = "".join(parts).strip()
    if not text:
        return None
    x0, y0, x1, y1 = [float(v) for v in b.get("bbox", [0, 0, 0, 0])]
    med = sorted(sizes)[len(sizes) // 2] if sizes else 0.0
    return {
        "id": None,
        "page": page_no,
        "doc": doc_name,
        "bbox": [round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2)],
        "text": text,
        "font_size": round(med, 2),
        "fonts": sorted(set(f for f in fonts if f))[:8],
        "bold": total_chars > 0 and bold_chars / total_chars > 0.6,
        "char_count": len(text),
        "page_width": page_w,
        "page_height": page_h,
    }


def order_blocks(blocks, page_w, page_h):
    """Column-aware reading order.

    Blocks above the repeated column anchors (title, authors, abstract) are read
    first in y order. The body is read band by band: full-width blocks in y
    order, and between them each column left-to-right, top-to-bottom.
    """
    if len(blocks) <= 1:
        return list(blocks)

    def cx(b):
        return b["bbox"][0] + b["bbox"][2] / 2.0

    def bkey(b):
        return (b["bbox"][1], b["bbox"][0])

    from collections import Counter
    narrow_all = [b for b in blocks
                  if b["bbox"][2] < 0.6 * page_w
                  and 0.06 * page_h < b["bbox"][1] < 0.94 * page_h]
    anchor_counts = Counter(round(b["bbox"][0]) for b in narrow_all)
    anchors = {x for x, c in anchor_counts.items() if c >= 3}
    body_top = None
    anchor_blocks = [b for b in narrow_all if round(b["bbox"][0]) in anchors]
    if len(anchors) >= 2 and anchor_blocks:
        body_top = min(b["bbox"][1] for b in anchor_blocks)
    top = []
    if body_top is not None:
        top = [b for b in blocks if b["bbox"][1] < body_top - 1]
    top_ids = {id(b) for b in top}
    rest = [b for b in blocks if id(b) not in top_ids]
    ordered = sorted(top, key=bkey)

    narrow = [b for b in rest if b["bbox"][2] < 0.72 * page_w]
    full = [b for b in rest if b["bbox"][2] >= 0.72 * page_w]

    xs = sorted(cx(b) for b in narrow)
    best = None
    for k in ((2, 3) if page_w > 800 else (2,)):
        if len(xs) < k * 3:
            continue
        gaps = sorted(((xs[i + 1] - xs[i], i) for i in range(len(xs) - 1)), reverse=True)
        for gap, idx in gaps[:k - 1]:
            if gap < 0.06 * page_w:
                continue
            splits = [(xs[i] + xs[i + 1]) / 2.0 for _, i in gaps[:k - 1]]
            counts = [sum(1 for x in xs if x < sp) for sp in splits]
            balance = min(counts) if counts else 0
            score = gap * balance
            if best is None or score > best[0]:
                best = (score, sorted(splits))

    def col_index(b):
        if best is None:
            return 0
        c = cx(b)
        for i, sp in enumerate(best[1]):
            if c < sp:
                return i
        return len(best[1])

    placed = set()

    def emit_narrow(items):
        by_col = {}
        for b in items:
            if id(b) in placed:
                continue
            by_col.setdefault(col_index(b), []).append(b)
        for c in sorted(by_col):
            for b in sorted(by_col[c], key=bkey):
                if id(b) not in placed:
                    placed.add(id(b))
                    ordered.append(b)

    for fb in sorted(full, key=bkey):
        above = [b for b in narrow if id(b) not in placed
                 and b["bbox"][1] < fb["bbox"][1]]
        emit_narrow(above)
        placed.add(id(fb))
        ordered.append(fb)
    emit_narrow([b for b in narrow if id(b) not in placed])
    seen = {id(b) for b in ordered}
    for b in blocks:
        if id(b) not in seen:
            ordered.append(b)
    return ordered


def detect_furniture(pages_blocks, page_heights):
    """Headers/footers/page numbers repeated across pages."""
    pagenum_re = re.compile(r"^(page\s*)?[0-9ivxlc]+(\s*/\s*[0-9]+)?$")

    def zone(b):
        H = b.get("page_height") or 0
        if not H:
            return None
        if b["bbox"][1] < 0.055 * H:
            return "top"
        if (b["bbox"][1] + b["bbox"][3]) > 0.945 * H:
            return "bottom"
        return None

    counts = {}
    for b in pages_blocks:
        if b["page"] is None:
            continue
        if not zone(b):
            continue
        t = norm_text(b["text"])
        if not t or len(t) > 160:
            continue
        if pagenum_re.match(t):
            counts.setdefault(("pagenum", "#"), set()).add(b["page"])
        else:
            counts.setdefault(("text", t), set()).add(b["page"])
    n_pages = max(1, len(page_heights))
    repeated = {k for k, pages in counts.items() if len(pages) >= max(2, int(0.3 * n_pages))}
    furniture_ids = set()
    for b in pages_blocks:
        if not zone(b):
            continue
        t = norm_text(b["text"])
        if not t or len(t) > 160:
            continue
        key = ("pagenum", "#") if pagenum_re.match(t) else ("text", t)
        if key in repeated:
            furniture_ids.add(b["id"])
    return furniture_ids


def ocr_page(page, fitz, lang="eng+chi_sim"):
    out = {"ok": False, "text": "", "engine": None, "error": None}
    try:
        pix = page.get_pixmap(dpi=200, colorspace=fitz.csRGB)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            img_path = tf.name
        pix.save(img_path)
        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore
            out["text"] = pytesseract.image_to_string(Image.open(img_path), lang=lang).strip()
            out["engine"] = "pytesseract"
            out["ok"] = bool(out["text"])
        except Exception:
            exe = shutil.which("tesseract")
            if exe:
                r = subprocess.run([exe, img_path, "stdout", "-l", lang],
                                   capture_output=True, text=True, timeout=120)
                out["text"] = (r.stdout or "").strip()
                out["engine"] = "tesseract-cli"
                out["ok"] = bool(out["text"])
                if r.returncode != 0 and not out["text"]:
                    out["error"] = (r.stderr or "").strip()[:300]
            else:
                out["error"] = "pytesseract and tesseract CLI unavailable"
        try:
            os.unlink(img_path)
        except OSError:
            pass
    except Exception as e:  # pragma: no cover - renderer dependent
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def detect_borderless_tables(page, fitz, ordered, existing, page_no, doc_name):
    """Detect caption-bound borderless tables without treating a whole page as a table.

    PyMuPDF's default line-based detector misses tables that use whitespace alone.
    The fallback is deliberately conservative: a table caption, at least three
    contiguous following text blocks in the same column, and an extracted matrix
    with a header plus two data rows are all required.
    """
    found = []
    W, H = float(page.rect.width), float(page.rect.height)

    def overlaps_existing(clip):
        for table in existing + found:
            b = table.get("bbox") or [0, 0, 0, 0]
            dx = max(0.0, min(clip[2], b[2]) - max(clip[0], b[0]))
            dy = max(0.0, min(clip[3], b[3]) - max(clip[1], b[1]))
            if dx * dy > 1.0:
                return True
        return False

    for cap_block in ordered:
        cap = caption_match(cap_block.get("text", ""))
        if not cap or cap.get("kind") != "table":
            continue
        x, y, w, h = [float(v) for v in cap_block.get("bbox", [0, 0, 0, 0])]
        cap_bottom = y + h
        right_column = x >= W / 2
        candidates = []
        for b in ordered:
            if b is cap_block:
                continue
            bx, by, bw, bh = [float(v) for v in b.get("bbox", [0, 0, 0, 0])]
            if by < cap_bottom - 1 or by > 0.94 * H:
                continue
            if right_column and bx < x - 20:
                continue
            if not right_column and bx >= W / 2 - 10:
                continue
            if abs(bx - x) > max(45, 0.12 * W):
                continue
            candidates.append(b)
        candidates.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        rows_blocks = []
        previous_bottom = cap_bottom
        for b in candidates:
            bx, by, bw, bh = [float(v) for v in b["bbox"]]
            if by - previous_bottom > max(30.0, 3.0 * h):
                break
            if caption_match(b.get("text", "")):
                break
            rows_blocks.append(b)
            previous_bottom = max(previous_bottom, by + bh)
        if len(rows_blocks) < 3:
            continue
        last = rows_blocks[-1]["bbox"]
        clip_right = min(W - 20, (W / 2 - 20) if not right_column else W - 20)
        clip = (max(0, x - 5), cap_bottom + 1, clip_right,
                min(H * 0.94, float(last[1]) + float(last[3]) + 5))
        if clip[2] - clip[0] < 80 or clip[3] - clip[1] < 30 or overlaps_existing(clip):
            continue
        tabs = page.find_tables(clip=fitz.Rect(*clip), vertical_strategy="text",
                                horizontal_strategy="text")
        for table in getattr(tabs, "tables", []):
            rows = [[("" if c is None else str(c)).strip() for c in row]
                    for row in table.extract()]
            rows = [row for row in rows if any(cell for cell in row)]
            substantive = sum(sum(bool(cell) for cell in row) >= 2 for row in rows)
            if len(rows) < 3 or substantive < 3:
                continue
            bbox = [round(float(v), 2) for v in getattr(table, "bbox", clip)]
            found.append({
                "id": f"p{page_no}-t{len(existing) + len(found) + 1}",
                "page": page_no, "doc": doc_name, "bbox": bbox, "rows": rows,
                "n_rows": len(rows), "n_cols": max((len(r) for r in rows), default=0),
                "detection": "text_caption_fallback",
                "caption_id": cap_block.get("id"),
                "source_blocks": [b.get("id") for b in rows_blocks],
            })
    return found


def pdf_document(path, doc_idx, ocr_mode="auto", max_pages=None):
    fitz, doc = open_pdf(path)
    if doc is None:
        return text_fallback_document(path, doc_idx,
                                      warning="PyMuPDF unavailable; used pdftotext/plain fallback")
    name = os.path.basename(path)
    pages = []
    warnings = []
    blocks = []
    tables = []
    formulas = []
    captions = []
    try:
        meta = doc.metadata or {}
    except Exception:
        meta = {}
    n = doc.page_count if max_pages is None else min(doc.page_count, max_pages)
    for pno in range(n):
        page = doc.load_page(pno)
        rect = page.rect
        W, H = float(rect.width), float(rect.height)
        raw = page.get_text("dict")
        page_blocks = []
        for b in raw.get("blocks", []):
            if b.get("type", 0) != 0:
                continue
            blk = block_from_dict(b, pno + 1, name, W, H)
            if blk:
                page_blocks.append(blk)
        ordered = order_blocks(page_blocks, W, H)
        for i, b in enumerate(ordered, start=1):
            b["id"] = f"p{pno + 1}-b{i}"
        # table detection (PyMuPDF >= 1.23)
        page_tables = []
        try:
            tabs = page.find_tables()
            for t in getattr(tabs, "tables", []):
                rows = t.extract()
                if not rows:
                    continue
                bbox = list(getattr(t, "bbox", (0, 0, 0, 0)))
                page_tables.append({
                    "id": f"p{pno + 1}-t{len(page_tables) + 1}",
                    "page": pno + 1,
                    "doc": name,
                    "bbox": [round(float(v), 2) for v in bbox],
                    "rows": [[("" if c is None else str(c)) for c in row] for row in rows],
                    "n_rows": len(rows),
                    "n_cols": max((len(r) for r in rows), default=0),
                })
        except Exception as e:
            if "find_tables" not in str(e):
                warnings.append(f"table detection page {pno + 1}: {type(e).__name__}")
        # formulas and captions from page blocks (before furniture removal)
        for b in ordered:
            cap = caption_match(b["text"])
            if cap:
                b["type"] = "caption"
                b["caption"] = cap
                captions.append({"id": b["id"], "page": pno + 1, "doc": name,
                                 "bbox": b["bbox"], "text": b["text"], "kind": cap["kind"],
                                 "number": cap["number"]})
            if looks_like_formula(b):
                b["type"] = "formula"
                m = re.search(r"\((\d+[a-zA-Z]?)\)\s*$", b["text"])
                formulas.append({"id": b["id"], "page": pno + 1, "doc": name,
                                 "bbox": b["bbox"], "text": b["text"],
                                 "number": m.group(1) if m else None})
        # Borderless tables need a caption-clipped text strategy; never apply
        # whole-page text detection because it can turn two-column prose into a table.
        try:
            page_tables.extend(detect_borderless_tables(
                page, fitz, ordered, page_tables, pno + 1, name))
        except Exception as e:
            warnings.append(f"borderless table detection page {pno + 1}: {type(e).__name__}")
        # OCR if the page has too little text
        text_len = sum(len(b["text"]) for b in ordered)
        ocr_info = None
        if ocr_mode != "never" and text_len < 25 and (ocr_mode == "force" or len(page.get_images()) > 0):
            ocr_info = ocr_page(page, fitz)
            if ocr_info.get("ok"):
                ocr_block = {
                    "id": f"p{pno + 1}-ocr1", "page": pno + 1, "doc": name,
                    "bbox": [0.0, 0.0, round(W, 2), round(H, 2)],
                    "text": ocr_info["text"], "font_size": 0.0, "fonts": [],
                    "bold": False, "char_count": len(ocr_info["text"]),
                    "page_width": W, "page_height": H, "type": "ocr",
                    "ocr_engine": ocr_info.get("engine"),
                }
                ordered.append(ocr_block)
            else:
                warnings.append(f"page {pno + 1}: OCR failed ({ocr_info.get('error')})")
        pages.append({
            "page": pno + 1, "doc": name, "width": round(W, 2), "height": round(H, 2),
            "n_blocks": len(ordered), "n_images": len(page.get_images()),
            "text_chars": text_len, "ocr": ocr_info,
        })
        blocks.extend(ordered)
        tables.extend(page_tables)
    doc.close()
    doc_obj = build_doc(name, path, "pdf", meta, pages, blocks, tables,
                        formulas, captions, warnings)
    return doc_obj


def caption_match(text):
    t = norm_text(text)
    m = re.match(r"^(fig(?:ure)?\.?|table|图|表)\s*([0-9]+[a-z]?)\b", t)
    if not m:
        return None
    kind = "figure" if m.group(1).startswith("fig") or m.group(1) == "图" else "table"
    return {"kind": kind, "number": m.group(2)}


def looks_like_formula(b):
    text = b["text"]
    if not text or len(text) > 300:
        return False
    fonts = " ".join(b.get("fonts") or []).lower()
    if any(h in fonts for h in MATH_FONT_HINTS):
        return True
    math_chars = sum(1 for c in text if c in GREEK or c in "∑∫√±×÷≈≠≤≥∂∇∞→←↔")
    if math_chars >= 3 and math_chars / max(1, len(text)) > 0.05:
        return True
    if re.search(r"[=≈<>≤≥]", text) and re.search(r"[A-Za-z]\s*[=≈]", text) and len(text) < 160:
        return True
    return False


def build_doc(name, path, kind, meta, pages, blocks, tables, formulas, captions, warnings):
    # ids are unique inside one document; prefix with doc index later
    furniture = detect_furniture(blocks, [p["height"] for p in pages]) if kind == "pdf" else set()
    body = [b for b in blocks if b["id"] not in furniture]
    furn = [b for b in blocks if b["id"] in furniture]
    sections = detect_sections(body)
    refs = extract_references(body, sections)
    for b in body:
        if "type" not in b:
            b["type"] = "body"
    return {
        "name": name, "path": os.path.abspath(path), "kind": kind,
        "metadata": meta if isinstance(meta, dict) else {},
        "pages": pages, "blocks": body, "furniture": furn,
        "tables": tables, "formulas": formulas, "captions": captions,
        "sections": sections, "references": refs, "warnings": warnings,
        "char_count": sum(len(b["text"]) for b in body),
    }


def detect_sections(blocks):
    if not blocks:
        return []
    sizes = []
    for b in blocks:
        sizes.extend([b.get("font_size", 0)] * max(1, min(b.get("char_count", 1), 40)))
    sizes = [s for s in sizes if s > 0]
    median = sorted(sizes)[len(sizes) // 2] if sizes else 0
    headings = []
    for idx, b in enumerate(blocks):
        t = b["text"].strip()
        low = norm_text(t)
        if not t or len(t) > 140:
            continue
        num = re.match(r"^(\d+(?:\.\d+)*)\.?\s+\S", t)
        known = any(low == h or low.startswith(h + ":") or low.startswith(h + " ") for h in HEADING_NAMES)
        if idx == 0 and not known and not num and len(t) < 250:
            continue  # the paper title is not a section
        big = b.get("font_size", 0) >= max(1.0, median * 1.12)
        bold = b.get("bold") and len(t) < 90 and not t.endswith(".")
        if num or known or (big and not t.endswith(".")) or bold:
            level = len(num.group(1).split(".")) if num else (1 if known else 2)
            headings.append({"title": t, "level": level, "block": b["id"],
                             "page": b["page"], "index": idx})
    sections = []
    for i, h in enumerate(headings):
        end_idx = headings[i + 1]["index"] if i + 1 < len(headings) else len(blocks)
        sections.append({
            "title": h["title"], "level": h["level"], "page": h["page"],
            "start_block": h["block"],
            "end_block": blocks[end_idx - 1]["id"] if end_idx - 1 >= h["index"] else h["block"],
            "block_ids": [b["id"] for b in blocks[h["index"]:end_idx]],
        })
    return sections


def extract_references(blocks, sections):
    ref_sec = None
    for s in sections:
        if norm_text(s["title"]).rstrip(":") in ("references", "bibliography", "参考文献"):
            ref_sec = s
            break
    if not ref_sec:
        return []
    ids = set(ref_sec["block_ids"])
    ref_blocks = [b for b in blocks if b["id"] in ids][1:]
    entries = []
    cur = ""
    for b in ref_blocks:
        t = b["text"].strip()
        if re.match(r"^(\[\d+\]|\d+\.)\s+", t) and cur:
            entries.append(cur.strip())
            cur = t
        else:
            cur = (cur + " " + t).strip()
    if cur:
        entries.append(cur.strip())
    return [{"text": e, "page": ref_sec["page"]} for e in entries if e]


def text_fallback_document(path, doc_idx, warning=None):
    name = os.path.basename(path)
    text = ""
    try:
        r = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True,
                           text=True, timeout=120)
        text = r.stdout or ""
    except Exception:
        pass
    if not text:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except Exception:
            text = ""
    pages = []
    blocks = []
    for i, chunk in enumerate(re.split(r"\f", text)):
        paras = [p.strip() for p in re.split(r"\n\s*\n", chunk) if p.strip()]
        for j, p in enumerate(paras, start=1):
            blocks.append({
                "id": f"p{i + 1}-b{j}", "page": i + 1, "doc": name,
                "bbox": [0, 0, 0, 0], "text": p, "font_size": 0, "fonts": [],
                "bold": False, "char_count": len(p), "page_width": 612,
                "page_height": 792, "type": "body",
            })
        pages.append({"page": i + 1, "doc": name, "width": 612, "height": 792,
                      "n_blocks": len(paras), "n_images": 0,
                      "text_chars": len(chunk), "ocr": None})
    doc = build_doc(name, path, "pdf", {}, pages, blocks, [], [], [],
                    [warning] if warning else [])
    return doc


def json_document(path, doc_idx):
    obj = read_json(path)
    pretty = json.dumps(obj, ensure_ascii=False, indent=2)
    name = os.path.basename(path)
    n = 0
    blocks = []
    for i, line in enumerate(pretty.splitlines(), start=1):
        if not line.strip():
            continue
        n += 1
        blocks.append({"id": f"p1-b{n}", "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
                       "text": line, "font_size": 0, "fonts": [], "bold": False,
                       "char_count": len(line), "page_width": 612, "page_height": 792,
                       "type": "body"})
    pages = [{"page": 1, "doc": name, "width": 612, "height": 792,
              "n_blocks": n, "n_images": 0, "text_chars": len(pretty), "ocr": None}]
    doc = build_doc(name, path, "json", {}, pages, blocks, [], [], [], [])
    doc["json"] = obj
    return doc


def csv_document(path, doc_idx):
    name = os.path.basename(path)
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    blocks = []
    for i, row in enumerate(rows, start=1):
        t = "\t".join(row)
        blocks.append({"id": f"p1-b{i}", "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
                       "text": t, "font_size": 0, "fonts": [], "bold": False,
                       "char_count": len(t), "page_width": 612, "page_height": 792,
                       "type": "body"})
    table = {"id": "p1-t1", "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
             "rows": rows, "n_rows": len(rows), "n_cols": max((len(r) for r in rows), default=0)}
    pages = [{"page": 1, "doc": name, "width": 612, "height": 792,
              "n_blocks": len(blocks), "n_images": 0,
              "text_chars": sum(len(b["text"]) for b in blocks), "ocr": None}]
    doc = build_doc(name, path, "csv", {}, pages, blocks, [table], [], [], [])
    doc["csv_rows"] = rows
    return doc


def text_document(path, doc_idx):
    name = os.path.basename(path)
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    blocks = []
    for i, p in enumerate(paras, start=1):
        blocks.append({"id": f"p1-b{i}", "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
                       "text": p, "font_size": 0, "fonts": [], "bold": False,
                       "char_count": len(p), "page_width": 612, "page_height": 792,
                       "type": "body"})
    pages = [{"page": 1, "doc": name, "width": 612, "height": 792,
              "n_blocks": len(blocks), "n_images": 0, "text_chars": len(text), "ocr": None}]
    return build_doc(name, path, "text", {}, pages, blocks, [], [], [], [])


def _simple_document(name, path, blocks, tables, pages_meta=None, warnings=None):
    """Build a one-page document from already-extracted blocks/tables."""
    pages = pages_meta or [{"page": 1, "doc": name, "width": 612, "height": 792,
                            "n_blocks": len(blocks), "n_images": 0,
                            "text_chars": sum(len(b.get("text", "")) for b in blocks),
                            "ocr": None}]
    doc = build_doc(name, path, Path(path).suffix.lower().lstrip("."), {}, pages,
                    blocks, tables, [], [], warnings or [])
    doc["char_count"] = sum(len(b.get("text", "")) for b in blocks)
    return doc


def docx_document(path, doc_idx):
    """Extract paragraphs, headings and tables from a .docx with python-docx."""
    from docx import Document  # type: ignore
    d = Document(path)
    name = os.path.basename(path)
    blocks = []
    tables = []
    n = 0
    for p in d.paragraphs:
        text = (p.text or "").strip()
        if not text:
            continue
        n += 1
        style = ""
        try:
            style = (p.style.name or "") if p.style is not None else ""
        except Exception:
            style = ""
        is_heading = style.lower().startswith("heading") or style.lower() in ("title", "subtitle")
        blocks.append({"id": f"p1-b{n}", "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
                       "text": text, "font_size": 16 if is_heading else 10,
                       "fonts": [style] if style else [], "bold": is_heading,
                       "char_count": len(text), "page_width": 612, "page_height": 792,
                       "type": "heading" if is_heading else "body",
                       "heading_level": int(style[-1]) if is_heading and style[-1].isdigit() else None})
    for ti, t in enumerate(d.tables, start=1):
        rows = []
        for row in t.rows:
            rows.append([(cell.text or "").strip() for cell in row.cells])
        if not rows:
            continue
        tid = f"p1-t{ti}"
        tables.append({"id": tid, "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
                       "rows": rows, "n_rows": len(rows),
                       "n_cols": max((len(r) for r in rows), default=0)})
        for ri, row in enumerate(rows, start=1):
            n += 1
            blocks.append({"id": f"p1-b{n}", "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
                           "text": " | ".join(row), "font_size": 10, "fonts": [],
                           "bold": False, "char_count": len(" | ".join(row)),
                           "page_width": 612, "page_height": 792,
                           "type": "table_row", "table_id": tid, "row": ri})
    doc = _simple_document(name, path, blocks, tables)
    doc["metadata"] = {"paragraphs": len(d.paragraphs), "tables": len(d.tables)}
    return doc


def xlsx_document(path, doc_idx):
    """Extract sheet cells from .xlsx with openpyxl (read-only, data_only)."""
    from openpyxl import load_workbook  # type: ignore
    wb = load_workbook(path, read_only=True, data_only=True)
    name = os.path.basename(path)
    blocks = []
    tables = []
    n = 0
    for si, ws in enumerate(wb.worksheets, start=1):
        rows = []
        for row in ws.iter_rows(values_only=True):
            vals = ["" if v is None else str(v) for v in row]
            if any(v.strip() for v in vals):
                rows.append(vals)
        if not rows:
            continue
        tid = f"p1-s{si}-t1"
        tables.append({"id": tid, "page": 1, "doc": name, "sheet": ws.title,
                       "bbox": [0, 0, 0, 0], "rows": rows, "n_rows": len(rows),
                       "n_cols": max((len(r) for r in rows), default=0)})
        for ri, row in enumerate(rows, start=1):
            n += 1
            blocks.append({"id": f"p1-b{n}", "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
                           "text": " | ".join(row), "font_size": 10, "fonts": [],
                           "bold": False, "char_count": len(" | ".join(row)),
                           "page_width": 612, "page_height": 792,
                           "type": "table_row", "table_id": tid, "row": ri,
                           "sheet": ws.title})
    wb.close()
    doc = _simple_document(name, path, blocks, tables)
    doc["metadata"] = {"sheets": len(tables)}
    return doc


def pptx_document(path, doc_idx):
    """Extract slide text and tables from a .pptx with python-pptx."""
    from pptx import Presentation  # type: ignore
    prs = Presentation(path)
    name = os.path.basename(path)
    blocks = []
    tables = []
    n = 0
    pages = []
    for si, slide in enumerate(prs.slides, start=1):
        slide_blocks = 0
        for sh in slide.shapes:
            if getattr(sh, "has_text_frame", False):
                text = "\n".join(p.text for p in sh.text_frame.paragraphs if p.text.strip()).strip()
                if text:
                    n += 1
                    slide_blocks += 1
                    blocks.append({"id": f"p{si}-b{n}", "page": si, "doc": name,
                                   "bbox": [0, 0, 0, 0], "text": text, "font_size": 14,
                                   "fonts": [], "bold": False, "char_count": len(text),
                                   "page_width": 960, "page_height": 540,
                                   "type": "body", "shape": getattr(sh, "name", "")})
            if getattr(sh, "has_table", False):
                rows = []
                for row in sh.table.rows:
                    rows.append([(c.text or "").strip() for c in row.cells])
                if rows:
                    tid = f"p{si}-t{len(tables) + 1}"
                    tables.append({"id": tid, "page": si, "doc": name, "bbox": [0, 0, 0, 0],
                                   "rows": rows, "n_rows": len(rows),
                                   "n_cols": max((len(r) for r in rows), default=0)})
        try:
            notes = slide.notes_slide.notes_text_frame.text.strip()
        except Exception:
            notes = ""
        if notes:
            n += 1
            blocks.append({"id": f"p{si}-b{n}", "page": si, "doc": name, "bbox": [0, 0, 0, 0],
                           "text": notes, "font_size": 10, "fonts": [], "bold": False,
                           "char_count": len(notes), "page_width": 960, "page_height": 540,
                           "type": "notes"})
        pages.append({"page": si, "doc": name, "width": 960, "height": 540,
                      "n_blocks": slide_blocks, "n_images": 0,
                      "text_chars": sum(len(b["text"]) for b in blocks if b["page"] == si),
                      "ocr": None})
    doc = _simple_document(name, path, blocks, tables, pages_meta=pages or None)
    doc["metadata"] = {"slides": len(prs.slides)}
    return doc


def image_document(path, doc_idx, ocr_mode="auto"):
    """Record image metadata and OCR text when available (never invent content)."""
    name = os.path.basename(path)
    warnings = []
    meta = {}
    try:
        from PIL import Image
        with Image.open(path) as im:
            meta = {"width": im.width, "height": im.height, "mode": im.mode,
                    "format": im.format}
    except Exception as e:
        warnings.append(f"image metadata failed: {type(e).__name__}: {e}")
    blocks = []
    if ocr_mode != "never":
        text = ""
        try:
            import pytesseract  # type: ignore
            from PIL import Image
            text = pytesseract.image_to_string(Image.open(path))
        except Exception:
            try:
                r = subprocess.run(["tesseract", path, "stdout"], capture_output=True,
                                   text=True, timeout=120)
                if r.returncode == 0:
                    text = r.stdout
            except Exception:
                pass
        if text.strip():
            blocks.append({"id": "p1-b1", "page": 1, "doc": name, "bbox": [0, 0, 0, 0],
                           "text": text.strip(), "font_size": 0, "fonts": [],
                           "bold": False, "char_count": len(text.strip()),
                           "page_width": meta.get("width", 612),
                           "page_height": meta.get("height", 792), "type": "ocr"})
        elif ocr_mode == "force":
            warnings.append("OCR requested but no OCR engine produced text")
    doc = _simple_document(name, path, blocks, [], warnings=warnings)
    doc["metadata"] = meta
    doc["kind"] = "image"
    return doc


def crop_figures(path, doc, figdir):
    """Render page previews and caption bands for figure captions (review aid)."""
    out = []
    try:
        import fitz  # PyMuPDF
        pdf = fitz.open(path)
    except Exception as e:
        return [{"error": f"crop unavailable: {type(e).__name__}: {e}"}]
    try:
        for cap in doc.get("captions", []) or []:
            if cap.get("kind") != "figure":
                continue
            pno = int(cap.get("page", 1)) - 1
            if pno < 0 or pno >= pdf.page_count:
                continue
            page = pdf.load_page(pno)
            rect = page.rect
            bbox = cap.get("bbox") or [0, 0, rect.width, rect.height]
            cap_top = float(bbox[1]) if len(bbox) >= 2 else rect.height * 0.7
            top = max(rect.height * 0.05, cap_top - rect.height * 0.5)
            clip = fitz.Rect(rect.x0 + 20, top, rect.x1 - 20, max(top + 40, cap_top - 4))
            num = re.sub(r"[^0-9A-Za-z]+", "", str(cap.get("number", "fig")))
            name = f"{Path(path).stem}-fig{num or 'x'}-p{pno + 1}.png"
            target = Path(figdir) / name
            try:
                pix = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0), clip=clip)
                pix.save(str(target))
                out.append({"caption_id": cap.get("id"), "figure": cap.get("number"),
                            "page": pno + 1, "path": str(target),
                            "caption": cap.get("text", "")[:300]})
            except Exception as e:
                out.append({"caption_id": cap.get("id"),
                            "error": f"crop failed: {type(e).__name__}: {e}"})
        # one full-page preview for context
        if pdf.page_count:
            page = pdf.load_page(0)
            target = Path(figdir) / f"{Path(path).stem}-page1.png"
            try:
                page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5)).save(str(target))
            except Exception:
                pass
    finally:
        pdf.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case")
    ap.add_argument("--input", nargs="*", default=[])
    ap.add_argument("--out", required=True)
    ap.add_argument("--ocr", choices=["auto", "never", "force"], default="auto")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--crop-figures", action="store_true",
                    help="render figure-caption bands and a page preview for review")
    ap.add_argument("--figure-dir", default=None)
    args = ap.parse_args()

    materials = []
    case = None
    if args.case:
        case = read_json(args.case)
        materials.extend(guess_material_paths(case, Path(args.case).parent))
    for p in args.input:
        rp = str(Path(p).resolve())
        if os.path.isfile(rp) and rp not in materials:
            materials.append(rp)
    if not materials:
        print("ERROR: no input materials resolved", file=sys.stderr)
        sys.exit(2)

    documents = []
    warnings = []
    for idx, path in enumerate(materials):
        ext = Path(path).suffix.lower()
        try:
            if ext == ".pdf":
                doc = pdf_document(path, idx, args.ocr, args.max_pages)
            elif ext == ".json":
                doc = json_document(path, idx)
            elif ext in (".csv", ".tsv"):
                doc = csv_document(path, idx)
            elif ext == ".docx":
                try:
                    doc = docx_document(path, idx)
                except Exception as e:
                    doc = text_document(path, idx)
                    doc["warnings"].append(f"docx parser failed ({type(e).__name__}: {e}); read as text")
            elif ext == ".xlsx":
                try:
                    doc = xlsx_document(path, idx)
                except Exception as e:
                    doc = text_document(path, idx)
                    doc["warnings"].append(f"xlsx parser failed ({type(e).__name__}: {e}); read as text")
            elif ext == ".pptx":
                try:
                    doc = pptx_document(path, idx)
                except Exception as e:
                    doc = text_document(path, idx)
                    doc["warnings"].append(f"pptx parser failed ({type(e).__name__}: {e}); read as text")
            elif ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"):
                doc = image_document(path, idx, args.ocr)
            elif ext in (".txt", ".md", ".tex", ".xml", ".svg"):
                doc = text_document(path, idx)
            else:
                doc = text_document(path, idx)
                doc["warnings"].append(f"unsupported extension {ext}; read as text")
            # namespace ids per document
            prefix = f"d{idx + 1}-"
            for coll in ("blocks", "furniture", "tables", "formulas", "captions"):
                for item in doc.get(coll, []):
                    item["id"] = prefix + item["id"]
            for s in doc.get("sections", []):
                s["start_block"] = prefix + s["start_block"]
                s["end_block"] = prefix + s["end_block"]
                s["block_ids"] = [prefix + x for x in s["block_ids"]]
            for table in doc.get("tables", []):
                if table.get("caption_id"):
                    table["caption_id"] = prefix + table["caption_id"]
                table["source_blocks"] = [prefix + x for x in table.get("source_blocks", [])]
            # Table provenance must resolve against the namespaced evidence index.
            doc["doc_index"] = idx + 1
            if args.crop_figures and ext == ".pdf":
                figdir = Path(args.figure_dir) if args.figure_dir else \
                    Path(args.out).parent / "figures"
                ensure_dir(figdir)
                crops = crop_figures(path, doc, figdir)
                doc["figure_crops"] = crops
                for c in crops:
                    if c.get("error"):
                        warnings.append(f"{os.path.basename(path)}: {c['error']}")
            documents.append(doc)
            warnings.extend(doc.get("warnings", []))
        except Exception as e:
            warnings.append(f"{path}: {type(e).__name__}: {e}")
            documents.append({"name": os.path.basename(path), "path": os.path.abspath(path),
                              "kind": "error", "error": f"{type(e).__name__}: {e}",
                              "blocks": [], "pages": [], "tables": [], "formulas": [],
                              "captions": [], "sections": [], "references": [],
                              "furniture": [], "warnings": []})

    evidence = {}
    doc_text = {}
    for d in documents:
        for b in d.get("blocks", []) + d.get("furniture", []):
            evidence[b["id"]] = {"doc": b["doc"], "page": b["page"],
                                 "bbox": b.get("bbox"), "text": b["text"],
                                 "type": b.get("type", "body")}
        for p in d.get("pages", []):
            key = f"{d['name']}:p{p['page']}"
            body = " ".join(b["text"] for b in d.get("blocks", [])
                            if b["page"] == p["page"])
            doc_text[key] = norm_text(body)

    out = {
        "created_at": now_utc_iso(),
        "documents": documents,
        "evidence_index": evidence,
        "normalized_text_by_page": doc_text,
        "materials": materials,
        "warnings": warnings,
    }
    ensure_dir(Path(args.out).parent)
    write_json(args.out, out)
    summary = {
        "documents": len(documents),
        "blocks": sum(len(d.get("blocks", [])) for d in documents),
        "tables": sum(len(d.get("tables", [])) for d in documents),
        "captions": sum(len(d.get("captions", [])) for d in documents),
        "formulas": sum(len(d.get("formulas", [])) for d in documents),
        "sections": sum(len(d.get("sections", [])) for d in documents),
        "warnings": warnings[:20],
        "out": args.out,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
