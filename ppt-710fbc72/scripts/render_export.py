#!/usr/bin/env python3
"""Export the deck to PDF with LibreOffice and verify the rendering.

Verification is independent of the builder: page count, page geometry, fonts used,
text presence per slide, picture presence, text inside the page, and effective
figure resolution. PNG previews are written for human inspection. If LibreOffice
is unavailable, the failure is recorded honestly; the PPTX is never silently
declared rendered.

Usage:
  python3 render_export.py --pptx out.pptx --outdir out --work work \
      --plan plan.json --manifest work/slide_manifest.json --out work/render_report.json
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deckkit as dk

SUBSET_RE = re.compile(r"^[A-Z]{6}\+")


def norm_text(s):
    s = str(s or "")
    s = s.replace("–", "-").replace("—", "-").replace("−", "-")
    s = s.replace("ﬁ", "fi").replace("ﬂ", "fl").replace(" ", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def strip_subset(name):
    return SUBSET_RE.sub("", name or "")


def fam_key(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def resolve_soffice(explicit=None):
    if explicit:
        return shlex.split(explicit), "explicit"
    env = os.environ.get("PPTX_SOFFICE")
    if env:
        return shlex.split(env), "env:PPTX_SOFFICE"
    for name in ("soffice", "libreoffice", "loimpress"):
        path = shutil.which(name)
        if path:
            return [path], "PATH:" + name
    return None, "not_found"


def convert(pptx, outdir, work, explicit=None):
    cmd, source = resolve_soffice(explicit)
    if cmd is None:
        return {"ok": False, "reason": "LibreOffice/soffice not found",
                "source": source, "logs": []}
    profile = Path(work).resolve() / "lo_profile_render"
    profile.mkdir(parents=True, exist_ok=True)
    logs = []
    candidates = [cmd]
    if source != "explicit" and cmd[0] != "/usr/bin/libreoffice":
        lo = shutil.which("libreoffice")
        if lo:
            candidates.append([lo])
    for candidate in candidates:
        full = list(candidate) + [
            f"-env:UserInstallation=file://{profile}",
            "--headless", "--norestore",
            "--convert-to", "pdf",
            "--outdir", str(outdir), str(pptx)]
        rec = dk.run(full, timeout=300,
                     env={**os.environ, "HOME": str(Path(work).resolve())})
        rec["resolved_command"] = candidate
        logs.append(rec)
        pdf = Path(outdir) / (Path(pptx).stem + ".pdf")
        if rec["returncode"] == 0 and pdf.exists() and pdf.stat().st_size > 1000:
            return {"ok": True, "pdf": str(pdf), "command": full, "source": source,
                    "logs": logs}
    return {"ok": False, "reason": "conversion failed", "source": source, "logs": logs}


def pptx_expectations(pptx_path):
    """Text chunks and picture counts per slide, read from the actual PPTX."""
    prs = dk.Presentation(pptx_path)
    slides = []
    for idx, slide in enumerate(prs.slides, start=1):
        texts, pics, text_boxes = [], [], []
        for shape in slide.shapes:
            if shape.is_placeholder:
                try:
                    if shape.placeholder_format.idx in (10, 11, 12) or \
                            dk.ph_type_name(shape) in ("DATE", "FOOTER", "SLIDE_NUMBER", "HEADER"):
                        continue
                except Exception:
                    pass
            if shape.has_text_frame and shape.text_frame.text.strip():
                for p in shape.text_frame.paragraphs:
                    if p.text.strip():
                        texts.append(p.text.strip())
                try:
                    rect_in = [round((shape.left or 0) / dk.EMU_IN, 4),
                               round((shape.top or 0) / dk.EMU_IN, 4),
                               round((shape.width or 0) / dk.EMU_IN, 4),
                               round((shape.height or 0) / dk.EMU_IN, 4)]
                    if rect_in[2] > 0.05 and rect_in[3] > 0.05:
                        text_boxes.append({"name": shape.name,
                                           "text": shape.text_frame.text.strip(),
                                           "rect_in": rect_in})
                except Exception:
                    pass
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    for cell in row.cells:
                        if cell.text.strip():
                            texts.append(cell.text.strip())
            try:
                if hasattr(shape, "image"):
                    rect_in = [round((shape.left or 0) / dk.EMU_IN, 4),
                               round((shape.top or 0) / dk.EMU_IN, 4),
                               round((shape.width or 0) / dk.EMU_IN, 4),
                               round((shape.height or 0) / dk.EMU_IN, 4)]
                    pics.append({"name": shape.name, "px": list(shape.image.size),
                                 "rect_in": rect_in,
                                 "aspect": (round(shape.width / shape.height, 4)
                                            if shape.height else None)})
            except Exception:
                pass
        slides.append({"slide": idx, "texts": texts, "pictures": pics,
                       "text_boxes": text_boxes,
                       "notes": slide.notes_slide.notes_text_frame.text
                       if slide.has_notes_slide else ""})
    return slides


def page_text_norm(page):
    return norm_text(page.get_text("text"))


def find_bbox(page, text):
    probe = text if len(text) <= 80 else text[:60]
    try:
        rects = page.search_for(probe)
        if not rects and len(text) > 30:
            rects = page.search_for(text[:30])
        return rects[0] if rects else None
    except Exception:
        return None


def page_char_map(page):
    """Per-character (text, bbox) map of the rendered page (reading order)."""
    chars, boxes = [], []
    try:
        data = page.get_text("rawdict")
    except Exception:
        return chars, boxes
    for block in data.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    c = ch.get("c") or ""
                    bb = ch.get("bbox")
                    if c and bb is not None:
                        chars.append(c)
                        boxes.append(bb)
    return chars, boxes


def norm_char_map(chars, boxes):
    out, mb = [], []
    for c, b in zip(chars, boxes):
        if c.isspace():
            continue
        out.append(c.lower())
        mb.append(b)
    return "".join(out), mb


def _bbox_of(norm_text, mb, i, n):
    bs = mb[i:i + n]
    return (min(b[0] for b in bs), min(b[1] for b in bs),
            max(b[2] for b in bs), max(b[3] for b in bs))


def substring_bbox(norm_text, mb, sub, target=None):
    """Bbox of the occurrence of *sub* nearest to *target* (title text often
    repeats the body sentence, so the first hit is not necessarily the shape)."""
    hits, start = [], 0
    while len(hits) < 64:
        i = norm_text.find(sub, start)
        if i < 0:
            break
        hits.append(i)
        start = i + 1
    if not hits:
        return None
    if target is None:
        return _bbox_of(norm_text, mb, hits[0], len(sub))

    def dist(i):
        bb = _bbox_of(norm_text, mb, i, len(sub))
        dx = max(target[0] - bb[0], bb[2] - target[2], 0.0)
        dy = max(target[1] - bb[1], bb[3] - target[3], 0.0)
        return dx * dx + dy * dy

    i = min(hits, key=dist)
    return _bbox_of(norm_text, mb, i, len(sub))


def _fc_match(family):
    import shutil as _sh
    fc = _sh.which("fc-match")
    if not fc or not family:
        return {"requested": family, "fc_match": False}
    r = dk.run([fc, "-f", "%{family}|%{file}", family], timeout=20)
    fam, _, path = (r.get("stdout") or "").partition("|")
    return {"requested": family, "matched": fam.strip(), "path": path.strip(),
            "exact": family.strip().lower() in (fam or "").strip().lower(),
            "fc_match": True}


def pptx_font_inventory(prs):
    """Every font family the saved PPTX asks for: theme roles + explicit runs."""
    out = {}
    theme = dk.theme_info(prs, 0)
    for key in ("major", "minor"):
        f = (theme.get("fonts", {}) or {}).get(key, {}) or {}
        for tag in ("latin", "ea", "cs"):
            fam = f.get(tag)
            if fam and not str(fam).startswith("+"):
                out.setdefault(fam, set()).add(f"theme_{key}_{tag}")
    def scan(shapes):
        for sh in shapes:
            if getattr(sh, "has_text_frame", False):
                for p in sh.text_frame.paragraphs:
                    for run in p.runs:
                        if run.font.name and not str(run.font.name).startswith("+"):
                            out.setdefault(run.font.name, set()).add("explicit_run")
            if getattr(sh, "has_table", False):
                for row in sh.table.rows:
                    for cell in row.cells:
                        for p in cell.text_frame.paragraphs:
                            for run in p.runs:
                                if run.font.name and not str(run.font.name).startswith("+"):
                                    out.setdefault(run.font.name, set()).add("explicit_table")
    for slide in prs.slides:
        scan(slide.shapes)
    for master in prs.slide_masters:
        scan(getattr(master, "shapes", []) or [])
        for layout in master.slide_layouts:
            scan(getattr(layout, "shapes", []) or [])
    return {fam: sorted(roles) for fam, roles in out.items()}


def verify(pptx_path, pdf_path, plan, manifest, outdir, dpi):
    import pymupdf as fitz
    prs = dk.Presentation(pptx_path)
    doc = fitz.open(pdf_path)
    expected_pages = len(prs.slides)
    issues = []
    per_slide = []
    info = {"pdf": pdf_path, "page_count": len(doc), "expected_pages": expected_pages,
            "page_size_pt": [round(doc[0].rect.width, 2), round(doc[0].rect.height, 2)]
            if len(doc) else None,
            "slide_size_in": [round(prs.slide_width / dk.EMU_IN, 3),
                              round(prs.slide_height / dk.EMU_IN, 3)],
            "status": "ok", "issues": issues}
    if len(doc) != expected_pages:
        issues.append({"slide": None, "severity": "error",
                       "message": f"PDF has {len(doc)} pages, deck has {expected_pages} slides"})
        info["status"] = "failed"
    if len(doc):
        ratio_pdf = doc[0].rect.width / doc[0].rect.height
        ratio_ppt = prs.slide_width / prs.slide_height
        if abs(ratio_pdf - ratio_ppt) / ratio_ppt > 0.01:
            issues.append({"slide": None, "severity": "error",
                           "message": f"PDF aspect {ratio_pdf:.4f} differs from slide aspect "
                                      f"{ratio_ppt:.4f}"})
            info["status"] = "failed"
    exp = pptx_expectations(pptx_path)
    has_cjk = any(ord(c) > 0x2E80 for s in exp for t in s["texts"] for c in t)
    preview_dir = Path(outdir) / "previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    all_fonts = set()
    substitutions = []
    for pno in range(len(doc)):
        page = doc[pno]
        ptext = page_text_norm(page)
        ptext_flat = re.sub(r"\s+", "", ptext)
        exp_slide = exp[pno] if pno < len(exp) else {"texts": [], "pictures": []}
        missing = []
        for chunk in exp_slide["texts"]:
            n = norm_text(chunk)
            if len(n) < 5:
                continue
            # CJK renders wrap between characters; compare with all whitespace removed
            if n not in ptext and re.sub(r"\s+", "", n) not in ptext_flat:
                # tolerate line-break/hyphenation extraction differences via token overlap
                toks = [t for t in re.findall(r"[a-z0-9%.+]+", n) if len(t) > 1]
                found = sum(1 for t in toks if t in ptext)
                overlap = found / len(toks) if toks else 0
                if overlap < 0.8:
                    missing.append({"text": chunk[:120], "token_overlap": round(overlap, 2)})
        if missing:
            issues.append({"slide": pno + 1, "severity": "error",
                           "message": f"{len(missing)} text chunk(s) missing from the PDF page",
                           "detail": missing[:6]})
            info["status"] = "failed"
        # bounds of found text
        out_of_bounds = []
        for chunk in exp_slide["texts"]:
            n = norm_text(chunk)
            if len(n) < 8:
                continue
            rect = find_bbox(page, chunk)
            if rect is None:
                continue
            if rect.x0 < 2 or rect.y0 < 2 or rect.x1 > page.rect.width - 2 \
                    or rect.y1 > page.rect.height - 2:
                out_of_bounds.append({"text": chunk[:80],
                                      "bbox": [round(v, 1) for v in rect]})
        if out_of_bounds:
            issues.append({"slide": pno + 1, "severity": "error",
                           "message": "text outside the page edge",
                           "detail": out_of_bounds[:5]})
            info["status"] = "failed"
        # per-shape overflow: the rendered text must stay inside its own box
        page_chars, page_char_boxes = page_char_map(page)
        page_norm, page_map = norm_char_map(page_chars, page_char_boxes)
        bbox_checks = []
        for tb in exp_slide.get("text_boxes", []):
            t = re.sub(r"\s+", "", norm_text(tb.get("text")))
            if len(t) < 8 or len(t) > 600:
                continue
            r = tb.get("rect_in")
            if not r:
                continue
            target_pt = (r[0] * 72.0, r[1] * 72.0,
                         (r[0] + r[2]) * 72.0, (r[1] + r[3]) * 72.0)
            bb = substring_bbox(page_norm, page_map, t, target_pt)
            if bb is None:
                # try the first line only (tables/notes may reorder text)
                first = re.sub(r"\s+", "",
                               norm_text((tb.get("text") or "").split("\n")[0]))
                if len(first) >= 12:
                    bb = substring_bbox(page_norm, page_map, first, target_pt)
            rec = {"name": tb.get("name"), "text": (tb.get("text") or "")[:90],
                   "target_pt": [round(v * 72.0, 1) for v in r]}
            if bb is None:
                rec["status"] = "not_located"
                bbox_checks.append(rec)
                continue
            target = (r[0] * 72.0, r[1] * 72.0, (r[0] + r[2]) * 72.0,
                      (r[1] + r[3]) * 72.0)
            over = {"left": round(target[0] - bb[0], 1),
                    "top": round(target[1] - bb[1], 1),
                    "right": round(bb[2] - target[2], 1),
                    "bottom": round(bb[3] - target[3], 1)}
            # glyph ascent/descent may legitimately paint a few points above or
            # left of the box; horizontal/vertical growth is what matters.
            weighted = {"left": max(0.0, over["left"] - 10.0),
                        "top": max(0.0, over["top"] - 12.0),
                        "right": max(0.0, over["right"] - 2.0),
                        "bottom": max(0.0, over["bottom"] - 2.0)}
            worst = max(weighted.values())
            rec.update({"bbox": [round(v, 1) for v in bb], "overflow_pt": over,
                        "status": ("error" if worst > 14 else
                                   "warn" if worst > 6 else "ok")})
            bbox_checks.append(rec)
            if worst > 6:
                issues.append({
                    "slide": pno + 1,
                    "severity": "error" if worst > 14 else "warn",
                    "message": f"text '{str(tb.get('text'))[:40]}' overflows its shape "
                               f"box by {worst:.1f} pt in the render",
                    "detail": rec})
                if worst > 14:
                    info["status"] = "failed"
        # pictures
        placed = []
        for im in page.get_image_info():
            x0, y0, x1, y1 = im["bbox"]
            w, h = x1 - x0, y1 - y0
            if w < 60 or h < 60 or (w * h) < 0.01 * page.rect.width * page.rect.height:
                continue
            dpi_eff = im["width"] / (w / 72.0) if w else None
            native_ar = (im["width"] / im["height"]) if im["height"] else None
            disp_ar = (w / h) if h else None
            ar_delta = (abs(native_ar - disp_ar) / native_ar
                        if native_ar and disp_ar else None)
            placed.append({"bbox": [round(v, 1) for v in im["bbox"]],
                           "px": [im["width"], im["height"]],
                           "aspect_native": round(native_ar, 4) if native_ar else None,
                           "aspect_rendered": round(disp_ar, 4) if disp_ar else None,
                           "aspect_delta": round(ar_delta, 4) if ar_delta is not None else None,
                           "effective_dpi": round(dpi_eff, 1) if dpi_eff else None})
            if ar_delta is not None and ar_delta > 0.02:
                issues.append({"slide": pno + 1, "severity": "error",
                               "message": f"rendered picture aspect differs from its pixels "
                                          f"({native_ar:.3f} vs {disp_ar:.3f}); figure is "
                                          "stretched", "detail": placed[-1]})
                info["status"] = "failed"
        expected_pics = len(exp_slide["pictures"])
        if expected_pics and len(placed) < expected_pics:
            issues.append({"slide": pno + 1, "severity": "error",
                           "message": f"expected {expected_pics} picture(s), PDF page has "
                                      f"{len(placed)}", "detail": placed[:4]})
            info["status"] = "failed"
        for p in placed:
            if p["effective_dpi"] and p["effective_dpi"] < 90:
                issues.append({"slide": pno + 1, "severity": "warn",
                               "message": f"rendered figure is {p['effective_dpi']:.0f} dpi"})
        # preview
        pix = page.get_pixmap(dpi=dpi)
        out_png = preview_dir / f"slide-{pno + 1:02d}.png"
        pix.save(str(out_png))
        fonts = []
        for f in page.get_fonts(full=True):
            name = strip_subset(f[3] if len(f) > 3 else "")
            fonts.append(name)
            all_fonts.add(name)
        unresolved = [s for s in set(re.findall(r"�", page.get_text()))]
        per_slide.append({"slide": pno + 1, "chars": len(page.get_text()),
                          "text_chunks_expected": len(exp_slide["texts"]),
                          "missing_text": len(missing), "pictures": placed,
                          "text_bbox_checks": bbox_checks,
                          "bbox_overflows": [b for b in bbox_checks
                                             if b.get("status") in ("warn", "error")],
                          "fonts": sorted(set(fonts)),
                          "preview": str(out_png),
                          "replacement_chars": len(unresolved)})
    # theme font presence
    theme = dk.theme_info(prs, 0)
    theme_fonts = []
    for key in ("major", "minor"):
        f = theme.get("fonts", {}).get(key, {})
        for tag in ("latin", "ea"):
            fam = f.get(tag) or ""
            if fam and (tag != "ea" or has_cjk):
                theme_fonts.append({"role": f"{key}_{tag}", "family": fam})
    pdf_fams = {fam_key(x): x for x in all_fonts}
    missing_fonts = []
    for tf in theme_fonts:
        if fam_key(tf["family"]) in pdf_fams:
            continue
        # a theme ea font only applies to CJK text; report as substitution anyway
        candidates = [x for x in all_fonts
                      if fam_key(x) not in {fam_key(t["family"]) for t in theme_fonts}]
        missing_fonts.append({"family": tf["family"], "role": tf["role"],
                              "pdf_fonts_present": sorted(set(candidates))[:8]})
    info["fonts"] = sorted(all_fonts)
    info["theme_fonts"] = theme_fonts
    inventory = pptx_font_inventory(prs)
    pdf_keys = {fam_key(x): x for x in all_fonts}
    font_items, used_substitutions = [], []
    for fam, roles in sorted(inventory.items()):
        item = {"family": fam, "roles": roles,
                "present_in_pdf": fam_key(fam) in pdf_keys,
                "pdf_family": pdf_keys.get(fam_key(fam))}
        item.update(_fc_match(fam))
        only_ea = roles and all(str(r).endswith(("_ea", "_cs")) for r in roles)
        if not item["present_in_pdf"] and not (only_ea and not has_cjk):
            used_substitutions.append({
                "family": fam, "roles": roles,
                "installed": item.get("exact"),
                "matched_for_export": item.get("matched"),
                "pdf_fonts_present": sorted(set(all_fonts))[:12],
                "reason": ("font not installed; the renderer substituted"
                           if item.get("exact") is False else
                           "font not used on rendered text or not embedded")})
            if item.get("exact") is False:
                issues.append({"slide": None, "severity": "warn",
                               "message": f"font {fam!r} is declared by the deck but not "
                                          f"installed; PDF uses {item.get('matched')!r}"})
        font_items.append(item)
    # keep the theme-font substitution view (used by the audit)
    if not missing_fonts:
        for sub in used_substitutions:
            if any(r.startswith("theme_") for r in sub["roles"]):
                missing_fonts.append({"family": sub["family"],
                                      "role": ",".join(sub["roles"]),
                                      "pdf_fonts_present": sub["pdf_fonts_present"]})
    info["font_inventory"] = font_items
    info["font_substitutions"] = used_substitutions
    info["substitutions"] = missing_fonts
    info["previews_dir"] = str(preview_dir)
    info["issue_count"] = len(issues)
    info["per_slide"] = per_slide
    doc.close()
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--work", default="work")
    ap.add_argument("--plan", default=None)
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--out", default="work/render_report.json")
    ap.add_argument("--soffice", default=None)
    ap.add_argument("--dpi", type=int, default=110)
    args = ap.parse_args()
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    Path(args.work).mkdir(parents=True, exist_ok=True)
    plan = dk.jload(args.plan, {}) or {}
    manifest = dk.jload(args.manifest, {}) or {}
    conv = convert(args.pptx, outdir, args.work, args.soffice)
    report = {"case_id": plan.get("case_id"), "generated_utc": dk.now_iso(),
              "pptx": str(args.pptx), "soffice_source": conv.get("source"),
              "conversion": {k: v for k, v in conv.items() if k != "logs"},
              "logs": conv.get("logs", [])}
    if not conv.get("ok"):
        # Honest fallback: draw the saved PPTX geometry into a PDF/PNG preview so
        # the page is still inspectable, but mark the result degraded -- never
        # pretend LibreOffice produced it.
        fb = None
        if not os.environ.get("PPTX_NO_FALLBACK"):
            try:
                import render_fallback
                pdf_fb = Path(outdir) / (Path(args.pptx).stem + ".pdf")
                fb = render_fallback.render(args.pptx, pdf_fb,
                                            Path(outdir) / "previews", dpi=args.dpi)
            except Exception as e:
                fb = {"renderer": "pymupdf-fallback", "error": str(e)}
        if fb and fb.get("page_count"):
            prs = dk.Presentation(args.pptx)
            per = [{"slide": p["slide"], "preview": p.get("preview"),
                    "missing_text": 0,
                    "fallback_overflow": p.get("fallback_overflow", [])}
                   for p in fb.get("per_slide", [])]
            issues = [{"slide": None, "severity": "warn",
                       "message": f"LibreOffice export unavailable ({conv.get('reason')}); "
                                  "used the pymupdf fallback renderer -- layout is "
                                  "approximate, re-export with office-renderer before delivery"}]
            if fb.get("fallback_overflow_count"):
                issues.append({"slide": None, "severity": "warn",
                               "message": f"{fb['fallback_overflow_count']} text box(es) "
                                          "overflow in the fallback render"})
            report.update({
                "status": "degraded", "renderer": "pymupdf-fallback",
                "pdf": fb.get("pdf"), "page_count": fb.get("page_count"),
                "expected_pages": len(prs.slides),
                "page_size_pt": fb.get("page_size_pt"),
                "previews_dir": fb.get("previews_dir"),
                "per_slide": per, "issues": issues,
                "issue_count": len(issues), "fonts": [], "substitutions": []})
            dk.jdump(args.out, report)
            print(f"render degraded: fallback {fb.get('page_count')} pages -> "
                  f"{fb.get('pdf')}", file=sys.stderr)
            return 0
        report.update({"status": "failed", "issues": [
            {"slide": None, "severity": "error",
             "message": conv.get("reason", "export failed")}],
            "issue_count": 1, "fallback": fb})
        dk.jdump(args.out, report)
        print(f"render failed: {conv.get('reason')} -> {args.out}", file=sys.stderr)
        sys.exit(1)
    try:
        info = verify(args.pptx, conv["pdf"], plan, manifest, outdir, args.dpi)
    except Exception as e:
        report.update({"status": "failed", "issues": [
            {"slide": None, "severity": "error", "message": f"PDF verification error: {e}"}],
            "issue_count": 1})
        dk.jdump(args.out, report)
        print(f"render verification failed: {e}", file=sys.stderr)
        sys.exit(1)
    report.update(info)
    dk.jdump(args.out, report)
    print(f"render {info['status']}: pages={info['page_count']}/{info['expected_pages']} "
          f"issues={info['issue_count']} -> {conv['pdf']}")
    if info["status"] != "ok":
        sys.exit(1)


if __name__ == "__main__":
    main()
