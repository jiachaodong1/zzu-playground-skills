#!/usr/bin/env python3
"""Source-preserving edit of a deck spec.

Usage:
  edit_deck.py --spec deck_spec.json --patch patch.json --out deck_edited.json

Patch keys:
  set_title, set_style, set_slide {id: {fields}}, add_slides [...],
  remove_slides [ids], reorder [ids], replace_figures {id: [...]}
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_json, write_json


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--patch", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    args = ap.parse_args()
    spec = copy.deepcopy(read_json(args.spec))
    patch = read_json(args.patch)
    applied, skipped = [], []
    if "set_title" in patch:
        spec["title"] = str(patch["set_title"])
        applied.append({"op": "set_title"})
    if "set_style" in patch:
        style = spec.setdefault("style", {})
        for k, v in (patch["set_style"] or {}).items():
            style[k] = v
        applied.append({"op": "set_style", "keys": sorted(patch["set_style"].keys())})
    by_id = {s.get("id"): s for s in spec.get("slides", [])}
    for sid, fields in (patch.get("set_slide") or {}).items():
        s = by_id.get(sid)
        if not s:
            skipped.append({"op": "set_slide", "id": sid, "reason": "id not found"})
            continue
        for k, v in (fields or {}).items():
            s[k] = v
        applied.append({"op": "set_slide", "id": sid, "fields": sorted(fields.keys())})
    for sid, figs in (patch.get("replace_figures") or {}).items():
        s = by_id.get(sid)
        if not s:
            skipped.append({"op": "replace_figures", "id": sid, "reason": "id not found"})
            continue
        s["figures"] = figs
        applied.append({"op": "replace_figures", "id": sid, "count": len(figs)})
    for sid in (patch.get("remove_slides") or []):
        if sid in by_id:
            spec["slides"] = [s for s in spec["slides"] if s.get("id") != sid]
            applied.append({"op": "remove_slides", "id": sid})
        else:
            skipped.append({"op": "remove_slides", "id": sid, "reason": "id not found"})
    for s in (patch.get("add_slides") or []):
        spec.setdefault("slides", []).append(s)
        applied.append({"op": "add_slides", "id": s.get("id")})
    order = patch.get("reorder")
    if order:
        index = {s.get("id"): s for s in spec.get("slides", [])}
        reordered = [index[i] for i in order if i in index]
        reordered += [s for s in spec.get("slides", []) if s.get("id") not in set(order)]
        spec["slides"] = reordered
        applied.append({"op": "reorder", "count": len(reordered)})
    write_json(args.out, spec)
    report = {"source": args.spec, "output": args.out,
              "applied": applied, "skipped": skipped,
              "slide_count": len(spec.get("slides", []))}
    if args.report:
        write_json(args.report, report)
    print(json.dumps({"ok": not skipped, "applied": len(applied),
                      "skipped": len(skipped), "out": args.out}, ensure_ascii=False, indent=2))
    sys.exit(0 if not skipped else 3)


if __name__ == "__main__":
    main()
