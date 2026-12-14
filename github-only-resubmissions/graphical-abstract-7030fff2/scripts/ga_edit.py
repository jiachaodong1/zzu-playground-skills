#!/usr/bin/env python3
"""Source-preserving SVG editing and inspection.

The edit keeps every untouched element, id, group and layer; the report records
which ids were preserved, changed, removed or added so an edit can be audited.

Usage:
  ga_edit.py --list original.svg [--out elements.json]
  ga_edit.py --svg original.svg --patch patch.json --out edited.svg \
             [--report edit_report.json] [--allow-missing]
  ga_edit.py --verify original.svg edited.svg [--report verify.json]

Patch format (same as edit_svg.py):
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
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import ensure_dir, now_utc_iso, read_json, sha256_file, write_json
import edit_svg

SVG = "http://www.w3.org/2000/svg"
NS = "{" + SVG + "}"


def sha_text(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def index_svg(path):
    root = ET.parse(path).getroot()
    idx = {}
    for el in root.iter():
        eid = el.get("id")
        if eid and eid not in idx:
            texts = ["".join(t.itertext()).strip() for t in el.iter(NS + "text")]
            idx[eid] = {"tag": el.tag.replace(NS, ""), "text": " | ".join(t for t in texts if t),
                        "attrs": {k: v for k, v in el.attrib.items() if k != "id"}}
    return root, idx


def list_elements(path, out=None):
    root, idx = index_svg(path)
    texts = []
    for t in root.iter(NS + "text"):
        texts.append({"id": t.get("id"), "text": "".join(t.itertext()).strip(),
                      "x": t.get("x"), "y": t.get("y"),
                      "font-size": t.get("font-size"),
                      "fill": t.get("fill")})
    data = {"svg": str(path), "sha256": sha_text(path),
            "viewBox": root.get("viewBox"), "width": root.get("width"),
            "height": root.get("height"),
            "counts": {"elements_with_id": len(idx),
                       "text_elements": len(texts),
                       "images": sum(1 for _ in root.iter(NS + "image"))},
            "ids": idx, "texts": texts,
            "created_at": now_utc_iso()}
    if out:
        write_json(out, data)
    return data


def apply_patch_file(svg_path, patch_path, out_path, report_path=None, allow_missing=False):
    root = ET.parse(svg_path).getroot()
    before = {}
    for el in root.iter():
        eid = el.get("id")
        if eid and eid not in before:
            before[eid] = "".join(el.itertext()).strip()
    patch = read_json(patch_path)
    try:
        applied, skipped, patch_ok = edit_svg.apply_patch(root, patch, allow_missing=allow_missing)
        stats = {"applied": applied, "skipped": skipped, "ok": patch_ok}
    except Exception as e:
        stats = {"error": f"{type(e).__name__}: {e}"}
    ET.register_namespace("", SVG)
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    ensure_dir(Path(out_path).parent)
    root.set("data-edited", "source-preserving")
    ET.ElementTree(root).write(out_path, encoding="utf-8", xml_declaration=True)
    after = {}
    for el in ET.parse(out_path).getroot().iter():
        eid = el.get("id")
        if eid and eid not in after:
            after[eid] = "".join(el.itertext()).strip()
    preserved = sorted(set(before) & set(after))
    removed = sorted(set(before) - set(after))
    added = sorted(set(after) - set(before))
    changed = sorted(k for k in preserved if before[k] != after[k])
    report = {"created_at": now_utc_iso(), "source_svg": str(svg_path),
              "patch": str(patch_path), "out_svg": str(out_path),
              "source_sha256": sha_text(svg_path), "out_sha256": sha_text(out_path),
              "stats": stats, "ids_before": len(before), "ids_after": len(after),
              "preserved": len(preserved), "preserved_pct": round(100.0 * len(preserved) / max(1, len(before)), 2),
              "removed": removed[:50], "added": added[:50], "texts_changed": changed[:50],
              "editability": {"text_elements": sum(1 for _ in ET.parse(out_path).getroot().iter(NS + "text")),
                              "raster_images": sum(1 for _ in ET.parse(out_path).getroot().iter(NS + "image"))},
              "ok": bool((stats or {}).get("ok")) and not removed
                    and sum(1 for _ in ET.parse(out_path).getroot().iter(NS + "image")) == 0}
    if report_path:
        write_json(report_path, report)
    return report


def report_error(stats):
    if isinstance(stats, dict):
        return stats.get("error") or (stats.get("missing") or [])
    return None


def verify(original, edited, report_path=None):
    _, before = index_svg(original)
    root_after, after = index_svg(edited)
    preserved = set(before) & set(after)
    report = {
        "created_at": now_utc_iso(),
        "original": str(original), "edited": str(edited),
        "original_sha256": sha_text(original), "edited_sha256": sha_text(edited),
        "ids_before": len(before), "ids_after": len(after),
        "preserved": len(preserved),
        "preserved_pct": round(100.0 * len(preserved) / max(1, len(before)), 2),
        "removed": sorted(set(before) - set(after))[:50],
        "added": sorted(set(after) - set(before))[:50],
        "texts_changed": sorted(k for k in preserved if before[k]["text"] != after[k]["text"])[:50],
        "text_elements": sum(1 for _ in root_after.iter(NS + "text")),
        "raster_images": sum(1 for _ in root_after.iter(NS + "image")),
    }
    report["ok"] = report["preserved_pct"] >= 99.0 and report["raster_images"] == 0
    if report_path:
        write_json(report_path, report)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--list", dest="list_svg")
    ap.add_argument("--svg")
    ap.add_argument("--patch")
    ap.add_argument("--out")
    ap.add_argument("--report")
    ap.add_argument("--verify", nargs=2, metavar=("ORIGINAL", "EDITED"))
    ap.add_argument("--allow-missing", action="store_true")
    args = ap.parse_args()
    if args.list_svg:
        data = list_elements(args.list_svg, args.out)
        print(json.dumps({k: v for k, v in data.items() if k not in ("ids",)}, ensure_ascii=False, indent=2))
        return 0
    if args.verify:
        rep = verify(args.verify[0], args.verify[1], args.report or args.out)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["ok"] else 1
    if not (args.svg and args.patch and args.out):
        ap.error("--svg, --patch and --out are required (or use --list/--verify)")
    rep = apply_patch_file(args.svg, args.patch, args.out, args.report, args.allow_missing)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
