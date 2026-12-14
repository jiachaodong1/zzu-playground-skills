#!/usr/bin/env python3
"""Source-preserving SVG editing by element id.

Loads an existing SVG, applies a JSON patch to text/attributes/positions, and
writes a new SVG that keeps every untouched element, id, group and layer.

Usage:
  edit_svg.py --svg in.svg --patch patch.json --out out.svg
              [--report edit_report.json] [--allow-missing]

Patch format:
{
  "set_text":  {"element_id": "new label"},
  "set_attr":  {"element_id": {"fill": "#ff0000"}},
  "set_style": {"element_id": {"fill": "#ff0000", "font-size": "22"}},
  "move":      {"element_id": [dx, dy]},
  "remove":    ["element_id"],
  "add":       [{"tag": "text", "attrs": {...}, "text": "..."}]
}
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
ET.register_namespace("inkscape", "http://www.inkscape.org/namespaces/inkscape")
ET.register_namespace("sodipodi", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd")


def q(tag):
    return f"{{{SVG}}}{tag}"


def index_ids(root):
    idx = {}
    for el in root.iter():
        eid = el.get("id")
        if eid and eid not in idx:
            idx[eid] = el
    return idx


def text_descendants(el):
    return [x for x in el.iter() if x.tag in (q("text"), q("tspan"))]


def set_element_text(el, new_text):
    """Replace visible text while keeping the element's id and style."""
    texts = [x for x in el.iter() if x.tag == q("text")]
    if el.tag == q("text"):
        target = el
    elif texts:
        target = texts[0]
    else:
        target = None
    if target is None:
        return False
    for child in list(target):
        target.remove(child)
    target.text = new_text
    return True


def translate_transform(el, dx, dy):
    t = el.get("transform") or ""
    # compose a translate before the existing transform
    el.set("transform", f"translate({dx:.3f},{dy:.3f}) {t}".strip())
    return True


def apply_patch(root, patch, allow_missing=False):
    idx = index_ids(root)
    applied, skipped = [], []
    for eid, new in (patch.get("set_text") or {}).items():
        el = idx.get(eid)
        if el is None:
            skipped.append({"op": "set_text", "id": eid, "reason": "id not found"})
            continue
        if set_element_text(el, str(new)):
            applied.append({"op": "set_text", "id": eid})
        else:
            skipped.append({"op": "set_text", "id": eid, "reason": "no text element inside"})
    for eid, attrs in (patch.get("set_attr") or {}).items():
        el = idx.get(eid)
        if el is None:
            skipped.append({"op": "set_attr", "id": eid, "reason": "id not found"})
            continue
        for k, v in (attrs or {}).items():
            el.set(str(k), str(v))
        applied.append({"op": "set_attr", "id": eid, "attrs": sorted(attrs.keys())})
    for eid, styles in (patch.get("set_style") or {}).items():
        el = idx.get(eid)
        if el is None:
            skipped.append({"op": "set_style", "id": eid, "reason": "id not found"})
            continue
        cur = el.get("style") or ""
        decls = {}
        for part in cur.split(";"):
            if ":" in part:
                k, v = part.split(":", 1)
                decls[k.strip()] = v.strip()
        for k, v in (styles or {}).items():
            decls[str(k)] = str(v)
        el.set("style", ";".join(f"{k}:{v}" for k, v in decls.items()))
        applied.append({"op": "set_style", "id": eid, "props": sorted(styles.keys())})
    for eid, delta in (patch.get("move") or {}).items():
        el = idx.get(eid)
        if el is None:
            skipped.append({"op": "move", "id": eid, "reason": "id not found"})
            continue
        try:
            dx, dy = float(delta[0]), float(delta[1])
        except Exception:
            skipped.append({"op": "move", "id": eid, "reason": "delta must be [dx,dy]"})
            continue
        translate_transform(el, dx, dy)
        applied.append({"op": "move", "id": eid, "dx": dx, "dy": dy})
    for eid in (patch.get("remove") or []):
        el = idx.get(eid)
        if el is None:
            skipped.append({"op": "remove", "id": eid, "reason": "id not found"})
            continue
        parent = {c: p for p in root.iter() for c in p}.get(el)
        if parent is None:
            skipped.append({"op": "remove", "id": eid, "reason": "no parent"})
            continue
        parent.remove(el)
        applied.append({"op": "remove", "id": eid})
    for spec in (patch.get("add") or []):
        tag = spec.get("tag", "text")
        el = ET.Element(q(tag))
        for k, v in (spec.get("attrs") or {}).items():
            el.set(str(k), str(v))
        if spec.get("text") is not None:
            el.text = str(spec["text"])
        root.append(el)
        applied.append({"op": "add", "tag": tag, "id": spec.get("attrs", {}).get("id")})
    # Text-targeted replacement: useful when the incoming source has no ids on
    # labels. Matching is exact on the flattened text of a <text> element.
    for old, new in (patch.get("replace_text") or {}).items():
        hits = 0
        for t in [x for x in root.iter() if x.tag == q("text")]:
            current = "".join(t.itertext())
            if current.strip() == str(old).strip():
                set_element_text(t, str(new))
                hits += 1
        if hits:
            applied.append({"op": "replace_text", "old": old, "new": new, "count": hits})
        else:
            skipped.append({"op": "replace_text", "old": old,
                            "reason": "no text element with that exact text"})
    # Node-label convenience: an element id may point at a <g> whose label text
    # should change; set_text already walks descendants, this covers the common
    # pattern where the id is the group and a "-label" id exists on a child.
    for eid, new in (patch.get("set_node_label") or {}).items():
        el = idx.get(eid)
        if el is None and f"{eid}-label" in idx:
            el = idx[f"{eid}-label"]
        if el is None:
            skipped.append({"op": "set_node_label", "id": eid, "reason": "id not found"})
            continue
        if set_element_text(el, str(new)):
            applied.append({"op": "set_node_label", "id": eid})
        else:
            skipped.append({"op": "set_node_label", "id": eid,
                            "reason": "no text element inside"})
    if not allow_missing and skipped:
        return applied, skipped, False
    return applied, skipped, True


def normalise_patch(patch):
    """Accept a few common edit-list shapes and fold them into one patch dict."""
    if not isinstance(patch, dict):
        return {}
    out = dict(patch)
    ops = patch.get("edits") or patch.get("operations") or patch.get("changes")
    if isinstance(ops, list):
        for op in ops:
            if not isinstance(op, dict):
                continue
            action = str(op.get("op") or op.get("action") or "").lower()
            eid = op.get("id") or op.get("element_id") or op.get("target")
            if action in ("set_text", "text", "set_label", "label") and eid:
                out.setdefault("set_text", {})[eid] = op.get("text") or op.get("value") or ""
            elif action in ("set_attr", "attr") and eid:
                out.setdefault("set_attr", {})[eid] = op.get("attrs") or op.get("value") or {}
            elif action in ("set_style", "style") and eid:
                out.setdefault("set_style", {})[eid] = op.get("style") or op.get("value") or {}
            elif action in ("move", "translate") and eid:
                out.setdefault("move", {})[eid] = op.get("delta") or op.get("value") or [0, 0]
            elif action == "remove" and eid:
                out.setdefault("remove", []).append(eid)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--svg", required=True)
    ap.add_argument("--patch", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--allow-missing", action="store_true")
    args = ap.parse_args()

    tree = ET.parse(args.svg)
    root = tree.getroot()
    before_ids = set(index_ids(root).keys())
    patch = normalise_patch(json.load(open(args.patch, encoding="utf-8")))
    applied, skipped, ok = apply_patch(root, patch, args.allow_missing)
    text = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_bytes(text)
    after_ids = set(index_ids(root).keys())
    removed_ids = sorted(before_ids - after_ids)
    added_ids = sorted(after_ids - before_ids)
    report = {
        "source": os.path.abspath(args.svg),
        "output": os.path.abspath(args.out),
        "applied": applied,
        "skipped": skipped,
        "ok": ok,
        "ids_before": len(before_ids),
        "ids_after": len(after_ids),
        "ids_removed": removed_ids,
        "ids_added": added_ids,
        "preserved_ids": not removed_ids,
        "patch_ops": {k: len(v) for k, v in patch.items()
                      if isinstance(v, (dict, list))},
    }
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
    print(json.dumps({"ok": ok, "applied": len(applied), "skipped": len(skipped),
                      "out": args.out}, ensure_ascii=False, indent=2))
    sys.exit(0 if ok else 3)


if __name__ == "__main__":
    main()
