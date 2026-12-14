#!/usr/bin/env python3
"""Turn extracted paper sources into an evidence-first deck outline.

Every bullet is a sentence (or a verbatim fragment) from the materials; every
slide carries doc/page/block and the quote it came from. No filler sentence and
no invented number is generated: a section without evidence is omitted.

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

HEAD = {
    "abstract": "abstract", "summary": "abstract", "摘要": "abstract",
    "introduction": "intro", "background": "intro", "引言": "intro", "前言": "intro", "背景": "intro",
    "related work": "intro", "相关工作": "intro",
    "methods": "methods", "method": "methods", "materials and methods": "methods",
    "methodology": "methods", "experimental setup": "methods", "方法": "methods",
    "材料与方法": "methods", "实验": "methods",
    "results": "results", "results and discussion": "results", "结果": "results",
    "结果与讨论": "results",
    "discussion": "discussion", "讨论": "discussion",
    "conclusion": "conclusion", "conclusions": "conclusion", "结论": "conclusion",
    "limitations": "limitations", "局限": "limitations",
    "references": "refs", "bibliography": "refs", "参考文献": "refs",
    "acknowledgements": "refs", "acknowledgments": "refs", "致谢": "refs",
    "supplementary": "refs", "附录": "refs",
}

HEAD_RE = re.compile(
    r"^(?:(\d+(?:\.\d+)*)\.?\s+)?(" + "|".join(sorted((re.escape(k) for k in HEAD),
                                                      key=len, reverse=True)) + r")\b[\s:：]*$",
    re.I)


def clean(s):
    s = str(s or "")
    s = s.replace("­", "")
    s = re.sub(r"-\s*\n\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([,.;:!?，。；：！？])", r"\1", s)
    return s


def sentences(text, min_len=24, max_len=400):
    text = clean(text)
    if not text:
        return []
    cjk = sum(1 for ch in text if "㐀" <= ch <= "鿿")
    if cjk > max(6, len(text) * 0.2):
        min_len = min(min_len, 12)
    # CJK sentence enders split without whitespace; Latin ones need a space so
    # decimals such as 0.01 and abbreviations are not split.
    parts = re.split(r"(?<=[。！？；])\s*|(?<=[.!?])\s+", text)
    out = []
    for p in parts:
        p = p.strip(" -–—")
        if len(p) >= min_len and not HEAD_RE.match(p):
            out.append(p[:max_len])
    return out


def split_units(blocks):
    """Split blocks into paragraph/sentence units with page/bbox provenance."""
    head_names = "|".join(sorted((re.escape(k) for k in HEAD), key=len, reverse=True))
    head_prefix = re.compile(
        r"^((?:\d+(?:\.\d+)*)\.?\s+)?(" + head_names + r")\b[\s:：]+(?=[A-Z㐀-鿿])", re.I)
    units = []
    for b in blocks:
        if b.get("type") in ("caption", "formula"):
            continue  # captions are evidence for figures, not body prose
        raw = str(b.get("text") or "")
        if not raw.strip():
            continue
        raw = re.sub(
            r"(?<=[.!?。！？:])\s+(?=(?:Abstract|Summary|Introduction|Background|"
            r"Related work|Methods?|Materials and Methods|Methodology|Results|"
            r"Discussion|Conclusions?|Limitations?|References|Bibliography|"
            r"Acknowledg(?:e)?ments|摘要|引言|前言|背景|方法|结果|讨论|结论|参考文献)\b)",
            "\n", raw)
        raw = re.sub(r"\s+(?=(?:\d+(?:\.\d+)+\.?)\s+[A-Z㐀-鿿])", "\n", raw)
        for para in re.split(r"\n\s*", raw):
            para = clean(para)
            while para:
                m = head_prefix.match(para)
                if m and len(para) > m.end():
                    units.append({"doc": b.get("doc"), "page": b.get("page"),
                                  "block": b.get("id"), "bbox": b.get("bbox"),
                                  "text": clean(m.group(0)), "heading": True,
                                  "key": HEAD.get(m.group(2).lower(), "other"),
                                  "font_size": b.get("font_size"), "bold": b.get("bold")})
                    para = clean(para[m.end():])
                    continue
                break
            if not para:
                continue
            m = HEAD_RE.match(para)
            if m:
                units.append({"doc": b.get("doc"), "page": b.get("page"), "block": b.get("id"),
                              "bbox": b.get("bbox"), "text": para, "heading": True,
                              "key": HEAD.get(m.group(2).lower(), "other"), "font_size": b.get("font_size"),
                              "bold": b.get("bold")})
            else:
                units.append({"doc": b.get("doc"), "page": b.get("page"), "block": b.get("id"),
                              "bbox": b.get("bbox"), "text": para, "heading": False,
                              "key": None, "font_size": b.get("font_size"), "bold": b.get("bold")})
    return units


def classify(unit):
    t = unit["text"]
    m = HEAD_RE.match(t)
    if m:
        return HEAD.get(m.group(2).lower(), "other")
    return None


def sectionize(units):
    sections = {}
    current = "body"
    order = []
    for u in units:
        key = classify(u) if u.get("heading") or len(u["text"]) < 60 else None
        if key:
            current = key
            if key not in sections:
                sections[key] = []
                order.append(key)
            continue
        sections.setdefault(current, []).append(u)
        if current not in order:
            order.append(current)
    return sections, order


def all_sentences(units):
    out = []
    for u in units:
        for s in sentences(u["text"]):
            out.append({"text": s, "doc": u["doc"], "page": u["page"],
                        "block": u["block"], "bbox": u.get("bbox")})
    return out


RESULT_CUES = re.compile(
    r"(increase|decrease|improv|reduc|outperform|higher|lower|gain|achiev|reach|"
    r"significant|p\s*[<=>]|accuracy|error|precision|recall|auc|f1|correlat|"
    r"提高|降低|提升|下降|显著|准确|误差|增益|达到)", re.I)
GAP_CUES = re.compile(r"(we ask|whether|unclear|little is known|remains|gap|challenge|"
                      r"是否|尚不清楚|问题|挑战|空白)", re.I)
LIMIT_CUES = re.compile(r"(limit|limitation|caveat|not (?:generalize|test)|future work|"
                        r"small sample|局限|限制|不足|未来|有待)", re.I)
CONCL_CUES = re.compile(r"(conclude|in summary|support|suggest|demonstrat|we show|"
                        r"表明|说明|结论|综上)", re.I)
METHOD_CUES = re.compile(r"(we (?:ran|used|trained|evaluated|measured|compared|collected|"
                         r"conducted|built|implemented)|dataset|participants|samples|"
                         r"experiment|protocol|采用|方法|实验|数据集|样本)", re.I)


def has_number(s):
    return bool(re.search(r"\d", s))


def pick_result_sentences(sents, n):
    scored = []
    for s in sents:
        t = s["text"]
        if len(t) > 260 or HEAD_RE.match(t):
            continue
        score = 0
        if has_number(t):
            score += 3
        if RESULT_CUES.search(t):
            score += 3
        if re.search(r"(%|p\s*[<=>]|\bn\s*=|±|CI\b)", t):
            score += 2
        if 40 <= len(t) <= 180:
            score += 1
        if score >= 4:
            scored.append((score, s))
    scored.sort(key=lambda x: (-x[0], len(x[1]["text"])))
    picked, seen = [], set()
    for _, s in scored:
        key = norm_text(s["text"])[:80]
        if key in seen:
            continue
        seen.add(key)
        picked.append(s)
        if len(picked) >= n:
            break
    return picked


def pick_cues(sents, cue, limit, exclude=()):
    out, seen = [], set()
    for s in sents:
        t = s["text"]
        if t in exclude or norm_text(t)[:80] in {norm_text(x)[:80] for x in out}:
            continue
        if cue.search(t) and 30 <= len(t) <= 240 and not HEAD_RE.match(t):
            out.append(s)
            if len(out) >= limit:
                break
    return out


def short_title(s, limit=92):
    s = clean(s)
    s = re.sub(r"^(?:we|our results?|results?)\s+(?:find|show|found|showed|report|observed?)\s+(?:that\s+)?",
               "", s, flags=re.I)
    if len(s) <= limit:
        return s.rstrip(" .;:")
    cut = s[:limit]
    for sep in ("; ", ", which ", ", and ", ", "):
        idx = cut.rfind(sep)
        if idx > 40:
            return cut[:idx].rstrip(" ,;:") + "…"
    return cut.rstrip() + "…"


def source_of(s):
    return {"doc": s.get("doc"), "page": s.get("page"), "block": s.get("block"),
            "quote": s.get("text")}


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
    all_blocks, captions, tables = [], [], []
    for d in docs:
        if d.get("kind") not in ("pdf", "text", "json", "csv"):
            continue
        all_blocks.extend(d.get("blocks") or [])
        captions.extend(d.get("captions") or [])
        tables.extend(d.get("tables") or [])
    if not all_blocks:
        print("ERROR: no text blocks in sources; cannot outline", file=sys.stderr)
        sys.exit(2)
    units = split_units(all_blocks)
    sections, order = sectionize(units)
    # build sentence pools
    pools = {k: all_sentences(v) for k, v in sections.items()}
    flat = [s for v in pools.values() for s in v]
    if not flat:
        # fall back to raw blocks split by sentence
        flat = all_sentences([{"doc": b.get("doc"), "page": b.get("page"),
                               "block": b.get("id"), "text": b.get("text"),
                               "bbox": b.get("bbox")} for b in all_blocks])
        pools = {"body": flat}
    # title: biggest-font first-page line, else case title
    title = args.title
    if not title:
        first = sorted([u for u in units if u.get("page") == 1],
                       key=lambda u: -(u.get("font_size") or 0))
        title = (first[0]["text"] if first else units[0]["text"])[:180]
    title = clean(title).split("\n")[0][:180]

    slides = []

    def add(layout, stitle, bullets, notes, role, timing_w, source=None, claim=None, sents=None):
        srcs = []
        for s in (sents or []):
            item = source_of(s)
            if item.get("quote") and item not in srcs:
                srcs.append(item)
        slides.append({"id": f"s-{role}" + (f"-{sum(1 for x in slides if x.get('role') == role) + 1}"
                                            if any(x.get("role") == role for x in slides) else ""),
                       "layout": layout, "role": role, "title": stitle,
                       "claim": claim or (bullets[0] if bullets else None),
                       "bullets": bullets, "notes": notes,
                       "source": source or {}, "sources": srcs,
                       "timing_weight": timing_w})

    # opening
    q_pool = pools.get("abstract", []) + pools.get("intro", []) + pools.get("body", [])
    q_sents = pick_cues(q_pool, GAP_CUES, 3) or q_pool[:3]
    md_pool = pools.get("methods", []) + pools.get("body", [])
    method_sents = pick_cues(md_pool, METHOD_CUES, 5) or md_pool[:4]
    res_pool = list(pools.get("results", []))
    if not res_pool:
        excl = {norm_text(x["text"]) for k in ("discussion", "conclusion", "limitations")
                for x in pools.get(k, [])}
        res_pool = [s for s in flat if has_number(s["text"]) and norm_text(s["text"]) not in excl]
    result_sents = pick_result_sentences(res_pool, max(1, args.max_results) * 2)
    disc_pool = pools.get("discussion", []) + pools.get("conclusion", []) + pools.get("body", [])
    limit_sents = pick_cues(disc_pool, LIMIT_CUES, 3)
    concl_sents = pick_cues(disc_pool, CONCL_CUES, 3)
    if not concl_sents:
        concl_sents = disc_pool[:3]
    slides.append({"id": "s-title", "layout": "title", "role": "title", "title": title,
                   "subtitle": f"{args.audience} · {args.duration:g} min",
                   "notes": "Open with the research question and why this audience should care. "
                            "Do not read the slide; state the gap in one sentence.",
                   "claim": None, "bullets": [], "source": {}, "timing_weight": 0.05})
    if q_sents:
        bullets = [short_title(s["text"], 150) for s in q_sents[:3]]
        add("bullets", "Question and gap", bullets,
            "State the gap, then the question. Point back to the source quote if challenged.",
            "question", 0.12, source_of(q_sents[0]), claim=short_title(q_sents[0]["text"], 120),
            sents=q_sents[:3])
    if method_sents:
        # up to two method slides if there is enough evidence
        chunks = [method_sents[:4]]
        if len(method_sents) > 4:
            chunks.append(method_sents[4:8])
        for i, chunk in enumerate(chunks):
            bullets = [short_title(s["text"], 160) for s in chunk]
            add("bullets", "Approach" if i == 0 else "Method details", bullets,
                "Explain the design choices and controls, not every protocol step.",
                "approach", 0.09 if len(chunks) == 1 else 0.08, source_of(chunk[0]),
                claim=short_title(chunk[0]["text"], 120), sents=chunk)
    # results: one claim per slide
    if result_sents:
        n = min(args.max_results, max(1, len(result_sents)))
        per = max(1, len(result_sents) // n)
        for i in range(n):
            part = result_sents[i * per:(i + 1) * per] or [result_sents[min(i, len(result_sents) - 1)]]
            bullets = [short_title(s["text"], 170) for s in part[:3]]
            st = short_title(part[0]["text"], 92)
            add("bullets_figure" if i == 0 else "bullets", st, bullets,
                "Point to the figure, state the number and its uncertainty, then interpret.",
                "result", 0.42 / n, source_of(part[0]), claim=short_title(part[0]["text"], 120),
                sents=part[:3])
    if limit_sents:
        bullets = [short_title(s["text"], 160) for s in limit_sents]
        add("bullets", "Limitations", bullets,
            "Separate what the evidence supports from what it does not. Invite the obvious objection.",
            "limitation", 0.08, source_of(limit_sents[0]), claim=short_title(limit_sents[0]["text"], 100),
            sents=limit_sents[:3])
    if concl_sents:
        bullets = [short_title(s["text"], 160) for s in concl_sents]
        add("bullets", "Conclusion", bullets,
            "Restate the single take-home claim and the evidence behind it.",
            "conclusion", 0.08, source_of(concl_sents[0]), claim=short_title(concl_sents[0]["text"], 100),
            sents=concl_sents[:3])
    slides.append({"id": "s-closing", "layout": "closing", "role": "qa", "title": "Questions",
                   "subtitle": "Evidence map and speaker notes are in the deck.",
                   "notes": "Keep the evidence map open for Q&A; answer from the cited page, not memory.",
                   "claim": None, "bullets": [], "source": {}, "timing_weight": 0.04})
    # timing from weights
    total_w = sum(s.get("timing_weight", 0.1) for s in slides) or 1.0
    for s in slides:
        s["timing_s"] = max(15, round(args.duration * 60 * s.pop("timing_weight", 0.1) / total_w))
    total = sum(s["timing_s"] for s in slides)
    outline = {
        "schema_version": "1.1", "deck_id": "outline", "title": title,
        "audience": args.audience, "duration_min": args.duration,
        "target_slides": len(slides), "slides": slides,
        "evidence_map": [{"slide_id": s["id"], "claim": s.get("claim"),
                          "doc": (s.get("source") or {}).get("doc"),
                          "page": (s.get("source") or {}).get("page"),
                          "quote": (s.get("source") or {}).get("quote")}
                         for s in slides if s.get("source")],
        "provenance": {"created_by": "outline_paper.py", "timing_total_s": total,
                       "sections_found": order,
                       "sentences": {k: len(v) for k, v in pools.items()}},
    }
    ensure_dir(Path(args.out).parent)
    write_json(args.out, outline)
    print(json.dumps({"ok": True, "slides": len(slides), "timing_total_s": total,
                      "sections": order, "out": args.out}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
