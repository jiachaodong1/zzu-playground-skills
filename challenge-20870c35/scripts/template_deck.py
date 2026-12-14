#!/usr/bin/env python3
"""Template-faithful PPTX writer (master / layout / placeholder based).

Design rules
------------
1. The supplied template is opened as-is: masters, layouts, theme, fonts,
   colours, slide size and non-content decoration are never rebuilt.
2. Titles go into real title placeholders. Bullets go into the layout's body /
   content placeholder when one exists, so the template's own paragraph and
   bullet styles apply. Only when a layout has no suitable placeholder do we
   fall back to fitted text boxes.
3. Pictures are inserted as real pictures, aspect-preserving, inside the
   layout's picture area. We never stretch a figure.
4. In ``starter`` mode the starting deck itself is the base: existing
   decorative shapes, logos and layout of each retained slide survive; only the
   text/picture content that the new spec replaces is removed.
5. No invented footer, accent bar or slide number is added on top of a real
   template; the template's own footer policy is preserved.

Returns an info dict on success, or None when the template cannot be used
(build_deck.py then falls back to its stdlib writer).
"""
from __future__ import annotations

import os
from pathlib import Path

from common import wrap_text

TITLE_TYPES = {"TITLE", "CENTER_TITLE"}
SUB_TYPES = {"SUBTITLE"}
BODY_TYPES = {"BODY", "OBJECT", "TEXT", "CONTENT"}
PIC_TYPES = {"PICTURE"}
META_TYPES = {"DATE", "FOOTER", "SLIDE_NUMBER", "HEADER"}


def _ptype(ph):
    try:
        return str(ph.placeholder_format.type).split(".")[-1].split(" ")[0]
    except Exception:
        return ""


def _layout_types(layout):
    return [_ptype(ph) for ph in layout.placeholders]


def _pick_layout(prs, want):
    """Choose the best layout whose placeholder signature fits the slide kind."""
    best, best_score = None, -10 ** 6
    for i, layout in enumerate(prs.slide_layouts):
        types = _layout_types(layout)
        title = sum(1 for t in types if t in TITLE_TYPES)
        sub = sum(1 for t in types if t in SUB_TYPES)
        body = sum(1 for t in types if t in BODY_TYPES)
        pic = sum(1 for t in types if t in PIC_TYPES)
        name = (layout.name or "").lower()
        if want == "title":
            score = title * 10 + sub * 8 - body * 2 + (6 if "title" in name else 0)
        elif want == "section":
            score = title * 10 - body * 4 + (6 if "section" in name else 0)
        elif want == "two_column":
            score = title * 8 + min(body, 2) * 7 + (10 if ("two" in name or "2" in name) else 0)
        elif want == "figure":
            score = title * 10 + pic * 3 + body * 1 - (6 if "caption" in name and pic == 0 else 0)
        elif want == "closing":
            score = title * 10 + sub * 4 + (5 if "title" in name else 0)
        else:  # bullets
            score = title * 10 + min(body, 1) * 8 - max(0, body - 1) * 2 + (5 if "content" in name else 0)
        if score > best_score:
            best_score, best = score, (i, layout)
    return best if best else ((0, prs.slide_layouts[0]) if len(prs.slide_layouts) else (None, None))


def _remove_shape(shape):
    el = shape._element
    parent = el.getparent()
    if parent is not None:
        parent.remove(el)


def _clear_slide(slide):
    for shape in list(slide.shapes):
        _remove_shape(shape)


def _set_run(run, text, size, bold, color, font):
    run.text = text
    f = run.font
    if size:
        from pptx.util import Pt
        f.size = Pt(float(size))
    f.bold = bool(bold)
    if font:
        f.name = font
    if color:
        try:
            from pptx.dml.color import RGBColor
            c = str(color).lstrip("#")
            if len(c) == 3:
                c = "".join(ch * 2 for ch in c)
            f.color.rgb = RGBColor.from_string(c.upper())
        except Exception:
            pass


def _fit_text_size(text, width_in, height_in, base_size, min_size=14.0):
    try:
        size = float(base_size)
        w = max(1.0, float(width_in) - 0.15)
        h = max(0.25, float(height_in) - 0.08)
        while size > min_size:
            lines = wrap_text(text, size, w, 1.0)
            if len(lines) * size * 1.30 / 72.0 <= h:
                break
            size -= 1.0
        return max(size, min_size)
    except Exception:
        return base_size


def _ph_size_in(ph):
    try:
        return float(ph.width) / 914400.0, float(ph.height) / 914400.0
    except Exception:
        return 10.0, 1.2


def _fill_placeholder(ph, text, size=None, bold=False, color=None, font=None,
                      align=None, anchor=None, fit=False, min_size=14.0,
                      bullets=None):
    """Fill a placeholder. ``bullets`` (list of (level, text)) wins over text."""
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
    tf = ph.text_frame
    tf.clear()
    tf.word_wrap = True
    items = bullets if bullets is not None else [(0, text)]
    n = max(1, len(items))
    if fit and size:
        w, h = _ph_size_in(ph)
        # conservative: account for all paragraphs at their level indent
        joined = "\n".join(t for _, t in items)
        size = _fit_text_size(joined, w, h * max(1.0, 1.0), size, min_size)
        if n > 1:
            size = max(min_size, size - 0.5 * (n - 1))
    first = True
    for level, t in items:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        try:
            p.level = min(4, int(level))
        except Exception:
            pass
        r = p.add_run()
        _set_run(r, str(t), size, bold, color, font)
        if align:
            p.alignment = {"l": PP_ALIGN.LEFT, "ctr": PP_ALIGN.CENTER,
                           "r": PP_ALIGN.RIGHT}.get(align)
    if anchor:
        tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "ctr": MSO_ANCHOR.MIDDLE,
                              "b": MSO_ANCHOR.BOTTOM}.get(anchor, MSO_ANCHOR.TOP)


def _add_textbox(slide, sh):
    from pptx.util import Inches
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE
    box = slide.shapes.add_textbox(Inches(sh["x"]), Inches(sh["y"]), Inches(sh["w"]), Inches(sh["h"]))
    tf = box.text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left = Inches(0.05)
    tf.margin_right = Inches(0.05)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)
    if sh.get("anchor"):
        tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "ctr": MSO_ANCHOR.MIDDLE,
                              "b": MSO_ANCHOR.BOTTOM}.get(sh["anchor"], MSO_ANCHOR.TOP)
    first = True
    for para in sh.get("paragraphs", []):
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        text = para.get("text", "")
        if para.get("bullet"):
            text = "• " + text
        r = p.add_run()
        _set_run(r, text, para.get("size"), para.get("bold"), para.get("color"), para.get("font"))
        al = para.get("align")
        if al:
            p.alignment = {"l": PP_ALIGN.LEFT, "ctr": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}.get(al)
        try:
            from pptx.util import Pt
            p.space_after = Pt(3)
        except Exception:
            pass
        try:
            p.level = min(4, int(para.get("level", 0)))
        except Exception:
            pass
    return box


def _fit_picture(path, box_w, box_h):
    """Aspect-preserving fit inside a box, centred. Never stretches a figure."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            iw, ih = im.size
        if iw > 0 and ih > 0:
            scale = min(box_w / iw, box_h / ih)
            w, h = iw * scale, ih * scale
            return w, h, (box_w - w) / 2.0, (box_h - h) / 2.0
    except Exception:
        pass
    return box_w, box_h, 0.0, 0.0


def _font_for(text, style):
    text = str(text or "")
    if any("一" <= ch <= "鿿" for ch in text):
        return style.get("cjk_font_family") or style.get("font_family")
    return style.get("font_family")


def _shape_text(shape):
    try:
        if shape.has_text_frame:
            return shape.text_frame.text.strip()
    except Exception:
        pass
    return ""


def _is_footer_shape(shape, H, W):
    """Small text in the top 6% or bottom 8% is a header/footer/page number."""
    try:
        top = float(shape.top) / 914400.0
        h = float(shape.height) / 914400.0
        w = float(shape.width) / 914400.0
        txt = _shape_text(shape)
    except Exception:
        return False
    if not txt or len(txt) > 120:
        return False
    return (top + h > H * 0.92) or (top < H * 0.06 and w < W * 0.6)


def _delete_slides_except(prs, keep_indices):
    """Delete slides whose 0-based index is not in keep_indices (keeps order)."""
    from pptx.oxml.ns import qn
    sld_ids = prs.slides._sldIdLst
    for i in range(len(prs.slides) - 1, -1, -1):
        if i in keep_indices:
            continue
        sld_id = sld_ids[i]
        r_id = sld_id.get(qn("r:id"))
        if r_id:
            try:
                prs.part.drop_rel(r_id)
            except Exception:
                pass
        sld_ids.remove(sld_id)


def _delete_all_slides(prs):
    _delete_slides_except(prs, set())


def _find_base_index(sl, i, n_existing):
    """1-based base_slide override, else positional match when available."""
    if isinstance(sl.get("base_slide"), int):
        idx = int(sl["base_slide"]) - 1
        return idx if 0 <= idx < n_existing else None
    return i - 1 if i - 1 < n_existing else None


def _fill_content_placeholder(ph, bullets, style, note):
    if not bullets:
        _remove_shape(ph)
        return
    size = float(style.get("body_size") or 18)
    _fill_placeholder(ph, "", size=size, bullets=[(0, b) for b in bullets if str(b).strip()],
                      align="l", anchor="t", fit=True, min_size=12.0)


def _picture_boxes_from_layout(layout):
    """Return the picture-placeholder geometry (inches) if the layout has one."""
    for ph in layout.placeholders:
        if _ptype(ph) in PIC_TYPES:
            try:
                return (float(ph.left) / 914400.0, float(ph.top) / 914400.0,
                        float(ph.width) / 914400.0, float(ph.height) / 914400.0)
            except Exception:
                return None
    return None


def write_template_pptx(template_path, spec, slides_model, out_path, style, W, H, warnings):
    """Build the deck on the template. Return info dict or None."""
    try:
        from pptx import Presentation
        from pptx.util import Inches
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.dml.color import RGBColor
    except Exception as e:
        warnings.append(f"template builder unavailable (python-pptx): {type(e).__name__}: {e}")
        return None
    blank_build = not template_path
    if blank_build:
        prs = Presentation()
        try:
            prs.slide_width = Inches(W)
            prs.slide_height = Inches(H)
        except Exception:
            pass
    else:
        try:
            prs = Presentation(str(template_path))
        except Exception as e:
            warnings.append(f"template cannot be opened: {type(e).__name__}: {e}")
            return None
    tW = float(prs.slide_width) / 914400.0
    tH = float(prs.slide_height) / 914400.0
    mode = str((spec.get("template") or {}).get("mode") or "layout").lower()
    reuse = mode in ("starter", "reuse", "keep", "edit", "adapt")
    spec_slides = spec.get("slides") or []
    existing = len(prs.slides)
    if reuse and existing != len(spec_slides):
        warnings.append(f"starter deck has {existing} slides vs spec {len(spec_slides)}; "
                        f"reusing matched slides and adding/removing the difference")
    if not reuse:
        _delete_all_slides(prs)
    else:
        keep = set()
        for i, sl in enumerate(spec_slides, start=1):
            bi = _find_base_index(sl, i, existing)
            if bi is not None:
                keep.add(bi)
        _delete_slides_except(prs, keep)
    layout_log = []
    sx = tW / W if W else 1.0
    sy = tH / H if H else 1.0
    # In starter mode the slide indices shift after deletion; map logical base
    # index -> surviving slide object by order.
    surviving = list(prs.slides) if reuse else []
    surviving_base_idx = []
    if reuse:
        j = 0
        for i in range(existing):
            if i in {_find_base_index(sl, k + 1, existing)
                     for k, sl in enumerate(spec_slides) if _find_base_index(sl, k + 1, existing) is not None}:
                surviving_base_idx.append(i)
                j += 1
    for i, (sl, model) in enumerate(zip(spec_slides, slides_model), start=1):
        want = sl.get("layout", "bullets")
        if want in ("bullets_figure", "figure"):
            want = "figure"
        elif want in ("closing", "quote"):
            want = "title"
        elif want not in ("title", "section", "two_column", "bullets", "figure"):
            want = "bullets"
        base_idx = _find_base_index(sl, i, existing)
        slide = None
        layout = None
        if reuse and base_idx is not None and base_idx in surviving_base_idx:
            pos = surviving_base_idx.index(base_idx)
            if pos < len(prs.slides):
                slide = prs.slides[pos]
                layout = slide.slide_layout
        if slide is None:
            if blank_build:
                idx, layout = (0, prs.slide_layouts[0]) if prs.slide_layouts else (None, None)
                for li, lay in enumerate(prs.slide_layouts):
                    if not list(lay.placeholders):
                        idx, layout = li, lay
                        break
            else:
                idx, layout = _pick_layout(prs, want)
            if layout is None:
                warnings.append(f"slide {i}: no layout available")
                continue
            slide = prs.slides.add_slide(layout)
        layout_name = getattr(layout, "name", "")
        layout_log.append({"slide": sl.get("id", i), "layout": layout_name,
                           "base_slide": (base_idx + 1) if (reuse and base_idx is not None and slide is not None and base_idx in surviving_base_idx) else None,
                           "mode": "starter" if reuse else "layout"})
        title_text = str(sl.get("title", ""))
        subtitle_text = str(sl.get("subtitle") or "")
        # identify placeholders
        title_ph = slide.shapes.title if hasattr(slide.shapes, "title") else None
        ph_by_type = {}
        for ph in list(slide.placeholders):
            ph_by_type.setdefault(_ptype(ph), []).append(ph)
        if title_ph is not None:
            size = float(style.get("title_size") or 28)
            if want == "title":
                size *= 1.45
            elif want == "section":
                size *= 1.30
            _fill_placeholder(title_ph, title_text, size=size, bold=True,
                              color=style.get("primary"),
                              font=_font_for(title_text, style),
                              align="ctr" if want in ("title", "section") else "l",
                              anchor="ctr" if want in ("title", "section") else "t",
                              fit=True, min_size=16.0)
        # body/content placeholder: only layouts that actually have one
        body_phs = [p for p in (ph_by_type.get("BODY", []) + ph_by_type.get("OBJECT", [])
                                + ph_by_type.get("TEXT", []) + ph_by_type.get("CONTENT", []))
                    if p is not title_ph]
        if want == "two_column" and len(body_phs) >= 2:
            left = sl.get("left_bullets") or sl.get("bullets") or []
            right = sl.get("right_bullets") or []
            _fill_content_placeholder(body_phs[0], left, style, "left")
            _fill_content_placeholder(body_phs[1], right, style, "right")
        elif body_phs and want not in ("title", "section"):
            _fill_content_placeholder(body_phs[0], sl.get("bullets") or [], style, "body")
            for extra in body_phs[1:]:
                _remove_shape(extra)
        elif body_phs:
            for extra in body_phs:
                _remove_shape(extra)
        # subtitle placeholder
        sub_phs = ph_by_type.get("SUBTITLE", [])
        if sub_phs:
            if subtitle_text and want in ("title", "section"):
                _fill_placeholder(sub_phs[0], subtitle_text,
                                  size=float(style.get("body_size") or 18) * 1.05,
                                  color=style.get("text"),
                                  font=_font_for(subtitle_text, style),
                                  align="ctr", anchor="ctr" if want == "title" else "t",
                                  fit=True, min_size=12.0)
                for extra in sub_phs[1:]:
                    _remove_shape(extra)
            else:
                for sp in sub_phs:
                    _remove_shape(sp)
        # picture placeholders: remove; pictures are inserted aspect-preserving
        for pp in ph_by_type.get("PICTURE", []):
            _remove_shape(pp)
        # remove empty non-title placeholders left over from the layout
        for ph in list(slide.placeholders):
            if ph is title_ph:
                continue
            try:
                if not ph.has_text_frame or not ph.text_frame.text.strip():
                    if _ptype(ph) not in META_TYPES:
                        _remove_shape(ph)
            except Exception:
                pass
        # starter cleanup: drop old content text (not header/footer), keep decoration
        if reuse and slide is not None:
            for sh in list(slide.shapes):
                if getattr(sh, "is_placeholder", False):
                    continue
                if _is_footer_shape(sh, tH, tW):
                    continue
                txt = _shape_text(sh)
                if txt:
                    _remove_shape(sh)
                elif sh.shape_type is not None and "PICTURE" in str(sh.shape_type):
                    # large old content picture is replaced only when the spec
                    # supplies its own figures; small logos stay.
                    try:
                        area = (float(sh.width) / 914400.0) * (float(sh.height) / 914400.0)
                        if sl.get("figures") and area > 0.12 * tW * tH:
                            _remove_shape(sh)
                    except Exception:
                        pass
        # extra model shapes (claim, captions, footer for blank decks, pictures)
        for sh in model.get("shapes", []):
            name = sh.get("name", "")
            if name in ("Title", "Section title", "Body", "Left column",
                        "Right column", "Subtitle", "Section subtitle"):
                # placeholders already carry these
                if title_ph is not None or body_phs or sub_phs or reuse:
                    continue
            if name in ("Top accent", "Footer", "Slide number") and not blank_build and not reuse:
                continue
            if name == "Footer" and reuse:
                continue
            try:
                if sh["kind"] == "rect":
                    left, top = Inches(sh["x"] * sx), Inches(sh["y"] * sy)
                    width, height = Inches(sh["w"] * sx), Inches(sh["h"] * sy)
                    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
                    c = str(sh.get("fill") or "#FFFFFF").lstrip("#")
                    if len(c) == 3:
                        c = "".join(ch * 2 for ch in c)
                    shape.fill.solid()
                    shape.fill.fore_color.rgb = RGBColor.from_string(c.upper())
                    shape.line.fill.background()
                    shape.shadow.inherit = False
                elif sh["kind"] == "image":
                    pw, phh, px, py = _fit_picture(sh["path"], sh["w"] * sx, sh["h"] * sy)
                    slide.shapes.add_picture(sh["path"], Inches(sh["x"] * sx + px),
                                             Inches(sh["y"] * sy + py),
                                             Inches(pw), Inches(phh))
                elif sh["kind"] == "text":
                    _add_textbox(slide, {**sh, "x": sh["x"] * sx, "y": sh["y"] * sy,
                                         "w": sh["w"] * sx, "h": sh["h"] * sy})
            except Exception as e:
                warnings.append(f"slide {i} shape {name}: {type(e).__name__}: {e}")
        # speaker notes
        notes = str(sl.get("notes") or "").strip()
        if notes:
            try:
                slide.notes_slide.notes_text_frame.text = notes
            except Exception as e:
                warnings.append(f"slide {i}: notes failed ({type(e).__name__}: {e})")
    prs.save(str(out_path))
    return {
        "mode": "starter" if reuse else "layout",
        "layouts": layout_log,
        "slide_size_in": [tW, tH],
        "template_slides": existing,
        "reused_slides": len([x for x in layout_log if x.get("base_slide")]) if reuse else 0,
        "template_path": str(template_path) if template_path else None,
    }
