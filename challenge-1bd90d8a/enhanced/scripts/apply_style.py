#!/usr/bin/env python3
"""Merge a reusable style preset into a figure spec.

Only canvas / style / exports are replaced (or merged when --merge is given);
figure_id, data, chart and provenance are never touched, so a restyle cannot
change the data-to-element mapping.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_json, write_json


def deep_merge(a, b):
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--style", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--merge", action="store_true",
                    help="merge into existing style instead of replacing it")
    args = ap.parse_args()
    spec = read_json(args.spec)
    preset = read_json(args.style)
    for key in ("canvas", "style", "exports"):
        if key not in preset:
            continue
        if args.merge and isinstance(spec.get(key), dict) and isinstance(preset[key], dict):
            spec[key] = deep_merge(spec[key], preset[key])
        else:
            spec[key] = preset[key]
    spec.setdefault("provenance", {})
    if isinstance(spec["provenance"], dict):
        notes = spec["provenance"].setdefault("style_preset", [])
        if isinstance(notes, list):
            notes.append({"preset": preset.get("name") or Path(args.style).stem,
                          "note": preset.get("note", "")})
    write_json(args.out, spec)
    print(json.dumps({"ok": True, "out": args.out,
                      "canvas": spec.get("canvas"),
                      "png_dpi": (spec.get("exports") or {}).get("png_dpi")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
