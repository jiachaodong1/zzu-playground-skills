#!/usr/bin/env python3
"""Plan an academic talk from a case, its task text and extracted sources.

This is the content-organisation stage: it turns "a paper + an audience + a
time limit + a slide budget" into a checkable plan before any slide is built.

Outputs (all under --outdir, default <work>/plan):
  talk_contract.json    goal, audience, duration, slide budget, template,
                        language, evidence/uncertainty rules and checkable goals
  audience_model.json   prior knowledge, concerns, likely challenges, term policy
  narrative_plan.json   ordered sections, slide slots, seconds per slide
  claim_ledger.json     every candidate claim with source, type, evidence
                        strength and status (stage | backup | cut)
  selection_audit.json  what was selected, what was cut and why (re-viewable)
  qa_bank.json          predicted questions with sourced answers, cited slide
                        and a backup-slide id
  talk_plan.json        the full stage-slide + backup-slide plan consumed by
                        draft_spec.py

Only extracted source sentences are used as scientific claims.  A derived
framing sentence (e.g. "This talk asks ...") is explicitly marked derived and
carries the source it was derived from.  Missing information is recorded as
uncertainty, never filled with invented content.

Usage:
  plan_talk.py --case /input/case.json [--task /input/task.md]
               --work /app/work --out /app/work/talk_plan.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (contains_quote, ensure_dir, find_key_paths, norm_text,
                    now_utc_iso, read_json, write_json)
import outline_paper as op


# --------------------------------------------------------------- profiles ----
PROFILES = {
    "group": {
        "label": "group meeting",
        "min_per_slide": 2.0,
        "background_ratio": 0.10,
        "likely_questions": ["What is the progress since the last meeting?",
                             "Which result is solid and which is preliminary?",
                             "What is the main risk / blocker?",
                             "What is the next experiment?"],
        "concerns": ["progress versus plan", "method pitfalls", "preliminary vs confirmed",
                     "next steps and risks"],
        "sections": [
            ("title", 1, 1, 0.03), ("question", 1, 2, 0.10),
            ("method", 1, 3, 0.20), ("results", 2, 6, 0.45),
            ("limitations", 0, 1, 0.06), ("conclusion", 1, 1, 0.12),
            ("qa", 1, 1, 0.04),
        ],
    },
    "defense": {
        "label": "thesis defense",
        "min_per_slide": 1.2,
        "background_ratio": 0.22,
        "likely_questions": ["What is genuinely new here?",
                             "Which controls rule out the alternative explanation?",
                             "How far can the result be generalised?",
                             "What is the statistical basis for the main claim?",
                             "What would you do differently?"],
        "concerns": ["novelty and contribution", "rigour and controls",
                     "statistical validity", "boundaries of the claim"],
        "sections": [
            ("title", 1, 1, 0.03), ("question", 1, 2, 0.10),
            ("background", 1, 2, 0.10), ("aims", 0, 1, 0.05),
            ("method", 1, 3, 0.17), ("results", 3, 6, 0.37),
            ("limitations", 1, 1, 0.07), ("conclusion", 1, 1, 0.07),
            ("qa", 1, 1, 0.04),
        ],
    },
    "review": {
        "label": "review panel",
        "min_per_slide": 1.5,
        "background_ratio": 0.15,
        "likely_questions": ["How strong is the evidence for the main conclusion?",
                             "What are the sample sizes and uncertainty?",
                             "Is the analysis reproducible?",
                             "What are the limitations and the alternative explanations?",
                             "What is the impact and cost?"],
        "concerns": ["evidence strength", "sample size and statistics",
                     "reproducibility", "limitations and impact"],
        "sections": [
            ("title", 1, 1, 0.03), ("question", 1, 2, 0.09),
            ("background", 0, 2, 0.08), ("method", 1, 3, 0.18),
            ("results", 3, 7, 0.42), ("limitations", 1, 2, 0.08),
            ("conclusion", 1, 1, 0.08), ("qa", 1, 1, 0.04),
        ],
    },
    "conference": {
        "label": "conference talk",
        "min_per_slide": 0.9,
        "background_ratio": 0.14,
        "likely_questions": ["What is the one-sentence contribution?",
                             "How does this compare with the state of the art?",
                             "What is the evidence for the claimed gain?",
                             "What are the failure cases?"],
        "concerns": ["one clear contribution", "comparison to prior work",
                     "evidence for the gain", "failure cases"],
        "sections": [
            ("title", 1, 1, 0.03), ("question", 1, 2, 0.10),
            ("method", 1, 2, 0.18), ("results", 3, 6, 0.47),
            ("conclusion", 1, 1, 0.18), ("qa", 1, 1, 0.04),
        ],
    },
    "grant": {
        "label": "grant / project review",
        "min_per_slide": 1.4,
        "background_ratio": 0.20,
        "likely_questions": ["What is the gap and why now?",
                             "Is the approach feasible?",
                             "What preliminary evidence exists?",
                             "What is the risk and the fallback?",
                             "What is the expected impact?"],
        "concerns": ["gap and significance", "feasibility", "preliminary evidence",
                     "risk and fallback", "impact"],
        "sections": [
            ("title", 1, 1, 0.03), ("question", 1, 2, 0.10),
            ("background", 1, 2, 0.10), ("aims", 1, 1, 0.06),
            ("method", 1, 3, 0.18), ("results", 2, 5, 0.36),
            ("limitations", 1, 2, 0.09), ("conclusion", 1, 1, 0.07),
            ("qa", 1, 1, 0.04),
        ],
    },
    "general": {
        "label": "academic talk",
        "min_per_slide": 1.5,
        "background_ratio": 0.20,
        "likely_questions": ["What question does this work answer?",
                             "How was it measured?",
                             "What is the main evidence?",
                             "What are the limitations?"],
        "concerns": ["question and motivation", "method", "evidence", "limitations"],
        "sections": [
            ("title", 1, 1, 0.03), ("question", 1, 2, 0.11),
            ("background", 0, 2, 0.09), ("method", 1, 3, 0.19),
            ("results", 2, 6, 0.40), ("limitations", 0, 2, 0.07),
            ("conclusion", 1, 1, 0.07), ("qa", 1, 1, 0.04),
        ],
    },
}

TYPE_PATTERNS = [
    ("defense", r"答辩|学位论文|毕业|thesis\s*(?:defen[cs]e|committee)|viva|dissertation"),
    ("review", r"评审|评估|基金|结题|grant|review\s*panel|study\s*section|rebuttal|funding"),
    ("group", r"组会|周会|lab\s*meeting|group\s*meeting|seminar|progress|进度|研讨"),
    ("conference", r"会议|大会|conference|symposium|workshop|poster|oral|学术报告"),
]

RESULT_CUES = re.compile(
    r"(increase|decrease|improv|reduc|outperform|higher|lower|gain|achiev|reach|"
    r"significant|p\s*[<=>]|accuracy|error|precision|recall|auc|f1|correlat|"
    r"提高|降低|提升|下降|显著|准确|误差|增益|达到|优于)", re.I)
GAP_CUES = re.compile(
    r"(we ask|whether|unclear|little is known|remains|gap|challenge|unknown|"
    r"not (?:established|known|clear)|missing|whether|是否|尚不清楚|问题|挑战|空白|未知|缺失|缺乏|尚未)", re.I)
STRONG_LIMIT_CUES = re.compile(
    r"(limited by|limitation(?:s)?\s*(?:is|are|of|:)|only (?:a |one |single )?|"
    r"small sample|cannot be|does not (?:generalize|extend)|局限(?:是|在于)|仅)", re.I)
LIMIT_CUES = re.compile(
    r"(limit|limitation|caveat|not (?:generalize|test)|future work|small sample|"
    r"cannot|only|constrain|weakness|局限|限制|不足|有待|不能|仅)", re.I)
CONCL_CUES = re.compile(
    r"(conclude|in summary|support|suggest|demonstrat|we show|our (?:data|results)|"
    r"表明|说明|结论|综上|支持)", re.I)
METHOD_CUES = re.compile(
    r"(we (?:ran|used|trained|evaluated|measured|compared|collected|conducted|built|"
    r"implemented|performed|applied|assembled)|dataset|participants|samples|"
    r"experiment|protocol|采用|方法|实验|数据集|样本|测量|采集)", re.I)
NOVEL_CUES = re.compile(
    r"(novel|first|we (?:propose|present|introduce|develop)|contribution|"
    r"unlike prior|previous work|创新|首次|我们提出|本文提出|贡献|不同于)", re.I)
STAT_CUES = re.compile(
    r"(p\s*[<=>]\s*0?\.\d+|95\s*%\s*ci|confidence interval|±|"
    r"standard deviation|\bs\.d\.|\bsem\b|n\s*=\s*\d+)", re.I)
HEDGE_CUES = re.compile(
    r"\b(may|might|could|suggest|appears?|likely|potential|possible|preliminary|"
    r"hypothesi[sz]e)\b|可能|提示|初步|推测", re.I)
MECH_CUES = re.compile(
    r"(mechanis|because|drives?|mediat|pathway|cascade|upstream|downstream|"
    r"receptor|inhibit|activate|机制|驱动|介导|通路|上游|下游|抑制|激活)", re.I)
NEXT_CUES = re.compile(
    r"(future work|next step|will (?:test|examine|extend)|further stud|"
    r"后续|下一步|进一步|未来)", re.I)
REPRO_CUES = re.compile(
    r"(data availability|code availability|available (?:at|from)|repository|"
    r"zenodo|github|数据可用|代码可用|公开)", re.I)

ROLE_HUMAN = {
    "title": "Title", "question": "Question & gap", "background": "Background",
    "aims": "Aim & contribution", "method": "Approach", "result": "Result",
    "limitations": "Limitations", "conclusion": "Conclusion", "qa": "Q&A",
    "figure": "Figure", "evidence": "Evidence overview", "next": "Next steps",
}
ROLE_WEIGHT = {"title": 0.5, "question": 1.1, "background": 1.0, "aims": 0.9,
               "method": 1.25, "result": 1.9, "limitations": 1.15,
               "conclusion": 1.1, "qa": 0.7, "figure": 1.5, "evidence": 1.2,
               "next": 1.0}


# ------------------------------------------------------------------ utils ----
def _first(case, names):
    for _, v in find_key_paths(case, names):
        if isinstance(v, (str, int, float)) and str(v).strip():
            return v
    return None


def _contract(case):
    for _, v in find_key_paths(case, ["output_contract", "outputContract",
                                      "expected_outputs", "required_outputs", "contract"]):
        if isinstance(v, dict):
            return v
    return {}


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"\d+(?:\.\d+)?", str(v or ""))
    return float(m.group(0)) if m else None


def parse_task(text):
    """Pull audience, duration, slide budget and language hints from task.md."""
    text = str(text or "")
    out = {"duration_min": None, "slides": None, "audience": None, "language": None}
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:分钟|minutes?|mins?\b|min\b)", text, re.I)
    if m:
        out["duration_min"] = float(m.group(1))
    m = re.search(r"(?:不超过|最多|共|总计|限|about|approximately|~)?\s*(\d+)\s*"
                  r"(?:页|张\s*幻灯片|slides?|pages?|张\s*PPT)", text, re.I)
    if m:
        out["slides"] = int(m.group(1))
    for key, pat in (("defense", r"答辩|thesis committee|defense"), ("review", r"评审|基金|grant"),
                     ("group", r"组会|lab meeting|group meeting"), ("conference", r"会议|conference")):
        if re.search(pat, text, re.I):
            out["audience"] = out["audience"] or key
    if re.search(r"中文|Chinese|汉语", text):
        out["language"] = "zh"
    elif re.search(r"\bEnglish\b|英文", text, re.I):
        out["language"] = "en"
    return out


def infer_talk_type(*texts):
    blob = " ".join(str(t or "") for t in texts)
    for name, pat in TYPE_PATTERNS:
        if re.search(pat, blob, re.I):
            return name
    return "general"


def clean_claim(text, limit=120):
    """Turn a source sentence into a stand-alone, speakable claim sentence."""
    s = op.clean(text)
    m = re.search(r"\b(?:found|showed|demonstrated|observed|reported)\s+that\s+(.+)$",
                  s, re.I)
    if m and len(m.group(1)) > 25:
        s = m.group(1)
    m = re.search(r"发现\s*(.+)$", s)
    if m and len(m.group(1)) > 10:
        s = m.group(1)
    s = re.sub(r"^(?:here\s+)?(?:we|our (?:data|results|study))\s+"
               r"(?:find|found|show|showed|demonstrate|demonstrated|report|reported|"
               r"observe|observed|suggest|suggested)\s+(?:that\s+)?", "", s, flags=re.I)
    s = re.sub(r"^results?\s+(?:show|showed|indicate|indicated)\s+(?:that\s+)?", "",
               s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" -–—,;:")
    if not s:
        return ""
    if len(s) > limit:
        cut = s[:limit]
        # never cut inside parentheses
        if cut.count("(") > cut.count(")"):
            cut = cut[:cut.rfind("(")]
        for sep in ("; ", " — ", ", which ", ", and ", ", "):
            i = cut.rfind(sep)
            if i >= max(35, limit // 2):
                cut = cut[:i]
                break
        s = cut.rstrip(" ,;:(-–—")
        # do not end on a function word
        s = re.sub(r"\s+(?:at|of|with|the|a|an|in|on|for|to|by|from|and|or|that)$", "",
                   s, flags=re.I)
        s = s.rstrip(" ,;:(-–—")
    s = re.sub(r"^(?:however|moreover|therefore|thus|in contrast|by contrast|"
               r"nevertheless|importantly)[,:]?\s+", "", s, flags=re.I)
    s = re.sub(r"^(?:然而|但是|因此|此外|同时|总之)[，,]?\s*", "", s)
    s = re.sub(r"^that\s+(?=[a-z])", "", s)
    if s and s[0].islower():
        s = s[0].upper() + s[1:]
    return s


def sentence_has_number(s):
    return bool(re.search(r"\d", s))


def numbers_in(text):
    return re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])", str(text or ""))


def clip_bullet(text, limit=150):
    return clean_claim(text, limit)


def source_of(unit):
    return {"doc": unit.get("doc"), "page": unit.get("page"),
            "block": unit.get("block"), "quote": unit.get("text")}


# ------------------------------------------------------------ contract ------
def build_contract(case, task_text, inv, outline, figs):
    contract = _contract(case)
    t = parse_task(task_text)
    audience_raw = (_first(case, ["audience", "target_audience", "listeners", "venue"]) or
                    inv.get("audience") or t.get("audience") or "academic audience")
    duration = (_num(_first(case, ["duration_min", "minutes", "talk_length_min",
                                   "time_limit_min", "duration"])) or
                _num(inv.get("duration_min")) or t.get("duration_min") or 12.0)
    duration = max(3.0, min(90.0, float(duration)))
    goal_explicit = _first(case, ["report_goal", "goal", "objective", "purpose", "aim"])
    goal = str(goal_explicit).strip() if goal_explicit else ""
    talk_type = infer_talk_type(
        str(_first(case, ["talk_type", "report_type", "task_type", "mode", "context"]) or ""),
        audience_raw, goal, task_text, str(_first(case, ["title"]) or ""), " ".join(
            str(v) for _, v in find_key_paths(case, ["talk_type", "report_type"])))
    profile = PROFILES.get(talk_type, PROFILES["general"])

    lang = str(_first(case, ["language", "lang"]) or t.get("language") or
               (contract.get("language") if isinstance(contract, dict) else None) or "").lower()
    if lang not in ("en", "zh"):
        blob = " ".join(str(s.get("title") or "") for s in (outline.get("slides") or []))
        cjk = sum(1 for ch in blob if "㐀" <= ch <= "鿿")
        lang = "zh" if cjk > max(6, len(blob) * 0.05) else "en"

    slides_target = None
    for k in ("slides", "slide_count", "num_slides", "target_slides", "slides_required"):
        v = contract.get(k) if isinstance(contract, dict) else None
        if isinstance(v, int) and not isinstance(v, bool):
            slides_target = v
            break
    slide_limit = None
    for k in ("max_slides", "slide_limit", "slides_max", "page_limit"):
        v = contract.get(k) if isinstance(contract, dict) else None
        if isinstance(v, int) and not isinstance(v, bool):
            slide_limit = v
            break
    if slides_target is None:
        v = _first(case, ["slide_count", "num_slides", "target_slides"])
        if _num(v):
            slides_target = int(_num(v))
    if slides_target is None:
        slides_target = int(t.get("slides") or 0) or None
    if slides_target is None:
        slides_target = max(5, min(24, int(round(duration / profile["min_per_slide"]))))
    if slide_limit is not None:
        slides_target = min(slides_target, slide_limit)
    slides_target = max(4, min(30, int(slides_target)))

    goal_map = {
        "group": "Align the group on progress, the method and the main risk; agree the next step.",
        "defense": "Convince the committee of one novel, well-controlled contribution and state its boundaries.",
        "review": "Let the panel judge the strength of the evidence and the limits of the conclusion.",
        "conference": "Communicate one contribution and the evidence for it in the time available.",
        "grant": "Establish the gap, the feasibility and the expected impact of the proposed work.",
        "general": "Explain the question, method, evidence and conclusion to this audience.",
    }
    if not goal:
        goal = goal_map.get(talk_type, goal_map["general"])

    template = dict(inv.get("template") or {})
    rules = contract.get("evidence_rules") or contract.get("rules") or {}
    if not isinstance(rules, dict):
        rules = {}
    return {
        "schema_version": "1.0",
        "created_at": now_utc_iso(),
        "case_id": inv.get("case_id") or case.get("case_id") or case.get("id"),
        "title": (inv.get("title") or case.get("title") or
                  (outline.get("title") if outline else None) or "Research talk"),
        "talk_type": talk_type,
        "talk_type_label": profile["label"],
        "audience": str(audience_raw),
        "goal": goal,
        "duration_min": round(duration, 2),
        "slides_target": slides_target,
        "slide_limit": slide_limit,
        "language": lang,
        "template": template,
        "output_contract": contract,
        "evidence_rules": {
            "every_claim_needs_source": True,
            "quote_must_resolve_on_cited_page": True,
            "numbers_must_occur_in_materials": True,
            "mark_evidence_strength": True,
            "uncertainty_must_be_reported": True,
            **rules,
        },
        "checkable_goals": [
            {"id": "g1", "goal": "Audience can restate the single main claim",
             "check": "conclusion slide carries a sourced claim; notes repeat it once"},
            {"id": "g2", "goal": f"Talk fits {duration:g} minutes / {slides_target} stage slides",
             "check": "sum(slide timing_s) within 10% of duration; stage slide count equals target"},
            {"id": "g3", "goal": "Every scientific number is traceable",
             "check": "numbers on stage slides occur in the materials; quotes resolve on the cited page"},
            {"id": "g4", "goal": f"Anticipate this audience's {len(profile['concerns'])} main concerns",
             "check": "Q&A bank covers each concern with a sourced answer or an explicit not-stated answer"},
            {"id": "g5", "goal": "The selection is reviewable",
             "check": "selection_audit.json lists cut candidates with a reason for each"},
        ],
        "source_materials": [m for m in (inv.get("materials") or []) if isinstance(m, str)],
        "figure_count": len(figs),
        "uncertainty": [],
    }


def build_audience(contract):
    profile = PROFILES.get(contract["talk_type"], PROFILES["general"])
    aud = contract["audience"].lower()
    if re.search(r"评审|panel|grant|基金|expert|专家|同行", aud):
        prior = "expert"
    elif re.search(r"学生|public|general|beginner|newcomer|新生|科普", aud):
        prior = "novice"
    elif re.search(r"答辩委员会|committee|interdisciplinary|合作者|collaborator|导师", aud):
        prior = "mixed"
    else:
        prior = "mixed" if contract["talk_type"] in ("defense", "review", "grant") else "expert"
    if contract["talk_type"] == "conference":
        prior = "expert"
    term_policy = {
        "expert": "Use domain terms without expansion; define only non-standard symbols.",
        "mixed": "Expand each acronym at first use; one clause of context for cross-field terms.",
        "novice": "Define core terms on a background slide; keep mechanism detail in notes.",
    }[prior]
    return {
        "schema_version": "1.0",
        "audience": contract["audience"],
        "talk_type": contract["talk_type"],
        "prior_knowledge": prior,
        "background_ratio_target": profile["background_ratio"],
        "primary_concerns": profile["concerns"],
        "likely_challenges": profile["likely_questions"],
        "term_policy": term_policy,
        "evidence_depth": ("show effect sizes, uncertainty, controls and n"
                           if prior in ("expert", "mixed") else
                           "show the headline result and explain what it means"),
        "implications_for_plan": [
            f"Background should be about {int(profile['background_ratio'] * 100)}% of the talk.",
            "Put one claim and one piece of evidence on each results page.",
            "Keep method detail proportional to the audience's need to trust the result.",
        ],
    }


# ------------------------------------------------------------ narrative -----
def allocate_sections(target, profile):
    sections = profile["sections"]
    alloc = {role: int(mn) for role, mn, mx, w in sections}
    caps = {role: int(mx) for role, mn, mx, w in sections}
    weights = {role: float(w) for role, mn, mx, w in sections}
    if target < sum(alloc.values()):
        # collapse to the smallest viable arc for very short talks
        order = ["title", "question", "method", "results", "conclusion", "qa"]
        alloc = {r: 0 for r in alloc}
        for r in order:
            if r in alloc:
                alloc[r] = 1
        target = max(1, target)
        while sum(alloc.values()) > target:
            for r in ("method", "question", "conclusion", "qa"):
                if alloc.get(r, 0) > (1 if r in ("title", "qa") else 0) and sum(alloc.values()) > target:
                    alloc[r] -= 1
        return alloc
    remaining = target - sum(alloc.values())
    guard = 0
    while remaining > 0 and guard < 200:
        guard += 1
        open_roles = [r for r in alloc if alloc[r] < caps[r]]
        if not open_roles:
            break
        wsum = sum(weights[r] for r in open_roles) or 1.0
        assigned = 0
        for r in sorted(open_roles, key=lambda x: -weights[x]):
            if remaining <= 0:
                break
            add = max(1, int(round(remaining * weights[r] / wsum)))
            add = min(add, caps[r] - alloc[r], remaining)
            alloc[r] += add
            remaining -= add
            assigned += add
        if assigned == 0:
            break
    return alloc


def allocate_time(roles, duration_min):
    weights = [max(0.2, ROLE_WEIGHT.get(r, 1.0)) for r in roles]
    total = sum(weights) or 1.0
    secs = [max(15, int(round(duration_min * 60 * w / total))) for w in weights]
    # correct rounding drift on the largest non-title slide
    if secs:
        drift = int(round(duration_min * 60)) - sum(secs)
        idx = max(range(len(secs)), key=lambda i: secs[i])
        secs[idx] = max(15, secs[idx] + drift)
    return secs


# --------------------------------------------------------------- claims -----
def merge_line_blocks(blocks):
    """Join PDF/text lines that are wrapped continuations of the same sentence."""
    out = []
    for b in blocks:
        b = dict(b)
        if out and b.get("type") == "body" and out[-1].get("type") == "body" \
                and b.get("doc") == out[-1].get("doc") and b.get("page") == out[-1].get("page"):
            prev = out[-1]
            ptxt = str(prev.get("text") or "").rstrip()
            ntxt = str(b.get("text") or "").lstrip()
            if ptxt and ntxt and re.match(r"^[a-z(\[]", ntxt) and \
                    not re.search(r"[.?!:;。！？：；]\s*$", ptxt):
                prev["text"] = ptxt + " " + ntxt
                pb, nb = prev.get("bbox") or [0, 0, 0, 0], b.get("bbox") or [0, 0, 0, 0]
                try:
                    prev["bbox"] = [min(pb[0], nb[0]), min(pb[1], nb[1]),
                                    max(pb[2], nb[2]), max(pb[3], nb[3])]
                except Exception:
                    pass
                continue
        out.append(b)
    return out


def collect_units(sources):
    docs = sources.get("documents") or []
    blocks, captions, tables = [], [], []
    for d in docs:
        if d.get("kind") not in ("pdf", "text", "json", "csv"):
            continue
        if d.get("kind") in ("pdf", "text"):
            dblocks = d.get("blocks") or []
            for b in dblocks:
                if b.get("type") == "body" and (b.get("font_size") or 0) > 0:
                    b = dict(b)
                    b["text"] = re.sub(r"\s*\n\s*", " ", str(b.get("text") or ""))
                blocks.append(b)
            blocks = merge_line_blocks(blocks)
        captions.extend(d.get("captions") or [])
        tables.extend(d.get("tables") or [])
    units = op.split_units(blocks) if blocks else []
    sections, order = op.sectionize(units) if units else ({}, [])
    pools = {k: op.all_sentences(v) for k, v in sections.items()}
    for k, arr in pools.items():
        for s in arr:
            s["section"] = k
    flat = [s for v in pools.values() for s in v]
    if not flat and blocks:
        flat = op.all_sentences([{"doc": b.get("doc"), "page": b.get("page"),
                                  "block": b.get("id"), "text": b.get("text"),
                                  "bbox": b.get("bbox")} for b in blocks])
        for s in flat:
            s["section"] = "body"
        pools = {"body": flat}
    return blocks, captions, tables, units, sections, order, pools, flat


def classify(s, section):
    t = s.get("text") or ""
    if LIMIT_CUES.search(t) and section in ("discussion", "conclusion", "limitations"):
        return "limitation"
    if LIMIT_CUES.search(t) and section in ("abstract", "intro", "body") and STRONG_LIMIT_CUES.search(t):
        return "limitation"
    if section == "limitations":
        return "limitation"
    if NEXT_CUES.search(t):
        return "next"
    if REPRO_CUES.search(t):
        return "repro"
    if NOVEL_CUES.search(t):
        return "novelty"
    if section == "results":
        return "result"
    if has_num(t) and RESULT_CUES.search(t) and (
            STAT_CUES.search(t) or re.search(r"\b(found|showed|observed)\s+that", t, re.I)):
        return "result"
    if section == "conclusion" or (section == "discussion" and CONCL_CUES.search(t)):
        return "conclusion"
    if section == "methods":
        return "method"
    if METHOD_CUES.search(t) and section not in ("results",):
        return "method"
    if section in ("conclusion", "discussion") and CONCL_CUES.search(t):
        return "conclusion"
    if has_num(t) and RESULT_CUES.search(t):
        return "result"
    if section in ("abstract", "intro", "body") and GAP_CUES.search(t):
        return "gap"
    if CONCL_CUES.search(t) and section in ("abstract", "conclusion", "discussion", "body"):
        return "conclusion"
    return "background"


def has_num(s):
    return bool(re.search(r"\d", str(s or "")))


def result_score(s, page_fig):
    t = s.get("text") or ""
    score = 0.0
    if has_num(t):
        score += 3
    if RESULT_CUES.search(t):
        score += 2.5
    if STAT_CUES.search(t):
        score += 2
    if 30 <= len(t) <= 220:
        score += 1
    if page_fig:
        score += 1.2
    if HEDGE_CUES.search(t):
        score -= 1.5
    if op.HEAD_RE.match(t):
        score -= 5
    return score


def strength_of(s, kind):
    t = s.get("text") or ""
    if kind in ("result", "figure"):
        if has_num(t) and STAT_CUES.search(t) and not HEDGE_CUES.search(t):
            return "strong"
        if has_num(t) and not HEDGE_CUES.search(t):
            return "moderate"
        if RESULT_CUES.search(t) and not HEDGE_CUES.search(t):
            return "moderate"
        return "weak"
    if kind == "conclusion":
        return "moderate" if not HEDGE_CUES.search(t) else "weak"
    if kind == "limitation":
        return "stated_limit"
    return "background"


def sentence_like(t):
    """A usable slide sentence rather than a line fragment or a table dump."""
    t = str(t or "").strip()
    cjk = sum(1 for ch in t if "㐀" <= ch <= "鿿")
    if len(t) < (10 if cjk > max(4, len(t) * 0.25) else 22):
        return False
    if not re.search(r"[.!?。！？)\]\"”]\s*$", t):
        return False
    if re.search(r"\b(?:and|or|the|of|with|at|by|that|is|are|was|were|found|"
                 r"showed|observed|using)\s*$", t, re.I):
        return False
    if len(re.findall(r"\d", t)) > 12 and len(t.split()) < 18:
        return False
    return True


def page_figure_map(figs):
    out = {}
    for f in figs:
        if f.get("page"):
            out.setdefault(int(f["page"]), []).append(f)
    return out


def title_blocks(units):
    """Blocks that look like the paper title: first page, largest bold font."""
    first = [u for u in (units or []) if u.get("page") == 1 and not u.get("heading")]
    if not first:
        return set()
    max_fs = max((u.get("font_size") or 0) for u in first)
    return {u.get("block") for u in first
            if (u.get("font_size") or 0) >= max_fs and u.get("bold")}


def build_candidates(flat, figs, sources, title_text="", skip_blocks=None):
    fig_by_page = page_figure_map(figs)
    out, seen = [], set()
    title_norm = norm_text(title_text or "")
    skip_blocks = skip_blocks or set()
    for s in flat:
        t = op.clean(s.get("text") or "")
        if len(t) < 20 or op.HEAD_RE.match(t):
            continue
        if s.get("block") in skip_blocks:
            continue
        if title_norm and (norm_text(t) == title_norm or
                           (len(title_norm) > 20 and norm_text(t).startswith(title_norm[:40]))):
            continue
        # table row dumps are data, not claims (the table-derived candidate covers them)
        if (len(re.findall(r"\d", t)) >= 4 and len(re.findall(r"[A-Za-z\u4e00-\u9fff]+", t)) <= 6
                and not re.search(r"[.!?。！？)）]\s*$", t)):
            continue
        key = norm_text(t)[:70]
        if key in seen:
            continue
        seen.add(key)
        section = s.get("section") or "body"
        kind = classify(s, section)
        page = s.get("page")
        pf = fig_by_page.get(int(page), []) if page else []
        out.append({
            "id": f"c{len(out)+1:03d}",
            "text": t,
            "doc": s.get("doc"), "page": page, "block": s.get("block"),
            "section": section, "kind": kind,
            "score": round(result_score(s, bool(pf)), 2),
            "strength": strength_of(s, kind),
            "has_number": has_num(t),
            "numbers": numbers_in(t),
            "hedged": bool(HEDGE_CUES.search(t)),
            "page_has_figure": bool(pf),
        })
    # figure captions: honest figure pages when the prose has no extra result
    for f in (figs or []):
        cap = op.clean(f.get("caption") or "")
        if len(cap) < 15:
            continue
        if any(norm_text(x["text"])[:60] == norm_text(cap)[:60] for x in out):
            continue
        out.append({
            "id": f"c{len(out)+1:03d}", "text": cap, "quote": cap,
            "doc": f.get("doc"), "page": f.get("page"),
            "block": f.get("caption_id"), "section": "results",
            "kind": "figure", "score": 3.0, "strength": "figure",
            "has_number": has_num(cap), "numbers": numbers_in(cap),
            "hedged": False, "page_has_figure": True,
        })
    # table data: verbatim header+cells as the source quote, values as a factual line
    for d in (sources.get("documents") or []):
        for t in (d.get("tables") or []):
            rows = t.get("rows") or []
            if len(rows) < 2 or len(rows[0]) < 2:
                continue
            header = [str(x) for x in rows[0]]
            body = [r for r in rows[1:] if len(r) >= 2]
            quote = " ".join(str(x) for r in rows for x in r)
            if len(quote) < 12 or not body:
                continue
            label0 = header[0].strip().lower()
            label1 = header[1].strip().title()
            rows_text = ", ".join(f"{r[1]} at {label0} {r[0]}" for r in body[:8])
            text = f"{label1} by {label0}: {rows_text} (tabulated values)"
            out.append({
                "id": f"c{len(out)+1:03d}", "text": text, "quote": quote,
                "doc": t.get("doc") or d.get("doc"), "page": t.get("page") or 1,
                "block": t.get("id"), "section": "results",
                "kind": "result", "score": 4.0, "strength": "moderate",
                "has_number": True, "numbers": numbers_in(text),
                "hedged": False, "page_has_figure": False,
            })
    return out


def pick(pool, kind=None, n=1, used=None, min_score=None):
    used = used or set()
    cands = [c for c in pool if c["id"] not in used]
    if kind:
        cands = [c for c in cands if c["kind"] == kind]
    if min_score is not None:
        cands = [c for c in cands if c["score"] >= min_score]
    cands.sort(key=lambda c: (-c["score"], len(c["text"])))
    return cands[:n]


def figure_for_claim(claim, figs, used_figs, prefer_label=None):
    if not figs:
        return None
    cands = [f for f in figs if f.get("id") not in used_figs]
    if prefer_label:
        for f in cands:
            if str(f.get("label") or "").lower() == str(prefer_label).lower():
                return f
    same = [f for f in cands if f.get("page") == claim.get("page")]
    if same:
        same.sort(key=lambda f: (0 if f.get("kind") != "table" else 1))
        return same[0]
    return None


# ------------------------------------------------------------- planning -----
def plan_slides(contract, audience, candidates, figs, sources):
    profile = PROFILES.get(contract["talk_type"], PROFILES["general"])
    target = int(contract["slides_target"])
    alloc = allocate_sections(target, profile)
    used = set()
    figures_used = set()
    slides = []
    ledger = []
    uncertainty = list(contract.get("uncertainty") or [])

    def add_slide(role, title, bullets, claim, sources_list, strength, notes,
                  timing=None, figures=None, derived=False, extra=None):
        sid = f"s-{role}" + (f"-{sum(1 for x in slides if x.get('role') == role)}"
                             if any(x.get("role") == role for x in slides) else "")
        layout = "title" if role == "title" else ("closing" if role == "qa" else "bullets")
        sl = {
            "id": sid, "role": role,
            "layout": layout,
            "title": title, "claim": claim or "",
            "bullets": [b for b in bullets if str(b).strip()],
            "notes": notes,
            "source": sources_list[0] if sources_list else {},
            "sources": sources_list,
            "strength": strength,
            "timing_s": timing or 60,
            "derived": bool(derived),
        }
        if figures:
            sl["figures"] = figures
            if bullets:
                sl["layout"] = "bullets_figure"
            else:
                sl["layout"] = "figure"
        if extra:
            sl.update(extra)
        slides.append(sl)
        return sl

    def add_claim_to_ledger(sl, kind, source, status="stage", reason="selected for the stage deck"):
        cid = f"L{len(ledger)+1:03d}"
        ledger.append({
            "id": cid, "slide_id": sl["id"], "claim": sl.get("claim") or sl.get("title"),
            "kind": kind, "strength": sl.get("strength"),
            "doc": (source or {}).get("doc"), "page": (source or {}).get("page"),
            "quote": (source or {}).get("quote"),
            "status": status, "reason": reason,
        })

    # title
    add_slide("title", contract["title"],
              [f"Audience: {contract['audience']}",
               f"{contract['duration_min']:g} min · {target} slides",
               f"Goal: {contract['goal']}"],
              "", [], "background",
              "Open with the question this audience cares about, not with the paper title. "
              "State the goal of the talk in one sentence and signpost the arc.",
              timing=None, extra={"subtitle": f"{contract['audience']} · "
                                              f"{contract['duration_min']:g} min"})

    # question / gap
    gap_pool = [c for c in candidates if c["kind"] == "gap"]
    bg_pool = [c for c in candidates if c["kind"] == "background"]
    q_slots = alloc.get("question", 0)
    q_used = [c for c in pick(gap_pool or bg_pool, n=max(4, q_slots * 3), used=used)
              if sentence_like(c["text"])]
    for i in range(q_slots):
        group = q_used[i * 3:(i + 1) * 3]
        if not group:
            group = pick(gap_pool or bg_pool, n=2 - i, used=used)
        if not group:
            break
        for c in group:
            used.add(c["id"])
        claim = clean_claim(group[0]["text"], 110)
        bullets = [clip_bullet(c["text"], 140) for c in group[1:3]]
        if not bullets:
            ctx = [c for c in bg_pool if c["id"] != group[0]["id"]][:1]
            bullets = [clip_bullet(c["text"], 140) for c in ctx]
        sl = add_slide("question", claim, bullets, claim,
                       [source_of_c(c) for c in group], strength_of_c(group[0]),
                       f"Open with the gap: state what is not known and why this audience should care. "
                       f"Evidence: {locator(group[0])}. If challenged, read the quoted sentence at "
                       f"{locator(group[0])}. Signpost the next slide.")
        for c in group:
            add_claim_to_ledger(sl, c["kind"], source_of_c(c))

    # background (only if allocated)
    for i in range(alloc.get("background", 0)):
        group = [c for c in pick(bg_pool, n=6, used=used) if sentence_like(c["text"])][:3]
        if not group:
            break
        for c in group:
            used.add(c["id"])
        claim = clean_claim(group[0]["text"], 110)
        sl = add_slide("background", claim,
                       [clip_bullet(c["text"], 140) for c in group[1:3]],
                       claim, [source_of_c(c) for c in group], strength_of_c(group[0]),
                       "Give only the context this audience needs; define terms in one clause, "
                       f"not a textbook lecture. Evidence: {locator(group[0])}.")
        for c in group:
            add_claim_to_ledger(sl, c["kind"], source_of_c(c))

    # aims / contribution
    for i in range(alloc.get("aims", 0)):
        group = pick([c for c in candidates if c["kind"] in ("novelty", "gap", "conclusion")],
                     n=3, used=used)
        if group:
            for c in group:
                used.add(c["id"])
            claim = clean_claim(group[0]["text"], 110)
            sl = add_slide("aims", claim,
                           [clip_bullet(c["text"], 140) for c in group],
                           claim, [source_of_c(c) for c in group], strength_of_c(group[0]),
                           "Name the contribution exactly as the material states it; do not "
                           f"upgrade a suggestion into a finding. Evidence: {locator(group[0])}.",
                           extra={"kind": "aims"})
            for c in group:
                add_claim_to_ledger(sl, c["kind"], source_of_c(c))

    # methods
    method_pool = [c for c in candidates if c["kind"] == "method"]
    method_pool.sort(key=lambda c: (-c["score"], len(c["text"])))
    for i in range(alloc.get("method", 0)):
        group = [c for c in pick(method_pool, n=6, used=used) if sentence_like(c["text"])][:3]
        if not group:
            break
        for c in group:
            used.add(c["id"])
        claim = clean_claim(group[0]["text"], 110)
        sl = add_slide("method", claim,
                       [clip_bullet(c["text"], 150) for c in group[1:3]],
                       claim, [source_of_c(c) for c in group], "background",
                       "Explain the design choice and the control that makes the result "
                       f"believable; do not read the protocol. Evidence: {locator(group[0])}.",
                       extra={"kind": "method"})
        for c in group:
            add_claim_to_ledger(sl, c["kind"], source_of_c(c))

    # results: one primary claim per slide
    result_pool = [c for c in candidates if c["kind"] in ("result", "figure")]
    result_pool.sort(key=lambda c: (-c["score"], len(c["text"])))
    r_slots = alloc.get("results", 0)
    r_used = set()
    result_added = 0
    for i in range(r_slots):
        primary = None
        for c in result_pool:
            if c["id"] in used or c["id"] in r_used:
                continue
            if c["score"] < 1.0:
                continue
            primary = c
            break
        if primary is None:
            break
        r_used.add(primary["id"])
        used.add(primary["id"])
        # supporting sentences: same page or same section, no new claim
        supporters = [c for c in candidates
                      if c["id"] not in used and c["id"] not in r_used
                      and c["kind"] == "conclusion"
                      and sentence_like(c["text"])
                      and (c.get("page") == primary.get("page") or
                           c.get("section") == primary.get("section"))
                      and norm_text(c["text"])[:50] != norm_text(primary["text"])[:50]]
        supporters.sort(key=lambda c: (-c["score"], len(c["text"])))
        group = [primary] + supporters[:2]
        for c in group[1:]:
            r_used.add(c["id"])
            used.add(c["id"])
        claim = clean_claim(primary["text"], 115)
        bullets = [clip_bullet(c["text"], 150) for c in group[1:]]
        num_note = numeric_takeaway(primary["text"])
        fig = figure_for_claim(primary, figs, figures_used)
        if primary["kind"] == "figure" and not fig:
            continue  # a caption page without its figure adds nothing
        figs_list = []
        if fig:
            figures_used.add(fig.get("id"))
            figs_list = [{
                "path": fig.get("path"), "label": fig.get("label"),
                "caption": fig.get("caption"), "doc": fig.get("doc"),
                "page": fig.get("page"),
                "source": {"doc": fig.get("doc"), "page": fig.get("page"),
                           "caption": fig.get("caption"), "kind": fig.get("kind")},
            }]
        notes = (
            "Transition: first point the audience at the comparison on this slide, then interpret "
            "the direction, size and uncertainty in your own words instead of reading the text. "
            f"Evidence: {locator(primary)}. "
            f"If asked how strong this is, call it {strength_of_c(primary)} and cite the same page."
            + (f" Point to {fig.get('label') or 'the original figure'} and name the axes, units and "
               f"comparison groups; keep the published caption and do not redraw it."
               if fig else " No figure was extracted; say the material supplies none and do not draw "
                           "a replacement curve.")
        )
        sl = add_slide("result", claim, bullets, num_note, [source_of_c(c) for c in group],
                       strength_of_c(primary), notes, figures=figs_list,
                       extra={"kind": "result"})
        for c in group:
            add_claim_to_ledger(sl, c["kind"], source_of_c(c))
        result_added += 1

    # limitations / boundaries
    lim_pool = [c for c in candidates if c["kind"] == "limitation"]
    lim_pool.sort(key=lambda c: (-c["score"], len(c["text"])))
    for i in range(alloc.get("limitations", 0)):
        group = pick(lim_pool, n=3, used=used)
        if not group:
            # use open questions from the material instead of invented limits
            group = pick(gap_pool, n=2, used=used)
        if not group:
            open_q = pick(gap_pool or bg_pool, n=1, used=set())
            if open_q:
                c = open_q[0]
                sl = add_slide("limitations",
                               "The material flags a boundary but does not state it explicitly",
                               [clip_bullet(c["text"], 150)],
                               "Open question: " + clip_bullet(c["text"], 100),
                               [source_of_c(c)], "not_stated",
                               "Do not invent a limitation. Say the supplied material does not "
                               f"state one and point to the open question it does state: {locator(c)}.")
                add_claim_to_ledger(sl, "limitation", source_of_c(c), status="stage",
                                    reason="explicit not-stated boundary derived from a sourced open question")
                uncertainty.append({"stage": "limitations", "status": "not_stated",
                                    "reason": "materials state no explicit limitation; "
                                              "boundary slide cites the stated open question"})
            else:
                uncertainty.append({"stage": "limitations", "status": "not_stated",
                                    "reason": "materials state no limitation; limitation slide omitted"})
            break
        for c in group:
            used.add(c["id"])
        claim = clean_claim(group[0]["text"], 110)
        sl = add_slide("limitations", claim,
                       [clip_bullet(c["text"], 150) for c in group[1:3]],
                       claim, [source_of_c(c) for c in group], "stated_limit",
                       "Say what the evidence does not establish before the audience asks; "
                       f"do not soften a stated limit. Evidence: {locator(group[0])}.")
        for c in group:
            add_claim_to_ledger(sl, c["kind"], source_of_c(c))

    # conclusion
    concl_pool = [c for c in candidates if c["kind"] == "conclusion"]
    if not concl_pool:
        concl_pool = [c for c in candidates if c["kind"] == "result"]
    concl_pool.sort(key=lambda c: (-c["score"], len(c["text"])))
    for i in range(alloc.get("conclusion", 0)):
        group = [c for c in pick(concl_pool, n=5, used=used) if sentence_like(c["text"])][:3]
        if not group:
            # repeat a sourced conclusion rather than a weaker unreferenced result
            group = [c for c in concl_pool if sentence_like(c["text"])][:2]
        if not group:
            group = [c for c in candidates if c["kind"] == "result"
                     and c["id"] not in used][:2]
        if not group:
            group = [c for c in candidates if c["kind"] == "result"][:2]
        if not group:
            group = [c for c in candidates if c["kind"] == "figure"][:2]
        if not group:
            break
        was_used = group[0]["id"] in used
        for c in group:
            used.add(c["id"])
        claim = clean_claim(group[0]["text"], 110)
        title = ("Take-home: " + clip_bullet(claim, 105)) if was_used else claim
        sl = add_slide("conclusion", title,
                       [clip_bullet(c["text"], 150) for c in group[1:3]],
                       claim, [source_of_c(c) for c in group], strength_of_c(group[0]),
                       "Restate the single take-home claim and the evidence behind it; "
                       f"repeat the scope limit in one clause. Evidence: {locator(group[0])}.")
        for c in group:
            add_claim_to_ledger(sl, c["kind"], source_of_c(c))

    # fill remaining slots honestly, in narrative order: methods before results,
    # results before limitations/conclusion, background after the question
    qa_count = 1 if alloc.get("qa", 1) >= 1 else 0
    missing = target - len(slides) - qa_count

    def insert_before(roles, sl):
        idx = len(slides)
        for i, x in enumerate(slides):
            if x.get("role") in roles:
                idx = i
                break
        if sl in slides:
            slides.remove(sl)
            if idx > len(slides):
                idx = len(slides)
        slides.insert(idx, sl)

    if missing > 0:
        add_methods = 0
        method_left = [c for c in method_pool if c["id"] not in used]
        while missing > 0 and method_left:
            group = method_left[:2]
            for c in group:
                used.add(c["id"])
                method_left.remove(c)
            claim = clean_claim(group[0]["text"], 110)
            sl = add_slide("method", claim,
                           [clip_bullet(c["text"], 150) for c in group[1:]],
                           claim, [source_of_c(c) for c in group], "background",
                           "Extra method page added to meet the slide budget; keep it to the "
                           f"design choice this audience needs. Evidence: {locator(group[0])}.",
                           extra={"kind": "method", "added_for_slide_budget": True})
            for c in group:
                add_claim_to_ledger(sl, c["kind"], source_of_c(c))
            insert_before(("result", "limitations", "conclusion"), sl)
            missing -= 1
            add_methods += 1
    if missing > 0:
        bg_left = [c for c in bg_pool if c["id"] not in used]
        while missing > 0 and bg_left:
            c = bg_left.pop(0)
            used.add(c["id"])
            claim = clean_claim(c["text"], 110)
            sl = add_slide("background", claim, [], claim, [source_of_c(c)],
                           strength_of_c(c),
                           "Extra context page added to meet the slide budget; include it only "
                           f"if this audience needs the background. Evidence: {locator(c)}.",
                           extra={"kind": "background", "added_for_slide_budget": True})
            add_claim_to_ledger(sl, c["kind"], source_of_c(c))
            idx = 0
            existing = slides[:-1]  # the new slide is appended at the end
            for i, x in enumerate(existing):
                if x.get("role") in ("question", "background"):
                    idx = i + 1
            slides.insert(idx, slides.pop())
            missing -= 1
    if missing > 0:
        for c in result_pool:
            if missing <= 0:
                break
            if c["id"] in used or c["score"] < 1.0:
                continue
            fig = figure_for_claim(c, figs, figures_used)
            if c["kind"] == "figure" and not fig:
                continue
            used.add(c["id"])
            claim = clean_claim(c["text"], 115)
            figs_list = []
            if fig:
                figures_used.add(fig.get("id"))
                figs_list = [{"path": fig.get("path"), "label": fig.get("label"),
                              "caption": fig.get("caption"), "doc": fig.get("doc"),
                              "page": fig.get("page"),
                              "source": {"doc": fig.get("doc"), "page": fig.get("page"),
                                         "caption": fig.get("caption"), "kind": fig.get("kind")}}]
            sl = add_slide("result", claim, [], numeric_takeaway(c["text"]),
                           [source_of_c(c)], strength_of_c(c),
                           f"Extra evidence page added to meet the slide budget; state only what "
                           f"the source says. Evidence: {locator(c)}.", figures=figs_list,
                           extra={"kind": "result", "added_for_slide_budget": True})
            add_claim_to_ledger(sl, c["kind"], source_of_c(c))
            insert_before(("limitations", "conclusion"), sl)
            missing -= 1
    if missing > 0 and not any(s["role"] == "evidence" for s in slides):
        stage = [s for s in slides if s.get("role") in ("question", "result", "conclusion")]
        if len(stage) >= 2:
            bullets, srcs = [], []
            for x in stage[:4]:
                bullets.append(f"{x['title'][:90]} — strength: {x.get('strength')}")
                if x.get("source"):
                    srcs.append(x["source"])
            sl = add_slide("evidence", "Evidence at a glance: claim → strength → source",
                           bullets, "Each row is a claim already made on an earlier slide.",
                           srcs, "background",
                           "Use this page only if the audience wants the evidence map; it is a "
                           "navigation aid, not a new result. Every row points back to an earlier slide.",
                           extra={"kind": "evidence_overview"})
            missing -= 1
    if missing > 0:
        next_pool = [c for c in candidates if c["kind"] == "next"]
        group = pick(next_pool, n=2, used=used)
        if group:
            for c in group:
                used.add(c["id"])
            claim = clean_claim(group[0]["text"], 110)
            sl = add_slide("next", claim, [clip_bullet(c["text"], 140) for c in group[1:2]],
                           claim, [source_of_c(c) for c in group], "background",
                           f"Separate what is planned from what is shown. Evidence: {locator(group[0])}.")
            for c in group:
                add_claim_to_ledger(sl, c["kind"], source_of_c(c))
            missing -= 1
    # Q&A closing
    if alloc.get("qa", 1) >= 1:
        add_slide("qa", "Questions", ["Evidence map and backup pages are available"],
                  "", [], "background",
                  "Answer from the cited page, not from memory. The backup deck holds the "
                  "detailed answers predicted in the Q&A bank.",
                  extra={"layout": "closing",
                         "subtitle": "Backup slides and evidence map available"})
    # if still below target, record the shortfall honestly (never invent filler)
    if len(slides) < target:
        uncertainty.append({"stage": "slide_budget", "status": "shortfall",
                            "reason": f"planned {len(slides)} evidence-backed slides but the "
                                      f"case asks for {target}; no filler was invented"})
    # timings
    roles = [s["role"] for s in slides]
    secs = allocate_time(roles, contract["duration_min"])
    for s, sec in zip(slides, secs):
        s["timing_s"] = sec

    # figure-derived evidence pages (only if a result claim left a real figure unused)
    return slides, ledger, uncertainty


def source_of_c(c):
    return {"doc": c.get("doc"), "page": c.get("page"), "block": c.get("block"),
            "quote": c.get("quote") or c.get("text")}


def locator(c):
    if not c:
        return "source not available"
    doc = c.get("doc") or "material"
    page = c.get("page")
    return f"{doc} p.{page}" if page else str(doc)


def strength_of_c(c):
    return c.get("strength") or "background"


def numeric_takeaway(text):
    """A short factual line with the numbers only; never a new interpretation."""
    t = str(text or "")
    nums = numbers_in(t)
    if not nums:
        return ""
    # keep the sentence fragment around the first number
    m = re.search(r"[^.;。；]*\d[^.;。；]*", t)
    frag = op.clean(m.group(0)) if m else ", ".join(nums)
    return clip_bullet(frag, 110)


# ------------------------------------------------------------------- Q&A -----
def build_qa(contract, audience, candidates, slides, fig_by_page):
    profile = PROFILES.get(contract["talk_type"], PROFILES["general"])
    qa = []
    used_q = set()

    def add(category, question, answer_points, evidence, cite_slides, confidence):
        key = norm_text(question)[:60]
        if key in used_q:
            return
        used_q.add(key)
        evs = [e for e in evidence if e]
        cites = [c for c in (cite_slides or []) if c]
        if not cites and slides:
            fallback = next((x["id"] for x in slides if x.get("role") == "conclusion"),
                            next((x["id"] for x in slides if x.get("role") == "question"),
                                 slides[0]["id"]))
            cites = [fallback]
        qa.append({
            "id": f"q{len(qa)+1:02d}", "category": category, "question": question,
            "answer_points": [p for p in answer_points if str(p).strip()],
            "evidence": evs,
            "cite_slides": cites, "backup_slide": None,
            "evidence_status": ("located" if evs else "not_stated"),
            "confidence": confidence,
        })

    def ev(c):
        return source_of_c(c)

    def slide_for(kind=None, page=None):
        for s in slides:
            src = s.get("source") or {}
            if kind and s.get("kind") != kind and s.get("role") != kind:
                continue
            if page is not None and src.get("page") == page:
                return [s["id"]]
        for s in slides:
            if kind and (s.get("kind") == kind or s.get("role") == kind):
                return [s["id"]]
        return []

    results = [c for c in candidates if c["kind"] == "result"]
    results.sort(key=lambda c: (-c["score"], len(c["text"])))
    methods = [c for c in candidates if c["kind"] == "method"]
    limits = [c for c in candidates if c["kind"] == "limitation"]
    gaps = [c for c in candidates if c["kind"] == "gap"]
    novelties = [c for c in candidates if c["kind"] == "novelty"]
    concl = [c for c in candidates if c["kind"] == "conclusion"]
    mech = [c for c in candidates if MECH_CUES.search(c["text"])]
    nexts = [c for c in candidates if c["kind"] == "next"]
    repro = [c for c in candidates if c["kind"] == "repro"]

    # data / uncertainty, one per numeric result (max 3)
    for c in results:
        if not c["has_number"]:
            continue
        if sum(1 for q in qa if q["category"] == "data") >= 3:
            break
        add("data",
            f"What exactly does “{clean_claim(c['text'], 78)}” rest on — sample, "
            f"uncertainty and comparison?",
            [c["text"]],
            [ev(c)], slide_for("result", c.get("page")), "high")

    # mechanism
    for c in (mech or concl or results)[:2]:
        add("mechanism",
            "What mechanism or causal chain do you propose for this effect?",
            [c["text"]] if c["kind"] != "result" else
            [c["text"], "The material states this result; it does not establish a full mechanism."],
            [ev(c)], slide_for("result", c.get("page")) or slide_for("conclusion"), "medium")
        break

    # controls / methods
    for c in methods[:2]:
        add("controls",
            "What controls, replicates or comparison groups support this result?",
            [c["text"]], [ev(c)], slide_for("method"), "high")
        break
    if len(methods) > 1:
        c = methods[1]
        add("methods",
            "Why were these doses / time points / samples chosen?",
            [c["text"]], [ev(c)], slide_for("method"), "medium")

    # limitations
    if limits:
        c = limits[0]
        add("limitations",
            "What are the main limitations of this study?",
            [x["text"] for x in limits[:3]], [ev(x) for x in limits[:3]],
            slide_for("limitations"), "high")
    else:
        add("limitations",
            "What are the main limitations of this study?",
            ["The supplied material does not state an explicit limitation; say so instead of "
             "inventing one and point to the evidence scope."],
            [ev(gaps[0])] if gaps else [], slide_for("limitations") or slide_for("question"), "low")

    # novelty / contribution
    if novelties or gaps:
        c = (novelties or gaps)[0]
        add("novelty",
            "What is new here compared with prior work?",
            [x["text"] for x in (novelties[:2] or gaps[:2])],
            [ev(x) for x in (novelties[:2] or gaps[:2])], slide_for("aims") or slide_for("question"),
            "medium")
    else:
        add("novelty", "What is new here compared with prior work?",
            ["The material does not make an explicit novelty claim."], [], slide_for("question"), "low")

    # reproducibility / data availability
    if repro:
        c = repro[0]
        add("reproducibility", "Are the data and analysis available for checking?",
            [c["text"]], [ev(c)], [], "high")

    # next steps / risks (group meeting and grant)
    if nexts:
        c = nexts[0]
        add("next_steps", "What is the next step, and what is the main risk?",
            [x["text"] for x in nexts[:2]], [ev(x) for x in nexts[:2]],
            slide_for("conclusion"), "medium")
    if contract["talk_type"] in ("group", "grant"):
        add("next_steps", "What is the main risk or blocker, and what is the fallback?",
            ["The material does not state a risk plan; name the open question and the evidence "
             "that is still missing."] +
            [g["text"] for g in gaps[:1]],
            [ev(gaps[0])] if gaps else [], slide_for("limitations") or slide_for("question"), "low")

    # audience-specific seeds that are not yet covered
    for seed in profile["likely_questions"]:
        cat = "audience"
        if "novel" in seed.lower() or "new" in seed.lower():
            cat = "novelty"
        elif "control" in seed.lower() or "statistic" in seed.lower():
            cat = "controls"
        elif "limitation" in seed.lower() or "general" in seed.lower():
            cat = "limitations"
        add(cat, seed,
            ["Answer from the cited evidence; if the material is silent, say so explicitly."],
            [ev(results[0])] if results else [], slide_for("result"), "medium")

    # assign backup slides by category, 2-3 questions per backup page
    cats, order = {}, []
    for q in qa:
        if q["category"] not in cats:
            cats[q["category"]] = []
            order.append(q["category"])
        cats[q["category"]].append(q)
    backup_slides = []
    for cat in order:
        qs = cats[cat]
        for start in range(0, len(qs), 3):
            chunk = qs[start:start + 3]
            bid = f"b-{cat}" + (f"-{start//3+1}" if start else "")
            bullets = []
            for q in chunk:
                bullets.append(f"Q: {q['question']}")
                answer = q["answer_points"][0] if q["answer_points"] else "Not stated in the material."
                bullets.append(f"A: {answer}")
                q["backup_slide"] = bid
            srcs = []
            for q in chunk:
                for e in q["evidence"]:
                    if e not in srcs:
                        srcs.append(e)
            notes = []
            for q in chunk:
                notes.append(f"Q: {q['question']}")
                notes.append("Answer points: " + " | ".join(q["answer_points"]))
                if q["evidence"]:
                    notes.append("Evidence: " + "; ".join(
                        f"{e.get('doc')} p.{e.get('page')}: {e.get('quote')}" for e in q["evidence"]))
                notes.append(f"Confidence: {q['confidence']}; if unsupported, say it is not stated.")
            backup_slides.append({
                "id": bid, "role": "backup", "layout": "bullets",
                "title": f"Backup: {cat.replace('_', ' ')}",
                "claim": f"Prepared answers for {len(chunk)} predicted question(s).",
                "bullets": bullets,
                "notes": "\n".join(notes),
                "source": srcs[0] if srcs else {},
                "sources": srcs,
                "strength": "backup",
                "timing_s": 0,
                "backup": True,
                "qa_ids": [q["id"] for q in chunk],
            })
    return qa, backup_slides


# --------------------------------------------------------------- audit -------
def build_selection_audit(candidates, ledger, slides, target):
    stage_ids = {s["id"] for s in slides}
    used_claim_ids = {x.get("claim") for x in ledger if x.get("status") == "stage"}
    cut = []
    for c in candidates:
        if any((x.get("quote") == c["text"]) for x in ledger if x.get("status") == "stage"):
            continue
        if c["kind"] in ("result", "conclusion", "limitation") and c["score"] >= 4:
            reason = "strong candidate held back by the slide/time budget"
        elif c["kind"] in ("method",):
            reason = "method detail moved off stage; keep it for Q&A"
        elif c["kind"] in ("background", "gap"):
            reason = "context not required by this audience or already covered"
        else:
            reason = "lower relevance to the stated goal or weaker evidence"
        cut.append({"claim_id": c["id"], "text": c["text"][:220],
                    "kind": c["kind"], "score": c["score"], "reason": reason})
    by_kind = {}
    for c in candidates:
        by_kind[c["kind"]] = by_kind.get(c["kind"], 0) + 1
    stage_by_kind = {}
    for x in ledger:
        if x.get("status") == "stage":
            stage_by_kind[x["kind"]] = stage_by_kind.get(x["kind"], 0) + 1
    return {
        "schema_version": "1.0",
        "target_slides": target,
        "stage_slides": len(slides),
        "candidates_total": len(candidates),
        "stage_claims": len([x for x in ledger if x.get("status") == "stage"]),
        "cut_claims": len(cut),
        "candidates_by_kind": by_kind,
        "stage_claims_by_kind": stage_by_kind,
        "cut": cut[:120],
        "rule": "Results are limited to one claim per slide; method detail moves to notes or "
                "backup; context is kept only when the audience model requires it.",
    }


def check_consistency(contract, slides, backup_slides, qa, sources, ledger):
    """Deterministic, source-bound consistency gate for the plan."""
    checks = []
    norm_pages = sources.get("normalized_text_by_page") or {}

    def add(cid, status, detail):
        checks.append({"id": cid, "status": status, "detail": detail})

    target = int(contract["slides_target"])
    if len(slides) == target:
        add("plan:slide_count", "pass", f"{len(slides)} stage slides equals the target {target}")
    elif len(slides) < target:
        add("plan:slide_count", "warn",
            f"{len(slides)} evidence-backed stage slides vs target {target}; shortfall recorded")
    else:
        add("plan:slide_count", "fail", f"{len(slides)} stage slides exceed target {target}")

    no_src = [s["id"] for s in slides
              if s.get("role") in ("question", "background", "aims", "method", "result",
                                   "limitations", "conclusion") and not (s.get("source") or {}).get("quote")]
    add("plan:claim_source", "fail" if no_src else "pass",
        f"content slides without a source quote: {no_src}" if no_src else
        "every content slide carries a source quote")

    content_roles = {"question", "background", "aims", "method", "result",
                     "limitations", "conclusion"}
    content = [s for s in slides if s.get("role") in content_roles]
    sourced = [s for s in content if (s.get("source") or {}).get("quote")]
    if not content:
        add("plan:content", "fail",
            "no content slides were planned; the supplied material did not yield a talk")
    elif len(sourced) < max(2, len(content) // 2):
        add("plan:content", "warn",
            f"only {len(sourced)} of {len(content)} content slides carry a source quote")
    else:
        add("plan:content", "pass",
            f"{len(sourced)}/{len(content)} content slides carry a source quote")

    bad_quote = []
    for s in slides:
        for src in ([s.get("source")] if s.get("source") else []) + (s.get("sources") or []):
            if not isinstance(src, dict) or not src.get("quote"):
                continue
            doc, page = src.get("doc"), src.get("page")
            key = f"{doc}:p{page}"
            hay = norm_pages.get(key)
            if hay is None:
                cand = [v for k, v in norm_pages.items() if k.startswith(f"{doc}:p")]
                hay = " ".join(cand)
            if hay and not contains_quote(hay, src["quote"]):
                bad_quote.append(f"{s['id']}@{key}")
    add("plan:quote_resolves", "fail" if bad_quote else "pass",
        f"quotes not found on cited page: {bad_quote[:8]}" if bad_quote else
        "all stage quotes resolve on the cited page")

    strengths = [s.get("strength") for s in slides if s.get("role") == "result"]
    valid = {"strong", "moderate", "weak", "background", "stated_limit",
             "not_stated", "figure", "backup"}
    bad_strength = [s["id"] for s in slides if s.get("strength") not in valid]
    add("plan:strength", "fail" if bad_strength else "pass",
        f"invalid/missing evidence strength: {bad_strength[:8]}" if bad_strength else
        f"evidence strength labelled on every slide; result labels: {sorted(set(x for x in strengths if x))}")

    # notes should add information, not paste the slide
    poor_notes = []
    for s in slides:
        note = str(s.get("notes") or "")
        if len(note) < 60:
            poor_notes.append((s["id"], "short"))
            continue
        note_words = set(re.findall(r"[\w\u4e00-\u9fff]+", note.lower()))
        slide_words = set(re.findall(r"[\w\u4e00-\u9fff]+", " ".join(
            [str(s.get("title") or ""), str(s.get("claim") or "")] + list(s.get("bullets") or [])).lower()))
        novel = len(note_words - slide_words) / max(1, len(note_words))
        has_pointer = bool(re.search(r"evidence|source|p\.|if asked|transition|backup", note, re.I))
        if slide_words and novel < 0.25 and not has_pointer:
            poor_notes.append((s["id"], f"novel words {novel:.2f}"))
    add("plan:notes_add_value", "warn" if poor_notes else "pass",
        f"notes add too little beyond the slide: {poor_notes[:6]}" if poor_notes else
        "notes add transitions, evidence pointers or Q&A cues (>=25% new wording)")

    if qa:
        cats = {q["category"] for q in qa}
        need = set(PROFILES.get(contract["talk_type"], PROFILES["general"])["concerns"])
        add("qa:bank", "pass" if len(qa) >= 5 else "warn",
            f"{len(qa)} predicted questions across {sorted(cats)}")
        missing_core = [c for c in ("data", "limitations", "novelty") if c not in cats]
        add("qa:core_categories", "warn" if missing_core else "pass",
            f"missing categories: {missing_core}" if missing_core else
            "data, limitation and novelty questions covered")
        no_answer = [q["id"] for q in qa if not q.get("answer_points")]
        add("qa:answers", "fail" if no_answer else "pass",
            f"questions without answer points: {no_answer}" if no_answer else
            "every predicted question has answer points")
        backup_ids = {b["id"] for b in backup_slides}
        bad_ref = [q["id"] for q in qa if q.get("backup_slide") and q["backup_slide"] not in backup_ids]
        add("qa:backup_refs", "fail" if bad_ref else "pass",
            f"Q&A entries point to missing backup pages: {bad_ref}" if bad_ref else
            f"{len(backup_slides)} backup pages mapped to {len(qa)} questions")
        # every factual answer point should carry evidence or be explicitly not-stated
        unsourced = []
        for q in qa:
            joined = " ".join(q["answer_points"]).lower()
            if not q.get("evidence") and "does not state" not in joined and "not stated" not in joined \
                    and "does not make" not in joined and "silent" not in joined:
                unsourced.append(q["id"])
        add("qa:evidence", "warn" if unsourced else "pass",
            f"answers without evidence or explicit not-stated wording: {unsourced}" if unsourced else
            "every answer is sourced or explicitly marked not stated")
    else:
        add("qa:bank", "warn", "no Q&A bank generated")

    # ---- one claim per slide: claim is non-empty, sourced, unique ----
    claim_roles = {"question", "background", "aims", "method", "result",
                   "limitations", "conclusion"}
    claim_missing, claim_bad, seen_claims = [], [], {}
    for sl in slides:
        if sl.get("role") not in claim_roles:
            continue
        cl = norm_text(sl.get("claim") or "")
        if not cl:
            claim_missing.append(sl["id"])
            continue
        if cl in seen_claims:
            if sl.get("role") != "conclusion":
                claim_bad.append({"slide": sl["id"], "reason": "duplicate claim",
                                  "first_seen": seen_claims[cl]})
            continue
        seen_claims[cl] = sl["id"]
        quotes = [norm_text((x or {}).get("quote") or "")
                  for x in ([sl.get("source")] if sl.get("source") else [])
                  + (sl.get("sources") or [])]
        quotes = [q for q in quotes if q]
        core = re.sub(r"^(take[- ]?home|open question|bottom line)\s*:?\s*", "", cl)
        direct = any(core[:60] in q or cl[:60] in q for q in quotes)
        nums = re.findall(r"\d+(?:\.\d+)?", cl)
        qnums = set(re.findall(r"\d+(?:\.\d+)?", " ".join(quotes)))
        numeric_ok = bool(nums) and all(n in qnums for n in nums)
        tw = {w for w in re.findall(r"[\w\u4e00-\u9fff]+", core)
              if w not in {"the", "a", "an", "of", "and", "or", "in", "on", "to", "for",
                           "with", "by", "is", "are", "was", "were", "be", "been", "this",
                           "that", "these", "those", "we", "our", "it", "its", "as", "at",
                           "from", "than", "into", "not", "no"}}
        qw = set(re.findall(r"[\w\u4e00-\u9fff]+", " ".join(quotes)))
        overlap_ok = bool(tw) and len(tw & qw) / len(tw) >= 0.6
        if quotes and not (direct or numeric_ok or overlap_ok):
            claim_bad.append({"slide": sl["id"], "reason": "claim not grounded in its source quote"})
    add("plan:one_claim", "fail" if (claim_missing or claim_bad) else "pass",
        f"content slides lacking one sourced claim: {claim_missing[:6]}; {claim_bad[:6]}"
        if (claim_missing or claim_bad) else
        "every content slide has exactly one sourced primary claim (conclusion may restate)")

    # ---- notes must not repeat the slide body (hard gate) ----
    def _wordset(text):
        return set(re.findall(r"[\w\u4e00-\u9fff]+", str(text or "").lower()))

    copy_notes = []
    for sl in slides:
        body = " ".join([str(sl.get("title") or ""), str(sl.get("claim") or "")]
                        + [str(b) for b in (sl.get("bullets") or [])])
        bw, nw = _wordset(body), _wordset(sl.get("notes") or "")
        if not bw or not nw:
            continue
        inter = len(bw & nw)
        cont = inter / len(bw)
        jac = inter / len(bw | nw)
        title_n = norm_text(sl.get("title") or "")
        title_verbatim = bool(title_n) and len(title_n) >= 12 and title_n in norm_text(sl.get("notes") or "")
        if (cont >= 0.85 and jac >= 0.55) or title_verbatim:
            copy_notes.append({"slide": sl["id"], "containment": round(cont, 2),
                               "jaccard": round(jac, 2), "title_verbatim": title_verbatim})
    add("plan:notes_distinct", "fail" if copy_notes else "pass",
        f"notes repeat the slide body: {copy_notes[:6]}" if copy_notes else
        "speaker notes add wording and pointers beyond the slide body")

    # ---- per-slide seconds must sum exactly to the talk duration ----
    per = [(sl["id"], int(sl.get("timing_s") or 0)) for sl in slides]
    below = [x for x in per if x[1] < 15]
    total_t = sum(t for _, t in per)
    want = contract["duration_min"] * 60
    if want and abs(total_t - want) <= 1 and not below:
        add("plan:timing_exact", "pass",
            f"per-slide seconds {per} sum to {total_t}s = duration {want:.0f}s")
    elif want and abs(total_t - want) <= 1:
        add("plan:timing_exact", "fail",
            f"slides below 15s: {below}; per-slide {per}")
    else:
        add("plan:timing_exact", "warn",
            f"per-slide seconds {per} sum to {total_t}s vs duration {want:.0f}s")

    # ---- Q&A evidence locators and citable slide references ----
    stage_ids = {sl["id"] for sl in slides}
    backup_ids = {b["id"] for b in backup_slides}
    qa_ev_bad, qa_no_ev, qa_slide_bad = [], [], []
    for q in qa:
        evs = q.get("evidence") or []
        if not evs:
            joined = " ".join(q.get("answer_points") or []).lower()
            if not any(x in joined for x in ("not stated", "does not state", "does not make", "silent")):
                qa_no_ev.append(q["id"])
        for e in evs:
            if not isinstance(e, dict) or not e.get("doc") or e.get("page") in (None, "") \
                    or not str(e.get("quote") or "").strip():
                qa_ev_bad.append(q["id"])
                break
            doc, page = e.get("doc"), e.get("page")
            hay = norm_pages.get(f"{doc}:p{page}")
            if hay is None:
                hay = " ".join(v for k, v in norm_pages.items() if str(k).startswith(f"{doc}:p"))
            if hay and not contains_quote(hay, e["quote"]):
                qa_ev_bad.append(q["id"])
                break
        cites = [c for c in (q.get("cite_slides") or []) if c]
        missing = [c for c in cites if c not in stage_ids]
        if missing or (not cites and not q.get("backup_slide")):
            qa_slide_bad.append({"q": q["id"], "missing": missing, "cites": cites})
        if q.get("backup_slide") and q["backup_slide"] not in backup_ids:
            qa_slide_bad.append({"q": q["id"], "missing_backup": q["backup_slide"]})
    add("qa:evidence_located", "fail" if (qa_ev_bad or qa_no_ev) else "pass",
        f"answers with incomplete/unresolvable evidence locators: {qa_ev_bad[:6]}; "
        f"answers lacking evidence or explicit not-stated wording: {qa_no_ev[:6]}"
        if (qa_ev_bad or qa_no_ev) else
        "every answer carries a resolvable doc/page/quote locator or is explicitly not stated")
    add("qa:cite_slides", "fail" if qa_slide_bad else "pass",
        f"Q&A slide references that do not resolve: {qa_slide_bad[:6]}" if qa_slide_bad else
        "every predicted question cites a real stage slide and/or backup page")

    total_t = sum(int(s.get("timing_s") or 0) for s in slides)
    want = contract["duration_min"] * 60
    ratio = total_t / want if want else 0
    add("plan:time_fit", "pass" if 0.9 <= ratio <= 1.1 else "warn",
        f"stage timings {total_t:.0f}s vs {want:.0f}s ({ratio:.2f})")

    over = []
    for s in slides:
        chars = len(" ".join([str(s.get("title") or "")] + list(s.get("bullets") or [])))
        sec = max(1, int(s.get("timing_s") or 1))
        if chars / sec > 9:
            over.append((s["id"], chars, sec))
    add("plan:speakable", "warn" if over else "pass",
        f"slides with too many characters per second: {over[:5]}" if over else
        "slide text is within a speakable density")

    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    return {
        "created_at": now_utc_iso(),
        "overall": "fail" if fails else ("warn" if warns else "pass"),
        "counts": {"pass": len(checks) - len(fails) - len(warns),
                   "warn": len(warns), "fail": len(fails)},
        "checks": checks,
    }


# ------------------------------------------------------------------ main -----
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--task", default=None)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    work = Path(args.work)
    out = Path(args.out) if args.out else work / "talk_plan.json"
    case = read_json(args.case)
    task_text = ""
    if args.task and os.path.isfile(args.task):
        task_text = Path(args.task).read_text(encoding="utf-8", errors="replace")
    elif (Path(args.case).parent / "task.md").is_file():
        task_text = (Path(args.case).parent / "task.md").read_text(encoding="utf-8", errors="replace")
    inv = read_json(work / "inventory.json") if (work / "inventory.json").is_file() else {}
    outline = read_json(work / "deck_outline.json") if (work / "deck_outline.json").is_file() else {}
    sources = read_json(work / "sources.json") if (work / "sources.json").is_file() else {}
    figs_index = read_json(work / "figures" / "figures_index.json") if (
        work / "figures" / "figures_index.json").is_file() else {}
    figs = figs_index.get("figures") or []

    contract = build_contract(case, task_text, inv, outline, figs)
    audience = build_audience(contract)
    blocks, captions, tables, units, sections, order, pools, flat = collect_units(sources)
    if not flat:
        contract["uncertainty"].append({
            "stage": "extract", "status": "no_text",
            "reason": "no extractable text; the deck cannot carry sourced claims"})
    candidates = build_candidates(flat, figs, sources, title_text=contract.get("title") or "",
                                  skip_blocks=title_blocks(units))
    slides, ledger, uncertainty = plan_slides(contract, audience, candidates, figs, sources)
    contract["uncertainty"].extend(uncertainty)
    qa, backup_slides = build_qa(contract, audience, candidates, slides,
                                 page_figure_map(figs))
    audit = build_selection_audit(candidates, ledger, slides, int(contract["slides_target"]))
    consistency = check_consistency(contract, slides, backup_slides, qa, sources, ledger)

    narrative = {
        "schema_version": "1.0",
        "talk_type": contract["talk_type"],
        "arc": [{"section": s["role"], "slide_id": s["id"], "title": s["title"],
                 "claim": s.get("claim"), "strength": s.get("strength"),
                 "seconds": s.get("timing_s")} for s in slides],
        "total_seconds": sum(int(s.get("timing_s") or 0) for s in slides),
        "background_ratio": round(
            sum(1 for s in slides if s["role"] in ("question", "background")) /
            max(1, len(slides)), 3),
        "one_claim_per_slide": True,
        "transition_rule": "Each slide's notes open with the link from the previous slide; "
                           "the closing slide returns to the question slide.",
    }
    plan = {
        "schema_version": "1.0",
        "created_at": now_utc_iso(),
        "contract": contract,
        "audience_model": audience,
        "narrative": narrative,
        "stage_slides": slides,
        "backup_slides": backup_slides,
        "qa": qa,
        "candidate_count": len(candidates),
        "selection_summary": {k: audit[k] for k in
                              ("candidates_total", "stage_claims", "cut_claims",
                               "candidates_by_kind", "stage_claims_by_kind")},
        "consistency": consistency,
        "source_documents": [d.get("doc") for d in (sources.get("documents") or [])],
        "figure_count": len(figs),
        "provenance": {"planner": "plan_talk.py", "deterministic": True,
                       "sections_found": order,
                       "sentences_extracted": len(flat)},
    }
    ensure_dir(out.parent)
    write_json(out, plan)
    write_json(work / "talk_contract.json", contract)
    write_json(work / "audience_model.json", audience)
    write_json(work / "narrative_plan.json", narrative)
    write_json(work / "claim_ledger.json", {
        "created_at": now_utc_iso(), "entries": ledger,
        "counts": {"stage": sum(1 for x in ledger if x.get("status") == "stage"),
                   "backup": sum(1 for x in ledger if x.get("status") == "backup"),
                   "cut": sum(1 for x in ledger if x.get("status") == "cut")}})
    write_json(work / "selection_audit.json", audit)
    write_json(work / "qa_bank.json", {
        "created_at": now_utc_iso(), "questions": qa,
        "backup_slides": [b["id"] for b in backup_slides],
        "counts": {"questions": len(qa), "backup_pages": len(backup_slides)}})
    write_json(work / "consistency_report.json", consistency)
    print(json.dumps({
        "ok": True, "talk_type": contract["talk_type"],
        "audience": contract["audience"], "duration_min": contract["duration_min"],
        "slides_target": contract["slides_target"], "stage_slides": len(slides),
        "backup_slides": len(backup_slides), "candidates": len(candidates),
        "qa_questions": len(qa), "consistency": consistency["overall"],
        "uncertainty": len(contract["uncertainty"]), "out": str(out),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
