#!/usr/bin/env python3
"""Draft a complete, source-located content plan from the indexed source.

This is the deterministic fallback used when an agent has not authored a plan
and the case has no starting deck. It is deliberately extractive: every bullet
is a verbatim sentence (or a verbatim span of one) from the indexed source and
every slide carries the page/section locator, so nothing is invented. Figures
and tables come from the index captions and extracted image paths.

The draft is a starting point for the agent: review it against the paper,
merge/split slides, rewrite titles as claims and add speaker notes. Re-running
the pipeline with an edited plan changes nothing else.

Usage:
  python3 auto_plan.py --input /input --source-index work/source_index.json \
      --out work/plan.json [--case-id ID] [--max-slides 12]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deckkit as dk
import quality as ql
from discover_inputs import extract_constraints

HEAD_WORDS = (r"abstract|introduction|related work|background|motivation|"
              r"materials? and methods?|methods?|methodology|study design|"
              r"experimental setup|results?|findings|discussion|limitations?|"
              r"conclusions?|future work|references|acknowledg")
HEAD_RE = re.compile(
    r"^\s*(?:(?P<num>\d+(?:\.\d+)*)[.)]?\s+)?"
    r"(?P<name>" + HEAD_WORDS + r")\b[^\n]{0,90}$", re.IGNORECASE)
NUM_HEAD_RE = re.compile(r"^\s*(?P<num>\d+(?:\.\d+)*)[.)]?\s+(?P<name>[A-Z][^\n]{0,80})$")
CN_WORDS = (r"摘要|引言|前言|背景|相关工作|研究背景|材料与方法|方法|实验设计|"
            r"结果与分析|结果|讨论|局限性|局限|结论与展望|结论|展望|"
            r"参考文献|致谢")
CN_HEAD_RE = re.compile(
    r"^\s*(?:(?P<num>\d+(?:\.\d+)*)[.)、．]?\s*)?"
    r"(?P<name>" + CN_WORDS + r")(?P<rest>[^\n]*)$")
MD_RE = re.compile(r"^(#{1,6})\s*(.+?)\s*#*\s*$")
SENT_SPLIT = re.compile(r"(?<=[。！？])|(?<=[.!?])\s+|\n+")
SKIP_SECTIONS = re.compile(
    r"^(references|acknowledg|funding|conflict|supplement|参考文献|致谢|基金|利益冲突)", re.I)
NUM_RE = re.compile(r"\d")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def sentences(text: str):
    """Split prose without turning initials, abbreviations or page wraps into fragments."""
    protected = re.sub(r"<!--\s*page\s+\d+\s*-->", " ", text or "", flags=re.I)
    protected = re.sub(r"\b([A-Z])\.\s+", lambda m: m.group(1) + "␟ ", norm(protected))
    protected = re.sub(r"\b(e\.g|i\.e|et al|cf|vs|Fig|Figs|Eq|Dr|Prof)\.\s+",
                       lambda m: m.group(1) + "␟ ", protected, flags=re.I)
    out = []
    for raw in SENT_SPLIT.split(protected):
        s = norm(raw).replace("␟", ".")
        s = re.sub(r"^\s*\d+(?:\.\d+)*[.)]?\s+(?:" + HEAD_WORDS + r")\b\s*",
                   "", s, flags=re.I)
        s = re.sub(r"^\s*\d+(?:\.\d+)*[.)、．]?\s*(?:" + CN_WORDS + r")\s*",
                   "", s)
        if s and len(s) >= 20:
            out.append(s)
    return out


def find_quote_page(primary, quote):
    """Page number where a verbatim quote actually occurs (None if not found)."""
    nq = norm(quote)
    if not nq:
        return None
    pages = primary.get("pages") or []
    for pg in pages:
        if nq in norm(pg.get("text", "")):
            return int(pg.get("page", 0))
    frag = nq[: max(40, int(len(nq) * 0.7))]
    for pg in pages:
        if frag in norm(pg.get("text", "")):
            return int(pg.get("page", 0))
    return None


def _heading_only(text: str, heading: str = "") -> bool:
    """True when a candidate title is just a section label, not a claim."""
    t = norm(text)
    h = norm(heading)
    if not t:
        return True
    bare_h = re.sub(r"^\d+(?:\.\d+)*[.)、．]?\s*", "", h)
    if h and t in (h, bare_h):
        return True
    if re.match(r"^\d+(?:\.\d+)+\s+\S", t) and len(t.split()) <= 8:
        return True
    if re.match(r"^\d+(?:\.\d+)*[.)、．]?\s*(abstract|introduction|related work|"
                r"background|methods?|methodology|results?|findings|discussion|"
                r"limitations?|conclusions?|references|摘要|引言|前言|背景|方法|"
                r"结果|讨论|结论|参考文献)\s*$", t, re.I):
        return True
    words = len(re.findall(r"[A-Za-z0-9]+", t))
    cjk = len(re.findall(r"[\u4e00-\u9fff]", t))
    return words < 3 and cjk < 6


def _first_quote(section) -> str:
    """A verbatim, single-sentence quote from a section (authors/labels skipped)."""
    for sent in sentences(section.get("text", "")):
        if not _heading_only(sent, section.get("heading", "")):
            return trim(sent, 180)
    return trim(section.get("text", ""), 180)


def _takeaway_pool(page_text: str, full_text: str, caption: str,
                   number: str) -> list:
    """Sentences that can serve as a figure/table conclusion, best first."""
    cap_tokens = ql.content_tokens(caption)
    num = re.sub(r"\D", "", str(number or ""))
    scored = []
    for idx, sent in enumerate(sentences((page_text or "") + "\n" + (full_text or ""))):
        low = sent.strip().lower()
        if _heading_only(sent):
            continue
        if re.match(r"^(figure|fig\.?|table|图|表)\s*[0-9]", low):
            continue
        if len(sent) < 25:
            continue
        if not (ql._has_claim_signal(sent) or ql.numbers_in(sent)):
            continue
        score = 0
        if num and re.search(rf"(?:figure|fig\.?|图)\s*{re.escape(num)}\b", low):
            score += 3
        if len(cap_tokens & ql.content_tokens(sent)) >= 2:
            score += 1
        if ql.numbers_in(sent):
            score += 1
        scored.append((-score, idx, sent))
    scored.sort()
    return [x[2] for x in scored]


def ev_ref(primary, quote: str, default_page, heading: str = "") -> str:
    """Locator whose page is the page the (trimmed) quote actually occurs on."""
    page = find_quote_page(primary, quote) or default_page
    ref = f"p.{page}" if page not in (None, "") else "source"
    if heading:
        ref = f"{ref} {heading}".strip()
    return ref


def trim(s: str, limit: int = 240) -> str:
    s = norm(s)
    if len(s) <= limit:
        return s
    cut = s[:limit]
    # prefer a clause boundary
    for sep in ("; ", ", ", " — ", " - ", " "):
        i = cut.rfind(sep)
        if i > limit * 0.55:
            return cut[:i].rstrip(" ,;:")
    return cut.rstrip(" ,;:")


def concise_claim_title(text: str, limit: int = 120) -> str:
    """Keep dense statistical parentheses in the takeaway, not the visible title."""
    concise = re.sub(r"\s*\([^()]*\d[^()]*\)", "", norm(text))
    concise = re.sub(r"\s*[;；]\s*p\s*[=<>].*$", "", concise, flags=re.I)
    return trim(concise, limit)


def norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", norm(text)).strip().lower()


def _score_sentence(s: str) -> int:
    score = 0
    if ql.numbers_in(s):
        score += 3
    if ql._has_claim_signal(s):
        score += 2
    if len(s.split()) >= 8:
        score += 1
    if re.match(r"^(figure|fig\.?|table|图|表)\s*[0-9]+[.:：]", s.strip(), re.I):
        score -= 1
    return score


def choose_claim(sentences_list, fallback=""):
    """Pick a source sentence that reads as a claim (result-bearing when possible)."""
    best, best_score = None, -99
    for s in sentences_list or []:
        sc = _score_sentence(s)
        if sc > best_score:
            best, best_score = s, sc
    if best and best_score >= 2:
        return trim(best, 140)
    return trim(fallback or (sentences_list[0] if sentences_list else ""), 140)


def claim_from_figure(number, caption, full_text, page_text=""):
    """Return (claim_title, takeaway), preferring results on the figure's own page.

    Only when that page has no usable result does the search widen to the full
    source.  Figure labels are reduced to their numeric identifier before body
    citations are matched, and the caption itself is never recycled as a result.
    """
    label = str(number or "").strip()
    num_match = re.search(r"\d+[A-Za-z]?", label)
    num = num_match.group(0) if num_match else ""
    cap = norm(caption)
    cap_body = re.sub(r"^(figure|fig\.?|table|表|图)\s*[0-9A-Za-z]+[.:：]?\s*",
                      "", cap, flags=re.I)

    def select_take(corpus):
        if not corpus:
            return ""
        cite_re = (rf"(?:figure|fig\.?|图)\s*{re.escape(num)}(?![0-9A-Za-z])"
                   if num else None)
        excluded = {norm_key(cap), norm_key(cap_body)}
        cands = [s for s in sentences(corpus)
                 if norm_key(s) not in excluded
                 and ((cite_re and re.search(cite_re, s, re.I))
                      or ql.content_tokens(s) & ql.content_tokens(cap_body))]
        citing = [s for s in cands
                  if cite_re and re.search(cite_re, s, re.I) and _score_sentence(s) >= 3]
        take = choose_claim(citing, "") if citing else ""
        if take:
            return take
        pool = [s for s in sentences(corpus)
                if norm_key(s) not in excluded and _score_sentence(s) >= 3
                and len(ql.content_tokens(s) & ql.content_tokens(cap_body)) >= 2]
        return choose_claim(pool, "") if pool else ""

    take = select_take(page_text)
    if not take and full_text and norm_key(full_text) != norm_key(page_text):
        take = select_take(full_text)
    if not take:
        take = cap_body or cap
    if not cap_body:
        title = trim(f"{label} is shown in the source" if label else "Figure from the source", 120)
    elif take and norm_key(take) != norm_key(cap_body):
        title = concise_claim_title(take, 120)
    else:
        verb = "shows" if label.lower().startswith(("figure", "fig", "图")) else "reports"
        title = trim(f"{label} {verb} {cap_body[:1].lower() + cap_body[1:]}", 120)
    return title, trim(take, 180)


def table_claim(tbl):
    """State the table's most relevant numeric contrast in one claim sentence."""
    headers = tbl.get("headers") or []
    rows = tbl.get("rows") or []
    if len(rows) < 2:
        return ""
    for ci in range(max(len(r) for r in rows)):
        a = rows[0][ci] if ci < len(rows[0]) else ""
        b = rows[1][ci] if ci < len(rows[1]) else ""
        if a == b or not (ql.numbers_in(a) or ql.numbers_in(b)):
            continue
        label = headers[ci] if ci < len(headers) and headers[ci] else f"column {ci + 1}"
        r0 = rows[0][0] if rows[0] else "row 1"
        r1 = rows[1][0] if rows[1] else "row 2"
        return trim(f"{r1} vs {r0}: {label} {b} vs {a}", 140)
    return ""


def talk_notes(section_text, used_texts, page, heading, role="bullets"):
    """Build a talk track that does not copy the slide body.

    It uses one source sentence that is *not* on the slide as context, plus a
    delivery instruction. Nothing is invented as a finding.
    """
    used = {norm_key(u) for u in used_texts if u}
    extras = [s for s in sentences(section_text)
              if norm_key(s) not in used and len(s) >= 55]
    extra = extras[0] if extras else ""
    loc = f"p.{page}" + (f" {heading}" if heading else "")
    if role == "figure":
        lead = (f"Walk from the axes and legend to the comparison the panel makes; "
                f"then say the bottom line aloud. Locator: {loc}.")
    elif role == "table":
        lead = (f"Read the header, then the one row that carries the argument; do "
                f"not read every cell. Locator: {loc}.")
    elif role == "conclusion":
        lead = ("Close on the paper's own conclusion and name one limitation; do "
                "not add a stronger claim than the source supports.")
    else:
        lead = (f"Open by naming the question this slide answers ({loc}), then keep "
                f"the audience on the comparison instead of reading the bullets.")
    if extra:
        lead += f" Source context not shown on the slide: {trim(extra, 220)}"
    else:
        lead += (" Add one caveat from the paper's limitations before moving on.")
    return lead


def match_heading(raw: str, first_h1: bool):
    """Return (heading, rest, is_title) for a heading-like line, else None.

    Handles plain text ("1 Introduction"), Markdown ("## 2 Methods") and
    Chinese section headings ("2 方法 我们监测了..."). The document's first
    level-1 Markdown line is treated as the paper title, not a section.
    """
    line = raw.strip()
    if not line:
        return None
    md = MD_RE.match(line)
    if md:
        body = md.group(2).strip()
        if len(md.group(1)) == 1 and first_h1 and not (
                HEAD_RE.match(body) or NUM_HEAD_RE.match(body) or CN_HEAD_RE.match(body)):
            return (body, "", True)
        line = body
    if len(line) > 130:
        return None
    m = CN_HEAD_RE.match(line)
    if m:
        name = m.group("name")
        rest = (m.group("rest") or "").lstrip("：: .、．)）")
        return (name, rest, False)
    m = HEAD_RE.match(line) or NUM_HEAD_RE.match(line)
    if m and (not line.endswith(".") or re.match(r"^\s*\d", line)):
        name = line
        rest = ""
        # "2.1 Study design. We monitored ..." -> heading + body on one line
        if len(name) > 40 and ". " in name:
            head, tail = name.split(". ", 1)
            if len(head) <= 40:
                name, rest = head + ".", tail
        return (name, rest, False)
    return None


def page_sections(source):
    """Return [(page, heading, body_text)] in reading order."""
    sections = []
    current = None
    first_h1 = True
    for pg in source.get("pages", []):
        pno = int(pg.get("page", 0))
        text = pg.get("text", "") or ""
        for line in text.splitlines():
            raw = line.strip()
            if not raw:
                continue
            hit = match_heading(raw, first_h1)
            if hit:
                name, rest, is_title = hit
                first_h1 = False
                if is_title:
                    continue
                if SKIP_SECTIONS.match(name):
                    name = ""
                if name:
                    # Title/author lines collected before an explicit Abstract
                    # heading are front matter, not abstract evidence.
                    if current and not (current.get("implicit") and
                                        norm(name).lower() == "abstract"):
                        sections.append(current)
                    current = {"page": pno, "heading": norm(name.rstrip(".")),
                               "lines": [], "implicit": False}
                    if rest:
                        current["lines"].append(rest)
                    continue
            if current is None:
                current = {"page": pno,
                           "heading": "Abstract" if pno == 1 else f"Page {pno}",
                           "lines": [], "implicit": True}
            current["lines"].append(raw)
    if current:
        sections.append(current)
    for s in sections:
        s["text"] = norm("\n".join(s.pop("lines")))
    # merge consecutive parts with the same heading (page-split sections)
    merged = []
    for s in sections:
        if merged and merged[-1]["heading"].lower() == s["heading"].lower():
            merged[-1]["text"] = norm(merged[-1]["text"] + " " + s["text"])
        else:
            merged.append(s)
    return [s for s in merged if s.get("text")]


AFFIL_RE = re.compile(
    r"(?i)\b(university|universit[äé]t|institute|institut|department|laborator|"
    r"corresponding author|e-?mail|orcid|@)\b|大学|学院|研究所|研究院|"
    r"通讯作者|通信作者|邮箱")


def pick_bullets(text, want=4):
    sents = sentences(text)
    if not sents:
        return []
    # rank: numbers/claims first, keep reading order within a rank band
    scored = []
    for i, s in enumerate(sents):
        words = s.split()
        cjk = len(re.findall(r"[\u4e00-\u9fff]", s))
        # CJK sentences have no spaces; count characters instead of words
        if len(words) < 6 and cjk < 12:
            continue
        # author/affiliation lines are never slide bullets
        if AFFIL_RE.search(s) and not NUM_RE.search(s):
            continue
        if re.match(r"^[A-Z][\w.'-]+(?:, [A-Z][\w.'-]+){1,}(?: and [A-Z][\w.'-]+)?\s*[—–-]", s):
            continue
        score = 0
        if NUM_RE.search(s):
            score += 2
        if re.search(r"(we|our|this study|results?|showed?|found?|increase|decrease|"
                     r"improve|p =|p<|ci|auc|accuracy|percentage|%|表|图)", s, re.I):
            score += 1
        if 40 <= len(s) <= 220:
            score += 1
        scored.append((score, i, s))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = sorted(scored[:want], key=lambda x: x[1])
    return [trim(s) for _, _, s in picked]


def parse_pipe_table(text):
    """Parse the first pipe/multi-space table in a page's text; best effort."""
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line.count("|") >= 2:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 2 and any(cells):
                rows.append(cells)
    if len(rows) >= 3:
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        return {"headers": rows[0], "rows": rows[1:7],
                "caption": "", "font_pt": 12, "min_font_pt": 9}
    return None


def build_plan(case_json, source_index, case_id, max_slides):
    sources = source_index.get("sources") or []
    primary = None
    for s in sources:
        if s.get("pages"):
            primary = s
            break
    primary = primary or (sources[0] if sources else {})
    meta_md = primary.get("metadata") or {}
    sections = page_sections(primary)
    captions = primary.get("captions") or []
    figures = primary.get("figures") or []

    case = case_json or {}
    constraints = extract_constraints(case, None)
    title = (case.get("title") or case.get("paper_title") or meta_md.get("title")
             or (sections[0]["heading"] if sections else "") or "Academic presentation")
    authors = case.get("authors") or meta_md.get("author") or ""
    venue = case.get("venue") or case.get("event") or ""
    lang = str(case.get("language") or case.get("lang") or "").lower()
    if lang not in ("zh", "en"):
        full = primary.get("full_text", "") or ""
        cjk = len(re.findall(r"[一-鿿]", full))
        lang = "zh" if cjk > max(20, len(full) * 0.02) else "en"
    try:
        max_slides = int(constraints.get("slide_count") or max_slides)
    except (TypeError, ValueError):
        pass
    max_slides = max(5, min(int(max_slides), 60))

    slides = []
    used_claims = set()
    used_takeaways = set()
    subtitle = " · ".join(x for x in (norm(authors), norm(venue)) if x)
    first = sections[0] if sections else {"page": 1, "heading": "", "text": ""}
    first_sentences = sentences(first.get("text", ""))
    title_context = first_sentences[0] if first_sentences else first.get("text", "")
    slides.append({
        "role": "title",
        "title": norm(title)[:140],
        "subtitle": subtitle,
        "takeaway": trim(title_context, 180) if title_context else title,
        "notes": (f"Open with the paper's own framing on p.{first.get('page', 1)}. "
                  "State the question, why it matters and what the audience will see."),
        "evidence": [{"ref": ev_ref(primary, title_context, first.get("page", 1),
                                    first.get("heading", "")),
                      "quote": trim(title_context, 160) if title_context else ""}],
    })
    used_claims.add(norm_key(title))

    # content sections, leaving room for figures, a table and a closing slide
    budget = max_slides - 1
    fig_slides = []
    for fig in figures[: min(3, max(0, budget // 3))]:
        cap = norm(fig.get("caption") or "")
        if not cap:
            continue
        num = norm(fig.get("number") or "Figure")
        page_text = ""
        for pg in primary.get("pages", []):
            if int(pg.get("page", 0)) == int(fig.get("page", -1)):
                page_text = pg.get("text", "")
                break
        fig_title, fig_take = claim_from_figure(
            num, cap, primary.get("full_text") or "", page_text)
        fig_claim = trim(fig_title or cap, 120)
        cap_body = re.sub(r"^(figure|fig\.?|table|图|表)\s*[0-9A-Za-z]+[.:：]?\s*",
                          "", cap, flags=re.I)
        if norm_key(fig_claim) in used_claims or _heading_only(fig_claim):
            for alt in (trim(fig_take, 120), trim(cap_body, 120), trim(cap, 120)):
                if alt and norm_key(alt) not in used_claims and not _heading_only(alt):
                    fig_claim = alt
                    break
        used_claims.add(norm_key(fig_claim))
        if (not fig_take or _heading_only(fig_take)
                or norm_key(fig_take) in used_takeaways
                or norm_key(fig_take) in used_claims
                or norm_key(fig_take) == norm_key(fig_claim)
                or len(fig_take) < 25):
            cap_key = norm_key(cap_body)
            pool = [x for x in _takeaway_pool(page_text,
                                              primary.get("full_text") or "",
                                              cap, num)
                    if norm_key(x) not in used_takeaways
                    and norm_key(x) not in used_claims
                    and norm_key(x) != norm_key(fig_claim)
                    and not (cap_key and norm_key(x).startswith(cap_key[:40]))]
            if pool:
                fig_take = trim(pool[0], 180)
            elif not fig_take or _heading_only(fig_take):
                fig_take = trim(cap_body, 180)
        used_takeaways.add(norm_key(fig_take))
        quote_page = find_quote_page(primary, fig_take) or fig.get("page", "")
        fig_slides.append({
            "role": "figure",
            "title": fig_claim,
            "figure": {"path": fig.get("path", ""), "number": num,
                       "caption": cap, "ref": f"p.{fig.get('page', '')} {num}".strip()},
            "takeaway": trim(fig_take, 180),
            "notes": talk_notes(page_text or primary.get("full_text", ""),
                                [cap, fig_title, fig_take],
                                fig.get("page", ""), num, role="figure"),
            "evidence": [{"ref": f"p.{quote_page} source context",
                          "quote": trim(fig_take or cap, 160)}],
        })

    # table slide candidate: first parsed pipe table with a caption
    table_slide = None
    table_caps = [c for c in captions if c.get("kind") == "table"]
    if table_caps:
        cap = table_caps[0]
        tbl = None
        for pg in primary.get("pages", []):
            if int(pg.get("page", 0)) == int(cap.get("page", -1)):
                tbl = parse_pipe_table(pg.get("text", ""))
                break
        if tbl:
            raw_cap = norm(cap.get("text") or "")
            cap_clean = raw_cap
            if "|" in raw_cap:
                head = raw_cap.split(" | ")[0].strip()
                m = re.match(r"^(.*[.!?。！？])(?:\s+[^.!?]*)?$", head)
                cap_clean = (m.group(1) if m else head).strip()
            tbl["caption"] = cap_clean
            page_text = ""
            for pg in primary.get("pages", []):
                if int(pg.get("page", 0)) == int(cap.get("page", -1)):
                    page_text = pg.get("text", "")
                    break
            cap_body = re.sub(r"^(table|表)\s*[0-9A-Za-z]+[.:：]?\s*", "",
                              cap_clean, flags=re.I)
            tbl_claim = table_claim(tbl)
            if not tbl_claim:
                pool = [x for x in sentences(page_text)
                        if norm_key(x) != norm_key(cap_clean)
                        and _score_sentence(x) >= 3]
                tbl_claim = choose_claim(pool, "") if pool else ""
            if not tbl_claim:
                tbl_claim = cap_body or cap_clean
            table_slide = {
                "role": "table",
                "title": trim(tbl_claim, 140),
                "table": tbl,
                "takeaway": trim(tbl_claim, 180),
                "notes": talk_notes(page_text, [cap_clean, tbl_claim],
                                    cap.get("page", ""),
                                    cap.get("number", "Table"), role="table"),
                "evidence": [{"ref": ev_ref(primary, raw_cap or cap_clean,
                                            cap.get("page", ""),
                                            cap.get("number", "Table")),
                              "quote": raw_cap or cap_clean}],
            }

    reserve_closing = 1 if sections else 0
    content_budget = max(1, budget - len(fig_slides)
                         - (1 if table_slide else 0) - reserve_closing)
    closing_re = re.compile(r"conclusion|summary|outlook|结论|总结|结语", re.I)
    picked_sections = [s for s in sections[: content_budget + 3]
                       if not SKIP_SECTIONS.match(s.get("heading", ""))
                       and not closing_re.search(s.get("heading", ""))]
    body_sections = picked_sections[:content_budget]
    content_slides = []
    for sec in body_sections:
        bullets = pick_bullets(sec.get("text", ""), want=4)
        if not bullets:
            continue
        fresh = [b for b in bullets if norm_key(b) not in used_claims]
        claim = choose_claim(fresh or bullets, "")
        if (not claim or _heading_only(claim, sec.get("heading", ""))
                or norm_key(claim) in used_claims):
            subs = [x for x in sentences(sec.get("text", ""))
                    if not _heading_only(x, sec.get("heading", ""))
                    and len(x.split()) >= 4 and norm_key(x) not in used_claims]
            pick = ""
            for x in subs:
                if ql._has_claim_signal(x) or ql.numbers_in(x):
                    pick = x
                    break
            pick = pick or (subs[0] if subs else
                            (fresh[0] if fresh else
                             (bullets[0] if bullets else sec.get("heading", ""))))
            claim = trim(pick, 140)
        used_claims.add(norm_key(claim))
        # Keep the claim sentence out of the bullet list whenever another source
        # sentence can support it.  Never restore the duplicate merely to reach an
        # arbitrary two-bullet quota.
        remaining = [b for b in bullets if norm_key(b) != norm_key(claim)]
        if not remaining:
            remaining = [trim(x) for x in sentences(sec.get("text", ""))
                         if norm_key(x) != norm_key(claim)
                         and not _heading_only(x, sec.get("heading", ""))][:2]
        if not remaining:
            continue
        ev = []
        for b in remaining[:3]:
            q = trim(b, 150)
            ev.append({"ref": ev_ref(primary, q, sec.get("page", 1),
                                     sec.get("heading", "")), "quote": q})
        content_slides.append({
            "role": "bullets",
            "section": sec.get("heading", ""),
            "title": trim(claim, 140),
            "bullets": [{"text": b, "level": 0} for b in remaining],
            "takeaway": trim(claim, 180),
            "notes": talk_notes(sec.get("text", ""), remaining + [claim],
                                sec.get("page", ""), sec.get("heading", "")),
            "evidence": ev,
        })

    # closing slide: last conclusion-like section, else the last body section
    closing = None
    strong = re.compile(r"conclusion|summary|outlook|结论|总结|结语", re.I)
    weak = re.compile(r"discussion|limitations?|讨论|局限", re.I)
    for pattern in (strong, weak):
        for sec in reversed(sections):
            if SKIP_SECTIONS.match(sec.get("heading", "")):
                continue
            if pattern.search(sec.get("heading", "")):
                closing = sec
                break
        if closing is not None:
            break
    if closing is None and body_sections:
        closing = body_sections[-1]
    closing_slide = None
    if closing is not None:
        bullets = pick_bullets(closing.get("text", ""), want=3)
        if bullets:
            fresh = [b for b in bullets if norm_key(b) not in used_claims]
            claim = choose_claim(fresh or bullets, "")
            if (not claim or _heading_only(claim, closing.get("heading", ""))
                    or norm_key(claim) in used_claims):
                subs = [x for x in sentences(closing.get("text", ""))
                        if not _heading_only(x, closing.get("heading", ""))]
                pick = ""
                for x in subs:
                    if ql._has_claim_signal(x) or ql.numbers_in(x):
                        pick = x
                        break
                if not pick and subs:
                    pick = subs[0]
                claim = trim(pick or
                             (f"{closing.get('heading', 'Conclusion')}: "
                              f"{bullets[0]}" if bullets else
                              closing.get("heading", "Conclusions")), 140)
            used_claims.add(norm_key(claim))
            closing_slide = {
                "role": "conclusion",
                "title": trim(claim, 140),
                "bullets": [{"text": b, "level": 0} for b in bullets],
                "takeaway": trim(claim, 180),
                "notes": talk_notes(closing.get("text", ""), bullets + [claim],
                                    closing.get("page", ""),
                                    closing.get("heading", ""), role="conclusion"),
                "evidence": [{"ref": ev_ref(primary, trim(bullets[0], 150),
                                            closing.get("page", ""),
                                            closing.get("heading", "")),
                              "quote": trim(bullets[0], 150)}],
            }

    if closing_slide:
        distinct = [b for b in closing_slide.get("bullets", [])
                    if norm_key(b.get("text", "")) != norm_key(closing_slide.get("title", ""))]
        if distinct:
            closing_slide["bullets"] = distinct
        else:
            original = (closing_slide.get("bullets") or [{}])[0].get("text", "")
            concise = concise_claim_title(closing_slide.get("title", ""), 100)
            if original and norm_key(concise) != norm_key(original):
                closing_slide["title"] = concise
                closing_slide["takeaway"] = concise
            else:
                # A one-sentence section cannot honestly supply both a distinct
                # title and support; omit it rather than duplicate the sentence.
                closing_slide = None

    # A figure/table already carries its result claim; suppress a prose slide with
    # the same normalized title instead of presenting the evidence twice.
    reference_keys = {norm_key(value)
                      for s in fig_slides for value in (s.get("title", ""), s.get("takeaway", ""))}
    if table_slide:
        reference_keys.update(norm_key(table_slide.get(field, ""))
                              for field in ("title", "takeaway"))
    reference_keys.discard("")
    unique_content = []
    dropped_duplicates = []
    seen = set(reference_keys)
    for slide in content_slides:
        key = norm_key(slide.get("title", ""))
        if key and key in seen:
            dropped_duplicates.append({"title": slide.get("title", ""),
                                       "section": slide.get("section", ""),
                                       "reason": "claim already carried by a figure/table or earlier slide"})
            continue
        unique_content.append(slide)
        if key:
            seen.add(key)
    content_slides = unique_content

    # assemble: title -> first content -> figures -> remaining content -> table -> closing
    content_slides = content_slides[:max(1, budget - len(fig_slides)
                                         - (1 if table_slide else 0)
                                         - (1 if closing_slide else 0))]
    if fig_slides:
        at = min(len(content_slides), 1)
        content_slides[at:at] = fig_slides
    if table_slide:
        content_slides.append(table_slide)
    if closing_slide:
        content_slides.append(closing_slide)
    slides.extend(content_slides)
    slides = slides[:max_slides]
    footer = norm(venue) or norm(title)[:60]
    plan = {
        "case_id": case_id,
        "title": norm(title)[:140],
        "meta": {
            "source_kind": "auto_draft",
            "language": lang,
            "audience": constraints.get("audience") or case.get("audience") or "",
            "duration_min": (constraints.get("duration_min") or
                             case.get("duration_min") or case.get("time_minutes") or ""),
            "slide_count": len(slides),
            "min_body_pt": 14,
            "min_title_pt": 22,
            "continuation_suffix": " (cont.)",
            "footer": footer,
            "page_numbers": True,
            "warning": "auto-generated extractive draft from the indexed source; "
                       "review claims, numbers, figure captions and notes against "
                       "the paper before presenting",
        },
        "slides": slides,
        "uncertainties": [{"issue": "plan.auto_draft",
                           "detail": "auto titles are source sentences chosen for a "
                                     "claim signal; bullets are verbatim source "
                                     "sentences. An agent must still verify every "
                                     "number and figure caption, and may rewrite the "
                                     "claims for the audience."}],
    }
    plan["selection_audit"] = {"duplicate_claims_removed": dropped_duplicates}
    return plan


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--inputs", default=None, help="inputs.json from discover_inputs.py")
    ap.add_argument("--source-index", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--max-slides", type=int, default=12)
    args = ap.parse_args()
    case_json = {}
    inputs_path = Path(args.inputs) if args.inputs else Path(args.input) / "case.json"
    if inputs_path.exists():
        try:
            blob = json.loads(inputs_path.read_text(encoding="utf-8"))
            case_json = blob.get("case_json") or blob
        except Exception:
            case_json = {}
    si = dk.jload(args.source_index, {}) or {}
    case_id = (args.case_id or si.get("case_id")
               or case_json.get("case_id") or case_json.get("id") or "case")
    plan = build_plan(case_json, si, case_id, args.max_slides)
    dk.jdump(args.out, plan)
    n = len(plan["slides"])
    kinds = {}
    for s in plan["slides"]:
        kinds[s["role"]] = kinds.get(s["role"], 0) + 1
    print(f"auto plan: {n} slides -> {args.out} ({kinds})")
    if n < 3:
        print("warning: very few sections found; pass a hand-written plan for a "
              "better deck", file=sys.stderr)


if __name__ == "__main__":
    main()
