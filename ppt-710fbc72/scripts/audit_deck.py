#!/usr/bin/env python3
"""Audit a generated deck against its template, plan, manifest and source index.

Checks are structural and deterministic: real layout/theme inheritance, placeholder
mapping, text fit/overlap, figure aspect/crop/dpi, caption numbering, batch
consistency, numeric grounding, and (when supplied) export-render results.

Usage:
  python3 audit_deck.py --pptx out.pptx --template template.pptx --plan plan.json \
      --manifest work/slide_manifest.json --source-index work/source_index.json \
      --out work/audit.json
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deckkit as dk
import quality as ql

from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT

NUM_RE = re.compile(r"\d[\d,]*\.?\d*%?")
PAGE_REF_RE = re.compile(r"\b(?:p\.?|page)\s*(\d+)\b", re.IGNORECASE)


def norm(text):
    if text is None:
        return ""
    t = str(text)
    t = t.replace("–", "-").replace("—", "-").replace("−", "-")
    t = t.replace(" ", " ")
    return re.sub(r"\s+", " ", t).strip().lower()


def num_tokens(text):
    out = set()
    for m in NUM_RE.findall(text or ""):
        out.add(m.replace(",", "").rstrip("."))
    return out


def all_text_of_shape(shape):
    if not shape.has_text_frame:
        return ""
    return "\n".join(p.text for p in shape.text_frame.paragraphs)


def is_meta_shape(shape):
    if not shape.is_placeholder:
        return False
    try:
        return shape.placeholder_format.idx in (10, 11, 12) or \
            dk.ph_type_name(shape) in ("DATE", "FOOTER", "SLIDE_NUMBER", "HEADER")
    except Exception:
        return False


def shape_type_name(shape):
    try:
        if shape.is_placeholder:
            return "placeholder:" + dk.ph_type_name(shape)
        return str(shape.shape_type)
    except Exception:
        return "unknown"


class Auditor:
    def __init__(self, args):
        self.args = args
        self.prs = dk.Presentation(args.pptx)
        self.template = dk.Presentation(args.template)
        self.plan = dk.jload(args.plan, {}) or {}
        self.manifest = dk.jload(args.manifest, {}) or {}
        self.build_log = dk.jload(args.build_log, {}) or {}
        self.source_index = dk.jload(args.source_index, None) if args.source_index else None
        self.render = dk.jload(args.render_report, None) if args.render_report else None
        self.workdir = Path(args.work or "work")
        self.meas = dk.Measurer(self.workdir)
        self.theme = dk.theme_info(self.prs, 0)
        self.major, self.minor = self._theme_fonts(self.theme)
        self.layout_parts = {}
        for mi, master in enumerate(self.prs.slide_masters):
            for layout in master.slide_layouts:
                self.layout_parts[str(layout.part.partname)] = (mi, layout)
        # OPC-level inheritance evidence: layout -> master -> theme part hashes
        self.tpl_layouts = self._layout_map(self.template)
        self.out_layouts = self._layout_map(self.prs)
        self.tpl_masters = self._master_map(self.template)
        self.out_masters = self._master_map(self.prs)
        self.inheritance = {}
        self.findings = []
        self.gates = {}

    @staticmethod
    def _theme_fonts(theme):
        fonts = theme.get("fonts", {})
        return (fonts.get("major", {}).get("latin") or "DejaVu Sans",
                fonts.get("minor", {}).get("latin") or "DejaVu Sans")

    @staticmethod
    def _part_digest(part):
        try:
            return dk.sha256_bytes(part.blob)
        except Exception:
            return None

    def _master_map(self, prs):
        out = {}
        for mi, master in enumerate(prs.slide_masters):
            theme_part = None
            for rel in master.part.rels.values():
                if rel.reltype == RT.THEME:
                    theme_part = rel.target_part
                    break
            out[str(master.part.partname)] = {
                "index": mi, "sha256": self._part_digest(master.part),
                "theme_part": str(theme_part.partname) if theme_part else None,
                "theme_sha256": self._part_digest(theme_part) if theme_part else None}
        return out

    def _layout_map(self, prs):
        out = {}
        for master in prs.slide_masters:
            for layout in master.slide_layouts:
                out[str(layout.part.partname)] = {
                    "name": layout.name,
                    "sha256": self._part_digest(layout.part),
                    "master_part": str(layout.slide_master.part.partname),
                    "placeholders": {
                        ph.placeholder_format.idx: {
                            "type": dk.ph_type_name(ph),
                            "rect_in": dk.rect_to_in(ph.left, ph.top, ph.width, ph.height)}
                        for ph in layout.placeholders}}
        return out

    def check_inheritance(self):
        """Prove master/layout/theme/placeholder inheritance at the OPC level."""
        chains, problems = [], []
        tpl_parts = set(self.tpl_layouts)
        extra_layouts = sorted(set(self.out_layouts) - tpl_parts)
        missing_layouts = sorted(tpl_parts - set(self.out_layouts))
        if extra_layouts:
            problems.append(f"{len(extra_layouts)} layout part(s) not present in the template")
            self.add("inheritance", "error",
                     "output contains layout part(s) that are not in the template: "
                     + ", ".join(extra_layouts[:5]))
        if missing_layouts:
            self.add("inheritance", "warn",
                     "template layout part(s) missing from the output: "
                     + ", ".join(missing_layouts[:5]))
        tpl_master_parts = set(self.tpl_masters)
        out_master_parts = set(self.out_masters)
        if not tpl_master_parts.issubset(out_master_parts):
            problems.append("output lost a template master")
            self.add("inheritance", "error", "a template slide master is missing")
        for idx, slide in enumerate(self.prs.slides, start=1):
            layout_part = dk.slide_rel_target(slide, "/slideLayout")
            rec = {"slide": idx, "layout_part": layout_part}
            ol = self.out_layouts.get(layout_part)
            tl = self.tpl_layouts.get(layout_part)
            if ol is None:
                problems.append(f"slide {idx}: layout not resolvable")
                rec["status"] = "fail"
                rec["reason"] = "layout part not in the output package"
                chains.append(rec)
                continue
            master_part = ol["master_part"]
            om = self.out_masters.get(master_part)
            tm = self.tpl_masters.get(master_part)
            rec.update({"layout_name": ol["name"],
                        "layout_sha256": ol["sha256"],
                        "layout_in_template": tl is not None,
                        "layout_xml_identical": bool(tl and tl["sha256"] == ol["sha256"]),
                        "master_part": master_part,
                        "master_in_template": tm is not None,
                        "master_xml_identical": bool(
                            om and tm and om["sha256"] == tm["sha256"]),
                        "theme_part": (om or {}).get("theme_part"),
                        "theme_xml_identical": bool(
                            om and tm and om.get("theme_sha256") == tm.get("theme_sha256"))})
            # placeholder inheritance: idx/type must exist in the layout; geometry
            # stays inherited unless the item is a picture placeholder (the picture
            # itself carries the fitted extent).
            mapped, mismatched, overridden, geom_changed = 0, [], [], []
            for ph in slide.placeholders:
                sidx = ph.placeholder_format.idx
                lph = (tl or {}).get("placeholders", {}).get(sidx) if tl else None
                if lph is None:
                    if (tl or {}).get("placeholders"):
                        mismatched.append({"idx": sidx, "issue": "no layout placeholder"})
                    continue
                mapped += 1
                if lph["type"] != dk.ph_type_name(ph):
                    mismatched.append({"idx": sidx,
                                       "issue": f"type {lph['type']}->{dk.ph_type_name(ph)}"})
                explicit = dk.placeholder_has_explicit_xfrm(ph)
                is_pic = hasattr(ph, "image")
                rect = dk.rect_to_in(ph.left, ph.top, ph.width, ph.height)
                delta = max(abs(rect[i] - lph["rect_in"][i]) for i in range(4))
                if delta > 0.01:
                    if is_pic:
                        pass
                    elif explicit:
                        overridden.append({"idx": sidx, "delta_in": round(delta, 3)})
                    else:
                        geom_changed.append({"idx": sidx, "delta_in": round(delta, 3)})
            rec.update({"placeholders_mapped": mapped,
                        "placeholder_mismatch": mismatched,
                        "placeholder_xfrm_overridden": overridden,
                        "placeholder_geometry_changed": geom_changed})
            good = (rec["layout_in_template"] and rec["layout_xml_identical"]
                    and rec["master_in_template"] and rec["master_xml_identical"]
                    and rec["theme_xml_identical"] and not mismatched
                    and not geom_changed)
            rec["status"] = "pass" if good else "fail"
            if not good:
                problems.append(f"slide {idx}: inheritance chain incomplete")
                self.add("inheritance", "error",
                         f"slide {idx}: master/layout/theme inheritance is not intact",
                         idx, {k: rec.get(k) for k in (
                             "layout_in_template", "layout_xml_identical",
                             "master_in_template", "master_xml_identical",
                             "theme_xml_identical", "placeholder_mismatch",
                             "placeholder_geometry_changed")})
            chains.append(rec)
        self.inheritance = {
            "template": {"masters": self.tpl_masters, "layout_count": len(self.tpl_layouts),
                         "slide_size_in": [round(self.template.slide_width / dk.EMU_IN, 3),
                                           round(self.template.slide_height / dk.EMU_IN, 3)]},
            "output": {"masters": self.out_masters, "layout_count": len(self.out_layouts),
                       "slide_size_in": [round(self.prs.slide_width / dk.EMU_IN, 3),
                                         round(self.prs.slide_height / dk.EMU_IN, 3)]},
            "slides": chains,
            "extra_layout_parts": extra_layouts,
            "missing_layout_parts": missing_layouts,
            "problems": problems}
        self.gate("master_layout_chain", "fail" if problems else "pass",
                  {"slides_checked": len(chains),
                   "layout_parts_template": len(self.tpl_layouts),
                   "layout_parts_output": len(self.out_layouts),
                   "master_parts_template": len(self.tpl_masters),
                   "master_parts_output": len(self.out_masters),
                   "problems": problems, "slides": chains})

    def check_fonts(self):
        """Font inventory (theme + explicit), install status and export substitution."""
        inv = {}
        if self.render and self.render.get("font_inventory"):
            for item in self.render.get("font_inventory") or []:
                inv[item["family"]] = item
        else:
            theme = self.theme.get("fonts", {}) or {}
            for key in ("major", "minor"):
                for tag in ("latin", "ea", "cs"):
                    fam = (theme.get(key, {}) or {}).get(tag)
                    if fam and not str(fam).startswith("+"):
                        inv.setdefault(fam, {"family": fam, "roles": []})
                        inv[fam]["roles"] = sorted(set(
                            inv[fam].get("roles", []) + [f"theme_{key}_{tag}"]))
            for slide in self.prs.slides:
                for sh in slide.shapes:
                    if not getattr(sh, "has_text_frame", False):
                        continue
                    for p in sh.text_frame.paragraphs:
                        for run in p.runs:
                            if run.font.name and not str(run.font.name).startswith("+"):
                                inv.setdefault(run.font.name, {"family": run.font.name,
                                                               "roles": []})
                                inv[run.font.name]["roles"] = sorted(set(
                                    inv[run.font.name].get("roles", []) + ["explicit_run"]))
        import shutil as _sh
        fc = _sh.which("fc-match")
        items, missing, substitutions = [], [], []
        for fam, item in sorted(inv.items()):
            rec = dict(item)
            rec["family"] = fam
            if fc:
                r = dk.run([fc, "-f", "%{family}|%{file}", fam], timeout=20)
                matched, _, path = (r.get("stdout") or "").partition("|")
                rec["matched_family"] = matched.strip()
                rec["font_file"] = path.strip()
                rec["installed"] = fam.strip().lower() in matched.strip().lower()
            else:
                rec["installed"] = None
            present = item.get("present_in_pdf")
            if rec.get("installed") is False or present is False:
                missing.append(rec)
                if any(str(x).startswith("theme_") for x in rec.get("roles", [])):
                    substitutions.append({
                        "family": fam, "roles": rec.get("roles"),
                        "matched": rec.get("matched_family"),
                        "present_in_pdf": present})
            items.append(rec)
        repl_chars = 0
        for rec in (self.render or {}).get("per_slide", []) or []:
            repl_chars += int(rec.get("replacement_chars") or 0)
        broken = [r for r in items
                  if r.get("installed") is False and not r.get("present_in_pdf")]
        status = "fail" if repl_chars else "pass"
        self.gate("font_substitution", status,
                  {"fonts": items,
                   "not_installed": [r["family"] for r in missing
                                     if r.get("installed") is False],
                   "export_substitutions": substitutions,
                   "replacement_chars": repl_chars,
                   "note": ("Theme/declared fonts stay in the PPTX; the PDF font list "
                            "is compared against them and every substitution is "
                            "recorded. A missing font is a warning on the theme gate, "
                            "not a silent swap."),
                   "broken_text_fonts": [r["family"] for r in broken]})

    def add(self, area, severity, message, slide=None, evidence=None):
        rec = {"area": area, "severity": severity, "message": message,
               "slide": slide}
        if evidence:
            rec["evidence"] = evidence
        self.findings.append(rec)

    def gate(self, name, status, detail):
        self.gates[name] = {"status": status, "detail": detail}

    # -------------------------------------------------------------- checks
    def check_package(self):
        n = len(self.prs.slides)
        expected = self.manifest.get("slide_count") or len(self.plan.get("slides", []))
        if self.manifest and expected != n:
            self.add("package", "error",
                     f"manifest slide_count={expected} but deck has {n} slides")
        size_out = (self.prs.slide_width / dk.EMU_IN, self.prs.slide_height / dk.EMU_IN)
        size_tpl = (self.template.slide_width / dk.EMU_IN, self.template.slide_height / dk.EMU_IN)
        if abs(size_out[0] - size_tpl[0]) > 0.01 or abs(size_out[1] - size_tpl[1]) > 0.01:
            self.add("package", "error",
                     f"slide size changed: template {size_tpl} vs output {size_out}")
        self.gate("package", "fail" if any(f["area"] == "package" and f["severity"] == "error"
                                           for f in self.findings) else "pass",
                  {"slides": n, "slide_size_in": [round(v, 3) for v in size_out],
                   "template_slide_size_in": [round(v, 3) for v in size_tpl]})

    def check_theme(self):
        tpl = sorted(t.get("sha256") for t in dk.all_theme_hashes(self.template) if t.get("sha256"))
        out = sorted(t.get("sha256") for t in dk.all_theme_hashes(self.prs) if t.get("sha256"))
        preserved = tpl == out
        if not preserved:
            self.add("theme", "error", "theme XML changed between template and output")
        colors = self.theme.get("colors", {})
        bg = colors.get("lt1") or "#FFFFFF"
        body = colors.get("dk1") or "#000000"
        accent = colors.get("accent1") or body
        ratios = {"body_on_bg": dk.contrast_ratio(body, bg),
                  "accent1_on_bg": dk.contrast_ratio(accent, bg)}
        for name, ratio in ratios.items():
            if ratio < 3.0:
                self.add("theme", "error", f"contrast {name}={ratio} below 3.0")
            elif ratio < 4.5:
                self.add("theme", "warn", f"contrast {name}={ratio} below 4.5 (body text)")
        fonts = {}
        import shutil
        fc = shutil.which("fc-match")
        for label, fam in (("major", self.major), ("minor", self.minor)):
            if fc:
                r = dk.run([fc, "-f", "%{family}|%{file}", fam], timeout=20)
                matched, _, path = (r.get("stdout") or "").partition("|")
                fonts[label] = {"requested": fam, "matched": matched.strip(),
                                "exact": fam.lower() in matched.lower(),
                                "path": path.strip()}
                if fam.lower() not in matched.lower():
                    self.add("theme", "warn",
                             f"theme {label} font {fam!r} is not installed; "
                             f"renderer will substitute {matched.strip()!r}")
            else:
                fonts[label] = {"requested": fam, "matched": None, "exact": None}
        self.gate("theme_preserved", "pass" if preserved else "fail",
                  {"theme_hashes_equal": preserved, "contrast": ratios, "fonts": fonts})

    def check_layouts_and_text(self):
        ok = True
        slide_recs = self.manifest.get("slides", [])
        tpl_layout_parts = set(self.layout_parts)
        overflows, bounds, overlaps = [], [], []
        explicit_fonts = []
        for idx, slide in enumerate(self.prs.slides, start=1):
            rec = slide_recs[idx - 1] if idx - 1 < len(slide_recs) else {}
            layout_part = dk.slide_rel_target(slide, "/slideLayout")
            if layout_part not in tpl_layout_parts:
                self.add("layout", "error",
                         f"slide {idx} uses layout {layout_part} not present in the template",
                         idx)
                ok = False
                continue
            mi, layout = self.layout_parts[layout_part]
            layout_idx = {}
            for ph in layout.placeholders:
                layout_idx[ph.placeholder_format.idx] = dk.ph_type_name(ph)
            for ph in slide.placeholders:
                sidx = ph.placeholder_format.idx
                if sidx not in layout_idx:
                    self.add("layout", "error",
                             f"slide {idx} placeholder idx={sidx} has no layout placeholder",
                             idx)
                    ok = False
                elif layout_idx[sidx] != dk.ph_type_name(ph):
                    self.add("layout", "warn",
                             f"slide {idx} placeholder idx={sidx} type changed "
                             f"{layout_idx[sidx]} -> {dk.ph_type_name(ph)}", idx)
                if (not is_meta_shape(ph)) and dk.placeholder_has_explicit_xfrm(ph):
                    self.add("layout", "warn",
                             f"slide {idx} placeholder idx={sidx} has an explicit "
                             "transform (layout position overridden)", idx)

            # slide bounds
            sw, sh = self.prs.slide_width, self.prs.slide_height
            content_shapes = []
            for shape in slide.shapes:
                if is_meta_shape(shape):
                    continue
                if shape.left is None or shape.top is None:
                    continue
                l, t, w, h = shape.left, shape.top, shape.width, shape.height
                if l < -1000 or t < -1000 or l + w > sw + 1000 or t + h > sh + 1000:
                    bounds.append({"slide": idx, "shape": shape.name,
                                   "rect_in": dk.rect_to_in(l, t, w, h)})
                if not (shape.has_text_frame and shape.text_frame.text.strip()) and not hasattr(shape, "image"):
                    continue
                content_shapes.append(shape)

            # text fit and explicit fonts
            for shape in content_shapes:
                if shape.has_text_frame:
                    self._check_text_fit(idx, slide, layout, shape, overflows)
                    explicit_fonts.extend(self._explicit_fonts(idx, shape))
                if hasattr(shape, "image"):
                    pass
            # overlaps
            for i in range(len(content_shapes)):
                for j in range(i + 1, len(content_shapes)):
                    a, b = content_shapes[i], content_shapes[j]
                    inter = self._intersection(a, b)
                    if inter <= 0:
                        continue
                    amin = (a.width or 0) * (a.height or 0)
                    bmin = (b.width or 0) * (b.height or 0)
                    smaller = max(1, min(amin, bmin))
                    frac = inter / smaller
                    if frac > 0.08:
                        a_pic = hasattr(a, "image")
                        b_pic = hasattr(b, "image")
                        severity = "error" if (a_pic != b_pic) else "warn"
                        overlaps.append({"slide": idx, "a": a.name, "b": b.name,
                                         "fraction_of_smaller": round(frac, 3),
                                         "a_type": shape_type_name(a),
                                         "b_type": shape_type_name(b)})
                        self.add("overlap", severity,
                                 f"slide {idx}: {a.name} overlaps {b.name} "
                                 f"({frac:.0%} of the smaller shape)", idx)
        for b in bounds:
            self.add("bounds", "error",
                     f"slide {b['slide']} shape {b['shape']} extends outside the slide",
                     b["slide"], b["rect_in"])
            ok = False
        for ex in explicit_fonts:
            if ex["typeface"] and not ex["typeface"].startswith("+"):
                self.add("font", "warn",
                         f"slide {ex['slide']} run uses explicit font {ex['typeface']!r} "
                         "instead of the theme font", ex["slide"])
        self.gate("layout_inheritance", "pass" if ok else "fail",
                  {"template_layout_parts": len(tpl_layout_parts),
                   "slides_checked": len(self.prs.slides)})
        self.gate("text_fit", "fail" if any(o["severity"] == "error" for o in overflows) else
                  ("warn" if overflows else "pass"),
                  {"overflow_count": len(overflows), "overflows": overflows,
                   "outside_slide": bounds})
        self.gate("no_overlap", "fail" if any(o for o in overlaps if True) and
                  any(f["area"] == "overlap" and f["severity"] == "error" for f in self.findings)
                  else ("warn" if overlaps else "pass"),
                  {"overlap_count": len(overlaps), "overlaps": overlaps})

    def _explicit_fonts(self, idx, shape):
        out = []
        if not shape.has_text_frame:
            return out
        for p in shape.text_frame.paragraphs:
            for r in p.runs:
                t = r.font.name
                if t:
                    out.append({"slide": idx, "typeface": t, "text": r.text[:30]})
        return out

    def _check_text_fit(self, idx, slide, layout, shape, overflows):
        if not shape.has_text_frame:
            return
        text = shape.text_frame.text
        if not text.strip():
            return
        try:
            w_in = (shape.width or 0) / dk.EMU_IN
            h_in = (shape.height or 0) / dk.EMU_IN
        except Exception:
            return
        if w_in <= 0 or h_in <= 0:
            return
        ph_type = dk.ph_type_name(shape) if shape.is_placeholder else "TEXT_BOX"
        base = (dk.base_level_sizes(self.prs, layout, ph_type)
                if shape.is_placeholder else {i: 18 for i in range(5)})
        total = 0.0
        detail = []
        for p in shape.text_frame.paragraphs:
            level = int(p.level or 0)
            sizes = [r.font.size.pt for r in p.runs if r.font.size is not None]
            size = max(sizes) if sizes else base.get(min(level, 4), 18)
            text_p = p.text
            lines = self.meas.wrap(text_p, max(0.4, (w_in - 0.2 - 0.24 * level)) * 72,
                                   size, self.major if ph_type in ("TITLE", "CENTER_TITLE") else self.minor)
            h = len(lines) * size * 1.18 / 72.0 + size * 0.35 / 72.0
            total += h
            detail.append({"text": text_p[:50], "size_pt": round(size, 2),
                           "lines": len(lines), "height_in": round(h, 3)})
        if total > h_in + 0.03:
            overflows.append({"slide": idx, "shape": shape.name, "ph_type": ph_type,
                              "estimated_height_in": round(total, 3),
                              "box_h_in": round(h_in, 3),
                              "paragraphs": detail,
                              "severity": "error" if total > h_in + 0.15 else "warn"})
            self.add("text_fit", "error" if total > h_in + 0.15 else "warn",
                     f"slide {idx}: {shape.name} text estimated {total:.2f}in in a "
                     f"{h_in:.2f}in box", idx)

    @staticmethod
    def _intersection(a, b):
        ax0, ay0 = a.left or 0, a.top or 0
        ax1, ay1 = ax0 + (a.width or 0), ay0 + (a.height or 0)
        bx0, by0 = b.left or 0, b.top or 0
        bx1, by1 = bx0 + (b.width or 0), by0 + (b.height or 0)
        dx = max(0, min(ax1, bx1) - max(ax0, bx0))
        dy = max(0, min(ay1, by1) - max(ay0, by0))
        return dx * dy

    def check_content(self):
        slide_recs = self.manifest.get("slides", [])
        problems = []
        for idx, slide in enumerate(self.prs.slides, start=1):
            rec = slide_recs[idx - 1] if idx - 1 < len(slide_recs) else {}
            title_shape = dk.title_placeholder(slide)
            title = title_shape.text_frame.text.strip() if title_shape is not None else ""
            role = rec.get("role", "")
            if role not in ("blank",) and not title:
                problems.append({"slide": idx, "issue": "missing title"})
                self.add("content", "error", f"slide {idx}: empty title", idx)
            if role in ("bullets", "conclusion", "table", "two_col", "references"):
                # any non-meta text shape other than the title counts as body
                # (placeholders and added fallback text boxes alike)
                body = [s for s in slide.shapes
                        if s is not title_shape and not is_meta_shape(s) and
                        s.has_text_frame and s.text_frame.text.strip()]
                tables = [s for s in slide.shapes if getattr(s, "has_table", False)]
                if not body and not tables:
                    problems.append({"slide": idx, "issue": "missing body"})
                    self.add("content", "error", f"slide {idx}: no body text", idx)
            if not slide.has_notes_slide or not slide.notes_slide.notes_text_frame.text.strip():
                self.add("content", "warn", f"slide {idx}: speaker notes are empty", idx)
            elif "[Evidence]" not in slide.notes_slide.notes_text_frame.text and role != "title":
                self.add("content", "warn", f"slide {idx}: notes have no [Evidence] block", idx)
        # evidence coverage
        plan_slides = self.plan.get("slides", [])
        covered = 0
        for i, s in enumerate(plan_slides):
            if s.get("evidence"):
                covered += 1
            else:
                self.add("evidence", "warn",
                         f"plan slide {i + 1} has no evidence locator", None)
        total = len(plan_slides) or 1
        self.gate("content_coverage",
                  "fail" if any(p["issue"].startswith("missing") for p in problems) else "pass",
                  {"plan_slides": len(plan_slides), "with_evidence": covered,
                   "coverage": round(covered / total, 3), "problems": problems})

    def check_figures(self):
        issues = 0
        records = []
        plan_figs = []
        for pit, s in enumerate(self.plan.get("slides", []), start=1):
            if s.get("figure"):
                plan_figs.append((pit, s["figure"]))
            for im in s.get("images") or []:
                plan_figs.append((pit, im))
        fignum = []
        for idx, slide in enumerate(self.prs.slides, start=1):
            pics = []
            for shape in slide.shapes:
                if hasattr(shape, "image"):
                    try:
                        px = shape.image.size
                        crop = [round(shape.crop_left, 4), round(shape.crop_right, 4),
                                round(shape.crop_top, 4), round(shape.crop_bottom, 4)]
                        w_in = (shape.width or 0) / dk.EMU_IN
                        h_in = (shape.height or 0) / dk.EMU_IN
                        native_ar = px[0] / px[1] if px[1] else None
                        disp_ar = w_in / h_in if h_in else None
                        ar_diff = abs(native_ar - disp_ar) / native_ar if native_ar else 0
                        dpi = px[0] / w_in if w_in else None
                        rec = {"slide": idx, "name": shape.name, "px": list(px),
                               "display_in": [round(w_in, 3), round(h_in, 3)],
                               "aspect_native": round(native_ar, 4),
                               "aspect_display": round(disp_ar, 4),
                               "aspect_delta": round(ar_diff, 4),
                               "crop": crop, "effective_dpi": round(dpi, 1) if dpi else None}
                        pics.append(rec)
                        records.append(rec)
                        if ar_diff > 0.01:
                            issues += 1
                            self.add("figure", "error",
                                     f"slide {idx}: picture {shape.name} aspect ratio "
                                     f"changed {native_ar:.3f}->{disp_ar:.3f}", idx)
                        if any(abs(c) > 0.0005 for c in crop):
                            issues += 1
                            self.add("figure", "error",
                                     f"slide {idx}: picture {shape.name} is cropped", idx)
                        if dpi and dpi < 100:
                            self.add("figure", "warn",
                                     f"slide {idx}: picture effective {dpi:.0f} dpi (<100)", idx)
                    except Exception as e:
                        self.add("figure", "warn", f"slide {idx}: picture unreadable: {e}", idx)
            rec = self.manifest.get("slides", [])[idx - 1] if idx - 1 < len(self.manifest.get("slides", [])) else {}
            expected = 1 if rec.get("figure_spec") else 0
            expected += len(rec.get("images_spec") or [])
            if len(pics) != expected:
                issues += 1
                self.add("figure", "error",
                         f"slide {idx}: expected {expected} picture(s), found {len(pics)}", idx)
            # caption numbers on the slide
            texts = [all_text_of_shape(s) for s in slide.shapes if s.has_text_frame]
            joined = "\n".join(texts)
            for m in re.finditer(r"(Figure|Table)\s+([0-9]+[A-Za-z]?)", joined):
                fignum.append({"slide": idx, "kind": m.group(1), "number": m.group(2)})
        # sequence by kind
        for kind in ("Figure", "Table"):
            seen = [f for f in fignum if f["kind"] == kind]
            # unique per slide
            uniq = []
            for s in seen:
                if not any(u["number"] == s["number"] and u["slide"] == s["slide"] for u in uniq):
                    uniq.append(s)
            nums = [int(re.sub(r"[^0-9]", "", u["number"]) or 0) for u in uniq]
            if nums and nums != list(range(1, len(nums) + 1)):
                self.add("figure", "warn",
                         f"{kind} numbering is not sequential in reading order: {nums}")
        # caption text vs source
        if self.source_index:
            src_caps = {}
            for src in self.source_index.get("sources", []):
                for c in src.get("captions", []):
                    src_caps.setdefault((c["kind"], c["number"]), c["text"])
            for pit, fig in plan_figs:
                kind = "figure" if "figure" in str(fig.get("number", "Figure")).lower() else "table"
                number = str(fig.get("number", "")).strip()
                cap = str(fig.get("caption", "")).strip()
                if not cap:
                    self.add("figure", "warn", f"plan slide {pit}: figure has no caption text")
                    continue
                src = src_caps.get((kind, number))
                if src is None:
                    self.add("figure", "warn",
                             f"plan slide {pit}: {number} not found in source captions", None)
                    continue
                a = norm(re.sub(r"^(Figure|Table)\s*[0-9A-Za-z]+[.:\s]*", "", cap))
                b = norm(re.sub(r"^(Figure|Table)\s*[0-9A-Za-z]+[.:\s]*", "", src))
                if a and b and a not in b and b not in a:
                    overlap = len(set(a.split()) & set(b.split())) / max(1, len(set(b.split())))
                    if overlap < 0.7:
                        self.add("figure", "error",
                                 f"slide {pit}: caption differs from the source caption "
                                 f"({overlap:.0%} token overlap)", None,
                                 {"slide_caption": cap[:160], "source_caption": src[:160]})
        self.gate("figure_integrity", "fail" if issues else "pass",
                  {"pictures": records, "issues": issues,
                   "numbers_seen": fignum[:40]})

    def check_readability(self):
        """Every slide's effective type size is at or above the readable floor.

        Body text floor comes from plan.meta.min_body_pt (default 14 pt), titles
        from min_title_pt (default 22 pt); captions, footers and any auxiliary
        text may go no lower than 9 pt. Explicit run sizes win; otherwise the
        layout/master style inherited by the placeholder decides. This is the
        check that forbids "shrink until it fits" solutions.
        """
        meta = (self.plan.get("meta", {}) or {})
        floor_body = float(meta.get("min_body_pt", 14) or 14)
        floor_title = float(meta.get("min_title_pt", 22) or 22)
        floor_aux = 9.0
        violations, per_slide = [], []
        for idx, slide in enumerate(self.prs.slides, start=1):
            layout = slide.slide_layout
            slide_min = {"slide": idx, "body": None, "title": None, "aux": None}
            for shape in slide.shapes:
                if not shape.has_text_frame:
                    continue
                text = shape.text_frame.text
                if not text.strip():
                    continue
                ph_type = dk.ph_type_name(shape) if shape.is_placeholder else "TEXT_BOX"
                base = (dk.base_level_sizes(self.prs, layout, ph_type)
                        if shape.is_placeholder else {i: 18 for i in range(5)})
                for p in shape.text_frame.paragraphs:
                    if not p.text.strip():
                        continue
                    level = min(int(p.level or 0), 4)
                    sizes = [r.font.size.pt for r in p.runs
                             if r.font.size is not None]
                    size = max(sizes) if sizes else base.get(level)
                    if size is None:
                        size = base.get(0, 18)
                    size = float(size)
                    if ph_type in ("TITLE", "CENTER_TITLE"):
                        kind, floor = "title", floor_title
                    elif ph_type in ("SUBTITLE", "FOOTER", "SLIDE_NUMBER", "DATE"):
                        kind, floor = "aux", floor_aux
                    elif ph_type in dk.CONTENT_TYPES:
                        kind, floor = "body", floor_body
                    else:
                        kind, floor = "aux", floor_aux
                    if slide_min[kind] is None or size < slide_min[kind]:
                        slide_min[kind] = round(size, 2)
                    if size < floor - 0.01:
                        violations.append({
                            "slide": idx, "shape": shape.name, "kind": kind,
                            "size_pt": round(size, 2), "floor_pt": floor,
                            "text": p.text[:60]})
                        self.add("readability", "error",
                                 f"slide {idx}: {kind} text at {size:.1f}pt is below "
                                 f"the {floor:.0f}pt floor", idx)
            per_slide.append(slide_min)
        self.gate("readability", "fail" if violations else "pass",
                  {"body_floor_pt": floor_body, "title_floor_pt": floor_title,
                   "aux_floor_pt": floor_aux, "violations": violations,
                   "per_slide_min_pt": per_slide})

    def check_batch(self):
        problems = []
        footer = (self.plan.get("meta", {}) or {}).get("footer", "")
        page_numbers = (self.plan.get("meta", {}) or {}).get("page_numbers", True)
        slide_recs = self.manifest.get("slides", [])
        for idx, slide in enumerate(self.prs.slides, start=1):
            rec = slide_recs[idx - 1] if idx - 1 < len(slide_recs) else {}
            if rec.get("role") == "title":
                continue
            texts = [all_text_of_shape(s) for s in slide.shapes if s.has_text_frame]
            if footer and not any(footer in t for t in texts):
                problems.append({"slide": idx, "issue": "footer missing"})
                self.add("batch", "warn", f"slide {idx}: footer text missing", idx)
            if page_numbers:
                has_num = False
                ph = dk.find_slide_placeholder(slide, "SLIDE_NUMBER")
                if ph is not None:
                    xml = ph._element.xml
                    if 'type="slidenum"' in xml or str(idx) in ph.text_frame.text:
                        has_num = True
                if not has_num and str(idx) in " ".join(texts):
                    has_num = True
                if not has_num:
                    problems.append({"slide": idx, "issue": "page number missing"})
                    self.add("batch", "warn", f"slide {idx}: page number missing", idx)
        # title geometry by layout
        groups = {}
        for idx, slide in enumerate(self.prs.slides, start=1):
            layout_part = dk.slide_rel_target(slide, "/slideLayout")
            t = dk.title_placeholder(slide)
            if t is None:
                continue
            key = (layout_part, round(t.left or 0), round(t.top or 0),
                   round(t.width or 0), round(t.height or 0))
            groups.setdefault(layout_part, set()).add(key[1:])
        for layout_part, geoms in groups.items():
            if len(geoms) > 1:
                self.add("batch", "warn",
                         f"title geometry differs across slides using {layout_part}: {sorted(geoms)}")
        # footer text equality, page-number values, title/body geometry + fonts
        rows = []
        footer_texts = {}
        title_sizes = {}
        body_rects = {}
        bad_numbers = []
        for idx, slide in enumerate(self.prs.slides, start=1):
            rec = slide_recs[idx - 1] if idx - 1 < len(slide_recs) else {}
            row = {"slide": idx, "role": rec.get("role")}
            ftext = ""
            for sh in slide.shapes:
                try:
                    if sh.is_placeholder and dk.ph_type_name(sh) == "FOOTER":
                        ftext = sh.text_frame.text.strip()
                        break
                except Exception:
                    continue
            if ftext:
                footer_texts.setdefault(ftext, []).append(idx)
            row["footer"] = ftext
            num_text = ""
            for sh in slide.shapes:
                try:
                    if sh.is_placeholder and dk.ph_type_name(sh) == "SLIDE_NUMBER":
                        num_text = sh.text_frame.text.strip()
                        break
                except Exception:
                    continue
            row["page_number"] = num_text
            if page_numbers and rec.get("role") != "title":
                if not num_text or num_text != str(idx):
                    bad_numbers.append({"slide": idx, "found": num_text,
                                        "expected": str(idx)})
            layout_part = dk.slide_rel_target(slide, "/slideLayout")
            t = dk.title_placeholder(slide)
            if t is not None:
                sizes = [r.font.size.pt for p in t.text_frame.paragraphs
                         for r in p.runs if r.font.size is not None]
                if sizes:
                    title_sizes.setdefault(layout_part, set()).add(round(max(sizes), 1))
                row["title_rect_in"] = dk.rect_to_in(t.left, t.top, t.width, t.height)
            body = [b for b in dk.content_placeholders(slide)
                    if b.text_frame.text.strip()]
            if body:
                b = body[0]
                row["body_rect_in"] = dk.rect_to_in(b.left, b.top, b.width, b.height)
                body_rects.setdefault(layout_part, set()).add(
                    tuple(round(v, 2) for v in row["body_rect_in"]))
            # margins: text/picture/table shapes must not hug the slide edge
            sw, sh_ = self.prs.slide_width / dk.EMU_IN, self.prs.slide_height / dk.EMU_IN
            tight = []
            for shape in slide.shapes:
                if is_meta_shape(shape):
                    continue
                if not (getattr(shape, "has_text_frame", False)
                        or getattr(shape, "has_table", False)
                        or hasattr(shape, "image")):
                    continue
                if shape.left is None or shape.top is None:
                    continue
                l, t_, w, h = (shape.left / dk.EMU_IN, shape.top / dk.EMU_IN,
                               (shape.width or 0) / dk.EMU_IN,
                               (shape.height or 0) / dk.EMU_IN)
                if l < 0.12 or t_ < 0.08 or l + w > sw - 0.12 or t_ + h > sh_ - 0.08:
                    tight.append(shape.name)
            if tight:
                row["edge_tight"] = tight
                problems.append({"slide": idx, "issue": "content closer than 0.12in to "
                                                       "the slide edge: " + ", ".join(tight[:3])})
                self.add("batch", "warn",
                         f"slide {idx}: content closer than 0.12in to the slide edge", idx)
            rows.append(row)
        if len(footer_texts) > 1:
            problems.append({"issue": "footer text differs across slides",
                             "variants": {k[:40]: v[:6] for k, v in footer_texts.items()}})
            self.add("batch", "warn", "footer text differs across slides")
        if bad_numbers:
            self.add("batch", "error",
                     f"{len(bad_numbers)} slide(s) have a missing or wrong page number")
            for b in bad_numbers[:8]:
                problems.append({"slide": b["slide"], "issue":
                                 f"page number {b['found']!r} != {b['expected']}"})
        for layout_part, sizes in title_sizes.items():
            if len(sizes) > 1:
                problems.append({"issue": f"title font sizes differ within {layout_part}: "
                                          f"{sorted(sizes)}"})
                self.add("batch", "warn",
                         f"title font size differs across slides on {layout_part}: "
                         f"{sorted(sizes)}")
        for layout_part, rects in body_rects.items():
            if len(rects) > 1:
                problems.append({"issue": f"body geometry differs within {layout_part}"})
                self.add("batch", "warn",
                         f"body placeholder geometry differs across slides on "
                         f"{layout_part}")
        roles = [r.get("role") for r in slide_recs]
        if roles and roles[0] != "title":
            self.add("batch", "warn", "deck does not start with a title/cover slide")
            problems.append({"issue": "first slide role is not title"})
        if roles and roles[-1] not in ("conclusion", "references"):
            self.add("batch", "warn",
                     "deck does not end with a conclusion/references slide")
        has_fail = bool(bad_numbers)
        self.gate("batch_consistency", "fail" if has_fail else
                  ("warn" if problems else "pass"),
                  {"issues": problems, "footer": footer, "page_numbers": page_numbers,
                   "footer_variants": {k[:60]: v for k, v in footer_texts.items()},
                   "page_number_errors": bad_numbers, "per_slide": rows})

    def check_grounding(self):
        has_source = bool(self.source_index and any(
            norm(s.get("full_text", "")) for s in self.source_index.get("sources", [])))
        if not has_source:
            self.gate("grounding", "warn",
                      {"available": False,
                       "reason": "no indexed source text (starting-deck-only or empty index)"})
            self.add("grounding", "warn",
                     "source text unavailable; numeric grounding not verified "
                     "(starting-deck content must be checked by the author)")
            return
        full = "\n".join(s.get("full_text", "") for s in self.source_index.get("sources", []))
        full_norm = norm(full)
        full_numbers = num_tokens(full_norm)
        srcs = self.source_index.get("sources", [])
        primary = next((s for s in srcs
                        if "paper" in Path(s.get("path", "")).name.lower()), None)
        primary = primary or (srcs[0] if srcs else {"pages": []})
        page_text = {}
        for pg in primary.get("pages", []):
            page_text[int(pg.get("page", 0))] = norm(pg.get("text", ""))
        # Evidence quotes must be verbatim on the cited page, not merely somewhere
        # in the document.  A wrong-page quote is an unresolved locator.
        quote_issues = 0
        for i, s in enumerate(self.plan.get("slides", []), start=1):
            for ev in s.get("evidence") or []:
                if not isinstance(ev, dict):
                    continue
                ref = str(ev.get("ref") or ev.get("source") or "")
                quote = str(ev.get("quote") or "")
                m = PAGE_REF_RE.search(ref)
                if m:
                    pno = int(m.group(1))
                    if pno not in page_text:
                        self.add("grounding", "warn",
                                 f"plan slide {i}: evidence page {pno} does not exist", None)
                        quote_issues += 1
                if quote:
                    q = norm(quote)
                    if q and q not in full_norm:
                        quote_issues += 1
                        self.add("grounding", "warn",
                                 f"plan slide {i}: evidence quote is not verbatim in the "
                                 "source; verify before presenting", None,
                                 {"quote": quote[:120]})
                    elif m and q not in page_text.get(int(m.group(1)), ""):
                        quote_issues += 1
                        self.add("grounding", "warn",
                                 f"plan slide {i}: quote found in source but not on cited "
                                 f"page {m.group(1)}", None, {"quote": quote[:120]})
        # Numeric grounding uses complete numeric tokens, so 0.8 does not match
        # 0.82 and 2 does not match 12.  When a slide cites pages, its numbers
        # must occur on at least one cited page; the full-document fallback is
        # only for slides without a page locator.  No small-number exemption is
        # applied: invented values 1..10 are scientific content too.
        slide_recs = self.manifest.get("slides", [])
        plan_slides = self.plan.get("slides", []) or []
        ungrounded = []
        for idx, slide in enumerate(self.prs.slides, start=1):
            rec = slide_recs[idx - 1] if idx - 1 < len(slide_recs) else {}
            pi = rec.get("plan_index")
            ps = (plan_slides[pi - 1]
                  if isinstance(pi, int) and 0 < pi <= len(plan_slides)
                  else plan_slides[idx - 1] if idx - 1 < len(plan_slides) else {})
            chunks = []
            for shape in slide.shapes:
                if is_meta_shape(shape):
                    continue
                if shape.name == "ClaimTrace Page Number":
                    continue
                if (not shape.is_placeholder and
                        "added_page_number_textbox" in (rec.get("footer_method") or []) and
                        all_text_of_shape(shape).strip() == str(idx)):
                    continue
                if shape.has_text_frame:
                    chunks.append(all_text_of_shape(shape))
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        for cell in row.cells:
                            chunks.append(cell.text)
            cited_pages = set()
            for ev in ps.get("evidence") or []:
                if isinstance(ev, dict):
                    m = PAGE_REF_RE.search(str(ev.get("ref") or ev.get("source") or ""))
                    if m:
                        cited_pages.add(int(m.group(1)))
            fig = ps.get("figure") or {}
            if isinstance(fig, dict):
                m = PAGE_REF_RE.search(str(fig.get("ref") or fig.get("source") or ""))
                if m:
                    cited_pages.add(int(m.group(1)))
            cited_pages = sorted(cited_pages)
            scope = ("\n".join(page_text.get(p, "") for p in cited_pages)
                     if cited_pages else full_norm)
            scope_numbers = num_tokens(scope)
            text = "\n".join(chunks)
            for tok in sorted(num_tokens(text)):
                if tok and tok not in scope_numbers:
                    item = {"slide": idx, "number": tok,
                            "cited_pages": cited_pages,
                            "found_elsewhere_in_source": tok in full_numbers}
                    ungrounded.append(item)
        for u in ungrounded:
            if u["cited_pages"] and u["found_elsewhere_in_source"]:
                msg = (f"slide {u['slide']}: number {u['number']} is not on cited "
                       f"page(s) {u['cited_pages']}")
            else:
                msg = f"slide {u['slide']}: number {u['number']} not found in the source"
            self.add("grounding", "error", msg, u["slide"],
                     {"cited_pages": u["cited_pages"],
                      "found_elsewhere_in_source": u["found_elsewhere_in_source"]})
        self.gate("grounding", "fail" if ungrounded else
                  ("warn" if quote_issues else "pass"),
                  {"available": True, "ungrounded_numbers": ungrounded,
                   "quote_issues": quote_issues,
                   "matching": "exact numeric tokens scoped to cited page(s) when available"})

    def check_render(self):
        if not self.render:
            self.gate("export_render", "warn",
                      {"available": False, "reason": "no render_report.json supplied"})
            return
        status = self.render.get("status")
        gate_status = ("pass" if status == "ok" else
                       "warn" if status == "degraded" else "fail")
        self.gate("export_render", gate_status,
                  {"status": status, "pdf": self.render.get("pdf"),
                   "renderer": self.render.get("renderer"),
                   "pages": self.render.get("page_count"),
                   "expected_pages": len(self.prs.slides),
                   "fonts": self.render.get("fonts"),
                   "substitutions": self.render.get("substitutions"),
                   "font_substitutions": self.render.get("font_substitutions"),
                   "per_slide_issues": self.render.get("issue_count", 0)})
        for issue in self.render.get("issues", []):
            self.add("render", issue.get("severity", "warn"),
                     f"render slide {issue.get('slide')}: {issue.get('message')}",
                     issue.get("slide"))
        # independent per-shape overflow check read back from the PDF
        errs, warns, missing_boxes, not_located, total = [], [], [], 0, 0
        for rec in self.render.get("per_slide", []) or []:
            for chk in rec.get("text_bbox_checks", []) or []:
                total += 1
                st = chk.get("status")
                if st == "error":
                    errs.append({"slide": rec.get("slide"), **{k: chk.get(k) for k in
                                 ("name", "text", "overflow_pt", "target_pt", "bbox")}})
                elif st == "warn":
                    warns.append({"slide": rec.get("slide"), **{k: chk.get(k) for k in
                                   ("name", "text", "overflow_pt")}})
                elif st == "not_located":
                    not_located += 1
                    missing_boxes.append({"slide": rec.get("slide"),
                                          "name": chk.get("name"),
                                          "text": chk.get("text")})
        overflow_status = ("fail" if errs or not_located else
                           "warn" if warns or total == 0 else "pass")
        self.gate("overflow_render", overflow_status,
                  {"shape_boxes_checked": total, "errors": errs, "warnings": warns,
                   "not_located": not_located, "not_located_boxes": missing_boxes,
                   "note": "PDF text bboxes are compared with the shape rectangles "
                           "from the saved PPTX; >6pt outside is a warning, >14pt an error. "
                           "An expected box that cannot be located fails verification."})

    # ------------------------------------------- editorial quality (v2 gates)
    def _slide_texts(self, slide):
        chunks = []
        for shape in slide.shapes:
            if is_meta_shape(shape):
                continue
            if shape.has_text_frame and shape.text_frame.text.strip():
                chunks.append(shape.text_frame.text)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    for cell in row.cells:
                        if cell.text.strip():
                            chunks.append(cell.text)
        return chunks

    def _find_takeaway(self, slide, planned):
        """Return the takeaway text actually rendered on the slide (or '')."""
        want = ql.content_tokens(planned)
        for shape in slide.shapes:
            if not shape.has_text_frame or is_meta_shape(shape):
                continue
            text = shape.text_frame.text.strip()
            if not text:
                continue
            low = text.lower()
            if low.startswith(("bottom line:", "so what:", "takeaway:", "结论：",
                               "结论:", "要点：", "要点:")):
                return text.split(":", 1)[-1].strip() if ":" in text else text
            if want:
                got = ql.content_tokens(text)
                if got and len(want & got) / len(want) >= 0.7:
                    return text
        return ""

    def check_budget(self):
        """Deck must respect the case's fixed slide budget (continuations included)."""
        meta = self.plan.get("meta", {}) or {}
        limit = meta.get("slide_limit") or meta.get("slide_count")
        n = len(self.prs.slides)
        detail = {"slides": n, "planned_limit": limit}
        if not limit:
            self.gate("slide_budget", "pass", detail)
            return
        try:
            limit_i = int(limit)
        except (TypeError, ValueError):
            self.gate("slide_budget", "warn", detail)
            return
        if n > limit_i:
            self.add("budget", "error",
                     f"deck has {n} slides but the case budget is {limit_i} "
                     "(continuation slides count against the limit)")
            self.gate("slide_budget", "fail", detail)
        elif n < max(1, limit_i - 1):
            self.add("budget", "warn",
                     f"deck has {n} slides, below the requested {limit_i}")
            self.gate("slide_budget", "warn", detail)
        else:
            self.gate("slide_budget", "pass", detail)

    def check_slide_quality(self):
        """The four editorial non-negotiables, per slide, with overflow evidence."""
        plan_slides = self.plan.get("slides", []) or []
        recs = self.manifest.get("slides", []) or []
        sec_norms = ql.section_headings(self.source_index)
        src_text = ql.source_text_for(self.source_index)
        text_fit = (self.gates.get("text_fit", {}) or {}).get("detail", {}) or {}
        overflows = text_fit.get("overflows") or []
        readability = (self.gates.get("readability", {}) or {}).get("detail", {}) or {}
        read_min = readability.get("per_slide_min_pt") or []
        read_viol = readability.get("violations") or []
        render_slides = {}
        if self.render:
            for rec in self.render.get("per_slide") or []:
                render_slides[int(rec.get("slide", 0))] = rec

        per = {}
        claim_fail = claim_warn = 0
        notes_fail = notes_warn = 0
        fig_fail = fig_warn = 0
        fig_total = 0
        for idx, slide in enumerate(self.prs.slides, start=1):
            rec = recs[idx - 1] if idx - 1 < len(recs) else {}
            pi = rec.get("plan_index")
            ps = (plan_slides[pi - 1]
                  if isinstance(pi, int) and 0 < pi <= len(plan_slides)
                  else plan_slides[idx - 1] if idx - 1 < len(plan_slides) else {})
            role = rec.get("role") or ps.get("role") or ""
            title_shape = dk.title_placeholder(slide)
            title = (title_shape.text_frame.text.strip()
                     if title_shape is not None else str(rec.get("title") or ""))
            body_text = "\n".join(self._slide_texts(slide))

            c_status, c_reasons = ql.classify_claim(title, role, sec_norms)
            if c_status == "fail":
                claim_fail += 1
                self.add("claim", "error",
                         f"slide {idx}: title is not a claim: {'; '.join(c_reasons)}", idx)
            elif c_status == "warn":
                claim_warn += 1
                self.add("claim", "warn",
                         f"slide {idx}: weak claim signal: {'; '.join(c_reasons)}", idx)

            raw_notes = (slide.notes_slide.notes_text_frame.text
                         if slide.has_notes_slide else "")
            talk, _take, _ev = ql.split_notes(raw_notes)
            n_status, n_reasons, n_metrics = ql.notes_verdict(talk, body_text)
            if n_status == "fail":
                notes_fail += 1
                self.add("notes", "error",
                         f"slide {idx}: {'; '.join(n_reasons)}", idx)
            elif n_status == "warn":
                notes_warn += 1
                self.add("notes", "warn",
                         f"slide {idx}: {'; '.join(n_reasons)}", idx)

            fig_status, fig_reasons, fig_metrics, fig_meta = "n/a", [], {}, None
            fig = ps.get("figure") if isinstance(ps.get("figure"), dict) else None
            table = ps.get("table") if isinstance(ps.get("table"), dict) else None
            if role == "figure" or fig:
                fig_total += 1
                num_raw = str((fig or {}).get("number") or "").strip()
                number = re.sub(r"^(figure|fig\.?|图)\s*", "", num_raw, flags=re.I).strip()
                caption = str((fig or {}).get("caption") or "")
                planned = str(ps.get("takeaway") or "")
                rendered = self._find_takeaway(slide, planned)
                fig_status, fig_reasons, fig_metrics = ql.figure_link_verdict(
                    rendered or planned, caption, src_text, title, number,
                    have_source=bool(src_text))
                if planned and not rendered:
                    fig_status = "fail"
                    fig_reasons = list(fig_reasons) + [
                        "conclusion is in the plan but is not rendered on the slide"]
                if not planned:
                    fig_status = "fail"
                    fig_reasons = list(fig_reasons) + ["plan has no takeaway for this figure"]
                fig_meta = {"kind": "figure", "number": num_raw or None,
                            "caption": caption[:160], "rendered": bool(rendered)}
            elif role == "table" and table:
                fig_total += 1
                caption = str(table.get("caption") or "")
                mnum = re.search(r"(?:table|表)\s*([0-9]+[a-z]?)", caption, re.I)
                number = mnum.group(1) if mnum else ""
                planned = str(ps.get("takeaway") or "")
                rendered = self._find_takeaway(slide, planned)
                fig_status, fig_reasons, fig_metrics = ql.figure_link_verdict(
                    rendered or planned, caption, src_text, title, number,
                    have_source=bool(src_text))
                if planned and not rendered:
                    fig_status = "fail"
                    fig_reasons = list(fig_reasons) + [
                        "conclusion is in the plan but is not rendered on the slide"]
                if not planned:
                    fig_status = "fail"
                    fig_reasons = list(fig_reasons) + ["plan has no takeaway for this table"]
                fig_meta = {"kind": "table", "number": number or None,
                            "caption": caption[:160], "rendered": bool(rendered)}
            if fig_status == "fail" and not src_text:
                # starting-deck mode: there is no paper page to bind the
                # conclusion to, so an unbound takeaway is an author-review
                # warning rather than a hard failure.
                fig_status = "warn"
                fig_reasons = list(fig_reasons) + [
                    "starting-deck mode: no source page available to bind the "
                    "conclusion; author review required"]
            if fig_status == "fail":
                fig_fail += 1
                self.add("figure_conclusion", "error",
                         f"slide {idx}: {'; '.join(fig_reasons)}", idx)
            elif fig_status == "warn":
                fig_warn += 1
                self.add("figure_conclusion", "warn",
                         f"slide {idx}: {'; '.join(fig_reasons)}", idx)

            # per-slide overflow evidence
            ov = [o for o in overflows if int(o.get("slide", 0)) == idx]
            if any(o.get("severity") == "error" for o in ov):
                tf_status = "fail"
            elif ov:
                tf_status = "warn"
            else:
                tf_status = "pass"
            rd = read_min[idx - 1] if idx - 1 < len(read_min) else {}
            rv = [v for v in read_viol if int(v.get("slide", 0)) == idx]
            rd_status = "fail" if rv else "pass"
            rrec = render_slides.get(idx) or {}
            if self.render:
                if rrec.get("missing_text"):
                    r_status = "fail"
                elif rrec.get("replacement_chars"):
                    r_status = "warn"
                else:
                    r_status = "pass" if self.render.get("status") in ("ok", "degraded") else "warn"
            else:
                r_status = "not_run"
            statuses = [s for s in (c_status, n_status,
                                    fig_status if fig_status != "n/a" else "pass",
                                    tf_status, rd_status) if s in ("pass", "warn", "fail")]
            overall = ("fail" if "fail" in statuses else
                       "warn" if "warn" in statuses else "pass")
            per[idx] = {
                "slide": idx, "title": title, "role": role, "layout": rec.get("layout"),
                "claim": {"status": c_status, "reasons": c_reasons},
                "notes": {"status": n_status, "reasons": n_reasons,
                          "metrics": n_metrics},
                "figure_link": ({"status": fig_status, "reasons": fig_reasons,
                                 "metrics": fig_metrics, **fig_meta}
                                if fig_meta else None),
                "text_fit": {"status": tf_status, "overflows": ov},
                "readability": {"status": rd_status,
                                "min_pt": rd, "violations": rv},
                "render": {"status": r_status,
                           "missing_text": rrec.get("missing_text"),
                           "pictures": len(rrec.get("pictures") or []),
                           "preview": rrec.get("preview")},
                "overall": overall,
            }
        # Repeated claims on non-concluding pages usually mean that a figure and
        # a prose result slide were both generated from the same sentence.
        seen_claims = {}
        duplicate_claims = []
        for idx in sorted(per):
            role = per[idx]["role"]
            if role in ("title", "conclusion", "references", "blank"):
                continue
            key = ql.norm_key(per[idx]["title"])
            if not key:
                continue
            if key in seen_claims:
                first = seen_claims[key]
                reason = f"duplicates the claim title on slide {first}"
                claim = per[idx]["claim"]
                if claim["status"] == "pass":
                    claim["status"] = "warn"
                    claim_warn += 1
                claim["reasons"] = list(claim.get("reasons") or []) + [reason]
                if per[idx]["overall"] == "pass":
                    per[idx]["overall"] = "warn"
                duplicate_claims.append({"slide": idx, "first_slide": first,
                                         "title": per[idx]["title"]})
                self.add("claim", "warn", f"slide {idx}: {reason}", idx)
            else:
                seen_claims[key] = idx
        content_slides = sum(1 for p in per.values()
                             if p["role"] not in ("title", "references", "blank"))
        self.gate("claim_per_slide",
                  "fail" if claim_fail else ("warn" if claim_warn else "pass"),
                  {"content_slides": content_slides, "fail": claim_fail,
                   "warn": claim_warn, "duplicates": duplicate_claims,
                   "slides": {k: v["claim"] for k, v in per.items()
                              if v["claim"]["status"] != "pass"}})
        self.gate("notes_distinct",
                  "fail" if notes_fail else ("warn" if notes_warn else "pass"),
                  {"fail": notes_fail, "warn": notes_warn,
                   "slides": {k: v["notes"] for k, v in per.items()
                              if v["notes"]["status"] != "pass"}})
        self.gate("figure_conclusion",
                  "fail" if fig_fail else ("warn" if fig_warn else "pass"),
                  {"figure_and_table_slides": fig_total, "fail": fig_fail,
                   "warn": fig_warn,
                   "slides": {k: v["figure_link"] for k, v in per.items()
                              if v["figure_link"] and
                              v["figure_link"].get("status") != "pass"}})
        self.per_slide_checks = per

    def run(self):
        self.check_package()
        self.check_theme()
        self.check_layouts_and_text()
        self.check_inheritance()
        self.check_fonts()
        self.check_content()
        self.check_figures()
        self.check_readability()
        self.check_batch()
        self.check_grounding()
        self.check_render()
        self.check_budget()
        self.check_slide_quality()
        fail = any(g["status"] == "fail" for g in self.gates.values())
        warn = any(g["status"] == "warn" for g in self.gates.values())
        status = "failed" if fail else ("partial" if warn else "success")
        out = {
            "case_id": self.plan.get("case_id"),
            "generated_utc": dk.now_iso(),
            "status": status,
            "gates": self.gates,
            "inheritance": self.inheritance,
            "findings": self.findings,
            "counts": {"errors": sum(1 for f in self.findings if f["severity"] == "error"),
                       "warnings": sum(1 for f in self.findings if f["severity"] == "warn")},
            "slide_quality": {
                "slide_count": len(self.per_slide_checks),
                "per_slide": [self.per_slide_checks[k]
                              for k in sorted(self.per_slide_checks)],
                "summary": {
                    "slides_with_failure": [k for k, v in self.per_slide_checks.items()
                                            if v["overall"] == "fail"],
                    "slides_with_warning": [k for k, v in self.per_slide_checks.items()
                                            if v["overall"] == "warn"],
                    "overflow_slides": [k for k, v in self.per_slide_checks.items()
                                        if v["text_fit"]["status"] != "pass"],
                    "claim_fail_slides": [k for k, v in self.per_slide_checks.items()
                                          if v["claim"]["status"] == "fail"],
                    "notes_fail_slides": [k for k, v in self.per_slide_checks.items()
                                          if v["notes"]["status"] == "fail"],
                    "figure_link_fail_slides": [
                        k for k, v in self.per_slide_checks.items()
                        if v["figure_link"] and
                        v["figure_link"].get("status") == "fail"],
                },
            },
            "files": {"pptx": self.args.pptx, "template": self.args.template,
                      "plan": self.args.plan, "manifest": self.args.manifest},
            "limitations": [] if self.source_index else
            ["no source index: numeric/quote grounding not verified"],
        }
        dk.jdump(self.args.out, out)
        md = [f"# Deck audit — {out['case_id']}", "",
              f"Status: **{status}** · errors {out['counts']['errors']} · "
              f"warnings {out['counts']['warnings']}", "", "## Gates", ""]
        for name, g in self.gates.items():
            md.append(f"- **{name}**: {g['status']}")
        if self.findings:
            md += ["", "## Findings", ""]
            for f in self.findings[:80]:
                slide = f" (slide {f['slide']})" if f.get("slide") else ""
                md.append(f"- `{f['severity']}` **{f['area']}**{slide}: {f['message']}")
        if self.args.md_out:
            Path(self.args.md_out).write_text("\n".join(md) + "\n", encoding="utf-8")
        print(f"audit {status}: errors={out['counts']['errors']} "
              f"warnings={out['counts']['warnings']} -> {self.args.out}")
        return 0 if status != "failed" else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--template", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--build-log", default=None)
    ap.add_argument("--source-index", default=None)
    ap.add_argument("--render-report", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--md-out", default=None)
    ap.add_argument("--work", default="work")
    args = ap.parse_args()
    aud = Auditor(args)
    sys.exit(aud.run())


if __name__ == "__main__":
    main()
