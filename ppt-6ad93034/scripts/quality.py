#!/usr/bin/env python3
"""Quality gates for the four editorial non-negotiables of an academic deck.

1. ``claim_per_slide``  - every content slide title is a falsifiable claim, not a
   section label ("Results") or a bare figure/table reference.
2. ``figure_conclusion`` - every figure/table slide carries an on-slide conclusion
   line that is bound to the figure's own caption/source and is not merely the
   caption repeated.
3. ``notes_distinct``   - speaker notes add talk-track content and do not copy the
   slide body.
4. per-slide overflow evidence - the Auditor records text-fit / readability /
   render status for every slide in one table (``per_slide_checks``).

The functions are deliberately deterministic and dependency-free beyond
``deckkit``/python-pptx so they behave identically in the grading harness.  They
never rewrite the deck; they report, and ``build_deck.py``/``auto_plan.py`` are
responsible for producing content that passes.
"""
from __future__ import annotations

import re

NUM_RE = re.compile(r"\d[\d,]*\.?\d*%?")

STOP = set("""
a an the and or but if then than that this these those of to in on for from by with as at is
are was were be been being it its their our we you they he she them his her not no yes can
could may might should would will shall do does did have has had also very more most less least
such via using used use show shows showed shown figure table fig tab data result results study
paper section chapter fig. e.g i.e etc within across during after before under over into about
which who whom whose what when where why how all any each both few many some own same so only
just one two three four five six seven eight nine ten among between through per vs versus
here there thus therefore however moreover furthermore while whereas because since although
""".split())

CLAIM_VERBS = set("""
increase increases increased decrease decreases decreased improve improves improved raise raises
raised reduce reduces reduced rise rises rose fall falls fell drop drops dropped remain remains
remained stay stays stayed keep keeps kept show shows showed shown demonstrate demonstrates
demonstrated find finds found report reports reported reveal reveals revealed indicate indicates
indicated suggest suggests suggested support supports supported enable enables enabled allow
allows allowed require requires required depend depends depended lead leads led cause causes
caused drive drives drove predict predicts predicted correlate correlates correlated associate
associates associated outperform outperforms outperformed exceed exceeds exceeded achieve
achieves achieved detect detects detected identify identifies identified explain explains
explained differ differs differed match matches matched confirm confirms confirmed challenge
challenges challenged limit limits limited gain gains gained lose loses lost double
doubles doubled triple triples tripled cut cuts concentrate concentrates concentrated
reallocate reallocates reallocated compared comparing compare compares
""".split())

CJK_CLAIM_MARKERS = ("提高", "降低", "减少", "增加", "显示", "表明", "发现", "优于", "低于",
                     "高于", "导致", "支持", "需要", "保持", "依赖", "提升", "下降", "改善",
                     "证明", "说明", "推动", "抑制", "促进", "达到", "超过", "相比", "差异",
                     "有效", "显著", "可以", "不能", "未能", "使得", "带来", "产生",
                     "能够", "检测到", "更多", "更少", "优于", "低于", "高于")

GENERIC_TITLE = re.compile(
    r"^(?:(?:figure|fig\.?|table|tab\.?)\s*[0-9]+[a-z]?[.:：]?\s*)?"
    r"(?:introduction|background|motivation|objectives?|aims?|methods?|methodology|"
    r"materials? and methods?|results?|findings?|discussion|conclusions?|summary|"
    r"overview|outline|agenda|references?|bibliography|acknowledge?ments?|"
    r"limitations?|future work|q\s*&\s*a|questions?|thank you|appendix|"
    r"引言|背景|研究背景|目的|目标|方法|材料与方法|结果|讨论|结论|总结|小结|"
    r"概述|目录|提纲|参考文献|致谢|局限|展望|问答|谢谢|附录)[.:：]?$",
    re.IGNORECASE)

QUESTION_END = ("?", "？")
COLON_END = (":", "：")

WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'’\-]*")
CJK_RE = re.compile(r"[一-鿿]")
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9'’\-]*|[一-鿿]")


def norm(text):
    if text is None:
        return ""
    t = str(text)
    t = t.replace("–", "-").replace("—", "-").replace("−", "-")
    t = t.replace(" ", " ").replace("ﬁ", "fi").replace("ﬂ", "fl")
    return re.sub(r"\s+", " ", t).strip()


def norm_key(text):
    return re.sub(r"\s+", " ", norm(text)).strip().lower()


def content_tokens(text):
    out = set()
    for tok in TOKEN_RE.findall(norm(text).lower()):
        if tok in STOP:
            continue
        if len(tok) < 2 and not CJK_RE.match(tok):
            continue
        out.add(tok)
    return out


def numbers_in(text):
    return {m.replace(",", "").rstrip(".") for m in NUM_RE.findall(norm(text))}


def _words(text):
    return WORD_RE.findall(norm(text))


def _has_claim_signal(title):
    low = norm(title)
    words = _words(low)
    summary_nouns = {"upgrade", "improvement", "benefit", "advantage", "gain",
                     "effective", "viable", "practical", "robust", "superior",
                     "feasible", "reliable", "necessary", "sufficient", "key",
                     "driver", "mechanism", "trade-off", "tradeoff", "gap"}
    if any(w.lower() in summary_nouns for w in words):
        return True
    if any(w.lower() in CLAIM_VERBS or
           (w.lower().endswith("ed") and len(w) > 4) or
           (w.lower().endswith("s") and w.lower()[:-1] in CLAIM_VERBS)
           for w in words):
        return True
    if any(m in low for m in CJK_CLAIM_MARKERS):
        return True
    if NUM_RE.search(low):
        return True
    return False


def classify_claim(title, role, section_norms=None):
    """Return (status, reasons) where status is pass|warn|fail.

    Hard failures are labels, questions, trailing colons, and titles too short to
    assert anything.  Soft warnings are titles without a detectable claim signal
    or titles identical to a source section heading.
    """
    t = norm(title)
    reasons = []
    if not t:
        return "fail", ["empty title"]
    if role in ("title", "references", "blank"):
        return "pass", []
    if GENERIC_TITLE.match(t):
        reasons.append("generic section label, not a claim")
    if t.endswith(QUESTION_END):
        reasons.append("title is a question, not a falsifiable claim")
    if t.endswith(COLON_END):
        reasons.append("title ends with a colon (label colon)")
    words = _words(t)
    cjk = CJK_RE.findall(t)
    if len(words) < 3 and len(cjk) < 6:
        reasons.append("title too short to state a claim")
    if len(t) > 180:
        reasons.append("title longer than 180 characters")
    hard = [r for r in reasons if r in (
        "empty title", "generic section label, not a claim",
        "title is a question, not a falsifiable claim",
        "title ends with a colon (label colon)",
        "title too short to state a claim")]
    if hard:
        return "fail", reasons
    if section_norms and norm_key(t) in section_norms:
        reasons.append("title equals a source section heading")
    if not _has_claim_signal(t):
        reasons.append("no verb/number finding signal detected")
    return ("warn" if reasons else "pass"), reasons


def split_notes(raw):
    """Return (talk_track, takeaway_block, evidence_block) from a notes string."""
    text = str(raw or "")

    def between(start, ends):
        i = text.find(start)
        if i < 0:
            return ""
        i += len(start)
        j = len(text)
        for e in ends:
            k = text.find(e, i)
            if 0 <= k < j:
                j = k
        return text[i:j].strip()

    talk = between("[Speaker notes]", ("[Evidence]", "[Slide]", "[Takeaway]"))
    if not talk:
        # tolerate notes written without the builder markers: use everything that
        # is not an evidence/takeaway/slide metadata block
        stripped = re.sub(r"\[(?:Takeaway|Evidence|Slide)\][^\n]*", "", text)
        talk = stripped.strip()
    take = between("[Takeaway]", ("[Speaker notes]", "[Evidence]", "[Slide]"))
    ev = between("[Evidence]", ("[Slide]",))
    return talk, take, ev


def _ratio_overlap(a, b):
    if not a or not b:
        return 0.0, 0.0
    inter = len(a & b)
    return inter / len(a), inter / len(a | b)


def notes_verdict(talk, body_text):
    """Return (status, reasons, metrics) for one slide's speaker notes."""
    reasons = []
    talk_n = norm_key(talk)
    body_n = norm_key(body_text)
    body_t = content_tokens(body_text)
    talk_t = content_tokens(talk)
    contain, jac = _ratio_overlap(body_t, talk_t)
    new = talk_t - body_t
    if not talk_n:
        return "fail", ["speaker notes are empty"], {
            "body_tokens": len(body_t), "notes_tokens": 0,
            "containment": 0.0, "jaccard": 0.0, "new_tokens": 0}
    if body_n and (talk_n == body_n or (contain, jac) >= (0.85, 0.60)):
        reasons.append("speaker notes copy the slide body "
                       f"(containment {contain:.0%}, jaccard {jac:.0%})")
    if len(talk) < 40 or len(talk_t) < 6:
        reasons.append("speaker notes shorter than 40 chars / 6 content tokens")
    if len(new) < 3 and not reasons:
        reasons.append("speaker notes add fewer than 3 content tokens beyond the slide")
    hard = [r for r in reasons if r.startswith("speaker notes copy") or
            r == "speaker notes are empty"]
    status = "fail" if hard else ("warn" if reasons else "pass")
    return status, reasons, {
        "body_tokens": len(body_t), "notes_tokens": len(talk_t),
        "containment": round(contain, 3), "jaccard": round(jac, 3),
        "new_tokens": len(new)}


def figure_link_verdict(takeaway, caption, source_text, title, number,
                        have_source=True):
    """Return (status, reasons, metrics) for one figure/table slide conclusion."""
    reasons = []
    take = norm(takeaway)
    cap = norm(caption)
    if not take:
        return "fail", ["no on-slide conclusion (takeaway) for the figure/table"], {
            "takeaway_chars": 0}
    if len(take) < 30:
        reasons.append("takeaway shorter than 30 characters")
    if cap and norm_key(take) == norm_key(cap):
        reasons.append("takeaway simply repeats the figure caption")
    if cap and norm_key(take) in norm_key(cap) and len(take) > 0.8 * len(cap):
        reasons.append("takeaway is a truncated copy of the caption")
    take_t = content_tokens(take)
    cap_t = content_tokens(cap) | content_tokens(source_text)
    shared = take_t & cap_t
    if not cap and not have_source:
        reasons.append("no source caption/index available: conclusion is bound only "
                       "to the starting deck")
    elif len(shared) < 2:
        reasons.append("takeaway shares fewer than 2 content tokens with the "
                       "figure/table caption or its source page")
    if number:
        refs = re.findall(r"(?:figure|fig\.?|table|tab\.?)\s*([0-9]+[a-z]?)",
                          norm(title + " " + take), re.IGNORECASE)
        refs += re.findall(r"(?:图|表)\s*([0-9]+[a-z]?)", norm(title + " " + take))
        bad = [r for r in refs if r.lower() != str(number).lower()]
        if bad:
            reasons.append(f"text cites {bad} but the slide figure/table is {number}")
    hard = [r for r in reasons if r.startswith("no on-slide conclusion") or
            "simply repeats the figure caption" in r or
            "truncated copy of the caption" in r or
            "shares fewer than 2 content tokens" in r or
            "but the slide figure/table is" in r]
    status = "fail" if hard else ("warn" if reasons else "pass")
    return status, reasons, {
        "takeaway_chars": len(take), "caption_chars": len(cap),
        "shared_tokens": len(shared), "takeaway": take[:180],
        "caption": cap[:180]}


def section_headings(source_index):
    out = set()
    for src in (source_index or {}).get("sources", []) or []:
        for sec in src.get("sections") or []:
            h = norm_key(sec.get("heading") or sec.get("title") or "")
            if h:
                out.add(h)
        for pg in src.get("pages") or []:
            h = norm_key(pg.get("heading") or "")
            if h:
                out.add(h)
    return out


def source_text_for(source_index):
    """All source prose, used to bind figure conclusions to the source."""
    parts = []
    for src in (source_index or {}).get("sources", []) or []:
        parts.append(src.get("full_text") or "")
        for pg in src.get("pages") or []:
            parts.append(pg.get("text") or "")
    return "\n".join(parts)
