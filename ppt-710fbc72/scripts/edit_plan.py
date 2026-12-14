#!/usr/bin/env python3
"""Edit one slide of a content plan by id/index without rebuilding the others.

This is the local-edit primitive: it changes only the addressed slide, writes a
before/after edit record and leaves every other slide byte-identical.  Re-running
``run_all.py`` after the edit snapshots a new version; ``version_deck.py`` then
reports a per-slide diff and supports rollback.

Usage:
  python3 edit_plan.py --plan work/plan.json --out work/plan.json --slide 3 \
      --set title="A claim that fits the audience" \
      --set notes="New talk track ..." --reason "supervisor feedback"
  python3 edit_plan.py --plan P --out P --slide 5 --add-bullet "..." --drop-bullet 2
  python3 edit_plan.py --plan P --out P --slide 3 --move-to 2 --reason "reorder"
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deckkit as dk

ALLOWED = {"title", "takeaway", "notes", "subtitle", "layout_hint", "role", "id"}


def _find(slides, spec):
    for i, s in enumerate(slides):
        if str(s.get("id")) == str(spec):
            return i
    try:
        idx = int(spec) - 1
        if 0 <= idx < len(slides):
            return idx
    except ValueError:
        pass
    raise SystemExit(f"slide not found: {spec}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--slide", required=True, help="1-based index or plan slide id")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--add-bullet", action="append", default=[])
    ap.add_argument("--drop-bullet", type=int, default=None,
                    help="1-based bullet index to drop")
    ap.add_argument("--move-to", type=int, default=None,
                    help="1-based destination position for the edited slide")
    ap.add_argument("--reason", default="")
    args = ap.parse_args()
    plan = dk.jload(args.plan, {}) or {}
    slides = plan.get("slides") or []
    idx = _find(slides, args.slide)
    slide = slides[idx]
    before = dk.jload(args.plan, {})["slides"][idx]
    changes = []
    for item in args.set:
        if "=" not in item:
            raise SystemExit(f"--set expects KEY=VALUE, got {item!r}")
        key, value = item.split("=", 1)
        key = key.strip()
        if key not in ALLOWED:
            raise SystemExit(f"cannot set {key!r}; allowed: {sorted(ALLOWED)}")
        old = slide.get(key)
        slide[key] = value
        changes.append({"field": key, "before": old, "after": value})
    for text in args.add_bullet:
        slide.setdefault("bullets", []).append({"text": text, "level": 0})
        changes.append({"field": "bullets", "action": "add", "text": text})
    if args.drop_bullet is not None:
        bullets = slide.get("bullets") or []
        if not 1 <= args.drop_bullet <= len(bullets):
            raise SystemExit(f"--drop-bullet {args.drop_bullet} out of range "
                             f"(1..{len(bullets)})")
        removed = bullets.pop(args.drop_bullet - 1)
        changes.append({"field": "bullets", "action": "drop", "text": removed})
    if args.move_to is not None:
        if not 1 <= args.move_to <= len(slides):
            raise SystemExit(f"--move-to {args.move_to} out of range (1..{len(slides)})")
        item = slides.pop(idx)
        slides.insert(args.move_to - 1, item)
        changes.append({"field": "order", "from": idx + 1, "to": args.move_to})
    plan.setdefault("edit_log", []).append({
        "edited_utc": dk.now_iso(), "slide": args.slide,
        "slide_id": slide.get("id"), "changes": changes, "reason": args.reason})
    out = args.out or args.plan
    dk.jdump(out, plan)
    print(f"edited slide {args.slide}: {len(changes)} change(s) -> {out}")
    if before == slide and not args.move_to:
        print("warning: no content changed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
