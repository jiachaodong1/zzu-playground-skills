#!/usr/bin/env python3
"""Recommend slide count and section timing for a talk.

Usage:
  time_budget.py --duration 12 [--audience defense] [--json]
"""
from __future__ import annotations

import argparse
import json

RULES = {
    "group meeting": {"min_per_slide": 2.0, "structure": {"question": 0.10, "methods": 0.20,
                                                          "results": 0.50, "conclusion": 0.15, "title": 0.05}},
    "thesis defense": {"min_per_slide": 1.2, "structure": {"question": 0.10, "methods": 0.20,
                                                            "results": 0.48, "conclusion": 0.15, "title": 0.07}},
    "review panel": {"min_per_slide": 1.5, "structure": {"question": 0.10, "methods": 0.22,
                                                          "results": 0.45, "conclusion": 0.16, "title": 0.07}},
    "conference": {"min_per_slide": 0.9, "structure": {"question": 0.08, "methods": 0.17,
                                                        "results": 0.55, "conclusion": 0.13, "title": 0.07}},
}
DEFAULT = "thesis defense"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, required=True)
    ap.add_argument("--audience", default=DEFAULT)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    key = args.audience.lower().strip()
    rule = RULES.get(key) or RULES[DEFAULT]
    target = max(3, round(args.duration / rule["min_per_slide"]))
    plan = {k: round(args.duration * 60 * v) for k, v in rule["structure"].items()}
    out = {
        "ok": True,
        "audience": key if key in RULES else DEFAULT,
        "duration_min": args.duration,
        "target_slides": target,
        "seconds_per_slide": round(args.duration * 60 / target),
        "section_seconds": plan,
        "guidance": [
            "One slide, one claim; put the claim in the title.",
            "Reserve 10-15% of the time for the opening question and the closing caveat.",
            "Every results slide needs a number and its uncertainty, with a source location.",
            "Keep body text <= 6 bullets and <= 12 words per bullet; move detail to speaker notes.",
            "If the deck is over target, cut methods detail before results evidence.",
        ],
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"Audience: {out['audience']} | {args.duration:g} min -> ~{target} slides "
              f"({out['seconds_per_slide']}s/slide)")
        for k, v in plan.items():
            print(f"  {k:12s} {v//60}m{v%60:02d}s")
        for g in out["guidance"]:
            print("  -", g)


if __name__ == "__main__":
    main()
