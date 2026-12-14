#!/usr/bin/env python3
"""Audit a PPTX: template design, starting deck, final deck and per-slide diff.

Usage:
  audit_deck.py --pptx template.pptx --role template --out audit_template.json
  audit_deck.py --pptx starting.pptx --role starting --out starting_deck.json
  audit_deck.py --pptx deck.pptx --role final --template-audit audit_template.json \
                --out audit_final.json
  audit_deck.py --pptx deck.pptx --compare existing.pptx --out deck_diff.json

The audit records slide size, masters/layouts/placeholders, theme fonts and
colours, per-slide text/notes/pictures, and (for a final deck) whether every
slide still uses a template layout and whether the theme/master parts are intact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ensure_dir, read_json, write_json, now_utc_iso

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def theme_info(z):
    out = {}
    themes = sorted(n for n in z.namelist() if re.match(r"ppt/theme/theme\d+\.xml$", n))
    if themes:
        try:
            root = ET.fromstring(z.read(themes[0]))
            clr = root.find(".//" + A + "clrScheme")
            colors = {}
            if clr is not None:
                for child in clr:
                    tag = child.tag.split("}")[-1]
                    c = child.find(".//" + A + "srgbClr")
                    colors[tag] = ("#" + c.get("val")) if c is not None else None
            out["colors"] = colors
            fs = root.find(".//" + A + "fontScheme")
            if fs is not None:
                for key in ("majorFont", "minorFont"):
                    node = fs.find(".//" + A + key)
                    if node is not None:
                        latin = node.find(A + "latin")
                        ea = node.find(A + "ea")
                        out[key] = {"latin": latin.get("typeface") if latin is not None else None,
                                    "ea": ea.get("typeface") if ea is not None else None}
            out["part"] = themes[0]
            out["sha256"] = hashlib.sha256(z.read(themes[0])).hexdigest()
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {e}"
    return out


def master_hashes(z):
    out = {}
    for n in sorted(z.namelist()):
        if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n) or \
           re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n):
            out[n] = hashlib.sha256(z.read(n)).hexdigest()
    return out


def pptx_audit(path):
    info = {"path": os.path.abspath(str(path)), "exists": os.path.isfile(str(path))}
    if not info["exists"]:
        info["error"] = "file not found"
        return info
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            info["parts"] = len(names)
            pres = ET.fromstring(z.read("ppt/presentation.xml"))
            sz = pres.find(P + "sldSz")
            if sz is not None:
                info["slide_size_in"] = [int(sz.get("cx", 12192000)) / 914400.0,
                                         int(sz.get("cy", 6858000)) / 914400.0]
            info["theme"] = theme_info(z)
            info["theme_hashes"] = {k: v for k, v in info["theme"].items() if k == "sha256"}
            info["master_layout_hashes"] = master_hashes(z)
            info["n_masters"] = len([n for n in names if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n)])
            info["n_layouts"] = len([n for n in names if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n)])
            info["n_slides_xml"] = len([n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)])
            info["n_notes_xml"] = len([n for n in names if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)])
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
        return info
    try:
        from pptx import Presentation
        prs = Presentation(str(path))
        layouts = []
        for i, lay in enumerate(prs.slide_layouts):
            phs = []
            for ph in lay.placeholders:
                try:
                    phs.append({"idx": ph.placeholder_format.idx,
                                "type": str(ph.placeholder_format.type).split(".")[-1].split(" ")[0],
                                "name": ph.name,
                                "geom_in": [round(float(ph.left) / 914400.0, 3),
                                            round(float(ph.top) / 914400.0, 3),
                                            round(float(ph.width) / 914400.0, 3),
                                            round(float(ph.height) / 914400.0, 3)]})
                except Exception:
                    phs.append({"idx": None, "type": "?", "name": getattr(ph, "name", "")})
            layouts.append({"index": i, "name": lay.name, "placeholders": phs})
        info["layouts"] = layouts
        slides = []
        for i, slide in enumerate(prs.slides, start=1):
            try:
                layout_name = slide.slide_layout.name
            except Exception:
                layout_name = None
            title = ""
            body_parts = []
            placeholders = []
            pictures = []
            other_text = []
            for sh in slide.shapes:
                try:
                    is_ph = bool(getattr(sh, "is_placeholder", False))
                except Exception:
                    is_ph = False
                try:
                    ptype = str(sh.placeholder_format.type).split(".")[-1].split(" ")[0] if is_ph else None
                except Exception:
                    ptype = None
                txt = ""
                if getattr(sh, "has_text_frame", False):
                    try:
                        txt = sh.text_frame.text.strip()
                    except Exception:
                        txt = ""
                if ptype in ("TITLE", "CENTER_TITLE"):
                    title = txt
                elif txt and is_ph:
                    body_parts.append(txt)
                elif txt:
                    other_text.append(txt)
                if is_ph:
                    placeholders.append({"type": ptype, "name": sh.name,
                                         "chars": len(txt)})
                st = str(getattr(sh, "shape_type", ""))
                if "PICTURE" in st:
                    try:
                        pictures.append({"name": sh.name,
                                         "geom_in": [round(float(sh.left) / 914400.0, 3),
                                                     round(float(sh.top) / 914400.0, 3),
                                                     round(float(sh.width) / 914400.0, 3),
                                                     round(float(sh.height) / 914400.0, 3)]})
                    except Exception:
                        pictures.append({"name": sh.name})
            notes = ""
            try:
                if slide.has_notes_slide:
                    notes = slide.notes_slide.notes_text_frame.text.strip()
            except Exception:
                pass
            slides.append({
                "index": i, "layout": layout_name, "title": title,
                "body_text": "\n".join(body_parts), "other_text": other_text,
                "placeholders": placeholders, "pictures": pictures,
                "notes": notes, "chars": len(title) + sum(len(x) for x in body_parts),
                "has_title_placeholder": any(p.get("type") in ("TITLE", "CENTER_TITLE")
                                             for p in placeholders),
            })
        info["slides"] = slides
        info["n_slides"] = len(slides)
    except Exception as e:
        info["python_pptx_error"] = f"{type(e).__name__}: {e}"
        info["n_slides"] = info.get("n_slides_xml")
    return info


def compare(a, b):
    """Per-slide diff of two audits (a=old/base, b=new)."""
    diff = []
    sa = {int(s["index"]): s for s in (a.get("slides") or [])}
    sb = {int(s["index"]): s for s in (b.get("slides") or [])}
    for i in sorted(set(sa) | set(sb)):
        old, new = sa.get(i), sb.get(i)
        if old is None:
            diff.append({"index": i, "change": "added", "new_title": new.get("title")})
        elif new is None:
            diff.append({"index": i, "change": "removed", "old_title": old.get("title")})
        else:
            changes = []
            for key in ("title", "body_text", "notes", "layout"):
                if (old.get(key) or "") != (new.get(key) or ""):
                    changes.append(key)
            if len(old.get("pictures") or []) != len(new.get("pictures") or []):
                changes.append("pictures")
            diff.append({"index": i, "change": "modified" if changes else "unchanged",
                         "fields": changes,
                         "old_title": old.get("title"), "new_title": new.get("title"),
                         "old_chars": old.get("chars"), "new_chars": new.get("chars")})
    return {"old": a.get("path"), "new": b.get("path"),
            "old_slides": len(sa), "new_slides": len(sb),
            "added": sum(1 for d in diff if d["change"] == "added"),
            "removed": sum(1 for d in diff if d["change"] == "removed"),
            "modified": sum(1 for d in diff if d["change"] == "modified"),
            "unchanged": sum(1 for d in diff if d["change"] == "unchanged"),
            "slides": diff}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--role", default="final", choices=["template", "starting", "final"])
    ap.add_argument("--template-audit")
    ap.add_argument("--compare", help="another pptx: diff --pptx (new) against it (old)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    audit = pptx_audit(args.pptx)
    audit["role"] = args.role
    audit["created_at"] = now_utc_iso()
    tpl = read_json(args.template_audit) if args.template_audit and os.path.isfile(args.template_audit) else None
    if tpl:
        checks = []
        same_size = audit.get("slide_size_in") and tpl.get("slide_size_in") and all(
            abs(x - y) < 0.02 for x, y in zip(audit["slide_size_in"], tpl["slide_size_in"]))
        checks.append({"check": "slide_size", "status": "pass" if same_size else "fail",
                       "detail": f"{audit.get('slide_size_in')} vs template {tpl.get('slide_size_in')}"})
        t_hash = (tpl.get("theme") or {}).get("sha256")
        d_hash = (audit.get("theme") or {}).get("sha256")
        checks.append({"check": "theme_unchanged", "status": "pass" if t_hash and t_hash == d_hash else "warn",
                       "detail": "theme part identical to template" if t_hash == d_hash else "theme differs from template"})
        t_layouts = {l["name"] for l in tpl.get("layouts") or []}
        used = {s.get("layout") for s in audit.get("slides") or [] if s.get("layout")}
        missing = sorted(x for x in used if x not in t_layouts)
        checks.append({"check": "layouts_from_template", "status": "pass" if not missing else "fail",
                       "detail": f"used layouts {sorted(used)}; not in template: {missing}"})
        master_ok = all((audit.get("master_layout_hashes") or {}).get(k) == v
                        for k, v in (tpl.get("master_layout_hashes") or {}).items()
                        if k.startswith("ppt/slideMasters/") or "slideLayout" in k)
        checks.append({"check": "master_layout_unchanged",
                       "status": "pass" if master_ok else "warn",
                       "detail": "masters/layouts byte-identical to template" if master_ok else "masters/layouts changed; local edits may not be intended"})
        audit["template_comparison"] = {
            "checks": checks,
            "theme_fonts": {"template": (tpl.get("theme") or {}).get("minorFont"),
                            "deck": (audit.get("theme") or {}).get("minorFont")},
        }
        audit["template_used_layouts"] = sorted(used)
    if args.compare:
        old = pptx_audit(args.compare)
        audit["diff"] = compare(old, audit)
    ensure_dir(Path(args.out).parent)
    write_json(args.out, audit)
    summary = {k: audit.get(k) for k in ("role", "n_slides", "n_layouts", "slide_size_in")}
    summary["out"] = args.out
    if tpl:
        summary["template_checks"] = audit.get("template_comparison", {}).get("checks")
    if args.compare:
        d = audit["diff"]
        summary["diff"] = {k: d[k] for k in ("old_slides", "new_slides", "added", "removed",
                                             "modified", "unchanged")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
