#!/usr/bin/env python3
"""Candidate entity / relation extraction with sentence-level evidence.

This is a *reader assistant*, not an oracle: it proposes candidate entities and
typed, directed relations from the extracted source text so the agent can
verify each one against the quoted sentence before drawing it. Nothing is
invented: every candidate carries doc/page/block/quote, and candidates that
cannot be typed are marked `association` with low confidence.

Usage:
  extract_relations.py --sources /app/work/sources.json --out /app/work/relations.json
                       [--case /input/case.json] [--max-per-kind 80]

Output: entities, candidates (subject, predicate, object, kind, evidence),
captions, figure_mentions, warnings.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ensure_dir, norm_text, now_utc_iso, read_json, write_json

# ---- entity vocabulary ----------------------------------------------------
STOP = {
    "DNA", "RNA", "MRNA", "CDNA", "PCR", "QPCR", "RT", "FIG", "FIG.", "FIGURE",
    "TABLE", "SUPP", "SD", "SEM", "SE", "CI", "WT", "KO", "OE", "CTRL", "CON",
    "HOURS", "HOUR", "MIN", "SEC", "MM", "UM", "NM", "ML", "UL", "MG", "KG",
    "NG", "PG", "PM", "NM", "DEG", "KDA", "IF", "PBS", "FBS", "DMSO", "SDS",
    "PAGE", "ELISA", "UV", "IR", "NMR", "MS", "HPLC", "ANOVA", "NIH", "NSF",
    "EU", "USA", "UK", "COVID", "SARS", "HIV", "ATP", "ADP", "GTP", "GDP",
    "NAD", "FAD", "CO2", "PH", "ROI", "FOV", "DAPI", "GFP", "RFP", "YFP",
    "CFP", "BSA", "EDTA", "TRIS", "HEPES", "NACL", "KCL", "MGCL2", "CA2",
    "TBS", "TBST", "PVDF", "ECL", "HRP", "FITC", "APC", "PE", "FACS", "MACS",
}
ENTITY_RE = re.compile(
    r"\b(?:"
    r"[A-Z]{2,}[A-Z0-9]*(?:[-/][A-Z0-9]{1,6})*"          # EGFR, NF-KB, IL-6, AKT1
    r"|[A-Z][a-z]{1,5}[A-Z0-9][A-Za-z0-9]*"              # Ras, p53-like mixed
    r"|p\d{2,3}"                                          # p53, p21
    r"|miR-?\d+[a-z]?"                                    # miR-21
    r"|[A-Za-z]{2,}\d[A-Za-z0-9]*"                        # AKT1, STAT3
    r"|[A-Z]{1,3}-?\d{3,}[A-Za-z]?"                       # U0126, LY294002
    r"|[a-z]{3,}inib"                                     # gefitinib, erlotinib
    r")\b"
)
LOSS_RE = re.compile(r"\b(?:loss|knockdown|knock-out|knockout|deletion|absence|"
                     r"depletion|silencing|inhibition) of\s+$", re.I)
INHIBITOR_WORD_RE = re.compile(r"\s*(?:inhibitor|inhibitors|blocker|antagonist)\b", re.I)
# Greek-letter gene names (NF-κB, TGF-β, TNF-α) are not covered by \b reliably.
GREEK_ENTITY_RE = re.compile(r"\b[A-Z]{2,}[-/][Α-ωα-βγδκλμνπσ Tau]+\b")

CUES = {
    "inhibition": [
        r"inhibit(?:s|ed|ion|ory)?\b", r"suppress(?:es|ed|ion)?\b",
        r"repress(?:es|ed|ion)?\b", r"down[- ]?regulat(?:e|es|ed|ion)\b",
        r"block(?:s|ed|ing)?\b", r"antagoniz(?:e|es|ed|ation)\b",
        r"attenuat(?:e|es|ed|ion)\b", r"impair(?:s|ed|ment)?\b",
        r"reduc(?:e|es|ed|tion) (?:of|in)\b", r"decreas(?:e|es|ed)\b",
    ],
    "activation": [
        r"activat(?:e|es|ed|ion)\b", r"promot(?:e|es|ed|ion)\b",
        r"induc(?:e|es|ed|tion)\b", r"up[- ]?regulat(?:e|es|ed|ion)\b",
        r"enhanc(?:e|es|ed|ement)\b", r"stimulat(?:e|es|ed|ion)\b",
        r"increas(?:e|es|ed)\b", r"elevat(?:e|es|ed)\b", r"driv(?:e|es|en)\b",
        r"trigger(?:s|ed)?\b", r"mediat(?:e|es|ed)\b", r"required for\b",
        r"necessary for\b", r"leads? to\b", r"results? in\b",
    ],
    "phosphorylation": [r"phosphorylat(?:e|es|ed|ion)\b"],
    "binding": [
        r"bind(?:s|ing)?\b", r"bound\b", r"interact(?:s|ed|ion)?\b",
        r"associat(?:e|es|ed|ion)\b", r"complex(?:es|ed)? with\b",
        r"recruit(?:s|ed|ment)?\b", r"docks? (?:on|to)\b",
    ],
    "expression": [
        r"express(?:es|ed|ion)?\b", r"transcrib(?:e|es|ed|tion)\b",
        r"translat(?:e|es|ed|ion)\b", r"encod(?:e|es|ed)\b",
        r"overexpress(?:es|ed|ion)\b", r"knockdown\b", r"knockout\b",
    ],
    "transport": [
        r"translocat(?:e|es|ed|ion)\b", r"transport(?:s|ed)?\b",
        r"secret(?:e|es|ed|ion)\b", r"releas(?:e|es|ed)\b",
        r"import(?:s|ed)?\b", r"export(?:s|ed)?\b",
    ],
    "containment": [
        r"consists? of\b", r"comprises?\b", r"contain(?:s|ed)?\b",
        r"includes?\b", r"is composed of\b", r"subunit of\b", r"component of\b",
        r"part of\b", r"belongs? to\b",
    ],
}
CUE_RES = [(kind, re.compile("|".join(f"(?:{p})" for p in pats), re.I))
           for kind, pats in CUES.items()]
PASSIVE_RE = re.compile(r"\b(?:is|are|was|were|be|been|being)\s+(?:\w+\s+){0,2}$", re.I)
BY_RE = re.compile(r"\bby\s+$", re.I)
# Noun forms name a state ("AKT activation"), not a relation between the two
# nearest entities; they only count when they head "activation of X".
NOUN_CUES = {"activation", "inhibition", "expression", "phosphorylation", "binding",
             "association", "interaction", "transcription", "translation",
             "transport", "suppression", "repression", "induction", "promotion"}
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")
FIG_RE = re.compile(r"\b(?:fig(?:ure)?\.?|图)\s*([0-9]+[a-z]?)\b", re.I)


def load_case_entities(case):
    """Optional canonical entity list from the case (aliases supported)."""
    if not isinstance(case, dict):
        return []
    out = []
    for key in ("entities", "genes", "proteins", "nodes", "molecules"):
        v = case.get(key)
        if isinstance(v, list):
            for item in v:
                if isinstance(item, str):
                    out.append({"label": item, "aliases": []})
                elif isinstance(item, dict):
                    label = item.get("label") or item.get("name") or item.get("id")
                    if label:
                        out.append({"label": str(label),
                                    "aliases": [str(a) for a in (item.get("aliases") or [])]})
    return out


def find_entities(sentence, canon):
    """Return [(start, end, label)] for known canonical names and novel tokens."""
    spans = []
    low = sentence.lower()
    # canonical names and aliases first
    for ent in canon:
        label = ent["label"]
        for name in [label] + list(ent.get("aliases") or []):
            if not name:
                continue
            for m in re.finditer(re.escape(name), sentence, re.I):
                spans.append((m.start(), m.end(), label))
    occupied = [(s, e) for s, e, _ in spans]

    def overlaps(s, e):
        return any(not (e <= a or b <= s) for a, b in occupied)

    for m in list(ENTITY_RE.finditer(sentence)) + list(GREEK_ENTITY_RE.finditer(sentence)):
        tok = m.group(0)
        if tok.upper() in STOP or len(tok) < 2:
            continue
        if tok.isalpha() and tok.upper() == tok and len(tok) > 8:
            continue
        if not re.search(r"[A-Za-z]", tok):
            continue
        if overlaps(m.start(), m.end()):
            continue
        spans.append((m.start(), m.end(), tok))
        occupied.append((m.start(), m.end()))
    # longest match wins at the same start
    spans.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    dedup = []
    for s in spans:
        if dedup and s[0] < dedup[-1][1]:
            continue
        dedup.append(s)
    return dedup


def nearest_before(spans, pos, max_gap=180):
    best = None
    for s, e, lab in spans:
        if e <= pos and pos - e <= max_gap:
            if best is None or e > best[1]:
                best = (s, e, lab)
    return best


def nearest_after(spans, pos, max_gap=180):
    best = None
    for s, e, lab in spans:
        if s >= pos and s - pos <= max_gap:
            if best is None or s < best[0]:
                best = (s, e, lab)
    return best


def split_sentences(text):
    return [s.strip() for s in SENT_SPLIT.split(text or "") if len(s.strip()) >= 12]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case")
    ap.add_argument("--task", default=None,
                    help="task statement; a mentioned 'Figure N' focuses the draft")
    ap.add_argument("--max-per-kind", type=int, default=80)
    args = ap.parse_args()

    if not args.sources or not os.path.isfile(args.sources):
        sources = {"documents": [], "materials": []}
    else:
        sources = read_json(args.sources)
    case = read_json(args.case) if args.case and os.path.isfile(args.case) else {}
    canon = load_case_entities(case)
    warnings = []
    task_text = ""
    if args.task and os.path.isfile(args.task):
        try:
            task_text = Path(args.task).read_text(encoding="utf-8", errors="replace")
        except Exception:
            task_text = ""
    if not task_text and isinstance(case, dict):
        task_text = str(case.get("task") or case.get("description") or "")
    target_figure = None
    m = re.search(r"(?:figure|fig\.?|图)\s*([0-9]+[a-z]?)", task_text or "", re.I)
    if m:
        target_figure = m.group(1).lower()

    entity_counts = {}
    entity_evidence = {}
    candidates = []
    captions_out = []
    figure_mentions = []

    for doc in sources.get("documents", []):
        for cap in doc.get("captions", []) or []:
            ents = [lab for _, _, lab in find_entities(cap.get("text", ""), canon)]
            captions_out.append({**cap, "entities": sorted(set(ents))})
        for b in doc.get("blocks", []) or []:
            text = b.get("text", "")
            if not text:
                continue
            for s in split_sentences(text):
                spans = find_entities(s, canon)
                for _, _, lab in spans:
                    entity_counts[lab] = entity_counts.get(lab, 0) + 1
                    entity_evidence.setdefault(lab, []).append(
                        {"doc": b.get("doc"), "page": b.get("page"), "block": b.get("id"),
                         "quote": s[:400]})
                for m in FIG_RE.finditer(s):
                    figure_mentions.append({"figure": m.group(1), "doc": b.get("doc"),
                                            "page": b.get("page"), "block": b.get("id"),
                                            "text": s[:500]})
                if len(spans) < 1:
                    continue
                # typed cues
                for kind, rx in CUE_RES:
                    for m in rx.finditer(s):
                        cue = m.group(0)
                        pre = s[max(0, m.start() - 50):m.start()]
                        # "AKT activation" is a noun phrase, not a relation.
                        if cue.lower() in NOUN_CUES and re.search(r"[A-Za-z0-9)\]]\s+$", pre):
                            continue
                        before = nearest_before(spans, m.start())
                        after = nearest_after(spans, m.end())
                        if not before or not after:
                            continue
                        subj, obj = before[2], after[2]
                        if subj == obj:
                            continue
                        # "was sufficient to activate Y" is an active infinitive,
                        # not a passive construction.
                        passive = (bool(PASSIVE_RE.search(pre))
                                   and not re.search(r"\bto\s+$", pre))
                        direction = "passive" if passive else "active"
                        if passive:
                            by = BY_RE.search(s[m.end():m.end() + 20].lower())
                            # "X is inhibited by Y": Y acts on X; swap if a
                            # second entity follows the cue after "by".
                            tail = nearest_after(spans, m.end())
                            if by and tail and tail[2] != obj:
                                actor, patient = tail[2], obj
                            elif by and tail and tail[2] == obj:
                                actor, patient = obj, subj
                            else:
                                actor, patient = obj, subj
                            subj, obj = actor, patient
                        confidence = 0.85 if direction == "active" else 0.7
                        notes = []
                        # "the EGFR inhibitor gefitinib suppressed Y": the actor
                        # is the inhibitor compound, not the inhibited target.
                        if kind == "inhibition" and INHIBITOR_WORD_RE.match(
                                s[before[1]:before[1] + 32]):
                            drug = None
                            for s2, e2, lab2 in spans:
                                if before[1] <= s2 and e2 <= m.start() and lab2 != subj:
                                    drug = lab2
                            if drug:
                                subj = drug
                                notes.append("subject is the inhibitor compound, not the target")
                            else:
                                confidence = min(confidence, 0.5)
                                notes.append("'<target> inhibitor' construction: actor unclear")
                        # "loss of X / knockdown of X enhanced|reduced Y": the
                        # perturbation inverts the regulatory direction of X on Y.
                        if LOSS_RE.search(s[max(0, before[0] - 40):before[0]]):
                            if kind == "activation":
                                kind = "inhibition"
                            elif kind == "inhibition":
                                kind = "activation"
                            confidence = min(confidence, 0.7)
                            notes.append("subject is a loss-of/knockdown perturbation; direction inverted")
                        candidates.append({
                            "subject": subj, "predicate": cue, "object": obj,
                            "kind": kind, "direction": direction,
                            "confidence": round(confidence, 2),
                            "review": notes,
                            "doc": b.get("doc"), "page": b.get("page"),
                            "block": b.get("id"), "quote": s[:600],
                        })
                # co-occurrence without any cue: weak association
                if len(spans) >= 2 and not any(rx.search(s) for _, rx in CUE_RES):
                    for i in range(len(spans) - 1):
                        a, b2 = spans[i][2], spans[i + 1][2]
                        if a != b2:
                            candidates.append({
                                "subject": a, "predicate": "co-occurs",
                                "object": b2, "kind": "association",
                                "direction": "undirected", "confidence": 0.3,
                                "doc": b.get("doc"), "page": b.get("page"),
                                "block": b.get("id"), "quote": s[:600],
                            })

    # If the task names a figure, evidence from that figure's caption (or a
    # sentence pointing at it) outranks the rest of the paper for the draft.
    caption_ids = set()
    if target_figure:
        for cap in captions_out:
            if str(cap.get("number", "")).lower() == target_figure:
                caption_ids.add(cap.get("id"))
    mention_ids = {fm.get("block") for fm in figure_mentions
                   if target_figure and str(fm.get("figure", "")).lower() == target_figure}
    for c in candidates:
        if c.get("block") in caption_ids:
            c["figure_relevance"] = 2
        elif c.get("block") in mention_ids:
            c["figure_relevance"] = 1
        else:
            c["figure_relevance"] = 0

    # dedupe: keep the highest-confidence evidence per (subject, kind, object)
    best = {}
    for c in candidates:
        key = (norm_text(c["subject"]), c["kind"], norm_text(c["object"]))
        if key not in best or (c["confidence"], c["figure_relevance"]) > \
                (best[key]["confidence"], best[key]["figure_relevance"]):
            best[key] = c
    deduped = sorted(best.values(),
                     key=lambda c: (-c["figure_relevance"], -c["confidence"], c["subject"]))
    # Flag contradictory pairs so the agent resolves them before drawing.
    pair_kinds = {}
    for c in deduped:
        key = tuple(sorted([norm_text(c["subject"]), norm_text(c["object"])]))
        pair_kinds.setdefault(key, set()).add(c["kind"])
    for c in deduped:
        key = tuple(sorted([norm_text(c["subject"]), norm_text(c["object"])]))
        kinds_here = pair_kinds.get(key, set())
        if {"activation", "inhibition"} <= kinds_here:
            c["conflict"] = True
            c["confidence"] = min(c["confidence"], 0.5)
            c.setdefault("review", []).append(
                "same pair has both activation and inhibition evidence; resolve against context")
    # cap per kind, keeping the strongest
    by_kind = {}
    kept = []
    for c in deduped:
        k = c["kind"]
        if len(by_kind.get(k, [])) >= args.max_per_kind:
            continue
        by_kind.setdefault(k, []).append(c)
        kept.append(c)
    for i, c in enumerate(kept, start=1):
        c["id"] = f"cand-{i}"

    entities = [{"label": lab, "count": cnt,
                 "examples": entity_evidence.get(lab, [])[:3]}
                for lab, cnt in sorted(entity_counts.items(), key=lambda kv: -kv[1])]
    out = {
        "created_at": now_utc_iso(),
        "entities": entities,
        "candidate_relations": kept,
        "counts": {"entities": len(entities), "candidates": len(kept),
                   "by_kind": {k: len(v) for k, v in by_kind.items()}},
        "captions": captions_out,
        "figure_mentions": figure_mentions[:100],
        "target_figure": target_figure,
        "warnings": warnings,
        "note": ("Candidates are machine-proposed from the text. Every candidate "
                 "must be checked against its quote before being drawn; correct the "
                 "direction/kind or drop it, and mark unstated items as inferred/unknown."),
    }
    ensure_dir(Path(args.out).parent)
    write_json(args.out, out)
    print(json.dumps({"out": args.out, **out["counts"],
                      "captions": len(captions_out)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
