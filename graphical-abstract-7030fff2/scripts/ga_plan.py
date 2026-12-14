#!/usr/bin/env python3
"""Build a conservative, fully sourced graphical-abstract plan from extracted
materials, and optionally emit a renderable figure spec.

The planner never invents content: every quote is verbatim from a source block,
every number is parsed from source text or a table cell, and every relation is
backed by an explicit cue phrase. Low-confidence candidates are marked for
review instead of being silently committed.

Usage:
  ga_plan.py --case /input/case.json --sources work/sources.json --out work/plan.json
             [--spec work/figure_spec.json] [--title "..."] [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (canonical_json, ensure_dir, now_utc_iso, read_json, safe_float,
                    slug, write_json)

# ------------------------------------------------------------------ lexicons ----
PROBLEM_CUES = [
    "we asked", "we investigated", "to determine", "remains unclear", "unknown",
    "challenge", "hypothesis", "we hypothesized", "question", "whether", "aim",
    "goal", "we set out", "little is known", "poorly understood", "critical",
    "problem", "need to", "why", "how does", "what drives",
    "我们", "是否", "问题", "未知", "尚不清楚", "目的", "假设", "旨在", "探究",
]
METHOD_CUES = [
    "we used", "we measured", "we performed", "we treated", "we cultured",
    "we generated", "we analyzed", "we analysed", "we assessed", "we tested",
    "we sequenced", "we stained", "we imaged", "assay", "western blot", "pcr",
    "rna-seq", "scrna-seq", "microscopy", "flow cytometry", "crispr", "sirna",
    "knockdown", "knockout", "overexpression", "dose", "treated with", "incubated",
    "mice were", "cells were", "patients were", "samples were", "cohort",
    "方法", "检测", "测定", "培养", "处理", "给予", "构建", "转染", "测序",
    "免疫", "染色", "显微", "动物", "细胞系", "样本", "队列", "剂量",
]
RESULT_CUES = [
    "we found", "we observed", "we show", "we showed", "results show",
    "results showed", "results indicate", "significantly", "increased",
    "decreased", "reduced", "enhanced", "inhibited", "promoted", "induced",
    "p =", "p<", "p <", "fold", "compared with", "compared to", "versus",
    "n =", "n=", "%", "percent", "upregulated", "downregulated", "accumulated",
    "结果", "发现", "观察到", "显著", "增加", "降低", "减少", "提高", "抑制",
    "促进", "诱导", "相比", "倍", "组", "表达上调", "表达下调",
]
CONCLUSION_CUES = [
    "suggest", "suggests", "suggesting", "indicate", "indicates", "indicating",
    "demonstrate", "demonstrates", "demonstrating", "conclude", "conclusion",
    "these results", "our data", "our findings", "support", "supports",
    "reveal", "reveals", "therefore", "thus", "together", "in summary",
    "collectively", "imply", "implies", "consistent with", "provide evidence",
    "结论", "表明", "提示", "说明", "证明", "证实", "因此", "总之", "综上",
    "这些结果", "我们的数据", "支持",
]
STOP_TERMS = {
    "the", "this", "that", "these", "those", "we", "our", "it", "they", "a", "an",
    "cells", "cell", "treatment", "treated", "control", "controls", "group",
    "groups", "data", "results", "result", "study", "studies", "figure", "fig",
    "table", "supplementary", "methods", "method", "signalling", "signaling",
    "pathway", "pathways", "expression", "activity", "protein", "proteins",
    "gene", "genes", "levels", "level", "increase", "decrease", "effect",
    "effects", "role", "roles", "analysis", "sample", "samples", "patient",
    "patients", "mice", "mouse", "time", "dose", "response", "significantly",
    "细胞", "处理", "对照", "组", "结果", "数据", "研究", "图", "表", "方法",
    "通路", "表达", "活性", "蛋白", "基因", "水平", "作用", "影响", "分析",
    "样本", "患者", "小鼠", "时间", "剂量", "反应", "显著",
}

NUMBER_RE = re.compile(
    r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?\s*"
    r"(?:%|percent(?:age)?|fold|×|x\b|µM|μM|uM|mM|nM|pM|mg|kg|µg|μg|ng|pg|"
    r"mL|µL|μL|uL|mm|cm|µm|μm|nm|h\b|hr\b|hrs\b|hours?\b|min\b|mins\b|"
    r"seconds?\b|days?\b|weeks?\b|months?\b|cells?\b|patients?\b|mice\b|"
    r"animals?\b|replicates?\b|samples?\b|n\s*=\s*\d+)?", re.I)
PVAL_RE = re.compile(r"\bp\s*[<>=≤≥]\s*0?\.\d+", re.I)

ZH_RELATION = re.compile(
    r"(?P<a>[一-鿿A-Za-z0-9\-]{2,18})\s*"
    r"(?P<verb>激活|促进|诱导|驱动|增强|上调|抑制|阻断|降低|减少|下调|结合|磷酸化|转化|生成)"
    r"\s*(?P<b>[一-鿿A-Za-z0-9\-]{2,18})")
ZH_KIND = {"激活": "activation", "促进": "activation", "诱导": "activation",
           "驱动": "activation", "增强": "activation", "上调": "activation",
           "抑制": "inhibition", "阻断": "inhibition", "降低": "inhibition",
           "减少": "inhibition", "下调": "inhibition", "结合": "binding",
           "磷酸化": "phosphorylation", "转化": "conversion", "生成": "conversion"}

VERB_KINDS = {
    "activates": "activation", "activate": "activation", "activated": "activation",
    "promotes": "activation", "promote": "activation", "promoted": "activation",
    "induces": "activation", "induce": "activation", "induced": "activation",
    "drives": "activation", "drive": "activation", "driven": "activation",
    "stimulates": "activation", "stimulate": "activation", "stimulated": "activation",
    "enhances": "activation", "enhance": "activation", "enhanced": "activation",
    "increases": "activation", "increase": "activation", "increased": "activation",
    "upregulates": "activation", "upregulate": "activation", "upregulated": "activation",
    "inhibits": "inhibition", "inhibit": "inhibition", "inhibited": "inhibition",
    "suppresses": "inhibition", "suppress": "inhibition", "suppressed": "inhibition",
    "blocks": "inhibition", "block": "inhibition", "blocked": "inhibition",
    "reduces": "inhibition", "reduce": "inhibition", "reduced": "inhibition",
    "decreases": "inhibition", "decrease": "inhibition", "decreased": "inhibition",
    "attenuates": "inhibition", "attenuate": "inhibition", "attenuated": "inhibition",
    "downregulates": "inhibition", "downregulate": "inhibition", "downregulated": "inhibition",
    "binds": "binding", "bind": "binding", "bound": "binding",
    "phosphorylates": "phosphorylation", "phosphorylate": "phosphorylation",
    "phosphorylated": "phosphorylation",
    "converts": "conversion", "convert": "conversion", "converted": "conversion",
    "produces": "conversion", "produce": "conversion", "generates": "conversion",
    "generate": "conversion", "generated": "conversion",
}
VERB_RE = re.compile(r"\b(" + "|".join(sorted(VERB_KINDS, key=len, reverse=True)) + r")\b", re.I)
MULTIWORD_VERBS = [
    ("interacts with", "binding"), ("interact with", "binding"),
    ("binds to", "binding"), ("bind to", "binding"),
    ("associates with", "binding"), ("associate with", "binding"),
    ("is required for", "activation"), ("are required for", "activation"),
    ("is sufficient for", "activation"),
]
GENE_RE = re.compile(r"\b(?:[A-Z][A-Za-z0-9]{1,7}|[A-Z]{2,}[0-9]*)\b")
DRUG_RE = re.compile(r"\b(?:[a-zA-Z]{4,}(?:ib|mab|nib|tinib|zumab|cept|stat|mycin)|drug\s+[A-Za-z0-9\-]+|compound\s+[A-Za-z0-9\-]+)\b")
CELL_RE = re.compile(r"\b(?:[A-Z][A-Za-z0-9\-]*\s+){0,2}cells?\b")
NOT_ENTITIES = {
    "the", "this", "these", "those", "we", "our", "it", "they", "a", "an", "and",
    "or", "but", "if", "when", "while", "after", "before", "during", "with", "by",
    "for", "from", "in", "on", "at", "of", "to", "as", "is", "are", "was", "were",
    "be", "been", "being", "has", "have", "had", "can", "may", "might", "could",
    "should", "would", "will", "does", "do", "did", "not", "no", "than", "that",
    "which", "who", "whom", "whose", "where", "why", "how", "whether", "results",
    "result", "figure", "fig", "table", "methods", "method", "abstract", "data",
    "we", "treatment", "treated", "control", "controls", "group", "groups",
    "study", "cell", "cells", "protein", "proteins", "gene", "genes", "level",
    "levels", "activity", "expression", "signalling", "signaling", "pathway",
    "pathways", "proliferation", "viability", "inhibition", "activation",
    "phosphorylation", "kinase", "cascade", "axis", "model", "media", "medium",
    "assay", "replicates", "sample", "samples", "patients", "mice", "mouse",
    "dose", "response", "time", "fold", "percent",
}
# ------------------------------------------------------------------- helpers ----
def sentence_split(text):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return []
    parts = re.split(r"(?<=[.!?。！？；;])\s+", text)
    out = []
    for p in parts:
        p = p.strip()
        if len(p) >= 8:
            out.append(p)
    return out


def score_sentence(s, cues, extra=0.0):
    low = s.lower()
    score = 0.0
    for cue in cues:
        if cue in low:
            score += 1.0 + min(len(cue) / 20.0, 0.8)
    score += extra
    # prefer informative but not enormous sentences
    n = len(s)
    if n < 40:
        score *= 0.7
    elif n > 320:
        score *= 0.85
    return score


def clean_entity_label(s):
    s = re.sub(r"\s+", " ", str(s or "")).strip(" .,:;()[]{}'\"")
    s = re.sub(r"^(the|a|an|this|these|those|its|their|our)\s+", "", s, flags=re.I)
    s = re.sub(r"^(in|on|at|with|by|for|from|of|and|or|after|before|during|when|while)\s+",
               "", s, flags=re.I)
    s = re.sub(r"\s+(and|or|to|of|in|on|with|by|for|from|that|which|was|were|is|are)$",
               "", s, flags=re.I)
    s = re.sub(r"\s+(inhibition|activation|stimulation|treatment|knockdown|knockout|"
               r"overexpression|expression|signalling|signaling|activity)$", "", s, flags=re.I)
    return s.strip()


def is_bad_entity(label):
    low = label.lower().strip()
    if not low or len(low) < 2:
        return True
    if low in STOP_TERMS:
        return True
    if len(low.split()) > 6:
        return True
    if re.fullmatch(r"[\d.,\s%±+-]+", low):
        return True
    return False


def infer_unit(header):
    h = str(header or "")
    m = re.search(r"\(([^)]+)\)", h)
    if m:
        return m.group(1).strip()
    low = h.lower()
    for suf, unit in (("_pct", "%"), ("_percent", "%"), ("_um", "µM"), ("_umol", "µM"),
                      ("_mm3", "mm³"), ("_cm3", "cm³"), ("_mm", "mM"), ("_nm", "nM"),
                      ("_fold", "fold"), ("_h", "h"), ("_hr", "h"), ("_min", "min"),
                      ("_days", "days"), ("_ng", "ng"), ("_mg", "mg")):
        if low.endswith(suf):
            return unit
    m = re.search(r"\b(uM|µM|μM|mM|nM|pM|mg|kg|µg|μg|ng|mL|µL|μL|mm|cm|µm|μm|nm)\b", h)
    if m:
        return m.group(1)
    if "%" in h:
        return "%"
    return ""


def pretty_header(header):
    h = str(header or "").strip()
    unit = infer_unit(header)
    h = re.sub(r"[_\-]+", " ", h)
    h = re.sub(r"\s*\((?:[^)]*)\)\s*", " ", h)
    h = re.sub(r"\b(pct|percent|percentage|uM|µM|μM|mM|nM|pM|mg|kg|µg|μg|ng|"
               r"mL|µL|μL|mm3|cm3|mm|cm|µm|μm|nm|fold)\b", " ", h, flags=re.I)
    h = re.sub(r"\s+", " ", h).strip(" _-")
    if not h:
        h = "Value"
    h = h[:1].upper() + h[1:]
    if unit and unit not in h:
        h = f"{h} ({unit})"
    return h


# ------------------------------------------------------------------ evidence ----
TASK_DOC_NAMES = {"task.md", "task.txt", "instructions.md"}


def iter_blocks(sources):
    for doc in sources.get("documents") or []:
        name = doc.get("name") or Path(doc.get("path") or "").name
        task_doc = name.lower() in TASK_DOC_NAMES
        for b in doc.get("blocks") or []:
            text = str(b.get("text") or "").strip()
            if not text:
                continue
            yield {"doc": name, "page": b.get("page"), "block": b.get("id"),
                   "text": text, "type": b.get("type") or "body",
                   "bold": bool(b.get("bold")), "font_size": b.get("font_size"),
                   "task_doc": task_doc, "doc_kind": doc.get("kind") or ""}
        for cap in doc.get("captions") or []:
            text = str(cap.get("text") or "").strip()
            if not text:
                continue
            yield {"doc": name, "page": cap.get("page"), "block": cap.get("id"),
                   "text": text, "type": "caption", "bold": False, "font_size": 0,
                   "task_doc": task_doc, "doc_kind": doc.get("kind") or ""}


def source_of(block, quote=None):
    return {"doc": block["doc"], "page": block["page"], "block": block["block"],
            "quote": quote if quote is not None else block["text"]}


def collect_sentences(sources):
    out = []
    for b in iter_blocks(sources):
        if b["type"] == "furniture":
            continue
        if b.get("doc_kind") in ("csv", "tsv", "xlsx"):
            continue
        if "\t" in b["text"]:
            continue
        for s in sentence_split(b["text"]):
            out.append({"text": s, "doc": b["doc"], "page": b["page"],
                        "block": b["block"], "block_type": b["type"],
                        "bold": b["bold"], "font_size": b["font_size"],
                        "task_doc": b.get("task_doc", False),
                        "doc_kind": b.get("doc_kind", "")})
    return out


def extract_key_numbers(sentences, limit=8):
    numbers = []
    seen = set()
    for s in sentences:
        text = s["text"]
        for m in NUMBER_RE.finditer(text):
            raw = m.group(0).strip()
            if not re.search(r"\d", raw):
                continue
            num_m = re.match(r"[-+]?\d[\d,]*(?:\.\d+)?", raw)
            if not num_m:
                continue
            try:
                value = float(num_m.group(0).replace(",", ""))
            except Exception:
                continue
            unit = raw[len(num_m.group(0)):].strip()
            low = raw.lower()
            if not unit and not re.search(r"p\s*[<>=]", text[max(0, m.start() - 3):m.start()]):
                continue
            if "n" in unit.lower() and "=" in unit:
                continue
            key = (s["doc"], s["block"], raw)
            if key in seen:
                continue
            seen.add(key)
            numbers.append({
                "id": f"num-{slug(raw)[:24]}-{len(numbers) + 1}",
                "raw": raw, "value": value, "unit": unit,
                "sentence": text, "source": source_of(s, text),
            })
    # rank: percentages / fold changes / p-values first, then magnitude
    def rank(n):
        raw = n["raw"].lower()
        score = 0.0
        if "%" in raw or "percent" in raw:
            score += 3
        if "fold" in raw:
            score += 2.5
        if re.search(r"p\s*[<>=]", n["sentence"].lower()):
            score += 1.5
        if n["unit"]:
            score += 1.0
        return score
    numbers.sort(key=rank, reverse=True)
    deduped = []
    seen_vals = set()
    for n in numbers:
        key = (round(n["value"], 6), (n["unit"] or "").lower())
        if key in seen_vals:
            continue
        seen_vals.add(key)
        deduped.append(n)
    return deduped[:limit]


def find_entity_mentions(text):
    """Extract entity mentions (genes/proteins, drugs, cell types) with spans."""
    mentions = []
    seen = set()

    def add(m, kind, label=None, start=None, end=None):
        lab = clean_entity_label(label if label is not None else m.group(0))
        if is_bad_entity(lab) or lab.lower() in NOT_ENTITIES:
            return
        key = (start if start is not None else m.start(), lab.lower())
        if key in seen:
            return
        seen.add(key)
        mentions.append({"label": lab, "start": start if start is not None else m.start(),
                         "end": end if end is not None else m.end(), "kind": kind})

    for m in GENE_RE.finditer(text):
        token = m.group(0)
        if token.upper() in {"DNA", "RNA", "ATP", "ADP", "PCR", "SD", "SEM", "CI"}:
            add(m, "molecule")
        elif token[0].isupper() and token.lower() not in NOT_ENTITIES:
            add(m, "gene_protein")
    for m in DRUG_RE.finditer(text):
        add(m, "drug")
    for m in CELL_RE.finditer(text):
        lab = m.group(0).strip()
        if lab.lower() not in NOT_ENTITIES and len(lab) <= 40:
            add(m, "cell_type", lab)
    # Chinese noun terms beside Chinese relation verbs
    for m in re.finditer(r"[一-鿿]{2,12}", text):
        if any(k in m.group(0) for k in ("激活", "促进", "诱导", "驱动", "增强", "上调",
                                        "抑制", "阻断", "降低", "减少", "下调", "结合",
                                        "磷酸化", "转化", "生成")):
            continue
        if m.group(0) in NOT_ENTITIES or any(st in m.group(0) for st in ("细胞", "处理", "结果", "研究")):
            continue
    mentions.sort(key=lambda x: (x["start"], -(x["end"] - x["start"])))
    # Remove mentions contained in a longer overlapping mention.
    out = []
    for m in mentions:
        if any(o is not m and o["start"] <= m["start"] and o["end"] >= m["end"] and
               (o["end"] - o["start"]) > (m["end"] - m["start"]) for o in mentions):
            continue
        out.append(m)
    return out


def _nearest_left(mentions, pos, max_dist=70, low_bound=0.0):
    best = None
    for m in mentions:
        if low_bound <= m["end"] <= pos and pos - m["end"] <= max_dist:
            if best is None or m["end"] > best["end"]:
                best = m
    return best


def _nearest_right(mentions, pos, max_dist=70, high_bound=None):
    best = None
    for m in mentions:
        if m["start"] >= pos and m["start"] - pos <= max_dist:
            if high_bound is not None and m["start"] > high_bound:
                continue
            if best is None or m["start"] < best["start"]:
                best = m
    return best


_CLAUSE_DELIM = re.compile(
    r"[,;]|\b(?:and|or|which|that|while|whereas|in|within|into|using|from|at|on|"
    r"for|with|after|before|when)\b", re.I)


def clause_bounds(text, pos):
    """Start/end of the clause containing pos, split at punctuation, common
    conjunctions and locative prepositions. Keeps a verb from picking up an
    object that belongs to a different clause ("... in NSCLC cells")."""
    low, high = 0.0, float(len(text))
    for m in _CLAUSE_DELIM.finditer(text):
        if m.end() <= pos:
            low = max(low, float(m.end()))
        elif m.start() >= pos:
            high = min(high, float(m.start()))
            break
    return low, high


def _verb_matches(text):
    out = []
    for m in VERB_RE.finditer(text):
        out.append((m.start(), m.end(), m.group(1).lower(), None))
    low = text.lower()
    for phrase, kind in MULTIWORD_VERBS:
        idx = low.find(phrase)
        while idx != -1:
            out.append((idx, idx + len(phrase), phrase, kind))
            idx = low.find(phrase, idx + len(phrase))
    out.sort(key=lambda x: x[0])
    return out


def extract_relations(sentences, max_relations=14):
    rels = []
    seen = set()
    for s in sentences:
        text = s["text"]
        mentions = find_entity_mentions(text)
        if len(mentions) < 2:
            continue
        for vstart, vend, verb, forced_kind in _verb_matches(text):
            kind = forced_kind or VERB_KINDS.get(verb, "association")
            low_bound, high_bound = clause_bounds(text, vstart)
            left = _nearest_left(mentions, vstart, 80, low_bound)
            right = _nearest_right(mentions, vend, 80, high_bound)
            if not left or not right or left["label"].lower() == right["label"].lower():
                continue
            # passive voice: "X is activated by Y" -> Y activates X
            between = text[left["end"]:vstart].lower()
            after = text[vend:vend + 24].lower()
            reverse = bool(re.search(r"\b(is|are|was|were|be|been)\s+(?:[a-z]+ly\s+)?$", between.strip()) and
                           re.match(r"\s+by\s+", after))
            a, b = (right, left) if reverse else (left, right)
            if a["label"].lower() == b["label"].lower():
                continue
            # avoid self-referential noise: both endpoints must be real mentions
            key = (kind, a["label"].lower(), b["label"].lower())
            if key in seen:
                continue
            seen.add(key)
            rels.append({"kind": kind, "from": a["label"], "to": b["label"],
                         "confidence": "high",
                         "sentence": text, "source": source_of(s, text)})
        for m in ZH_RELATION.finditer(text):
            a, verb, b = m.group("a"), m.group("verb"), m.group("b")
            if is_bad_entity(a) or is_bad_entity(b) or a == b:
                continue
            kind = ZH_KIND.get(verb, "association")
            key = (kind, a, b)
            if key in seen:
                continue
            seen.add(key)
            rels.append({"kind": kind, "from": a, "to": b, "confidence": "high",
                         "sentence": text, "source": source_of(s, text)})
        # explicit arrows: A -> B
        for m in re.finditer(r"(?P<a>[A-Za-z0-9][A-Za-z0-9\-/ ]{1,30})\s*(?:→|->|=>)\s*(?P<b>[A-Za-z0-9][A-Za-z0-9\-/ ]{1,30})", text):
            a, b = clean_entity_label(m.group("a")), clean_entity_label(m.group("b"))
            if is_bad_entity(a) or is_bad_entity(b):
                continue
            key = ("flow", a.lower(), b.lower())
            if key in seen:
                continue
            seen.add(key)
            rels.append({"kind": "flow", "from": a, "to": b, "confidence": "high",
                         "sentence": text, "source": source_of(s, text)})
    # rank by evidence quality and entity concreteness
    def rank(r):
        score = 2.0 if r["confidence"] == "high" else 1.0
        score += 1.0 if re.match(r"^[A-Za-z0-9\-]{2,12}$", r["from"]) else 0.0
        score += 1.0 if re.match(r"^[A-Za-z0-9\-]{2,12}$", r["to"]) else 0.0
        return score
    rels.sort(key=rank, reverse=True)
    return rels[:max_relations]


def collect_entities(relations, numbers):
    entities = {}
    for r in relations:
        for label in (r["from"], r["to"]):
            key = label.lower().strip()
            if key not in entities:
                entities[key] = {"id": "e-" + slug(label, "entity")[:28], "label": label,
                                 "count": 0, "kinds": set(), "quotes": [],
                                 "source": r.get("source")}
            entities[key]["count"] += 1
            entities[key]["kinds"].add(r["kind"])
            if r["source"]["quote"] not in entities[key]["quotes"]:
                entities[key]["quotes"].append(r["source"]["quote"])
    out = []
    for key, e in entities.items():
        out.append({"id": e["id"], "label": e["label"], "mentions": e["count"],
                    "relation_kinds": sorted(e["kinds"]),
                    "source": e.get("source") or {"doc": None, "page": None, "block": None,
                                                  "quote": e["quotes"][0] if e["quotes"] else None}})
    out.sort(key=lambda e: e["mentions"], reverse=True)
    return out


# -------------------------------------------------------------------- tables ----
def numeric_column(values):
    vals = [safe_float(v) for v in values]
    good = [v for v in vals if v is not None]
    return len(good) >= max(2, int(0.6 * len(values))), vals


def _norm_key(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def _is_aux(name):
    key = _norm_key(name)
    if key in ("n", "n_cells", "n_samples", "replicates", "sample_size", "count"):
        return "n"
    if re.search(r"(^|_)(sd|sem|se|std|stdev|error|ci|ci95|ci_95)($|_)", key):
        return "error"
    return None


def _is_time(name):
    key = _norm_key(name)
    return bool(re.search(r"(^|_)(day|days|time|timepoint|time_point|week|weeks|hour|hours|hr|h|dose|"
                          r"dosage|concentration|conc|month|months|year|years)($|_)", key))


def _looks_like_x(name):
    """Header names that conventionally carry the independent variable."""
    key = _norm_key(name)
    return bool(re.search(r"(^|_)(x|dose|dosage|concentration|conc|time|timepoint|time_point|"
                          r"day|days|week|weeks|hour|hours|hr|h|min|minute|minutes|month|months|"
                          r"year|years|order|rank)($|_)", key))


def _monotonic_increasing(vals):
    xs = [v for v in vals if v is not None]
    return len(xs) >= 3 and all(xs[i + 1] > xs[i] for i in range(len(xs) - 1))


def fmt_category(value):
    """Keep source cells verbatim except for cosmetic integral '.0' suffixes."""
    s = str(value).strip()
    return s.split(".")[0] if re.fullmatch(r"[-+]?\d+\.0+", s) else s


def _unique_order(values):
    out, seen = [], set()
    for v in values:
        k = str(v).strip()
        if k == "" or k in seen:
            continue
        seen.add(k)
        out.append(k)
    return out


def _row_index(rows, conditions):
    for i, r in enumerate(rows):
        if all(str(r[ci]).strip() == str(v).strip() for ci, v in conditions.items() if ci < len(r)):
            return i
    return None


def _match_error_col(series_name, err_infos):
    """Best matching error column for a series (name prefix), else None."""
    key = _norm_key(series_name)
    for e in err_infos:
        ek = _norm_key(e["name"])
        stripped = re.sub(r"_(sd|sem|se|std|stdev|error|ci|ci95|ci_95)$", "", ek)
        if ek.startswith(key) or key.startswith(stripped) or stripped == key:
            return e
    return None


def find_declared_chart(case):
    """The chart declaration from case.json or the merged figure-workorder."""
    if not isinstance(case, dict):
        return None
    for key in ("chart", "chart_spec", "plot", "plot_spec"):
        v = case.get(key)
        if isinstance(v, dict):
            return v
    fig = case.get("figure")
    if isinstance(fig, dict):
        for key in ("chart", "chart_spec", "plot"):
            if isinstance(fig.get(key), dict):
                return fig[key]
    return None


def chart_from_declared(sources, declared, title_hint=""):
    """Build a chart from a declared workorder spec applied to a real table."""
    if not isinstance(declared, dict):
        return None
    type_map = {"bar_grouped": "grouped_bar", "grouped": "grouped_bar", "group": "grouped_bar",
                "bar": "bar", "line": "line", "dot": "dot", "scatter": "scatter",
                "stacked": "stacked_bar", "stacked_bar": "stacked_bar", "heatmap": "heatmap"}
    series_names = [str(x) for x in (declared.get("series") or declared.get("series_names") or [])]
    for doc in sources.get("documents") or []:
        name = doc.get("name")
        for table in doc.get("tables") or []:
            rows = table.get("rows") or []
            if len(rows) < 3 or not rows[0]:
                continue
            header = [str(h).strip() for h in rows[0]]
            body = [r for r in rows[1:] if any(str(c).strip() for c in r)]
            if len(body) < 2:
                continue
            ncol = max(len(r) for r in rows)
            cols = {ci: [r[ci] if ci < len(r) else "" for r in body] for ci in range(ncol)}
            infos = []
            for ci in range(ncol):
                ok, vals = numeric_column(cols[ci])
                infos.append({"ci": ci, "numeric": ok, "vals": vals,
                              "name": header[ci] if ci < len(header) else f"col{ci + 1}",
                              "uniq": _unique_order(cols[ci])})
            aux = {i["ci"]: _is_aux(i["name"]) for i in infos}

            def find_col(label):
                if not label:
                    return None
                key = _norm_key(label)
                for i in infos:
                    ik = _norm_key(i["name"])
                    if ik == key or key in ik or ik in key:
                        return i
                return None

            x_col = find_col(declared.get("x") or declared.get("x_column")
                             or declared.get("xlabel") or declared.get("x_label"))
            if x_col is None:
                x_col = next((i for i in infos if not i["numeric"]
                              and aux.get(i["ci"]) is None), None)
            if x_col is None:
                x_col = next((i for i in infos if i["numeric"] and aux.get(i["ci"]) is None
                              and _looks_like_x(i["name"])), None)
            s_col = None
            for i in infos:
                if i["numeric"] or aux.get(i["ci"]) is not None:
                    continue
                if x_col is not None and i["ci"] == x_col["ci"]:
                    continue
                vals = [str(v).strip().lower() for v in i["uniq"]]
                if series_names and all(any(sn.strip().lower() == v or sn.strip().lower() in v
                                            or v in sn.strip().lower() for v in vals)
                                        for sn in series_names):
                    s_col = i
                    break
            if s_col is None:
                cands = [i for i in infos if not i["numeric"] and aux.get(i["ci"]) is None
                         and (x_col is None or i["ci"] != x_col["ci"])]
                s_col = cands[0] if cands else None
            if x_col is None and s_col is not None:
                # x was not found by name: use the remaining categorical column
                for i in infos:
                    if not i["numeric"] and aux.get(i["ci"]) is None and i["ci"] != s_col["ci"]:
                        x_col = i
                        break
            val_col = find_col(declared.get("y") or declared.get("value")
                               or declared.get("value_column") or declared.get("y_column"))
            if val_col is None or not val_col["numeric"]:
                val_col = next((i for i in infos if i["numeric"] and aux.get(i["ci"]) is None
                                and (x_col is None or i["ci"] != x_col["ci"])
                                and (s_col is None or i["ci"] != s_col["ci"])
                                and not _is_time(i["name"])), None)
            if val_col is None:
                val_col = next((i for i in infos if i["numeric"] and aux.get(i["ci"]) is None), None)
            if val_col is None:
                continue
            err_infos = [i for i in infos if aux.get(i["ci"]) == "error"]
            err_col = _match_error_col(val_col["name"], err_infos) if err_infos else None
            if err_col is None and len(err_infos) == 1:
                err_col = err_infos[0]
            n_info = next((i for i in infos if aux.get(i["ci"]) == "n"), None)
            x_vals = [fmt_category(v) for v in x_col["uniq"]] if x_col is not None else \
                [str(i + 1) for i in range(len(body))]
            s_vals = [str(v).strip() for v in s_col["uniq"]] if s_col is not None else [None]
            series = []
            for si, sv in enumerate(s_vals):
                values, errors, per_sources = [], [], []
                for xv in x_vals:
                    cond = {}
                    if x_col is not None:
                        cond[x_col["ci"]] = xv
                    if s_col is not None and sv is not None:
                        cond[s_col["ci"]] = sv
                    ri = _row_index(body, cond) if cond else None
                    if ri is None:
                        values.append(None)
                        errors.append(None)
                        per_sources.append(None)
                        continue
                    try:
                        values.append(float(str(body[ri][val_col["ci"]]).replace(",", "")))
                    except Exception:
                        values.append(None)
                    if err_col is not None:
                        try:
                            errors.append(float(str(body[ri][err_col["ci"]]).replace(",", "")))
                        except Exception:
                            errors.append(None)
                    else:
                        errors.append(None)
                    per_sources.append({"doc": name, "table": table.get("id"),
                                        "row": ri + 2, "column": val_col["name"]})
                display = series_names[si] if si < len(series_names) and series_names else (sv or "Series 1")
                s_obj = {"name": str(display), "values": values, "sources": per_sources,
                         "source": {"doc": name, "table": table.get("id"),
                                    "page": table.get("page"), "column": val_col["name"],
                                    "rows": f"2-{len(body) + 1}"}}
                if err_col is not None:
                    s_obj["errors"] = errors
                    s_obj["error_kind"] = _norm_key(err_col["name"]).split("_")[-1] or declared.get("error_bar_kind")
                series.append(s_obj)
            if not any(v is not None for s in series for v in s["values"]):
                continue
            unit = str(declared.get("y_unit") or declared.get("unit") or infer_unit(val_col["name"]) or "")
            y_label = str(declared.get("y_label") or "")
            if not y_label and s_col is None:
                y_label = pretty_header(val_col["name"])
            x_label = str(declared.get("x_label") or (pretty_header(x_col["name"]) if x_col else ""))
            ctype = type_map.get(str(declared.get("type") or "grouped_bar").lower(),
                                 str(declared.get("type") or "grouped_bar").lower())
            note_parts = []
            if declared.get("show_n") and n_info is not None:
                nvals = [str(v).strip() for v in cols[n_info["ci"]] if str(v).strip()]
                note_parts.append(f"n = {nvals[0]}" if nvals else "n as declared")
            if err_col is not None:
                note_parts.append(f"error bars: {pretty_header(err_col['name'])}")
            if declared.get("error_bar_kind"):
                note_parts.append(f"declared error kind: {declared.get('error_bar_kind')}")
            chart = {"id": f"chart-{slug(name, 'data')[:18]}-declared", "type": ctype,
                     "title": title_hint or str(declared.get("title") or pretty_header(val_col["name"])),
                     "data": {"categories": x_vals, "series": series,
                              "x_label": x_label,
                              "x_column": x_col["name"] if x_col is not None else "",
                              "y_label": y_label, "unit": unit},
                     "note": "; ".join(note_parts) if note_parts else None,
                     "source": {"doc": name, "table": table.get("id"), "page": table.get("page")},
                     "declared": True}
            if declared.get("significance"):
                chart["significance"] = declared["significance"]
            if declared.get("error_bar_kind"):
                chart["error_bar_kind"] = declared["error_bar_kind"]
            if declared.get("show_n"):
                chart["show_n"] = True
            return chart
    return None


def extract_table_charts(sources, max_charts=2, hint=None):
    """Build chart specs from tables.

    Handles both wide tables (one categorical axis + numeric series) and tidy
    long tables (a treatment column plus a time/day column with one measured
    value column), which is the common shape of real source data.
    """
    hint = hint or {}
    charts = []
    for doc in sources.get("documents") or []:
        name = doc.get("name")
        for table in doc.get("tables") or []:
            rows = table.get("rows") or []
            if len(rows) < 3 or not rows[0]:
                continue
            header = [str(h).strip() for h in rows[0]]
            body = [r for r in rows[1:] if any(str(c).strip() for c in r)]
            if len(body) < 2:
                continue
            ncol = max(len(r) for r in rows)
            cols = {ci: [r[ci] if ci < len(r) else "" for r in body] for ci in range(ncol)}
            infos = []
            for ci in range(ncol):
                ok, vals = numeric_column(cols[ci])
                infos.append({"ci": ci, "numeric": ok, "vals": vals,
                              "name": header[ci] if ci < len(header) else f"col{ci + 1}",
                              "uniq": _unique_order(cols[ci])})
            aux = {i["ci"]: _is_aux(i["name"]) for i in infos}
            err_infos = [i for i in infos if aux.get(i["ci"]) == "error"]
            n_info = next((i for i in infos if aux.get(i["ci"]) == "n"), None)
            cats = [i for i in infos if not i["numeric"] and aux.get(i["ci"]) is None]
            nums = [i for i in infos if i["numeric"] and aux.get(i["ci"]) is None]
            if not nums:
                continue
            x_info = cats[0] if cats else None
            # Numeric dose/time/concentration columns are data, not row indices.
            if x_info is None:
                xnum = next((c for c in nums if _is_time(c["name"])), None)
                if xnum is None:
                    xnum = next((c for c in nums if _looks_like_x(c["name"])), None)
                if xnum is None and len(nums) >= 2 and _monotonic_increasing(nums[0]["vals"]):
                    xnum = nums[0]
                if xnum is not None and any(c["ci"] != xnum["ci"] for c in nums):
                    x_info = xnum
            series_info = None
            for cand in cats[1:]:
                if 2 <= len(cand["uniq"]) <= 8:
                    series_info = cand
                    break
            if series_info is None:
                for cand in nums:
                    if (x_info is None or cand["ci"] != x_info["ci"]) and _is_time(cand["name"]) \
                            and 2 <= len(cand["uniq"]) <= 8:
                        series_info = cand
                        break
            value_info = None
            for cand in nums:
                if x_info is not None and cand["ci"] == x_info["ci"]:
                    continue
                if not _is_time(cand["name"]) and (series_info is None or cand["ci"] != series_info["ci"]):
                    value_info = cand
                    break
            if value_info is None:
                value_info = next((c for c in nums
                                   if (x_info is None or c["ci"] != x_info["ci"])
                                   and (series_info is None or c["ci"] != series_info["ci"])), nums[0])

            # ---------------- long/tidy pivot ----------------
            if (series_info is not None and x_info is not None
                    and not x_info["numeric"] and value_info is not None):
                x_vals = x_info["uniq"]
                s_vals = series_info["uniq"]
                err_col = _match_error_col(value_info["name"], err_infos) if err_infos else None
                series = []
                for sv in s_vals:
                    values, errors, per_sources = [], [], []
                    for xv in x_vals:
                        ri = _row_index(body, {x_info["ci"]: xv, series_info["ci"]: sv})
                        if ri is None:
                            values.append(None)
                            errors.append(None)
                            per_sources.append(None)
                            continue
                        try:
                            values.append(float(str(body[ri][value_info["ci"]]).replace(",", "")))
                        except Exception:
                            values.append(None)
                        if err_col is not None:
                            try:
                                errors.append(float(str(body[ri][err_col["ci"]]).replace(",", "")))
                            except Exception:
                                errors.append(None)
                        else:
                            errors.append(None)
                        per_sources.append({"doc": name, "table": table.get("id"),
                                            "row": ri + 2,
                                            "column": value_info["name"]})
                    s_obj = {
                        "name": f"{pretty_header(series_info['name'])} {sv}".strip(),
                        "values": values,
                        "sources": per_sources,
                        "source": {"doc": name, "table": table.get("id"),
                                   "page": table.get("page"),
                                   "column": value_info["name"], "rows": f"2-{len(body) + 1}",
                                   "group_column": series_info["name"], "group_value": sv},
                    }
                    if err_col is not None:
                        s_obj["errors"] = errors
                    series.append(s_obj)
                ctype = "grouped_bar" if len(series) > 1 else "bar"
                chart = {
                    "id": f"chart-{slug(name, 'data')[:18]}-{len(charts) + 1}",
                    "type": ctype,
                    "title": hint.get("title") or pretty_header(value_info["name"]),
                    "data": {"categories": x_vals, "series": series,
                             "x_label": pretty_header(x_info["name"]),
                             "x_column": x_info["name"],
                             "y_label": hint.get("y_label") or pretty_header(value_info["name"]),
                             "unit": hint.get("unit") or infer_unit(value_info["name"])},
                    "note": (f"n = {cols[n_info['ci']][0]}" if n_info is not None
                             and cols.get(n_info["ci"]) else None),
                    "source": {"doc": name, "table": table.get("id"), "page": table.get("page")},
                }
                charts.append(chart)
                if len(charts) >= max_charts:
                    return charts
                continue

            # ---------------- wide table ----------------
            categories = [fmt_category(v) for v in cols[x_info["ci"]]] if x_info else \
                [str(i + 1) for i in range(len(body))]
            series_cands = [c for c in nums
                            if (x_info is None or c["ci"] != x_info["ci"])
                            and not _is_time(c["name"])
                            and (series_info is None or c["ci"] != series_info["ci"])]
            if not series_cands:
                series_cands = [c for c in nums
                                if (x_info is None or c["ci"] != x_info["ci"])
                                and (series_info is None or c["ci"] != series_info["ci"])] or [value_info]
            if len(series_cands) > 1:
                non_time = [c for c in series_cands if not _is_time(c["name"])]
                series_cands = non_time or series_cands
            series = []
            for si, cand in enumerate(series_cands):
                values = cand["vals"]
                s = {"name": pretty_header(cand["name"]),
                     "values": values,
                     "source": {"doc": name, "table": table.get("id"), "page": table.get("page"),
                                "column": cand["name"], "rows": f"2-{len(body) + 1}"},
                     "sources": [{"doc": name, "table": table.get("id"), "row": i + 2,
                                  "column": cand["name"]} for i in range(len(values))]}
                err_col = _match_error_col(cand["name"], err_infos) if err_infos else None
                if err_col is not None:
                    ok, evals = numeric_column(cols[err_col["ci"]])
                    s["errors"] = evals
                    s["error_kind"] = _norm_key(err_col["name"]).split("_")[-1]
                series.append(s)
            if not series:
                continue
            numeric_x = False
            try:
                xs = [float(c) for c in categories]
                numeric_x = all(xs[i + 1] > xs[i] for i in range(len(xs) - 1))
            except Exception:
                numeric_x = False
            ctype = "line" if (numeric_x and len(categories) > 5 and len(series) == 1) else \
                ("grouped_bar" if len(series) > 1 else "bar")
            value_name = pretty_header(value_info["name"]) if len(series_cands) <= 1 else ""
            y_label = hint.get("y_label") or value_name or "Value"
            chart = {
                "id": f"chart-{slug(name, 'data')[:18]}-{len(charts) + 1}",
                "type": ctype,
                "title": hint.get("title") or value_name or "Source data",
                "data": {"categories": categories, "series": series,
                         "x_label": pretty_header(header[x_info["ci"]]) if x_info and header[x_info["ci"]] else "Condition",
                         "x_column": header[x_info["ci"]] if x_info and x_info["ci"] < len(header) else "",
                         "y_label": y_label,
                         "unit": hint.get("unit") or infer_unit(value_info["name"])},
                "note": (f"n = {cols[n_info['ci']][0]}" if n_info is not None
                         and cols.get(n_info["ci"]) else None),
                "source": {"doc": name, "table": table.get("id"), "page": table.get("page")},
            }
            if not (hint.get("y_label") or value_name):
                chart["axis_note"] = ("the source materials do not state the measured quantity; "
                                      "the y axis is labelled 'Value'")
            charts.append(chart)
            if len(charts) >= max_charts:
                return charts
    return charts


def prettify_title(header):
    h = pretty_header(header)
    return h


# ---------------------------------------------------------------------- plan ----
INSTRUCTION_HINTS = ("deliver ", "figure.svg", "figure.png", "figure.pdf", "300 dpi",
                     "output_contract", "result.json", "editable source", "provenance",
                     "write the answer", "submission", "示例", "交付")


def is_instruction(s):
    low = str(s).lower()
    return any(k in low for k in INSTRUCTION_HINTS)


def pick_best(sentences, cues, used, min_score=0.9, task_penalty=-1.2):
    scored = []
    for s in sentences:
        if id(s) in used or is_instruction(s["text"]) or s["text"].lstrip().startswith("#"):
            continue
        extra = task_penalty if s.get("task_doc") else 0.0
        if s["block_type"] == "caption":
            extra += 0.3
        if s["bold"]:
            extra += 0.2
        score = score_sentence(s["text"], cues, extra)
        if score > 0:
            scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    for score, s in scored:
        if score >= min_score:
            used.add(id(s))
            return s
    return None


def shorten(s, limit=160):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "…"


def derive_title(sentences, case, blocks):
    for key in ("title", "name", "task_name"):
        if isinstance(case, dict) and case.get(key):
            return str(case[key])
    # prefer the first substantial block of the document with the most content
    # (the paper), never the task instructions.
    by_doc = {}
    for b in blocks:
        if (b["doc"] or "").lower() in TASK_DOC_NAMES:
            continue
        by_doc.setdefault(b["doc"], []).append(b)
    if by_doc:
        primary = max(by_doc.values(), key=len)
        if not all(("\t" in b["text"]) for b in primary[:1]):
            for b in primary[:3]:
                t = re.sub(r"^#+\s*", "", b["text"].strip())
                if 12 <= len(t) <= 200 and not t.lower().startswith(("abstract", "figure", "table")):
                    return t
    for b in blocks:
        if not b.get("task_doc"):
            continue
        t = b["text"].strip()
        if t.startswith("#") and len(t) > 10:
            cand = re.sub(r"^#+\s*", "", t)
            if not re.search(r"(graphical abstract task|submission|smoke test|instructions)", cand, re.I):
                return cand
    task = str((case or {}).get("task") or "").strip()
    if task:
        first = re.split(r"(?<=[.!?。！？])\s+", task)[0]
        if 10 <= len(first) <= 180:
            return first
    for b in blocks:
        if (b["doc"] or "").lower() in TASK_DOC_NAMES:
            continue
        t = b["text"].strip()
        if t.startswith("#") and len(t) > 3:
            return re.sub(r"^#+\s*", "", t)
        if b["bold"] and 12 <= len(t) <= 160 and b["block_type"] != "caption":
            return t
    for s in sentences:
        if s["block_type"] != "caption" and 20 <= len(s["text"]) <= 140:
            return shorten(s["text"], 120)
    return "Graphical abstract"


REL_KIND_MAP = {
    "activates": "activation", "activate": "activation", "activation": "activation",
    "promotes": "activation", "promote": "activation", "induces": "activation",
    "induce": "activation", "upregulates": "activation", "upregulate": "activation",
    "enhances": "activation", "stimulates": "activation", "drives": "activation",
    "inhibits": "inhibition", "inhibit": "inhibition", "inhibition": "inhibition",
    "suppresses": "inhibition", "suppress": "inhibition", "represses": "inhibition",
    "repress": "inhibition", "blocks": "inhibition", "block": "inhibition",
    "reduces": "inhibition", "decreases": "inhibition",
    "binds": "binding", "bind": "binding", "binding": "binding",
    "phosphorylates": "phosphorylation", "phosphorylation": "phosphorylation",
    "ubiquitinates": "ubiquitination", "ubiquitination": "ubiquitination",
    "transports": "transport", "transport": "transport", "translocates": "transport",
    "converts": "conversion", "conversion": "conversion",
    "contains": "containment", "containment": "containment",
    "interacts": "association", "interaction": "association", "association": "association",
    "flow": "flow", "activates_expression": "activation",
}


def _declared_source(kind="workorder"):
    return {"status": "derived",
            "reason": f"declared in the case/{kind} figure block; confirm against the source workorder",
            "doc": "case.json"}


def apply_declared_figure(plan, case):
    """Prefer structures declared by the case or figure-workorder over auto candidates."""
    if not isinstance(case, dict):
        return 0
    fig = case.get("figure") if isinstance(case.get("figure"), dict) else {}
    entities = fig.get("entities") or case.get("entities") or []
    relations = fig.get("relations") or case.get("relations") or []
    if not entities and not relations:
        return 0
    known = {str(e.get("label") or "").strip().lower() for e in plan.get("entities") or []}
    added_e = 0
    for e in entities:
        if not isinstance(e, dict):
            continue
        label = str(e.get("label") or e.get("name") or e.get("id") or "").strip()
        if not label or len(label) < 2 or is_bad_entity(label) or label.lower() in known:
            continue
        plan.setdefault("entities", []).insert(0, {
            "id": str(e.get("id") or ("e-" + slug(label, "entity")[:28])),
            "label": label, "mentions": 1,
            "relation_kinds": [],
            "source": _declared_source("case")})
        known.add(label.lower())
        added_e += 1
    added_r = 0
    seen = {(r.get("from"), r.get("to"), r.get("kind")) for r in plan.get("relations") or []}
    for r in relations:
        if not isinstance(r, dict):
            continue
        a = str(r.get("from") or r.get("subject") or r.get("a") or "").strip()
        b = str(r.get("to") or r.get("object") or r.get("b") or "").strip()
        if not a or not b or a.lower() == b.lower() or is_bad_entity(a) or is_bad_entity(b):
            continue
        raw_kind = str(r.get("type") or r.get("kind") or r.get("relation") or "association").strip().lower()
        kind = REL_KIND_MAP.get(raw_kind, raw_kind if raw_kind in REL_KIND_MAP.values() else "association")
        key = (a, b, kind)
        if key in seen:
            continue
        seen.add(key)
        plan.setdefault("relations", []).insert(0, {
            "kind": kind, "from": a, "to": b, "confidence": "high",
            "sentence": f"{a} {raw_kind} {b}",
            "source": _declared_source("case")})
        for lab in (a, b):
            if lab.lower() not in known:
                plan["entities"].insert(0, {
                    "id": "e-" + slug(lab, "entity")[:28], "label": lab, "mentions": 1,
                    "relation_kinds": [kind], "source": _declared_source("case")})
                known.add(lab.lower())
        added_r += 1
    return added_e + added_r


MEASURE_TERMS = [
    "tumour volume", "tumor volume", "cell viability", "viability", "promoter activity",
    "enzyme activity", "activity", "gene expression", "expression", "protein level",
    "concentration", "absorbance", "fluorescence", "intensity", "tumour growth",
    "tumor growth", "growth", "body weight", "weight", "survival", "yield",
]


def task_title(task_text, fallback=""):
    """A short human title from the workorder (first Markdown heading/sentence)."""
    for line in (task_text or "").splitlines():
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip().strip(".")[:120]
    sents = [x.strip() for x in sentence_split(task_text or "") if x.strip()]
    for s in sents:
        if not is_instruction(s) and len(s) > 8:
            return shorten(s, 110)
    return fallback


def derive_measure_hint(case, task_text, sources):
    """Best-effort y-axis label/unit from the workorder, case title or table header."""
    text = " ".join([str((case or {}).get("title") or ""), str((case or {}).get("task") or ""),
                     task_text or ""])
    low = text.lower()
    label = ""
    for term in MEASURE_TERMS:
        if term in low:
            label = term
            break
    unit = ""
    m = re.search(r"\bunits?\b\s*(?:of|:|=)?\s*([A-Za-zµ%][\w/µ^²³%\-]{0,20})", text, re.I)
    if m:
        unit = m.group(1).strip(" .,;:")
    if not unit:
        m = re.search(r"\((mm[³3]|µm|um|nm|a\.u\.|AU|%|mg/kg|mg|kg|days?|hours?|h)\)", text, re.I)
        if m:
            unit = m.group(1)
    if not unit:
        m = re.search(r"\b(mm[³3]|µm|um|nM|µM|uM|mM|mg/kg|a\.u\.)\b", text, re.I)
        if m:
            unit = m.group(1)
    return label, unit


def _task_conclusion(task_text):
    for sent in sentence_split(task_text or ""):
        low = sent.lower()
        if any(c in low for c in ("indicat", "conclu", "suggest", "demonstrat", "therefore",
                                  "thus", "show that", "shows that", "表明", "说明", "因此", "结论")):
            return shorten(sent, 160)
    return ""


def build_plan(sources, case=None, title=None, task_text=""):
    case = case or {}
    if not task_text:
        task_text = str(case.get("task") or "")
    blocks = list(iter_blocks(sources))
    sentences = collect_sentences(sources)
    used = set()
    has_narrative = any(not s.get("task_doc") and not s["text"].lstrip().startswith("#")
                        for s in sentences)
    penalty = -1.2 if has_narrative else 0.0
    picked = {
        "problem": pick_best(sentences, PROBLEM_CUES, used, task_penalty=penalty),
        "method": pick_best(sentences, METHOD_CUES, used, task_penalty=penalty),
        "result": pick_best(sentences, RESULT_CUES, used, task_penalty=penalty),
        "conclusion": pick_best(sentences, CONCLUSION_CUES, used, task_penalty=penalty),
    }
    pool = [s for s in sentences if id(s) not in used and s["block_type"] != "caption"
            and not s["text"].lstrip().startswith("#") and not is_instruction(s["text"])]
    for name in ("problem", "method", "result", "conclusion"):
        if picked[name] is None and pool:
            picked[name] = pool.pop(0)
    problem, method = picked["problem"], picked["method"]
    result, conclusion = picked["result"], picked["conclusion"]
    numbers = extract_key_numbers(sentences, 10)
    relations = extract_relations(sentences)
    entities = collect_entities(relations, numbers)
    task_text = re.sub(r"\s+", " ", task_text or "").strip()
    measure_label, measure_unit = derive_measure_hint(case, task_text, sources)
    fig_title = (title or str(case.get("title") or "").strip()
                 or derive_title(sentences, case, blocks)
                 or task_title(task_text)
                 or str(case.get("case_id") or "").strip() or "Graphical abstract")
    fig_title = re.sub(r"\s+", " ", str(fig_title)).strip()
    declared_chart = find_declared_chart(case)
    hint = {"title": fig_title, "y_label": measure_label, "unit": measure_unit}
    if isinstance(declared_chart, dict):
        hint["y_label"] = str(declared_chart.get("y_label") or measure_label or "")
        hint["unit"] = str(declared_chart.get("y_unit") or declared_chart.get("unit") or measure_unit or "")
    charts = []
    if declared_chart is not None:
        dc = chart_from_declared(sources, declared_chart, fig_title)
        if dc:
            charts.append(dc)
    charts += extract_table_charts(sources, hint=hint)
    if declared_chart is not None and charts:
        # keep the declared chart first, drop duplicate table renders
        first = charts[0]
        charts = [first] + [c for c in charts[1:]
                            if c.get("source", {}).get("table") != first.get("source", {}).get("table")]
    headline = ""
    if conclusion:
        headline = shorten(conclusion["text"], 150)
    if not headline:
        fig = case.get("figure") if isinstance(case.get("figure"), dict) else {}
        headline = str(fig.get("headline") or fig.get("takeaway") or "").strip()
    if not headline:
        headline = _task_conclusion(task_text)
    if not headline:
        if result:
            headline = shorten(result["text"], 150)
        else:
            headline = fig_title

    def card_of(sent, role):
        if not sent:
            return None
        return {"role": role, "text": sent["text"], "source": source_of(sent, sent["text"])}

    plan = {
        "created_at": now_utc_iso(),
        "case_id": case.get("case_id") or case.get("caseId") or case.get("id"),
        "figure_id": case.get("figure_id") or case.get("figureId") or "graphical-abstract",
        "title": fig_title,
        "headline": headline,
        "mode": "generate",
        "cards": {
            "problem": card_of(problem, "problem"),
            "method": card_of(method, "method"),
            "result": card_of(result, "result"),
            "conclusion": card_of(conclusion, "conclusion"),
        },
        "key_numbers": numbers[:5],
        "entities": entities,
        "relations": relations,
        "charts": charts,
        "needs_review": [],
        "warnings": [],
        "stats": {"sentences": len(sentences), "blocks": len(blocks),
                  "documents": len(sources.get("documents") or []),
                  "tables": sum(len(d.get("tables") or []) for d in sources.get("documents") or [])},
    }
    for c in charts:
        if c.get("axis_note"):
            plan["warnings"].append(c["axis_note"])
    if isinstance(case.get("panels"), list) and case.get("panels"):
        plan["declared_panels"] = case["panels"]
    declared_n = apply_declared_figure(plan, case)
    if declared_n:
        plan["stats"]["declared_structure"] = declared_n
        plan["warnings"].append(f"used {declared_n} declared workorder structure item(s); confirm them against the source")
    if not problem:
        plan["warnings"].append("no problem-statement sentence matched; fill panel 1 from the task description")
    if not method:
        plan["warnings"].append("no method sentence matched; fill panel 2 from the protocol text")
    if not result and not charts and not (plan.get("key_numbers")):
        plan["warnings"].append("no result sentence or data table matched; results panel needs review")
    if not conclusion:
        plan["warnings"].append("no conclusion sentence matched; headline uses the available result/title")
    plan["needs_review"] = [
        "Every auto-extracted entity/relation must be checked against its quote before use.",
        "Confirm direction and activation/inhibition semantics; auto cues can misread passive sentences.",
        "Replace generic quote cards with entity-level schematics where the source supports them.",
        "Verify units, sample size and error-bar meaning against the table or methods.",
    ]
    if relations:
        plan["needs_review"].append("Auto relations are candidates only; keep only those stated by the source.")
    return plan


# ----------------------------------------------------------------- plan->spec ----
def role_subtitle(role, card, numbers, charts):
    if role == "problem":
        return "What the study set out to resolve"
    if role == "method":
        return "Experimental route used to test it"
    if role == "result":
        return "Primary readout with source values"
    return "What the evidence supports"


ROLE_TITLES_DEFAULT = {"problem": "The question", "method": "Approach",
                        "result": "Key result", "conclusion": "Conclusion",
                        "context": "Context", "extra": "Details"}


def spec_from_declared_panels(plan, style):
    """Build a spec from panels declared by the case or figure-workorder."""
    declared = plan.get("declared_panels")
    if not isinstance(declared, list) or not declared:
        return None
    palette = dict(style.get("palette") or {})
    for k, v in {"problem": "#D55E00", "method": "#0072B2", "result": "#009E73",
                 "conclusion": "#CC79A7", "evidence": "#E69F00", "entity": "#4D6B8A"}.items():
        palette.setdefault(k, v)
    panels = []
    for i, p in enumerate(declared):
        if not isinstance(p, dict):
            continue
        role = str(p.get("role") or ["problem", "method", "result", "conclusion"][min(i, 3)]).lower()
        ents, id_by_label = [], {}
        for j, e in enumerate(p.get("entities") or p.get("elements") or []):
            if isinstance(e, str):
                e = {"label": e}
            if not isinstance(e, dict):
                continue
            label = str(e.get("label") or e.get("name") or e.get("id") or "").strip()
            if not label:
                continue
            eid = str(e.get("id") or f"p{i + 1}-e{j + 1}")
            id_by_label[label.lower()] = eid
            src = e.get("source") if isinstance(e.get("source"), dict) else {
                "status": "derived", "reason": "declared in the case/workorder panel structure"}
            ents.append({"id": eid, "label": label,
                         "sublabel": str(e.get("sublabel") or e.get("type") or ""),
                         "shape": str(e.get("shape") or ("card" if role in ("problem", "result") else "pill")),
                         "icon": e.get("icon") or guess_icon(label, e.get("relation_kinds")),
                         "color_key": str(e.get("color_key") or role),
                         "source": src})
        rels = []
        for k, r in enumerate(p.get("relations") or []):
            if not isinstance(r, dict):
                continue
            a_raw = str(r.get("from") or r.get("subject") or "").strip()
            b_raw = str(r.get("to") or r.get("object") or "").strip()
            a = id_by_label.get(a_raw.lower(), a_raw)
            b = id_by_label.get(b_raw.lower(), b_raw)
            if a not in {x["id"] for x in ents} or b not in {x["id"] for x in ents}:
                continue
            raw_kind = str(r.get("kind") or r.get("type") or "flow").lower()
            kind = REL_KIND_MAP.get(raw_kind, raw_kind if raw_kind in set(REL_KIND_MAP.values()) else "flow")
            src = r.get("source") if isinstance(r.get("source"), dict) else {
                "status": "derived", "reason": "declared in the case/workorder relation"}
            rels.append({"id": str(r.get("id") or f"p{i + 1}-r{k + 1}"), "from": a, "to": b,
                         "kind": kind, "label": str(r.get("label") or ""), "source": src})
        panel = {"id": str(p.get("id") or f"p{i + 1}"), "role": role,
                 "title": str(p.get("title") or ROLE_TITLES_DEFAULT.get(role, role.title())),
                 "subtitle": str(p.get("subtitle") or ""),
                 "entities": ents, "relations": rels}
        chart = p.get("chart") if isinstance(p.get("chart"), dict) else None
        if chart is None and role == "result" and plan.get("charts"):
            chart = plan["charts"][0]
        if chart:
            panel["chart"] = chart
        if not (ents or rels or chart):
            continue
        panels.append(panel)
    if len(panels) < 3:
        return None
    return {
        "schema_version": "1.1", "figure_id": plan.get("figure_id") or "graphical-abstract",
        "kind": "graphical_abstract", "mode": "generate",
        "title": plan.get("title") or "Graphical abstract",
        "headline": plan.get("headline") or "",
        "canvas": {"width": 2100, "height": 1400, "background": "#FFFFFF"},
        "style": {"font_family": style.get("font_family") or "DejaVu Sans",
                  "cjk_font_family": style.get("cjk_font_family") or "Droid Sans Fallback",
                  "title_px": 58, "headline_px": 30, "panel_title_px": 36,
                  "body_px": 32, "small_px": 24, "min_px": 21, "palette": palette},
        "layout": {"template": "linear4", "margin_px": 46, "gutter_px": 26,
                   "transitions": True},
        "panels": panels,
        "legend": {"labels": {"problem": "Question", "method": "Method", "result": "Result",
                              "conclusion": "Conclusion", "entity": "Source entity",
                              "evidence": "Evidence"}},
        "footer": {"source_note": "Structure declared by the case workorder; verify each element against provenance.json."},
        "metadata": {"auto_draft": True, "declared_panels": True,
                     "needs_review": plan.get("needs_review") or []},
    }


def plan_to_spec(plan, style=None):
    style = dict(style or {})
    palette = style.setdefault("palette", {})
    palette.setdefault("problem", "#D55E00")
    palette.setdefault("method", "#0072B2")
    palette.setdefault("result", "#009E73")
    palette.setdefault("conclusion", "#CC79A7")
    palette.setdefault("evidence", "#E69F00")
    palette.setdefault("entity", "#4D6B8A")
    declared_spec = spec_from_declared_panels(plan, style)
    if declared_spec is not None:
        return declared_spec

    def card_entity(cid, role, card):
        if not card:
            return None
        return {"id": cid, "label": shortcut_quote(card["text"]),
                "sublabel": role + " · sourced statement",
                "shape": "note", "color_key": role, "source": card["source"]}

    def shortcut_quote(text):
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        return text

    panels = []
    used_entity_ids = set()
    entities_by_label = {}
    for e in plan.get("entities") or []:
        entities_by_label[e["label"].lower()] = e

    # P1 problem
    p1_entities = []
    card = plan["cards"].get("problem")
    ent = card_entity("problem-quote", "problem", card)
    if ent:
        p1_entities.append(ent)
    labels = select_entities_for(plan, "problem", limit=1)
    # follow the strongest relation chain so the question panel shows the
    # mechanism the paper is actually about (e.g. EGF -> EGFR -> MAPK).
    for r in plan.get("relations") or []:
        if len(labels) >= 3:
            break
        for lab in (r.get("from"), r.get("to")):
            if lab and lab.lower() in entities_by_label and lab not in labels:
                labels.append(lab)
    for lab in labels:
        e = entities_by_label.get(lab.lower())
        if e and e["id"] not in used_entity_ids:
            used_entity_ids.add(e["id"])
            p1_entities.append({"id": e["id"], "label": e["label"], "sublabel": "",
                                "shape": "card", "icon": guess_icon(e["label"], e.get("relation_kinds")),
                                "color_key": "entity", "source": e.get("source")})
    if not p1_entities:
        p1_entities.append({"id": "problem-placeholder", "label": "Problem not stated in the materials",
                            "shape": "note", "color_key": "problem",
                            "source": {"status": "unknown", "reason": "no problem statement found"}})
    if len(p1_entities) == 4:
        # problem statement across the top, then the mechanism chain as a
        # vertical cascade (sources at the top, read downward).
        node_labels = [e["label"] for e in p1_entities[1:]]
        ordered = order_chain(node_labels, plan.get("relations") or [])
        by_label = {e["label"]: e for e in p1_entities[1:]}
        p1_entities = [p1_entities[0]] + [by_label[l] for l in ordered if l in by_label]
        p1_entities[0]["box"] = [0.0, 0.02, 1.0, 0.34]
        for i, e in enumerate(p1_entities[1:]):
            e["box"] = [0.06, 0.42 + i * 0.19, 0.88, 0.15]
    panels.append({"id": "p1", "role": "problem", "title": "The question",
                   "subtitle": role_subtitle("problem", card, plan.get("key_numbers"), plan.get("charts")),
                   "entities": p1_entities})

    # P2 method
    m = plan["cards"].get("method")
    p2_entities = []
    facts = method_facts(m)
    if facts:
        base_src = (m or {}).get("source") or {}
        for i, st in enumerate(facts[:4]):
            src = dict(base_src)
            src["status"] = "derived"
            src["reason"] = "condensed from the method sentence; numbers/units occur verbatim in the quote"
            p2_entities.append({"id": f"method-step-{i + 1}", "label": st, "sublabel": "protocol",
                                "shape": "pill", "color_key": "method", "source": src})
    ent = card_entity("method-quote", "method", m)
    if ent and not facts:
        p2_entities.append(ent)
    if not p2_entities:
        p2_entities.append({"id": "method-placeholder", "label": "Method not stated in the materials",
                            "shape": "note", "color_key": "method",
                            "source": {"status": "unknown", "reason": "no method sentence found"}})
    panels.append({"id": "p2", "role": "method", "title": "Approach",
                   "subtitle": role_subtitle("method", m, plan.get("key_numbers"), plan.get("charts")),
                   "entities": p2_entities})

    # P3 result: chart if available, otherwise key-number stats + quote
    charts = plan.get("charts") or []
    p3_entities = []
    if charts:
        chart = dict(charts[0])
        chart["source"] = chart.get("source") or (plan["cards"].get("result") or {}).get("source")
        chart_subtitle = role_subtitle("result", plan["cards"].get("result"),
                                       plan.get("key_numbers"), charts)
        if chart.get("note"):
            chart_subtitle = f"{chart_subtitle} · {chart['note']}"
        panels.append({"id": "p3", "role": "result", "title": "Key result",
                       "subtitle": chart_subtitle,
                       "entities": [], "chart": chart})
    else:
        for i, n in enumerate((plan.get("key_numbers") or [])[:2]):
            p3_entities.append({"id": n["id"], "label": n["raw"], "sublabel": shorten(n["sentence"], 64),
                                "shape": "stat", "color_key": "result", "source": n["source"]})
        ent = card_entity("result-quote", "result", plan["cards"].get("result"))
        if ent:
            p3_entities.append(ent)
        if not p3_entities:
            p3_entities.append({"id": "result-placeholder", "label": "Result not stated in the materials",
                                "shape": "note", "color_key": "result",
                                "source": {"status": "unknown", "reason": "no result found"}})
        panels.append({"id": "p3", "role": "result", "title": "Key result",
                       "subtitle": role_subtitle("result", plan["cards"].get("result"),
                                                 plan.get("key_numbers"), charts),
                       "entities": p3_entities})

    # P4 conclusion
    c = plan["cards"].get("conclusion")
    p4_entities = []
    ent = card_entity("conclusion-quote", "conclusion", c)
    if ent:
        p4_entities.append(ent)
    if plan.get("key_numbers"):
        n = plan["key_numbers"][0]
        p4_entities.append({"id": "headline-number", "label": n["raw"],
                            "sublabel": "headline value", "shape": "stat",
                            "color_key": "conclusion", "source": n["source"]})
    if not p4_entities:
        p4_entities.append({"id": "conclusion-placeholder", "label": "Conclusion not stated in the materials",
                            "shape": "note", "color_key": "conclusion",
                            "source": {"status": "unknown", "reason": "no conclusion found"}})
    panels.append({"id": "p4", "role": "conclusion", "title": "Conclusion",
                   "subtitle": role_subtitle("conclusion", c, plan.get("key_numbers"), charts),
                   "entities": p4_entities})

    # relations between entities that ended up in the same panel (high confidence only)
    placed = {}
    for p in panels:
        for e in p.get("entities") or []:
            placed[e["label"].lower()] = (p["id"], e["id"])
    relations = plan.get("relations") or []
    for p in panels:
        p["relations"] = []
    seen_panels = {}
    for i, r in enumerate(relations):
        if r.get("confidence") != "high":
            continue
        a_key, b_key = r["from"].lower(), r["to"].lower()
        if a_key not in placed or b_key not in placed:
            continue
        pa, ea = placed[a_key]
        pb, eb = placed[b_key]
        if pa != pb or seen_panels.get(pa, 0) >= 2:
            # do not draw long cross-panel arrows in the auto draft
            continue
        panel = next(x for x in panels if x["id"] == pa)
        panel["relations"].append({
            "id": f"rel-{i + 1}", "from": ea, "to": eb, "kind": r["kind"],
            "label": r["kind"].replace("_", " "), "source": r["source"],
            "confidence": r.get("confidence", "high")})
        seen_panels[pa] = seen_panels.get(pa, 0) + 1

    spec = {
        "schema_version": "1.1",
        "figure_id": plan.get("figure_id") or "graphical-abstract",
        "kind": "graphical_abstract",
        "mode": "generate",
        "title": plan.get("title") or "Graphical abstract",
        "headline": plan.get("headline") or "",
        "canvas": {"width": 2100, "height": 1400, "background": "#FFFFFF"},
        "style": {
            "font_family": style.get("font_family") or "DejaVu Sans",
            "cjk_font_family": style.get("cjk_font_family") or "Droid Sans Fallback",
            "title_px": 58, "headline_px": 30, "panel_title_px": 36,
            "body_px": 32, "small_px": 24, "min_px": 21,
            "palette": palette,
        },
        "layout": {"template": "linear4", "margin_px": 46, "gutter_px": 26,
                   "transitions": True},
        "panels": panels,
        "legend": {"labels": {"problem": "Question", "method": "Method", "result": "Result",
                              "conclusion": "Conclusion", "entity": "Source entity",
                              "evidence": "Evidence"}},
        "footer": {"source_note": "Auto-drafted from source materials; verify each element against provenance.json."},
        "metadata": {"auto_draft": True, "needs_review": plan.get("needs_review") or []},
    }
    return spec


def method_facts(card):
    """Short, source-derived labels for the method panel (model, treatment,
    dose, duration, readout). Each label is a phrase present in the sentence
    (dose lists may be compressed to first-last; the source quote is kept)."""
    if not card:
        return []
    text = card["text"]
    out = []
    model = re.search(r"\b(?:[A-Z][A-Za-z0-9\-]*\s+)?(?:cells?|mice|mouse|rats?|patients?|"
                      r"organoids?|zebrafish|flies)\b", text, re.I)
    if model:
        out.append(model.group(0).strip())
    token = r"(?:drug\s+[A-Za-z0-9\-]+|compound\s+[A-Za-z0-9\-]+|[A-Za-z0-9\-]+)"
    treat = re.search(r"\b(?:treated|treatment|given|received|injected|administered)\s+with\s+("
                      + token + r"(?:\s+(?:or|and|versus|vs\.?)\s+" + token + r")?)", text, re.I)
    drug = re.search(r"\b(drug\s+[A-Za-z0-9\-]+|compound\s+[A-Za-z0-9\-]+|"
                     r"[a-zA-Z]{4,}(?:ib|mab|nib|tinib|zumab|cept|stat|mycin))\b", text, re.I)
    if treat:
        out.append(treat.group(1).strip())
    elif drug:
        out.append(drug.group(1).strip())
    dose = re.search(r"\d+(?:\s*[,;/]\s*\d+)*(?:\s*(?:and|&)\s*\d+)?\s*"
                     r"(?:uM|µM|μM|mM|nM|mg/kg|mg|µg|ng)", text)
    if dose:
        d = dose.group(0).strip()
        nums = re.findall(r"\d+(?:\.\d+)?", d)
        unit = re.search(r"(uM|µM|μM|mM|nM|mg/kg|mg|µg|ng)\s*$", d)
        if len(nums) > 2 and unit:
            d = f"{nums[0]}–{nums[-1]} {unit.group(1)}"
        if drug and not treat:
            d = f"{drug.group(1).strip()} {d}"
        if d.lower() not in {o.lower() for o in out}:
            out.append(d)
    tm = re.search(r"\b\d+(?:\.\d+)?\s*(?:h|hr|hrs|hours?|min|mins|days?|weeks?)\b", text)
    if tm:
        out.append(tm.group(0).strip())
    assay = re.search(r"\b(ATP|MTT|CCK-?8|XTT|ELISA|Western blot|immunoblot(?:ting)?|"
                      r"RNA-?seq|scRNA-?seq|flow cytometry|microscopy|qPCR|PCR|caliper|"
                      r"ultrasound|MRI|CT|viability assay|reporter assay)\b", text, re.I)
    if assay and len(out) < 4:
        out.append(assay.group(0).strip())
    # de-duplicate while preserving order
    seen, cleaned = set(), []
    for item in out:
        key = item.lower()
        if key not in seen and item:
            seen.add(key)
            cleaned.append(item)
    return cleaned[:4]


def order_chain(labels, relations):
    """Order a small node set along its directed relation chain (BFS from
    sources), so a vertical layout reads EGF -> EGFR -> MAPK."""
    labels = [l for l in labels if l]
    edges = [(r.get("from"), r.get("to")) for r in relations
             if r.get("from") in labels and r.get("to") in labels]
    indeg = {l: 0 for l in labels}
    for a, b in edges:
        indeg[b] = indeg.get(b, 0) + 1
    order, queue = [], [l for l in labels if indeg.get(l, 0) == 0]
    queue.sort(key=lambda l: labels.index(l))
    while queue:
        n = queue.pop(0)
        if n in order:
            continue
        order.append(n)
        for a, b in edges:
            if a == n and b not in order:
                queue.append(b)
    for l in labels:
        if l not in order:
            order.append(l)
    return order


def select_entities_for(plan, role, limit=1):
    """Pick the best-connected entity that appears in the role's card sentence."""
    card = (plan.get("cards") or {}).get(role) or {}
    text = (card.get("text") or "").lower()
    ents = plan.get("entities") or []
    scored = []
    for e in ents:
        score = e.get("mentions") or 0
        if e["label"].lower() in text:
            score += 5
        if role == "problem" and any(k != "inhibition" for k in e.get("relation_kinds") or []):
            score += 0.5
        scored.append((score, e))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [e["label"] for _, e in scored[:limit]]


def method_steps(card):
    if not card:
        return []
    text = card["text"]
    # split into clauses and keep short imperative fragments
    parts = re.split(r"[,;.]\s+|\s+(?:and|then|followed by)\s+", text)
    steps = []
    for p in parts:
        p = p.strip(" .;")
        if 8 <= len(p) <= 70:
            steps.append(p[:1].upper() + p[1:])
    return steps[:3] or [shorten(text, 70)]


def guess_icon(label, kinds):
    low = label.lower()
    if any(k in low for k in ("egfr", "receptor", "rtk", "gpcr", "tcr", "bcr", "her2")):
        return "receptor"
    if any(k in low for k in ("dna", "gene", "promoter", "chromatin")):
        return "dna"
    if any(k in low for k in ("rna", "mrna", "transcript")):
        return "rna"
    if any(k in low for k in ("virus", "viral", "sars", "hiv")):
        return "virus"
    if any(k in low for k in ("bacteri", "e. coli", "microb")):
        return "bacterium"
    if any(k in low for k in ("mouse", "mice", "murine")):
        return "mouse"
    if any(k in low for k in ("patient", "human", "donor", "cohort")):
        return "human"
    if any(k in low for k in ("cell", "t cell", "b cell", "neuron", "fibroblast")):
        return "cell"
    if any(k in low for k in ("nucleus", "nuclear", "mapk", "erk", "stat")):
        return "nucleus"
    if any(k in low for k in ("protein", "kinase", "phosphat", "complex")):
        return "protein"
    if any(k in low for k in ("drug", "inhibitor", "compound", "antibody")):
        return "inhibitor"
    if kinds and "binding" in kinds:
        return "protein"
    return "protein"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--sources", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--spec")
    ap.add_argument("--title", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    sources = read_json(args.sources)
    case = read_json(args.case) if Path(args.case).is_file() else {}
    plan = build_plan(sources, case, args.title)
    ensure_dir(Path(args.out).parent)
    write_json(args.out, plan)
    result = {"plan": str(args.out), "stats": plan["stats"],
              "cards": {k: (shorten(v["text"], 90) if v else None) for k, v in plan["cards"].items()},
              "key_numbers": [n["raw"] for n in plan["key_numbers"]],
              "entities": [e["label"] for e in plan["entities"][:12]],
              "relations": [f"{r['from']} -[{r['kind']}]-> {r['to']}" for r in plan["relations"][:12]],
              "charts": [{"id": c["id"], "type": c["type"], "series": len(c["data"]["series"]),
                          "categories": len(c["data"]["categories"])} for c in plan["charts"]],
              "warnings": plan["warnings"]}
    if args.spec:
        spec = plan_to_spec(plan)
        ensure_dir(Path(args.spec).parent)
        write_json(args.spec, spec)
        result["spec"] = str(args.spec)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
