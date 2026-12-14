#!/usr/bin/env python3
"""Write the deck onto a supplied PPTX template (master/layout based).

The template supplies the slide master, layouts, theme colours, fonts and slide
size. Slide titles go into real title placeholders; other content is placed with
our fitted geometry so long titles/bullets are never clipped. Images are real
pictures. Speaker notes are attached to every slide.

Falls back (returns None) when python-pptx is unavailable, so build_deck.py can
use its stdlib writer instead.
"""
from __future__ import annotations

import os
from pathlib import Path

from common import wrap_text

TITLE_TYPES = {"TITLE", "CENTER_TITLE"}
SUB_TYPES = {"SUBTITLE"}
BODY_TYPES = {"BODY", "OBJECT", "TEXT"}
PIC_TYPES = {"PICTURE"}


def _ptype(ph):
    try:
        return str(ph.placeholder_format.type).split(".")[-1].split(" ")[0]
    except Exception:
        return ""


def _layout_types(layout):
    return [_ptype(ph) for ph in layout.placeholders]


def _pick_layout(prs, want):
    """Choose the first layout whose placeholder signature fits the slide kind."""
    sigs = [(i, layout, _layout_types(layout)) for i, layout in enumerate(prs.slide_layouts)]
    best = None
    best_score = -10**6
    for i, layout, types in sigs:
        title = sum(1 for t in types if t in TITLE_TYPES)
        sub = sum(1 for t in types if t in SUB_TYPES)
        body = sum(1 for t in types if t in BODY_TYPES)
        pic = sum(1 for t in types if t in PIC_TYPES)
        name = (layout.name or "").lower()
        if want == "title":
            score = title * 10 + sub * 6 - body * 2 + (5 if "title" in name else 0)
        elif want == "section":
            score = title * 10 - body * 4 - sub * 1 + (6 if "section" in name else 0)
        elif want == "two_column":
            score = title * 8 + min(body, 2) * 6 - max(0, body - 2) + (8 if "two" in name or "2" in name else 0)
        elif want == "figure":
            score = title * 8 + pic * 8 + body * 2 + (6 if "picture" in name or "figure" in name else 0)
        else:  # bullets
            score = title * 10 + min(body, 1) * 7 - max(0, body - 1) * 2 + (5 if "content" in name else 0)
        if score > best_score:
            best_score, best = score, (i, layout)
    if best:
        return best
    return (0, prs.slide_layouts[0]) if len(prs.slide_layouts) else (None, None)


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


def _fill_placeholder(ph, text, size=None, bold=False, color=None, font=None,
                      align=None, anchor=None):
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
    tf = ph.text_frame
    tf.clear()
    tf.word_wrap = True
    p = tf.paragraphs[0]
    r = p.add_run()
    _set_run(r, text, size, bold, color, font)
    if align:
        p.alignment = {"l": PP_ALIGN.LEFT, "ctr": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}.get(align)
    if anchor:
        tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "ctr": MSO_ANCHOR.MIDDLE,
                              "b": MSO_ANCHOR.BOTTOM}.get(anchor, MSO_ANCHOR.TOP)


def _add_textbox(slide, sh):
    from pptx.util import Inches, Emu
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
        p.space_after = None
        try:
            from pptx.util import Pt
            p.space_after = Pt(3)
        except Exception:
            pass
        if para.get("indent"):
            p.level = min(4, int(para.get("level", 0)))
    return box


def write_template_pptx(template_path, spec, slides_model, out_path, style, W, H, warnings):
    """Return info dict on success, or None when the template cannot be used."""
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.dml.color import RGBColor
    except Exception as e:
        warnings.append(f"template builder unavailable (python-pptx): {type(e).__name__}: {e}")
        return None
    blank_build = not template_path
    if blank_build:
        prs = Presentation()
        try:
            from pptx.util import Inches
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
    reuse = mode in ("starter", "reuse", "keep", "edit")
    existing = len(prs.slides)
    spec_slides = spec.get("slides") or []
    if reuse and existing != len(spec_slides):
        warnings.append(f"template starter deck has {existing} slides vs spec {len(spec_slides)}; "
                        f"reusing {min(existing, len(spec_slides))} and rebuilding the rest")
    if not reuse:
        # python-pptx has no public delete; remove the sldId entries and their rels
        from pptx.oxml.ns import qn
        sld_ids = prs.slides._sldIdLst
        for sld_id in list(sld_ids):
            r_id = sld_id.get(qn("r:id"))
            if r_id:
                try:
                    prs.part.drop_rel(r_id)
                except Exception:
                    pass
            sld_ids.remove(sld_id)
    layout_log = []
    # our model coordinates use W,H read from the template; scale if they differ
    sx = tW / W if W else 1.0
    sy = tH / H if H else 1.0
    for i, (sl, model) in enumerate(zip(spec_slides, slides_model), start=1):
        want = sl.get("layout", "bullets")
        if want in ("bullets_figure", "figure"):
            want = "figure"
        elif want in ("closing", "quote"):
            want = "title"
        if blank_build:
            idx, layout = (0, prs.slide_layouts[0]) if not prs.slide_layouts else (0, prs.slide_layouts[0])
            for li, lay in enumerate(prs.slide_layouts):
                if not list(lay.placeholders):
                    idx, layout = li, lay
                    break
        else:
            idx, layout = _pick_layout(prs, want)
        if reuse and i <= existing:
            slide = prs.slides[i - 1]
            _clear_slide(slide)
            layout_name = getattr(slide.slide_layout, "name", "")
        else:
            if layout is None:
                warnings.append(f"slide {i}: no layout available")
                continue
            slide = prs.slides.add_slide(layout)
            layout_name = layout.name
        layout_log.append({"slide": sl.get("id", i), "layout": layout_name})
        title_ph = slide.shapes.title if hasattr(slide.shapes, "title") else None
        title_done = False
        if title_ph is not None:
            size = style.get("title_size") or 28
            if want == "title":
                size = size * 1.55
            elif want == "section":
                size = size * 1.35
            elif want == "closing":
                size = size * 1.4
            _fill_placeholder(title_ph, str(sl.get("title", "")), size=size,
                              bold=True, color=style.get("primary"),
                              font=_font_for(sl.get("title", ""), style),
                              align="ctr" if want in ("title", "section", "closing", "quote") else "l",
                              anchor="ctr")
            title_done = True
        # fill or remove remaining placeholders so no "click to add text" is left
        subtitle_text = str(sl.get("subtitle") or "")
        filled_subtitle = False
        for ph in list(slide.placeholders):
            if ph is title_ph:
                continue
            ptype = _ptype(ph)
            if ptype in SUB_TYPES and subtitle_text and want in ("title", "section"):
                _fill_placeholder(ph, subtitle_text,
                                  size=float(style.get("body_size") or 18) * 1.1,
                                  color=style.get("text"), font=_font_for(subtitle_text, style),
                                  align="ctr", anchor="ctr" if want == "title" else "t")
                filled_subtitle = True
            elif ptype in BODY_TYPES or ptype in SUB_TYPES or ptype in PIC_TYPES:
                _remove_shape(ph)
        # add the fitted geometry from the model (skip the Title text box when the
        # layout already carries a title placeholder)
        for sh in model.get("shapes", []):
            name = sh.get("name", "")
            if title_done and name in ("Title", "Section title", "Quote", "Closing"):
                continue
            if filled_subtitle and name in ("Subtitle", "Closing subtitle", "Section subtitle"):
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
                    pw, ph, px, py = _fit_picture(sh["path"], sh["w"] * sx, sh["h"] * sy)
                    slide.shapes.add_picture(sh["path"], Inches(sh["x"] * sx + px),
                                             Inches(sh["y"] * sy + py),
                                             Inches(pw), Inches(ph))
                elif sh["kind"] == "text":
                    _add_textbox(slide, {**sh, "x": sh["x"] * sx, "y": sh["y"] * sy,
                                         "w": sh["w"] * sx, "h": sh["h"] * sy})
            except Exception as e:
                warnings.append(f"slide {i} shape {name}: {type(e).__name__}: {e}")
        # speaker notes (never a copy of the bullets)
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
        "reused_slides": min(existing, len(spec_slides)) if reuse else 0,
    }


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
