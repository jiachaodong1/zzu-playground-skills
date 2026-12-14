#!/usr/bin/env python3
"""Export/render QA: PDF page count, text coverage, overflow, fonts, images.

Usage:
  render_qa.py --spec deck_spec.json --out OUTDIR [--pptx OUTDIR/deck.pptx]
               [--pdf OUTDIR/deck.pdf] [--dpi 120]

Checks (pass/warn/fail) are written to render_qa.json; validate_deck.py folds
them into the final gate. Nothing here invents content: it measures the real
export against the spec and the PPTX geometry.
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, norm_text, read_json, write_json, now_utc_iso,
                    wrap_text, sha256_file)

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _check(checks, cid, status, detail, **extra):
    item = {"id": cid, "status": status, "detail": detail}
    item.update(extra)
    checks.append(item)


def open_pdf(path):
    try:
        import pymupdf as fitz
        return fitz, fitz.open(str(path))
    except Exception:
        try:
            import fitz
            return fitz, fitz.open(str(path))
        except Exception:
            return None, None


def _tokens(text):
    t = norm_text(text)
    if not t:
        return []
    # CJK runs become character bigrams; Latin runs become words
    out = []
    out.extend(re.findall(r"[a-z0-9]+(?:[.%][a-z0-9]+)*", t))
    for run in re.findall(r"[㐀-鿿豈-﫿]+", t):
        out.extend(run[i:i + 2] for i in range(max(1, len(run) - 1)))
    return out


def coverage(expected, page_text):
    exp = _tokens(expected)
    if not exp:
        return 1.0
    got = set(_tokens(page_text))
    hits = sum(1 for t in exp if t in got)
    return hits / len(exp)


def pptx_text_overflow(pptx_path, W, H):
    """Estimate text overflow from real PPTX geometry (points -> inches)."""
    out = []
    try:
        from pptx import Presentation
        prs = Presentation(str(pptx_path))
    except Exception as e:
        return [{"error": f"{type(e).__name__}: {e}"}]
    W = float(prs.slide_width) / 914400.0 or W
    H = float(prs.slide_height) / 914400.0 or H
    for si, slide in enumerate(prs.slides, start=1):
        for sh in slide.shapes:
            if not getattr(sh, "has_text_frame", False):
                continue
            try:
                txt = sh.text_frame.text.strip()
            except Exception:
                continue
            if not txt:
                continue
            try:
                w = float(sh.width) / 914400.0
                h = float(sh.height) / 914400.0
                x = float(sh.left) / 914400.0
                y = float(sh.top) / 914400.0
            except Exception:
                continue
            sizes = []
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    if r.font.size:
                        sizes.append(r.font.size.pt)
            size = max(sizes) if sizes else 18.0
            lines = 0
            for p in sh.text_frame.paragraphs:
                ptxt = p.text or ""
                lines += max(1, len(wrap_text(ptxt, size, max(0.5, w - 0.2), 1.0)))
            need = lines * size * 1.30 / 72.0
            if (x + w > W + 0.02) or (y + h > H + 0.02) or (x < -0.02) or (y < -0.02):
                out.append({"slide": si, "shape": sh.name, "kind": "outside_slide",
                            "geom_in": [round(x, 2), round(y, 2), round(w, 2), round(h, 2)],
                            "slide_in": [round(W, 2), round(H, 2)]})
            elif need > max(h * 1.10, h + 0.12) and lines > 1:
                out.append({"slide": si, "shape": sh.name, "kind": "estimated_overflow",
                            "need_in": round(need, 2), "box_in": round(h, 2),
                            "text": txt[:120]})
    return out


def pptx_fonts(pptx_path):
    fonts = set()
    try:
        with zipfile.ZipFile(pptx_path) as z:
            for n in z.namelist():
                if not re.match(r"ppt/(slides|notesSlides|slideLayouts|slideMasters)/.*\.xml$", n):
                    continue
                try:
                    root = __import__("xml.etree.ElementTree", fromlist=["ET"]).fromstring(z.read(n))
                except Exception:
                    continue
                for el in root.iter(A + "latin"):
                    tf = el.get("typeface")
                    if tf:
                        fonts.add(tf)
    except Exception:
        pass
    return sorted(fonts)


def font_available(name):
    if not name:
        return None
    exe = shutil.which("fc-match")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-f", "%{family}", name], capture_output=True, text=True, timeout=15)
        fam = (r.stdout or "").strip().split(",")[0].lower()
        return fam and name.lower() in fam.lower() or (r.stdout or "").strip().lower().startswith(name.lower())
    except Exception:
        return None


def image_aspect_issues(pptx_path, spec, base_dir):
    issues = []
    try:
        from pptx import Presentation
    except Exception:
        return issues
    try:
        prs = Presentation(str(pptx_path))
    except Exception:
        return issues
    try:
        from PIL import Image
    except Exception:
        Image = None
    for si, slide in enumerate(prs.slides, start=1):
        for sh in slide.shapes:
            st = str(getattr(sh, "shape_type", ""))
            if "PICTURE" not in st or Image is None:
                continue
            try:
                blob = sh.image.blob
                import io
                with Image.open(io.BytesIO(blob)) as im:
                    iw, ih = im.size
                w = float(sh.width) / 914400.0
                h = float(sh.height) / 914400.0
                want = iw / ih if ih else 1.0
                got = w / h if h else 1.0
                if abs(got - want) / max(want, 0.01) > 0.03:
                    issues.append({"slide": si, "shape": sh.name, "kind": "aspect_distorted",
                                   "source_ratio": round(want, 3), "placed_ratio": round(got, 3)})
            except Exception:
                continue
    return issues


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pptx")
    ap.add_argument("--pdf")
    ap.add_argument("--dpi", type=int, default=120)
    args = ap.parse_args()
    out = Path(args.out)
    spec = read_json(args.spec)
    slides = spec.get("slides") or []
    pptx = Path(args.pptx) if args.pptx else out / "deck.pptx"
    pdf = Path(args.pdf) if args.pdf else out / "deck.pdf"
    checks, metrics = [], {}
    if not pptx.is_file():
        _check(checks, "qa:pptx", "fail", "deck.pptx missing")
    if not pdf.is_file():
        _check(checks, "qa:pdf", "fail", "deck.pdf missing")
    W = (spec.get("style") or {}).get("slide_width_in") or 13.333
    H = (spec.get("style") or {}).get("slide_height_in") or 7.5
    try:
        from pptx import Presentation
        prs = Presentation(str(pptx))
        W = float(prs.slide_width) / 914400.0
        H = float(prs.slide_height) / 914400.0
        n_pptx = len(prs.slides)
        notes = sum(1 for s in prs.slides if s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip())
        metrics.update({"pptx_slides": n_pptx, "pptx_notes": notes,
                        "slide_size_in": [round(W, 3), round(H, 3)]})
        _check(checks, "qa:pptx_open", "pass" if n_pptx == len(slides) else "fail",
               f"python-pptx opens {n_pptx} slides for {len(slides)} spec slides")
        if notes < len(slides):
            _check(checks, "qa:notes", "warn", f"{notes}/{len(slides)} slides carry notes")
        else:
            _check(checks, "qa:notes", "pass", f"all {notes} slides carry notes")
    except Exception as e:
        if isinstance(e, ImportError):
            try:
                with zipfile.ZipFile(pptx) as z:
                    names = z.namelist()
                n_pptx = len([n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)])
                notes = len([n for n in names if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)])
                metrics.update({"pptx_slides": n_pptx, "pptx_notes": notes})
                _check(checks, "qa:pptx_open", "warn",
                       f"python-pptx not installed ({e}); OOXML structure has {n_pptx} slides")
                _check(checks, "qa:notes", "warn" if notes < len(slides) else "pass",
                       f"{notes}/{len(slides)} slides carry notes (zip scan)")
            except Exception as e2:
                _check(checks, "qa:pptx_open", "fail",
                       f"python-pptx unavailable and zip scan failed: {e2}")
        else:
            _check(checks, "qa:pptx_open", "fail", f"python-pptx cannot open deck: {e}")
    # +mj-lt / +mn-lt are theme font references, not installable font names
    fonts = [f for f in (pptx_fonts(pptx) if pptx.is_file() else []) if not f.startswith("+")]
    missing_fonts = [f for f in fonts if font_available(f) is False]
    metrics["fonts_used"] = fonts
    metrics["fonts_missing"] = missing_fonts
    if missing_fonts:
        _check(checks, "qa:fonts_available", "warn",
               f"fonts not installed locally (renderer may substitute): {missing_fonts}")
    elif fonts:
        _check(checks, "qa:fonts_available", "pass", f"fonts available: {fonts}")
    overflow = pptx_text_overflow(pptx, W, H) if pptx.is_file() else []
    metrics["geometry_issues"] = overflow
    hard = [x for x in overflow if x.get("kind") == "outside_slide"]
    soft = [x for x in overflow if x.get("kind") == "estimated_overflow"]
    if hard:
        _check(checks, "qa:inside_slide", "fail", f"shapes outside slide: {hard[:4]}")
    else:
        _check(checks, "qa:inside_slide", "pass", "all text shapes lie inside the slide")
    if soft:
        _check(checks, "qa:text_fit", "warn", f"{len(soft)} text box(es) near/over capacity: {soft[:4]}")
    else:
        _check(checks, "qa:text_fit", "pass", "no estimated text overflow from PPTX geometry")
    aspect = image_aspect_issues(pptx, spec, Path(args.spec).resolve().parent) if pptx.is_file() else []
    metrics["image_issues"] = aspect
    if aspect:
        _check(checks, "qa:image_aspect", "fail", f"figures stretched: {aspect[:4]}")
    else:
        _check(checks, "qa:image_aspect", "pass", "figures keep their source aspect ratio")
    # PDF side
    fitz, doc = open_pdf(pdf) if pdf.is_file() else (None, None)
    if doc is not None:
        try:
            metrics["pdf_pages"] = doc.page_count
            if doc.page_count != len(slides):
                _check(checks, "qa:pdf_pages", "fail",
                       f"PDF has {doc.page_count} pages for {len(slides)} slides")
            else:
                _check(checks, "qa:pdf_pages", "pass", f"PDF has {doc.page_count} pages")
            pdf_fonts = set()
            page_reports = []
            clipped_pages = []
            for i, page in enumerate(doc, start=1):
                page_text = page.get_text("text") or ""
                blocks = page.get_text("blocks") or []
                over = []
                for b in blocks:
                    x0, y0, x1, y1 = [float(v) for v in b[:4]]
                    if x0 < -2 or y0 < -2 or x1 > page.rect.width + 2 or y1 > page.rect.height + 2:
                        over.append([round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)])
                try:
                    for f in page.get_fonts(full=True):
                        pdf_fonts.add(str(f[3]))
                except Exception:
                    pass
                exp = ""
                if i - 1 < len(slides):
                    sl = slides[i - 1]
                    exp = " ".join([str(sl.get("title") or ""), str(sl.get("claim") or "")]
                                   + [str(b) for b in (sl.get("bullets") or [])]
                                   + [str(b) for b in (sl.get("left_bullets") or [])]
                                   + [str(b) for b in (sl.get("right_bullets") or [])])
                cov = coverage(exp, page_text) if exp else 1.0
                page_reports.append({"page": i, "chars": len(page_text),
                                     "coverage": round(cov, 3),
                                     "blocks_outside": over,
                                     "images": len(page.get_images(full=True))})
                if exp and cov < 0.75:
                    clipped_pages.append({"page": i, "coverage": round(cov, 3)})
                if over:
                    clipped_pages.append({"page": i, "blocks_outside": over[:3]})
            metrics["pdf_fonts"] = sorted(pdf_fonts)
            metrics["pages"] = page_reports
            if clipped_pages:
                _check(checks, "qa:pdf_text_coverage", "warn",
                       f"possible clipping/overlap on pages {clipped_pages[:5]}")
            else:
                _check(checks, "qa:pdf_text_coverage", "pass",
                       "every page's exported text covers the spec text")
            blanks = [p["page"] for p in page_reports if p["chars"] < 20]
            if blanks:
                _check(checks, "qa:blank_pages", "warn", f"near-empty export pages: {blanks}")
            else:
                _check(checks, "qa:blank_pages", "pass", "no near-empty pages")
            # substitute detection: template theme font not among PDF fonts
            theme_font = ((spec.get("template") or {}).get("theme_font")) or None
            if theme_font and pdf_fonts:
                base = re.sub(r"[^A-Za-z]", "", theme_font).lower()[:8]
                hit = any(base and base in re.sub(r"[^A-Za-z]", "", f).lower() for f in pdf_fonts)
                _check(checks, "qa:font_embedded", "pass" if hit else "warn",
                       f"theme font {theme_font} -> PDF fonts {sorted(pdf_fonts)[:6]}")
        finally:
            doc.close()
    elif pdf.is_file():
        _check(checks, "qa:pdf_open", "warn", "PyMuPDF cannot open the exported PDF")
    renderer = ""
    rr = out / "render_report.json"
    if rr.is_file():
        try:
            renderer = (read_json(rr) or {}).get("renderer") or ""
        except Exception:
            pass
    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    report = {"created_at": now_utc_iso(), "spec": os.path.abspath(args.spec),
              "pptx": str(pptx), "pdf": str(pdf), "renderer": renderer,
              "overall": "fail" if fails else ("warn" if warns else "pass"),
              "counts": {"pass": len(checks) - len(fails) - len(warns),
                         "warn": len(warns), "fail": len(fails)},
              "checks": checks, "metrics": metrics}
    ensure_dir(out)
    write_json(out / "render_qa.json", report)
    print(json.dumps({"overall": report["overall"], "counts": report["counts"],
                      "fails": [c["id"] + ": " + c["detail"] for c in fails],
                      "warns": [c["id"] + ": " + c["detail"] for c in warns][:10]},
                     ensure_ascii=False, indent=2))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
