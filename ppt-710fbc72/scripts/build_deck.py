#!/usr/bin/env python3
"""Build an editable academic deck from a content plan and a PowerPoint template.

The template's own masters/layouts/placeholders are used for every slide, so
master/layout/theme inheritance is real (no lookalike rebuild). Text and images
are fitted with explicit, recorded decisions; unreadable shrink is refused in
favour of continuation slides.

Usage:
  python3 build_deck.py --template TEMPLATE.pptx --plan plan.json \
      --output out.pptx --work workdir [--manifest slide_manifest.json]
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deckkit as dk
import quality as ql

from pptx.util import Inches, Pt
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.dml.color import MSO_THEME_COLOR, RGBColor
from pptx.oxml.ns import qn


def _notes_text(s, index):
    parts = []
    takeaway = s.get("takeaway") or ""
    if takeaway:
        parts.append(f"[Takeaway] {takeaway}")
    if s.get("notes"):
        parts.append(f"[Speaker notes] {s['notes']}")
    refs = []
    for ev in s.get("evidence") or []:
        if isinstance(ev, dict):
            ref = ev.get("ref") or ev.get("source") or ""
            quote = ev.get("quote") or ""
            refs.append(f"{ref}" + (f" | \"{quote}\"" if quote else ""))
        else:
            refs.append(str(ev))
    if s.get("figure"):
        f = s["figure"]
        loc = f.get("ref") or f.get("source") or ""
        refs.append(f"{f.get('number','Figure')} | {loc}")
    if refs:
        parts.append("[Evidence] " + " ; ".join(refs))
    parts.append(f"[Slide] plan index {index}")
    return "\n".join(parts)


def _numbered_caption(number, caption):
    """Prefix a figure number once, including captions copied with their label."""
    caption = str(caption or "").strip()
    if re.match(r"^(?:figure|fig\.?|table|图|表)\s*\d+", caption, re.I):
        return caption
    return f"{number}. {caption}".strip()


class DeckBuilder:
    def __init__(self, template_path, plan, workdir, output_path,
                 manifest_path=None, log_path=None, starter_path=None):
        self.template_path = str(template_path)
        self.starter_path = str(starter_path) if starter_path else None
        self.starter = bool(starter_path)
        self.plan = plan
        self.workdir = Path(workdir)
        self.output_path = str(output_path)
        self.manifest_path = manifest_path
        self.log_path = log_path
        self.prs = dk.Presentation(self.starter_path if self.starter else self.template_path)
        self.slide_w = self.prs.slide_width / dk.EMU_IN
        self.slide_h = self.prs.slide_height / dk.EMU_IN
        self.starter_slides = list(self.prs.slides) if self.starter else []
        self.used_starter_slides = set()
        self.slide_objects = []
        self.meas = dk.Measurer(self.workdir)
        self.log = {
            "tool": "academic-deck-claimtrace/build_deck.py",
            "created_utc": dk.now_iso(),
            "template": {"path": self.template_path,
                         "sha256": dk.sha256_file(self.template_path),
                         "starter_path": self.starter_path,
                         "starter_mode": self.starter,
                         "slide_size_in": [round(self.slide_w, 3), round(self.slide_h, 3)],
                         "masters": len(self.prs.slide_masters),
                         "layouts": len([l for m in self.prs.slide_masters for l in m.slide_layouts])},
            "plan": {"path": getattr(plan, "_path", None),
                     "sha256": self.plan.get("_sha256")},
            "theme_before": dk.all_theme_hashes(self.prs),
            "slides": [],
            "warnings": [],
            "errors": [],
            "decisions": [],
        }
        self.manifest = {"slides": [], "slides_meta": []}
        self.continuation_total = 0
        self._page_number = 0

    # -------------------------------------------------------------- helpers
    def warn(self, msg, slide=None):
        self.log["warnings"].append({"slide": slide, "message": msg})
        print(f"[warn] slide {slide}: {msg}", file=sys.stderr)

    def error(self, msg, slide=None):
        self.log["errors"].append({"slide": slide, "message": msg})
        print(f"[error] slide {slide}: {msg}", file=sys.stderr)

    def theme_fonts(self):
        info = dk.theme_info(self.prs, 0)
        return (info.get("fonts", {}).get("major", {}).get("latin") or "DejaVu Sans",
                info.get("fonts", {}).get("minor", {}).get("latin") or "DejaVu Sans")

    def font_availability(self):
        import shutil
        fc = shutil.which("fc-match")
        major, minor = self.theme_fonts()
        out = {}
        if not fc:
            return {"fc_match": False, "fonts": {}}
        for label, fam in (("major_latin", major), ("minor_latin", minor)):
            r = dk.run([fc, "-f", "%{family}|%{file}", fam], timeout=20)
            fam_out, _, path = (r.get("stdout") or "").partition("|")
            exact = fam.strip().lower() in (fam_out or "").strip().lower()
            out[label] = {"requested": fam, "matched_family": fam_out.strip(),
                          "path": path.strip(), "exact_available": exact}
        return {"fc_match": True, "fonts": out}

    def content_rect(self, layout, slide=None):
        """Content area in inches, from the layout's content placeholders."""
        info = dk.layout_info(layout)
        rects = [r for r in info["content_rects"] if r[2] > 0.4 and r[3] > 0.3]
        if rects:
            left = min(r[0] for r in rects)
            top = min(r[1] for r in rects)
            right = max(r[0] + r[2] for r in rects)
            bottom = max(r[1] + r[3] for r in rects)
            return [left, top, right - left, bottom - top]
        if info["title_rect"]:
            t = info["title_rect"]
            top = t[1] + t[3] + 0.15
        else:
            top = 1.35
        return [0.6, top, self.slide_w - 1.2, self.slide_h - top - 0.7]

    @staticmethod
    def _overlap_area(a, b):
        if not a or not b:
            return 0.0
        dx = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
        dy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
        return dx * dy

    def _title_rect_in(self, layout, slide=None):
        if slide is not None:
            ph = dk.title_placeholder(slide)
            if ph is not None and ph.left is not None:
                return dk.rect_to_in(ph.left, ph.top, ph.width, ph.height)
        return dk.layout_info(layout).get("title_rect")

    def figure_region(self, layout, slide=None):
        """Largest usable figure rectangle that does not sit under the title.

        A real content/picture placeholder is preferred over the generic safe
        area; any candidate that overlaps the title band or the footer band is
        penalised, so a picture can never be plated on top of the title.
        """
        info = dk.layout_info(layout)
        title = self._title_rect_in(layout, slide)
        meta_bottom = 0.0
        for t in ("FOOTER", "SLIDE_NUMBER", "DATE"):
            r = info.get("meta_rects", {}).get(t)
            if r:
                meta_bottom = max(meta_bottom, r[1])
        cands = []
        for ph in info["placeholders"]:
            if ph["is_title"] or ph["is_meta"]:
                continue
            r = ph["rect_in"]
            if r[2] < 1.4 or r[3] < 1.0:
                continue
            cands.append({"rect": r, "kind": ph["type"], "bonus": 15.0})
        safe = [0.5, 0.35, self.slide_w - 1.0, self.slide_h - 0.35 - 0.75]
        if title:
            safe_top = title[1] + title[3] + 0.12
            safe = [0.5, safe_top, self.slide_w - 1.0,
                    max(1.0, self.slide_h - safe_top - 0.85)]
        if meta_bottom:
            safe[3] = max(1.0, min(safe[3], meta_bottom - safe[1] - 0.05))
        cands.append({"rect": safe, "kind": "SAFE", "bonus": 0.0})

        def score(c):
            r = c["rect"]
            area = r[2] * r[3]
            penalty = 0.0
            if title:
                ov = self._overlap_area(r, title)
                penalty += 12.0 * (ov / max(0.01, min(area, title[2] * title[3]))) * area
            if meta_bottom:
                over = max(0.0, (r[1] + r[3]) - (meta_bottom - 0.02))
                penalty += 6.0 * over * r[2]
            return area + c["bonus"] - penalty

        cands.sort(key=score, reverse=True)
        best = cands[0]["rect"]
        return [round(v, 4) for v in best]

    def _free_vertical_band(self, rect, obstacles):
        """Best sub-rect (same left/width) that avoids all obstacle rects."""
        tops = {round(rect[1], 3)}
        bottoms = {round(rect[1] + rect[3], 3)}
        for o in obstacles:
            tops.add(round(o[1], 3))
            bottoms.add(round(o[1] + o[3], 3))
        best = None
        for top in sorted(tops):
            for bot in sorted(bottoms):
                if bot - top < 0.7:
                    continue
                cand = [rect[0], top, rect[2], bot - top]
                if cand[1] < rect[1] - 1e-6 or cand[1] + cand[3] > rect[1] + rect[3] + 1e-6:
                    continue
                if any(self._overlap_area(cand, o) > 0.0005 for o in obstacles):
                    continue
                if best is None or cand[2] * cand[3] > best[2] * best[3]:
                    best = cand
        return best

    def fix_picture_collisions(self, slide, record, slide_index, role=""):
        """Post-pass: never leave a picture under text. Shrink the picture to the
        largest free vertical band of its current rectangle (aspect preserved)
        and record every adjustment in the build log."""
        title = dk.title_placeholder(slide)
        obstacles = []
        for sh in slide.shapes:
            if not sh.has_text_frame or sh is title:
                continue
            if not sh.text_frame.text.strip():
                continue
            try:
                if sh.is_placeholder and dk.ph_type_name(sh) in (
                        "DATE", "FOOTER", "SLIDE_NUMBER", "HEADER"):
                    continue
            except Exception:
                pass
            obstacles.append(dk.rect_to_in(sh.left, sh.top, sh.width, sh.height))
        if title is not None and title.text_frame.text.strip():
            obstacles.append(dk.rect_to_in(title.left, title.top, title.width, title.height))
        for sh in list(slide.shapes):
            try:
                if not hasattr(sh, "image"):
                    continue
            except Exception:
                continue
            rect = dk.rect_to_in(sh.left, sh.top, sh.width, sh.height)
            hits = [o for o in obstacles
                    if self._overlap_area(rect, o) > 0.01 * max(0.01, rect[2] * rect[3])]
            if not hits:
                continue
            band = self._free_vertical_band(rect, obstacles)
            if band is None or band[3] < 0.7:
                # as a last resort move below the title band
                title_rect = self._title_rect_in(slide.slide_layout, slide)
                top = (title_rect[1] + title_rect[3] + 0.1) if title_rect else rect[1]
                band = [rect[0], top, rect[2], max(0.7, self.slide_h - 0.55 - top)]
            try:
                px = list(sh.image.size)
            except Exception:
                px = None
            if px:
                left, top, w, h, _ = dk.contain_rect(px[0], px[1], *band)
            else:
                left, top, w, h = band
            old = [round(v, 3) for v in rect]
            sh.left, sh.top = Inches(left), Inches(top)
            sh.width, sh.height = Inches(w), Inches(h)
            self.log["decisions"].append({
                "slide": slide_index, "decision": "picture_shrunk_to_free_band",
                "from_in": old, "to_in": [round(left, 3), round(top, 3),
                                          round(w, 3), round(h, 3)],
                "reason": "picture overlapped text (title/caption/bottom-line)"})
            for fig in record.get("figures") or []:
                d = fig.get("display_in") or []
                if len(d) == 4 and all(abs(d[i] - old[i]) < 0.05 for i in range(4)):
                    fig["display_in"] = [round(left, 3), round(top, 3),
                                         round(w, 3), round(h, 3)]
                    fig["effective_dpi"] = round(px[0] / w, 1) if (px and w) else None

    def title_fits(self, layout_info, text):
        tr = layout_info.get("title_rect")
        if not tr or not text:
            return True
        layout = layout_info["layout_obj"]
        ph_type = "TITLE" if any(p["type"] == "TITLE" for p in layout_info["placeholders"]) else "CENTER_TITLE"
        base_sizes = dk.base_level_sizes(self.prs, layout, ph_type)
        min_pt = float(self.plan["meta"].get("min_title_pt", 22))
        # 5% width safety margin: the metric estimate is not a full PowerPoint
        # line-break engine, so keep a little room rather than render past the box
        _scale, overflow, _d, _c, _h = dk.fit_paragraphs(
            self.meas, [{"text": text}], tr[2] * 0.95, tr[3], base_sizes,
            self.theme_fonts()[0], min_pt=min_pt,
            factors=[1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6])
        return not overflow

    def make_slide(self, role, layout_hint=None, allow_picture_fallback=True,
                   title_text="", slide_index=None):
        title_fit = (lambda i: self.title_fits(i, title_text)) if title_text else None
        info, method, notes = dk.choose_layout(self.prs, role, layout_hint,
                                               allow_picture_fallback,
                                               title_fit=title_fit)
        if layout_hint and title_text and not self.title_fits(info, title_text):
            self.warn("no layout can fit the title at the minimum size", slide_index)
        layout = info["layout_obj"]
        slide = self.prs.slides.add_slide(layout)
        dk.clone_meta_placeholders(slide, layout)
        return slide, info, method, notes

    # -------------------------------------------------------------- title
    def fill_title(self, slide, layout, title_text, role, slide_index):
        ph = dk.title_placeholder(slide)
        if ph is None:
            # fallback: add a text box using the layout title position (if any)
            rect = dk.layout_info(layout).get("title_rect") or [0.6, 0.35, self.slide_w - 1.2, 1.0]
            base = 30.0
            dk.add_textbox(slide, rect, [{"text": title_text}], base_size=base,
                           kind="major", anchor=MSO_ANCHOR.MIDDLE)
            self.log["decisions"].append({"slide": slide_index, "decision": "title_textbox_added",
                                          "why": "layout has no title placeholder"})
            return {"method": "textbox", "base_pt": base, "scale": 1.0,
                    "overflow": False, "rect": rect}
        rect = dk.rect_to_in(ph.left, ph.top, ph.width, ph.height)
        base_sizes = dk.base_level_sizes(self.prs, layout, dk.ph_type_name(ph))
        base = base_sizes.get(0, 32)
        min_pt = float(self.plan["meta"].get("min_title_pt", 22))
        factors = [1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6]
        scale, overflow, details, chosen, height = dk.fit_paragraphs(
            self.meas, [{"text": title_text}], rect[2] * 0.95, rect[3], base_sizes,
            self.theme_fonts()[0], min_pt=min_pt, factors=factors)
        if overflow:
            # a title that cannot fit at the readable floor is shortened at a
            # clause boundary; the plan keeps the full claim and the evidence map
            # still points at the source sentence.
            short = self._shorten_title(title_text, rect, base_sizes, min_pt, factors)
            if short:
                self.log["decisions"].append({
                    "slide": slide_index, "decision": "title_shortened_for_fit",
                    "original": title_text, "displayed": short,
                    "why": f"full title overflows even at {min_pt}pt in "
                           f"{rect[2]:.2f}x{rect[3]:.2f}in"})
                title_text = short
                scale, overflow, details, chosen, height = dk.fit_paragraphs(
                    self.meas, [{"text": title_text}], rect[2] * 0.95, rect[3],
                    base_sizes, self.theme_fonts()[0], min_pt=min_pt,
                    factors=factors)
        explicit = abs(scale - 1.0) > 0.001
        dk.fill_paragraphs(ph.text_frame, [{"text": title_text}], base_sizes=base_sizes,
                           scale=scale, kind="major", explicit_size=explicit)
        if overflow:
            self.error(f"title does not fit even at {min_pt}pt: {title_text[:70]!r}",
                       slide_index)
        self.log["decisions"].append({
            "slide": slide_index, "decision": "title_fit",
            "base_pt": base, "chosen_scale": scale, "overflow": overflow,
            "estimated_height_in": round(height, 2), "box_h_in": rect[3],
            "explicit_font_size": explicit})
        return {"method": "placeholder", "idx": ph.placeholder_format.idx,
                "base_pt": base, "scale": scale, "overflow": overflow,
                "rect": rect, "details": details}

    def _shorten_title(self, text, rect, base_sizes, min_pt, factors):
        import re as _re
        cands = []
        for sep in ("；", "。", "，", "; ", ", ", " — ", " - ", " "):
            i = text.rfind(sep)
            while i > len(text) * 0.42:
                cand = text[:i].strip().rstrip(" ,;:，；：")
                if cand:
                    cands.append(cand)
                i = text.rfind(sep, 0, i)
        for frac in (0.92, 0.85, 0.78, 0.7, 0.62, 0.55, 0.48):
            cands.append(text[:max(10, int(len(text) * frac))].rstrip(" ,;:，；："))
        seen = set()
        for cand in cands:
            if cand in seen or len(cand) < 8:
                continue
            seen.add(cand)
            _sc, ov, _d, _c, _h = dk.fit_paragraphs(
                self.meas, [{"text": cand}], rect[2], rect[3], base_sizes,
                self.theme_fonts()[0], min_pt=min_pt, factors=factors)
            if not ov:
                return cand
        return ""

    def fill_subtitle(self, slide, layout, text, slide_index):
        ph = dk.find_slide_placeholder(slide, "SUBTITLE")
        if ph is None:
            bodies = dk.content_placeholders(slide)
            ph = bodies[0] if bodies else None
        if ph is not None:
            rect = dk.rect_to_in(ph.left, ph.top, ph.width, ph.height)
            base_sizes = dk.base_level_sizes(self.prs, layout, dk.ph_type_name(ph))
            base = base_sizes.get(0, 20)
            scale, overflow, details, chosen, h = dk.fit_paragraphs(
                self.meas, [{"text": text}], rect[2], rect[3], base_sizes,
                self.theme_fonts()[1], min_pt=12)
            dk.fill_paragraphs(ph.text_frame, [{"text": text}], base_sizes=base_sizes,
                               scale=scale, explicit_size=abs(scale - 1.0) > 0.001)
            return {"method": "placeholder", "idx": ph.placeholder_format.idx,
                    "scale": scale, "overflow": overflow}
        rect = [self.slide_w * 0.12, self.slide_h * 0.55, self.slide_w * 0.76, 1.4]
        dk.add_textbox(slide, rect, [{"text": text}], base_size=20, kind="minor",
                       anchor=MSO_ANCHOR.TOP)
        return {"method": "textbox", "rect": rect}

    # -------------------------------------------------------------- body
    def fill_body(self, slide, layout, ph, paragraphs, slide_index, kind="body"):
        rect = dk.rect_to_in(ph.left, ph.top, ph.width, ph.height)
        base_sizes = dk.base_level_sizes(self.prs, layout, dk.ph_type_name(ph))
        min_pt = float(self.plan["meta"].get("min_body_pt", 14))
        scale, overflow, details, chosen, height = dk.fit_paragraphs(
            self.meas, paragraphs, rect[2], rect[3], base_sizes,
            self.theme_fonts()[1], min_pt=min_pt)
        dk.fill_paragraphs(ph.text_frame, paragraphs, base_sizes=base_sizes,
                           scale=scale, explicit_size=abs(scale - 1.0) > 0.001)
        self.log["decisions"].append({
            "slide": slide_index, "decision": "body_fit",
            "placeholder_idx": ph.placeholder_format.idx,
            "base_pt_l1": base_sizes.get(0), "chosen_scale": scale,
            "overflow": overflow, "estimated_height_in": round(height, 2),
            "box_h_in": rect[3], "paragraphs": len(paragraphs),
            "explicit_font_size": abs(scale - 1.0) > 0.001})
        if overflow:
            self.warn(f"body still overflows at {min_pt}pt after fit", slide_index)
        return {"overflow": overflow, "scale": scale, "rect": rect,
                "base_sizes": base_sizes, "height": height, "details": details}

    def paginate(self, paragraphs, rect, base_sizes, family):
        """Split paragraphs so each part fits at the minimum legible size.

        If the template's inherited base is below the floor, the scale goes
        above 1.0 (the floor wins) and the text is split across slides.
        """
        min_pt = float(self.plan["meta"].get("min_body_pt", 14))
        levels = [min(int(p.get("level", 0)), 4) for p in paragraphs
                  if p.get("text", "").strip()]
        required = max([min_pt / max(1.0, base_sizes.get(l, 18)) for l in levels]
                       + [1.0])
        cand = sorted({round(x, 3) for x in
                       [1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6,
                        required, required + 0.05, required + 0.1,
                        required + 0.15, required + 0.2]})
        cand = [f for f in cand if f >= required - 0.001]
        fit_scale = required
        for f in cand:
            h, _ = dk.estimate_height(self.meas, paragraphs, rect[2], base_sizes, f, family)
            if h <= rect[3] - 0.02:
                return [paragraphs], f, False
        # greedily pack at the smallest allowed scale
        parts, current = [], []
        for p in paragraphs:
            trial = current + [p]
            h, _ = dk.estimate_height(self.meas, trial, rect[2], base_sizes, fit_scale, family)
            if current and h > rect[3] - 0.02:
                parts.append(current)
                current = [p]
            else:
                current = trial
        if current:
            parts.append(current)
        return parts, fit_scale, True

    # -------------------------------------------------------------- images
    def place_picture(self, slide, ph, path, slide_index):
        """Plate a picture inside a picture placeholder without distortion."""
        raster_path, info = dk.ensure_raster(path, self.workdir)
        px = dk.image_px(raster_path)
        box = dk.rect_to_in(ph.left, ph.top, ph.width, ph.height)
        picture = None
        method = "placeholder"
        if ph is not None:
            try:
                picture = ph.insert_picture(raster_path)
                picture.crop_left = 0
                picture.crop_right = 0
                picture.crop_top = 0
                picture.crop_bottom = 0
                method = "picture_placeholder"
            except Exception as e:
                self.warn(f"picture placeholder insert failed ({e}); adding picture", slide_index)
                picture = None
        if picture is None:
            box = self.figure_region(slide.slide_layout, slide) if slide is not None else box
            # reserve a caption strip at the bottom of the region
            img_box = [box[0], box[1], box[2], box[3] * 0.78]
            left, top, width, height, _ = dk.contain_rect(px[0], px[1], *img_box) if px else (*img_box, 1.0)
            picture = slide.shapes.add_picture(raster_path, Inches(left), Inches(top),
                                               Inches(width), Inches(height))
            method = "added_picture"
        else:
            if px:
                left, top, width, height, _ = dk.contain_rect(px[0], px[1], *box)
            else:
                left, top, width, height = box
            picture.left, picture.top = Inches(left), Inches(top)
            picture.width, picture.height = Inches(width), Inches(height)
        dpi = (px[0] / width) if (px and width) else None
        rec = {"path": raster_path, "original": str(path), "method": method,
               "px": px, "display_in": [round(left, 3), round(top, 3),
                                        round(width, 3), round(height, 3)],
               "effective_dpi": round(dpi, 1) if dpi else None,
               "aspect_ratio_native": round(px[0] / px[1], 4) if px else None,
               "aspect_ratio_display": round(width / height, 4) if height else None,
               "rasterised": info.get("rasterised", False)}
        if dpi and dpi < 120:
            self.warn(f"figure effective resolution {dpi:.0f} dpi (<120)", slide_index)
        if info.get("rasterised"):
            self.log["decisions"].append({"slide": slide_index,
                                          "decision": "figure_rasterised",
                                          "detail": info})
        return rec

    def place_grid(self, slide, rects, images, slide_index):
        return [self.add_image_in_box(slide, rect, im, slide_index)
                for rect, im in zip(rects, images)]

    def add_image_in_box(self, slide, box, image, slide_index):
        raster_path, info = dk.ensure_raster(image.get("path"), self.workdir)
        px = dk.image_px(raster_path)
        left, top, width, height, _ = dk.contain_rect(px[0], px[1], *box) if px else (*box, 1.0)
        pic = slide.shapes.add_picture(raster_path, Inches(left), Inches(top),
                                       Inches(width), Inches(height))
        dpi = (px[0] / width) if (px and width) else None
        if dpi and dpi < 120:
            self.warn(f"multi-figure effective resolution {dpi:.0f} dpi (<120)", slide_index)
        return {"path": raster_path, "original": image.get("path"),
                "method": "added_picture", "px": px,
                "display_in": [round(left, 3), round(top, 3), round(width, 3), round(height, 3)],
                "effective_dpi": round(dpi, 1) if dpi else None,
                "aspect_ratio_native": round(px[0] / px[1], 4) if px else None,
                "aspect_ratio_display": round(width / height, 4) if height else None,
                "rasterised": info.get("rasterised", False)}

    # -------------------------------------------------------------- table
    def add_table(self, slide, box, spec, slide_index):
        headers = [str(h) for h in spec.get("headers", [])]
        rows = [[str(c) for c in row] for row in spec.get("rows", [])]
        n_cols = max([len(headers)] + [len(r) for r in rows] + [1])
        n_rows = 1 + len(rows) if headers else len(rows)
        if n_rows == 0:
            return None
        left, top, width, height = box
        shape = slide.shapes.add_table(n_rows, n_cols, Inches(left), Inches(top),
                                       Inches(width), Inches(height))
        table = shape.table
        # column widths: honour explicit fractions or equal widths
        fracs = spec.get("col_widths") or [1.0 / n_cols] * n_cols
        total = sum(fracs) or 1.0
        for i, frac in enumerate(fracs[:n_cols]):
            table.columns[i].width = Inches(width * frac / total)
        body_pt = float(spec.get("font_pt", 12))
        min_pt = float(spec.get("min_font_pt", 9))
        # estimate and shrink
        cache = {}

        def est(pt):
            if pt in cache:
                return cache[pt]
            h = 0.0
            for ri in range(n_rows):
                lines = 1
                for ci in range(n_cols):
                    text = ""
                    if headers and ri == 0:
                        text = headers[ci] if ci < len(headers) else ""
                    elif ri - (1 if headers else 0) < len(rows):
                        row = rows[ri - (1 if headers else 0)]
                        text = row[ci] if ci < len(row) else ""
                    colw = width * (fracs[ci] if ci < len(fracs) else 1.0 / n_cols) / total
                    lines = max(lines, len(self.meas.wrap(text, max(20, (colw - 0.2) * 72), pt,
                                                          self.theme_fonts()[1])))
                h += lines * pt * 1.35 / 72.0 + 0.08
            cache[pt] = h
            return h

        pt = body_pt
        while pt > min_pt and est(pt) > height - 0.02:
            pt -= 0.5
        overflow = est(pt) > height - 0.02
        if overflow:
            self.error(f"table does not fit even at {min_pt}pt", slide_index)
        for ri in range(n_rows):
            for ci in range(n_cols):
                cell = table.cell(ri, ci)
                cell.margin_left = Inches(0.05)
                cell.margin_right = Inches(0.05)
                cell.margin_top = Inches(0.02)
                cell.margin_bottom = Inches(0.02)
                text = ""
                if headers and ri == 0:
                    text = headers[ci] if ci < len(headers) else ""
                elif ri - (1 if headers else 0) < len(rows):
                    row = rows[ri - (1 if headers else 0)]
                    text = row[ci] if ci < len(row) else ""
                tf = cell.text_frame
                tf.word_wrap = True
                clear = tf.clear()
                para = tf.paragraphs[0]
                run = para.add_run()
                run.text = text
                run.font.size = Pt(pt)
                dk.set_theme_font(run, "minor")
                if headers and ri == 0:
                    run.font.bold = True
        # header fill: theme accent, header text picks the theme color with the
        # better contrast on that accent (no hard-coded RGB in the deck).
        theme = dk.theme_info(self.prs, 0)
        accent = theme.get("colors", {}).get("accent1") or "#1F4E79"
        header_theme = (MSO_THEME_COLOR.BACKGROUND_1
                        if dk.contrast_ratio(accent, "#FFFFFF") >= 4.5
                        else MSO_THEME_COLOR.TEXT_1)
        for ci in range(n_cols):
            cell = table.cell(0, ci)
            try:
                cell.fill.solid()
                cell.fill.fore_color.theme_color = MSO_THEME_COLOR.ACCENT_1
            except Exception:
                pass
            if headers:
                for para in cell.text_frame.paragraphs:
                    for run in para.runs:
                        dk.set_theme_color(run, header_theme)
        return {"rows": n_rows, "cols": n_cols, "font_pt": pt, "overflow": overflow,
                "estimated_height_in": round(est(pt), 2), "box_h_in": height,
                "headers": headers, "row_count": len(rows)}

    # -------------------------------------------------------------- takeaway
    def _covered_by(self, text, paragraphs):
        """True when the takeaway is already stated by the title/bullets."""
        want = ql.content_tokens(text)
        if not want:
            return True
        for p in paragraphs or []:
            got = ql.content_tokens(p.get("text") if isinstance(p, dict) else p)
            if got and len(want & got) / len(want) >= 0.8:
                return True
        return False

    def add_takeaway_box(self, slide, layout, text, slide_index, record,
                         reserve=0.58):
        """Render the slide's conclusion line in a bounded band at content bottom.

        The band is reserved by shrinking the figure/table area in the callers;
        this method only draws and records it.
        """
        text = str(text or "").strip()
        if not text:
            return None
        box = self.content_rect(layout)
        band = [box[0], box[1] + box[3] - reserve, box[2], max(0.34, reserve - 0.04)]
        size = 13.0
        family = self.theme_fonts()[1]
        prefix = "Bottom line: "
        while size > 10.5:
            lines = self.meas.wrap(prefix + text, max(36, (band[2] - 0.16) * 72),
                                   size, family)
            if len(lines) * size * 1.2 / 72.0 <= band[3]:
                break
            size -= 0.5
        dk.add_textbox(slide, band,
                       [{"text": prefix + text, "level": 0, "bold": True}],
                       base_size=size, kind="minor", bullet_char=None,
                       bold_all=True)
        rec = {"text": text, "rect_in": [round(v, 3) for v in band],
               "font_pt": size, "prefix": "Bottom line"}
        record["takeaway_rendered"] = rec
        return rec

    # -------------------------------------------------------------- slide roles
    @staticmethod
    def _drop_shape(shape):
        try:
            shape._element.getparent().remove(shape._element)
            return True
        except Exception:
            return False

    def build_one(self, s, plan_index, title_override=None, bullets_override=None,
                  continuation=False):
        role = s.get("role", "bullets")
        slide_index = len(self.manifest["slides"]) + 1
        title = title_override if title_override is not None else s.get("title", "")
        existing = None
        src_idx = None
        if self.starter and not continuation:
            try:
                src_idx = int(s.get("source_slide") or plan_index)
            except (TypeError, ValueError):
                src_idx = plan_index
            if 1 <= src_idx <= len(self.starter_slides):
                existing = self.starter_slides[src_idx - 1]
                self.used_starter_slides.add(id(existing))
        starter_existing = existing is not None
        if starter_existing:
            slide = existing
            layout_info = dk.layout_info(slide.slide_layout)
            layout_info["layout_obj"] = slide.slide_layout
            method = "starter_existing_slide"
            method_notes = [f"reused starting deck slide {src_idx}; decorative "
                            "non-placeholder shapes preserved"]
            # Text boxes consumed by deck_to_plan are rebuilt as editable planned
            # content; unrelated non-placeholder decoration remains untouched.
            migrated_names = set(s.get("source_text_shapes") or [])
            for sh in list(slide.shapes):
                if not sh.is_placeholder and sh.name in migrated_names:
                    self._drop_shape(sh)
                    self.log["decisions"].append(
                        {"slide": slide_index, "decision": "starter_textbox_migrated",
                         "shape": sh.name})
            # clear old content text so no stale bullets survive; decoration
            # text boxes (non-placeholders) are kept unless migrated above
            for ph in list(slide.placeholders):
                if dk._is_meta(ph):
                    continue
                if ph.has_text_frame:
                    ph.text_frame.clear()
            # tables are rebuilt from the plan, remove the old ones
            for sh in list(slide.shapes):
                if getattr(sh, "has_table", False):
                    self._drop_shape(sh)
                    self.log["decisions"].append(
                        {"slide": slide_index, "decision": "starter_table_replaced"})
        else:
            slide, layout_info, method, method_notes = self.make_slide(
                role, s.get("layout_hint"), allow_picture_fallback=True,
                title_text=title, slide_index=slide_index)
        self._page_number += 1
        layout = layout_info["layout_obj"]
        if role == "title":
            for ph in list(slide.placeholders):
                if dk.ph_type_name(ph) in ("DATE", "FOOTER", "SLIDE_NUMBER"):
                    dk.remove_placeholder(ph)
        record = {
            "slide_index": slide_index, "plan_index": plan_index, "role": role,
            "continued": continuation, "title": title,
            "layout": layout_info["name"], "layout_xml_type": layout_info["xml_type"],
            "layout_part": layout_info["part"],
            "layout_method": method, "layout_method_notes": method_notes,
            "starter_edit": starter_existing,
            "layout_placeholders": [{"idx": p["idx"], "type": p["type"],
                                     "is_meta": p["is_meta"]} for p in layout_info["placeholders"]],
            "filled": {}, "figures": [], "table": None, "notes": "",
            "substitutions": list(method_notes),
        }
        if method_notes:
            self.warn("; ".join(method_notes), slide_index)

        # title
        title_info = self.fill_title(slide, layout, title, role, slide_index)
        record["filled"]["title"] = title_info
        if title_info.get("method") == "textbox":
            record["substitutions"].append("title placeholder missing: added theme text box")

        # body per role
        paragraphs = dk.paragraph_dicts(bullets_override if bullets_override is not None
                                        else s.get("bullets", []))
        remaining = []
        takeaway = "" if continuation else str(s.get("takeaway") or "").strip()
        if role == "title":
            sub = s.get("subtitle") or ""
            if sub:
                record["filled"]["subtitle"] = self.fill_subtitle(slide, layout, sub, slide_index)
            else:
                # remove empty subtitle placeholder so it is not a ghost
                ph = dk.find_slide_placeholder(slide, "SUBTITLE")
                if ph is not None:
                    dk.remove_placeholder(ph)
                    record["substitutions"].append("empty subtitle placeholder removed")
        elif role == "blank":
            pass
        elif role == "figure":
            reserve = 0.58 if takeaway else 0.0
            self.fill_figure_slide(slide, layout, s, record, slide_index,
                                   reserve_bottom=reserve,
                                   starter_existing=starter_existing)
            if takeaway:
                self.add_takeaway_box(slide, layout, takeaway, slide_index, record,
                                      reserve=0.58)
        elif role == "table" and s.get("table"):
            box = self.content_rect(layout)
            tcap = str((s["table"] or {}).get("caption") or "").strip()
            reserve = 0.58 if takeaway else 0.0
            if takeaway:
                box = [box[0], box[1], box[2], max(1.0, box[3] - reserve)]
            if tcap:
                box = [box[0], box[1], box[2], max(1.0, box[3] - 0.5)]
            record["table"] = self.add_table(slide, box, s["table"], slide_index)
            if tcap:
                dk.add_textbox(slide, [box[0], box[1] + box[3] + 0.04, box[2], 0.46],
                               [{"text": tcap}], base_size=10.5, kind="minor",
                               bullet_char=None)
                record["filled"]["table_caption"] = {"method": "textbox", "text": tcap}
            if takeaway:
                self.add_takeaway_box(slide, layout, takeaway, slide_index, record,
                                      reserve=0.58)
        elif role == "two_col" and not continuation:
            remaining = self.fill_two_col(slide, layout, s, record, slide_index,
                                          takeaway=takeaway)
        else:
            if takeaway and not self._covered_by(takeaway, paragraphs) \
                    and ql.norm_key(takeaway) != ql.norm_key(title):
                paragraphs.append({"text": f"Bottom line: {takeaway}", "level": 0,
                                   "bold": True})
                record["takeaway_inline"] = True
            bodies = dk.content_placeholders(slide)
            if not bodies:
                rect = self.content_rect(layout)
                base = 18.0
                scale, overflow, details, chosen, height = dk.fit_paragraphs(
                    self.meas, paragraphs, rect[2], rect[3],
                    {i: max(12, base - 2 * i) for i in range(5)},
                    self.theme_fonts()[1],
                    min_pt=float(self.plan["meta"].get("min_body_pt", 14)))
                dk.add_textbox(slide, rect, paragraphs, base_size=base, kind="minor")
                record["substitutions"].append("no content placeholder: added theme text box")
                record["filled"]["body"] = {"method": "textbox", "rect": rect,
                                            "overflow": overflow, "scale": scale}
                if overflow and len(paragraphs) > 1:
                    parts, f, _ = self.paginate(paragraphs, rect,
                                                {i: max(12, base - 2 * i) for i in range(5)},
                                                self.theme_fonts()[1])
                    remaining = [p for part in parts[1:] for p in part]
            else:
                ph = bodies[0]
                res = self.fill_body(slide, layout, ph, paragraphs, slide_index)
                record["filled"]["body"] = res
                if res["overflow"] and len(paragraphs) > 1:
                    parts, f, _ = self.paginate(paragraphs, res["rect"],
                                                res["base_sizes"], self.theme_fonts()[1])
                    # only keep the part that fits; rebuild the first part
                    dk.fill_paragraphs(ph.text_frame, parts[0], base_sizes=res["base_sizes"],
                                       scale=f, explicit_size=f < 0.999)
                    remaining = [p for part in parts[1:] for p in part]
                    record["filled"]["body"]["paginated"] = True
                    record["filled"]["body"]["parts"] = len(parts)
                    self.log["decisions"].append({"slide": slide_index,
                                                  "decision": "body_paginated",
                                                  "parts": len(parts)})
                # remove additional empty content placeholders (keep layout clean)
                for extra in bodies[1:]:
                    if not extra.text_frame.text.strip():
                        dk.remove_placeholder(extra)

        # notes and evidence
        notes = _notes_text(s, plan_index)
        try:
            slide.notes_slide.notes_text_frame.text = notes
            record["notes"] = notes
        except Exception as e:
            self.error(f"could not write notes: {e}", slide_index)

        record["evidence"] = s.get("evidence", [])
        record["takeaway"] = s.get("takeaway", "")
        record["figure_spec"] = s.get("figure")
        record["images_spec"] = s.get("images")
        if role in ("figure", "bullets", "table", "two_col", "conclusion", "blank"):
            self.fix_picture_collisions(slide, record, slide_index, role)
        self.manifest["slides"].append(record)
        self.manifest["slides_meta"].append({
            "slide_index": slide_index, "plan_index": plan_index, "role": role,
            "continued": continuation, "title": title})
        self.slide_objects.append(slide)
        return remaining

    def fill_figure_slide(self, slide, layout, s, record, slide_index,
                          reserve_bottom=0.0, starter_existing=False):
        fig = s.get("figure")
        images = s.get("images")
        pic_ph = dk.picture_placeholder(slide)
        bodies = dk.content_placeholders(slide)
        caption_ph = None
        if bodies:
            caption_ph = bodies[0]
        content_box = self.figure_region(layout, slide)
        if reserve_bottom:
            content_box = [content_box[0], content_box[1], content_box[2],
                           max(1.0, content_box[3] - reserve_bottom)]
        if images:
            n = len(images)
            cols = 1 if n == 1 else 2
            rows = math.ceil(n / cols)
            gap = 0.12
            # caption area: bottom 20% if caption text present
            cap_text = " ".join(_numbered_caption(im.get("number", "Figure"),
                                                  im.get("caption", ""))
                                for im in images).strip()
            cap_h = 0.55 if cap_text else 0.0
            grid_box = [content_box[0], content_box[1], content_box[2],
                        max(1.0, content_box[3] - cap_h - gap)]
            cell_w = (grid_box[2] - gap * (cols - 1)) / cols
            cell_h = (grid_box[3] - gap * (rows - 1)) / rows
            rects = []
            for i in range(n):
                r, c = divmod(i, cols)
                rects.append([grid_box[0] + c * (cell_w + gap),
                              grid_box[1] + r * (cell_h + gap), cell_w, cell_h])
            record["figures"] = self.place_grid(slide, rects, images, slide_index)
            if cap_text and caption_ph is not None:
                paras = [{"text": _numbered_caption(im.get("number", "Figure"),
                                                     im.get("caption", ""))}
                         for im in images]
                res = self.fill_body(slide, layout, caption_ph, paras, slide_index)
                record["filled"]["caption"] = res
            elif cap_text:
                cap_box = [content_box[0], content_box[1] + content_box[3] - cap_h,
                           content_box[2], cap_h]
                dk.add_textbox(slide, cap_box, [{"text": cap_text}], base_size=12,
                               kind="minor", bullet_char=None)
                record["substitutions"].append("caption text box added")
            return
        if not fig:
            self.error("figure role without figure data", slide_index)
            return
        path = fig.get("path")
        if not path or not Path(path).exists():
            self.error(f"figure source missing or not found: {path!r}", slide_index)
            return
        # In starter mode the figure is often already on the slide: reuse the
        # existing picture when its bytes are unchanged instead of stacking a copy.
        starter_pic = None
        if starter_existing:
            try:
                plan_sha = dk.sha256_file(path)
            except Exception:
                plan_sha = None
            pics = [sh for sh in slide.shapes if hasattr(sh, "image")]
            for sh in pics:
                try:
                    if plan_sha and hashlib.sha256(sh.image.blob).hexdigest() == plan_sha:
                        starter_pic = sh
                        break
                except Exception:
                    continue
            for sh in pics:
                if sh is starter_pic:
                    continue
                try:
                    area = (sh.width or 0) * (sh.height or 0)
                    if area > 0.02 * (self.prs.slide_width * self.prs.slide_height):
                        self._drop_shape(sh)
                        self.log["decisions"].append(
                            {"slide": slide_index,
                             "decision": "starter_content_picture_replaced"})
                except Exception:
                    pass
        # Reserve caption space below the picture if a caption is supplied.
        cap_text = str(fig.get("caption") or "").strip()
        number = str(fig.get("number") or "Figure").strip()
        title_rect = self._title_rect_in(layout, slide)
        pic_title_overlap = False
        if pic_ph is not None and title_rect:
            pic_title_overlap = self._overlap_area(
                dk.rect_to_in(pic_ph.left, pic_ph.top, pic_ph.width, pic_ph.height),
                title_rect) > 0.001
        if starter_pic is not None:
            # old content placeholders are empty now; drop them so they cannot
            # overlap the preserved picture or the conclusion band
            for ph in list(bodies):
                dk.remove_placeholder(ph)
            caption_ph = None
            try:
                px = list(starter_pic.image.size)
                w_in = (starter_pic.width or 0) / dk.EMU_IN
                h_in = (starter_pic.height or 0) / dk.EMU_IN
                # keep the preserved picture above the caption and the bottom-line
                # band; shrink it proportionally if it used the full content area
                top_in = (starter_pic.top or 0) / dk.EMU_IN
                top_in = max(top_in, content_box[1])
                starter_pic.top = Inches(top_in)
                limit_bottom = (content_box[1] + content_box[3]
                                - (0.75 if cap_text else 0.08)
                                - (reserve_bottom or 0.0))
                if px and px[1] and top_in + h_in > limit_bottom:
                    new_h = max(0.6, limit_bottom - top_in)
                    new_w = new_h * px[0] / px[1]
                    if new_w > content_box[2]:
                        new_w = content_box[2]
                        new_h = new_w * px[1] / px[0]
                    new_left = content_box[0] + (content_box[2] - new_w) / 2.0
                    starter_pic.left = Inches(new_left)
                    starter_pic.top = Inches(top_in)
                    starter_pic.width = Inches(new_w)
                    starter_pic.height = Inches(new_h)
                    w_in, h_in = new_w, new_h
                    self.log["decisions"].append(
                        {"slide": slide_index,
                         "decision": "starter_picture_shrunk_for_takeaway_band",
                         "display_in": [round(new_left, 3), round(top_in, 3),
                                        round(new_w, 3), round(new_h, 3)]})
                dpi = (px[0] / w_in) if w_in else None
                fig_rec = {"path": str(path), "original": str(path),
                           "method": "starter_existing_picture", "px": px,
                           "display_in": [round(w_in, 3), round(h_in, 3)],
                           "effective_dpi": round(dpi, 1) if dpi else None,
                           "aspect_ratio_native": round(px[0] / px[1], 4) if px[1] else None,
                           "aspect_ratio_display": round(w_in / h_in, 4) if h_in else None,
                           "rasterised": False}
            except Exception:
                fig_rec = {"path": str(path), "method": "starter_existing_picture"}
        elif pic_ph is not None and not reserve_bottom and not pic_title_overlap:
            pic_box = dk.rect_to_in(pic_ph.left, pic_ph.top, pic_ph.width, pic_ph.height)
            fig_rec = self.place_picture(slide, pic_ph, path, slide_index)
        else:
            # The body placeholder would sit on top of the picture. It is empty:
            # remove it and add a dedicated caption text box below the image.
            for ph in bodies:
                if not ph.text_frame.text.strip():
                    dk.remove_placeholder(ph)
            if pic_ph is not None:
                # a takeaway band needs the bottom of the content area: place the
                # picture manually in the reduced box instead of filling the
                # full-height picture placeholder
                dk.remove_placeholder(pic_ph)
                record["substitutions"].append(
                    "picture placeholder replaced by contained picture to reserve "
                    "the on-slide conclusion band")
            caption_ph = None
            cap_h = 0.8 if cap_text else 0.0
            img_box = [content_box[0], content_box[1], content_box[2],
                       max(1.0, content_box[3] - cap_h - 0.1)]
            raster_path, info = dk.ensure_raster(path, self.workdir)
            px = dk.image_px(raster_path)
            left, top, width, height, _ = dk.contain_rect(px[0], px[1], *img_box) if px else (*img_box, 1.0)
            slide.shapes.add_picture(raster_path, Inches(left), Inches(top),
                                     Inches(width), Inches(height))
            dpi = (px[0] / width) if (px and width) else None
            fig_rec = {"path": raster_path, "original": str(path), "method": "added_picture",
                       "px": px, "display_in": [round(left, 3), round(top, 3),
                                                round(width, 3), round(height, 3)],
                       "effective_dpi": round(dpi, 1) if dpi else None,
                       "aspect_ratio_native": round(px[0] / px[1], 4) if px else None,
                       "aspect_ratio_display": round(width / height, 4) if height else None,
                       "rasterised": info.get("rasterised", False)}
            record["substitutions"].append("no picture placeholder: added picture")
        record["figures"].append(fig_rec)
        if cap_text:
            caption = _numbered_caption(number, cap_text)
            if caption_ph is not None:
                res = self.fill_body(slide, layout, caption_ph,
                                     [{"text": caption}], slide_index)
                record["filled"]["caption"] = res
                if res["overflow"]:
                    self.warn("caption overflows its placeholder; not truncated", slide_index)
            else:
                cap_box = [content_box[0],
                           content_box[1] + content_box[3] - 0.7,
                           content_box[2], 0.7]
                dk.add_textbox(slide, cap_box, [{"text": caption}], base_size=12,
                               bullet_char=None)
                record["substitutions"].append("caption text box added")
        else:
            self.warn("figure has no verified caption text", slide_index)

    def fill_two_col(self, slide, layout, s, record, slide_index, takeaway=""):
        bodies = dk.content_placeholders(slide)
        if len(bodies) < 2:
            # collapse into single-column flow but keep both lists
            paras = []
            for col in s.get("columns") or []:
                paras.extend(dk.paragraph_dicts(col.get("bullets") or []))
            if not paras:
                paras = dk.paragraph_dicts(s.get("bullets", []))
            if takeaway and not self._covered_by(takeaway, paras):
                paras.append({"text": f"Bottom line: {takeaway}", "level": 0,
                              "bold": True})
                record["takeaway_inline"] = True
            if bodies:
                res = self.fill_body(slide, layout, bodies[0], paras, slide_index)
                record["filled"]["body"] = res
                if res["overflow"] and len(paras) > 1:
                    parts, f, _ = self.paginate(paras, res["rect"], res["base_sizes"],
                                                self.theme_fonts()[1])
                    dk.fill_paragraphs(bodies[0].text_frame, parts[0],
                                       base_sizes=res["base_sizes"], scale=f,
                                       explicit_size=f < 0.999)
                    record["filled"]["body"]["paginated"] = True
                    record["substitutions"].append("two columns collapsed to one")
                    return [p for part in parts[1:] for p in part]
            return []
        cols = s.get("columns")
        if cols:
            col_specs = []
            for i in range(2):
                if i < len(cols):
                    c = cols[i]
                    col_specs.append(dk.paragraph_dicts(c.get("bullets") or []))
                else:
                    col_specs.append([])
        else:
            bullets = dk.paragraph_dicts(s.get("bullets", []))
            half = max(1, math.ceil(len(bullets) / 2)) if bullets else 0
            col_specs = [bullets[:half], bullets[half:]]
        if takeaway and not self._covered_by(takeaway, col_specs[0] + col_specs[1]):
            target = 1 if col_specs[1] else 0
            col_specs[target].append({"text": f"Bottom line: {takeaway}", "level": 0,
                                      "bold": True})
            record["takeaway_inline"] = True
        leftovers = []
        for ph, paras in zip(bodies[:2], col_specs):
            if not paras:
                dk.remove_placeholder(ph)
                continue
            res = self.fill_body(slide, layout, ph, paras, slide_index)
            key = f"column_{ph.placeholder_format.idx}"
            record["filled"][key] = res
            if res["overflow"] and len(paras) > 1:
                parts, f, _ = self.paginate(paras, res["rect"], res["base_sizes"],
                                            self.theme_fonts()[1])
                dk.fill_paragraphs(ph.text_frame, parts[0], base_sizes=res["base_sizes"],
                                   scale=f, explicit_size=f < 0.999)
                leftovers.extend(p for part in parts[1:] for p in part)
                record["filled"][key]["paginated"] = True
                self.log["decisions"].append({"slide": slide_index,
                                              "decision": "column_paginated",
                                              "parts": len(parts)})
        for extra in bodies[2:]:
            if not extra.text_frame.text.strip():
                dk.remove_placeholder(extra)
        return leftovers

    # -------------------------------------------------------------- finalize
    def add_footers(self):
        footer = self.plan["meta"].get("footer") or ""
        page_numbers = bool(self.plan["meta"].get("page_numbers", True))
        for idx, slide in enumerate(self.prs.slides, start=1):
            rec = self.manifest["slides"][idx - 1]
            if rec["role"] == "title":
                continue
            method = []
            if footer:
                if dk.set_footer(slide, footer):
                    method.append("inherited_footer_placeholder")
                else:
                    dk.add_textbox(slide, [0.5, self.slide_h - 0.42, self.slide_w - 2.0, 0.3],
                                   [{"text": footer}], base_size=9, kind="minor",
                                   explicit=True)
                    method.append("added_footer_textbox")
            if page_numbers:
                if dk.set_slide_number(slide, idx):
                    method.append("inherited_slide_number_placeholder")
                else:
                    box = dk.add_textbox(slide, [self.slide_w - 1.15, self.slide_h - 0.42, 0.8, 0.3],
                                         [{"text": str(idx)}], base_size=9, kind="minor",
                                         align=PP_ALIGN.RIGHT, explicit=True)
                    box.name = "ClaimTrace Page Number"
                    method.append("added_page_number_textbox")
            rec["footer_method"] = method

    def _remove_unused_starter_slides(self):
        removed = 0
        sldIdLst = self.prs.slides._sldIdLst
        unused_ids = {id(s) for s in self.starter_slides
                      if id(s) not in self.used_starter_slides}
        for sldId in list(sldIdLst):
            sid = int(sldId.get("id"))
            target = next((s for s in self.starter_slides
                           if int(s.slide_id) == sid), None)
            if target is not None and id(target) in unused_ids:
                rid = sldId.get(qn("r:id"))
                try:
                    self.prs.part.drop_rel(rid)
                except Exception:
                    pass
                sldIdLst.remove(sldId)
                removed += 1
        return removed

    def _reorder_built_slides(self):
        sldIdLst = self.prs.slides._sldIdLst
        by_id = {int(sldId.get("id")): sldId for sldId in list(sldIdLst)}
        order = []
        for s in self.slide_objects:
            sid = int(s.slide_id)
            if sid in by_id:
                order.append(by_id[sid])
        if len(order) != len(by_id):
            return False
        for sldId in list(sldIdLst):
            sldIdLst.remove(sldId)
        for sldId in order:
            sldIdLst.append(sldId)
        return True

    def run(self):
        if not self.starter and len(self.prs.slides) > 0:
            removed = dk.remove_all_slides(self.prs)
            self.log["removed_template_slides"] = removed
            self.warn(f"template contained {removed} slide(s); removed them so the deck "
                      "is built from layouts")
        meta = self.plan["meta"]
        dk.set_core_properties(
            self.prs, meta.get("title") or self.plan.get("title", "Academic presentation"),
            meta.get("subject", "Academic presentation built from source material"),
            comments=f"case_id={self.plan.get('case_id')}; built by "
                     "academic-ppt-template-adapter; sources in plan/evidence map")
        slides = self.plan["slides"]
        queue = []  # (plan_index, slide_spec, title, bullets, continuation)
        for i, s in enumerate(slides, start=1):
            queue.append((i, s, None, None, False))
        guard = 0
        while queue:
            guard += 1
            if guard > len(slides) * 4 + 10:
                self.error("continuation guard tripped; stopping")
                break
            plan_index, s, title_ov, bullets_ov, cont = queue.pop(0)
            remaining = self.build_one(s, plan_index, title_ov, bullets_ov, cont)
            if remaining:
                if cont and len(queue) > 0 and queue[0][0] == plan_index:
                    # append to existing continuation for this plan slide
                    qi = queue[0]
                    queue[0] = (qi[0], qi[1], qi[2], (qi[3] or []) + remaining, True)
                else:
                    suffix = self.plan["meta"].get("continuation_suffix", " (cont.)")
                    queue.insert(0, (plan_index, s,
                                     (title_ov or s.get("title", "")) + suffix,
                                     remaining, True))
                    self.continuation_total += 1
        if self.starter:
            self.log["removed_unused_starter_slides"] = \
                self._remove_unused_starter_slides()
            self.log["starter_reordered"] = self._reorder_built_slides()
        self.add_footers()
        Path(self.output_path).parent.mkdir(parents=True, exist_ok=True)
        self.prs.save(self.output_path)
        # re-open to record actual output facts
        check = dk.Presentation(self.output_path)
        self.log["output"] = {
            "path": self.output_path,
            "sha256": dk.sha256_file(self.output_path),
            "slide_count": len(check.slides),
            "file_bytes": Path(self.output_path).stat().st_size,
        }
        self.log["theme_after"] = dk.all_theme_hashes(check)
        self.log["theme_unchanged"] = all(
            a.get("sha256") == b.get("sha256")
            for a, b in zip(self.log["theme_before"], self.log["theme_after"]))
        self.log["fonts"] = self.font_availability()
        self.log["continuation_slides"] = self.continuation_total
        self.manifest["case_id"] = self.plan.get("case_id")
        self.manifest["template"] = self.log["template"]
        self.manifest["slide_count"] = len(self.manifest["slides"])
        self.manifest["output"] = self.log["output"]
        if self.manifest_path:
            dk.jdump(self.manifest_path, self.manifest)
        if self.log_path:
            dk.jdump(self.log_path, self.log)
        return self.log, self.manifest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--work", default="work")
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--log", default=None)
    ap.add_argument("--starter", default=None,
                    help="edit this starting deck in place (preserve non-placeholder "
                         "decoration), instead of building fresh slides")
    args = ap.parse_args()
    plan = dk.jload(args.plan)
    if plan is None:
        print(f"plan not found: {args.plan}", file=sys.stderr)
        sys.exit(2)
    plan["_sha256"] = dk.sha256_file(args.plan)
    plan, errors, warnings = dk.normalize_plan(plan, default_case_id=Path(args.plan).stem)
    if errors:
        print("plan errors:", *errors, sep="\n  ", file=sys.stderr)
        sys.exit(2)
    for w in warnings:
        print("[plan warn]", w, file=sys.stderr)
    Path(args.work).mkdir(parents=True, exist_ok=True)
    log_path = args.log or str(Path(args.work) / "build_log.json")
    manifest_path = args.manifest or str(Path(args.work) / "slide_manifest.json")
    builder = DeckBuilder(args.template, plan, args.work, args.output,
                          manifest_path, log_path, starter_path=args.starter)
    log, manifest = builder.run()
    print(f"built {log['output']['slide_count']} slides -> {args.output}")
    print(f"errors={len(log['errors'])} warnings={len(log['warnings'])}")
    if log["errors"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
