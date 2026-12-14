#!/usr/bin/env python3
"""Turn extracted paper sources into a deck outline (deck spec draft).

Usage:
  outline_paper.py --sources sources.json --out deck_outline.json
                   [--duration 12] [--audience defense] [--title ...]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ensure_dir, read_json, write_json, norm_text


def sentences(text):
    text = re.sub(r"\s+", " ", str(text)).strip()
    parts = re.split(r"(?<=[.!?。！？])\s+", text)
    return [p.strip() for p in parts if len(p.strip()) > 20]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--duration", type=float, default=12)
    ap.add_argument("--audience", default="group meeting")
    ap.add_argument("--title")
    ap.add_argument("--max-results", type=int, default=3)
    args = ap.parse_args()
    src = read_json(args.sources)
    docs = src.get("documents") or []
    blocks = []
    sections = []
    captions = []
    for d in docs:
        blocks.extend(d.get("blocks") or [])
        sections.extend(d.get("sections") or [])
        captions.extend(d.get("captions") or [])
    title = args.title
    if not title and blocks:
        # first block with the largest font on page 1, else first block
        first_page = [b for b in blocks if b.get("page") == 1]
        cand = sorted(first_page, key=lambda b: -(b.get("font_size") or 0))
        title = (cand[0].get("text") if cand else blocks[0].get("text")) or "Research presentation"
    title = (title or "Research presentation").strip()[:160]

    by_name = {}
    for s in sections:
        by_name.setdefault(norm_text(s.get("title", "")), s)

    def section_blocks(names):
        ids = set()
        for n in names:
            for k, s in by_name.items():
                if k.startswith(n):
                    ids.update(s.get("block_ids") or [])
        return [b for b in blocks if b.get("id") in ids]

    abstract = section_blocks(["abstract", "摘要"])
    intro = section_blocks(["introduction", "background", "引言", "背景"])
    methods = section_blocks(["methods", "method", "materials and methods", "方法"])
    results = section_blocks(["results", "结果"])
    discussion = section_blocks(["discussion", "conclusion", "结论", "讨论"])
    if not results:
        results = [b for b in blocks if b.get("type") == "body"][:12]

    heading_texts = {norm_text(s.get("title", "")) for s in sections}

    def bullets_from(blks, limit=4, sentences_per=2):
        out = []
        for b in blks:
            if norm_text(b.get("text", "")) in heading_texts:
                continue
            ss = sentences(b.get("text", ""))
            if not ss:
                raw = re.sub(r"\s+", " ", str(b.get("text", ""))).strip()
                if raw:
                    ss = [raw[:160]]
            for s in ss[:sentences_per]:
                if len(s) > 180:
                    s = s[:177].rstrip() + "…"
                if s not in out:
                    out.append(s)
                if len(out) >= limit:
                    return out
        return out

    def slide_source(b):
        if not b:
            return {}
        return {"doc": b.get("doc"), "page": b.get("page"), "block": b.get("id"),
                "quote": (b.get("text") or "")[:240]}

    slides = []
    slides.append({"id": "s-title", "layout": "title", "title": title,
                   "subtitle": f"{args.audience} · {args.duration:g} min",
                   "notes": "Open with the question and why the audience should care.",
                   "timing_s": round(args.duration * 60 * 0.05)})
    q = bullets_from(abstract or intro, limit=3)
    slides.append({"id": "s-question", "layout": "bullets",
                   "title": "Question and motivation", "claim": q[0] if q else None,
                   "bullets": q, "notes": "State the gap in one sentence, then the question.",
                   "source": slide_source((abstract or intro or [None])[0]),
                   "timing_s": round(args.duration * 60 * 0.12)})
    m = bullets_from(methods, limit=5)
    slides.append({"id": "s-methods", "layout": "bullets",
                   "title": "Approach", "claim": "What we did and why this design.",
                   "bullets": m or ["Describe the design, inputs and controls."],
                   "notes": "Explain the design choices, not every protocol step.",
                   "source": slide_source((methods or [None])[0]),
                   "timing_s": round(args.duration * 60 * 0.20)})
    r_slides = []
    result_blocks = results[: args.max_results * 3]
    chunk = max(1, len(result_blocks) // max(1, args.max_results))
    for i in range(args.max_results):
        part = result_blocks[i * chunk:(i + 1) * chunk]
        if not part:
            break
        bs = bullets_from(part, limit=4)
        cap = captions[i * chunk] if i * chunk < len(captions) else None
        if cap and str(cap.get("text", "")).strip():
            bs = bs + ["Figure: " + str(cap.get("text", ""))[:150]]
        r_slides.append({"id": f"s-result-{i+1}", "layout": "bullets",
                         "title": f"Result {i+1}", "claim": bs[0] if bs else "Key result",
                         "bullets": bs or ["State the key result and its uncertainty."],
                         "figures": [],
                         "notes": "Point to the figure, then state the number and its uncertainty.",
                         "source": slide_source(part[0]),
                         "timing_s": round(args.duration * 60 * 0.45 / max(1, args.max_results))})
    slides.extend(r_slides)
    d = bullets_from(discussion, limit=4)
    slides.append({"id": "s-conclusion", "layout": "bullets",
                   "title": "Conclusion and limitations", "claim": d[0] if d else None,
                   "bullets": d or ["State what the evidence supports and what it does not."],
                   "notes": "Separate the claim from the caveat; invite the obvious objection.",
                   "source": slide_source((discussion or [None])[0]),
                   "timing_s": round(args.duration * 60 * 0.13)})
    slides.append({"id": "s-closing", "layout": "closing", "title": "Questions",
                   "subtitle": "Evidence map and speaker notes are in the deck.",
                   "notes": "Have the Q&A evidence map open.",
                   "timing_s": round(args.duration * 60 * 0.05)})
    total = sum(s.get("timing_s", 0) for s in slides)
    outline = {
        "schema_version": "1.0", "deck_id": "outline", "title": title,
        "audience": args.audience, "duration_min": args.duration,
        "target_slides": len(slides), "slides": slides,
        "evidence_map": [{"slide_id": s["id"], "claim": s.get("claim"),
                          "doc": (s.get("source") or {}).get("doc"),
                          "page": (s.get("source") or {}).get("page"),
                          "quote": (s.get("source") or {}).get("quote")}
                         for s in slides if s.get("source")],
        "provenance": {"created_by": "outline_paper.py", "timing_total_s": total},
    }
    ensure_dir(Path(args.out).parent)
    write_json(args.out, outline)
    print(json.dumps({"ok": True, "slides": len(slides), "timing_total_s": total,
                      "out": args.out}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
