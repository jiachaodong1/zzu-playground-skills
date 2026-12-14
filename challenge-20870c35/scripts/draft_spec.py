#!/usr/bin/env python3
"""Draft a complete deck_spec.json from the extracted outline and figures.

This is a *draft*, generated only from the real case materials: every bullet is
a sentence from the paper (or a verbatim caption), every slide carries a
doc/page/quote pointer, and no scientific value is invented. The agent should
review and improve the draft, but a usable, evidence-mapped deck already exists
if it does not.

Usage:
  draft_spec.py --case /input/case.json --work /app/work --out /app/work/deck_spec.json
                [--title ...] [--max-results 3] [--language auto|en|zh]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ensure_dir, read_json, write_json, norm_text

ROLE_BY_ID = [
    ("s-title", "title"), ("s-question", "question"), ("s-methods", "approach"),
    ("s-approach", "approach"), ("s-result", "result"), ("s-limitation", "limitation"),
    ("s-conclusion", "conclusion"), ("s-closing", "qa"),
]


def role_for(sl, idx, n):
    sid = str(sl.get("id") or "")
    for prefix, role in ROLE_BY_ID:
        if sid.startswith(prefix):
            return role
    if sid.startswith("s-result"):
        return "result"
    if idx == 0:
        return "title"
    if idx == n - 1:
        return "qa"
    return "content"


def guess_language(texts):
    s = " ".join(str(t) for t in texts[:50])
    cjk = sum(1 for ch in s if "㐀" <= ch <= "鿿")
    return "zh" if cjk > max(8, len(s) * 0.05) else "en"




def _resolve_fig_paths(slides, work):
    """Plan figure paths are relative to the figure directory; make them absolute."""
    for s in slides:
        for f in (s.get("figures") or []):
            p = str(f.get("path") or "")
            if not p:
                continue
            cand = Path(p)
            if not cand.is_absolute():
                cand = Path(work) / "figures" / p
            f["path"] = str(cand.resolve())
    return slides


def spec_from_talk_plan(plan, inv, work, args):
    """Build the deck spec (stage + backup) from talk_plan.json."""
    contract = plan.get("contract") or {}
    slides = [dict(s) for s in (plan.get("stage_slides") or [])]
    backup = [dict(s) for s in (plan.get("backup_slides") or [])]
    slides = _resolve_fig_paths(slides, work)
    backup = _resolve_fig_paths(backup, work)
    # an empty claim that repeats the title is visual noise
    for s in slides + backup:
        title_n = norm_text(s.get("title") or "")
        claim_n = norm_text(s.get("claim") or "")
        if not claim_n:
            s["claim"] = ""
        elif (claim_n == title_n or claim_n[:60] in title_n or title_n[:60] in claim_n):
            s["claim"] = ""
        # layout normalisation
        role = s.get("role")
        if role == "title":
            s["layout"] = "title"
        elif role == "qa":
            s["layout"] = "closing"
        elif s.get("figures"):
            s["layout"] = "bullets_figure" if s.get("bullets") else "figure"
        else:
            s.setdefault("layout", "bullets")
    # template / starting deck (same rules as the generic draft)
    template = {"path": None, "mode": "layout", "theme_font": None,
                "footer_policy": "preserve"}
    t = inv.get("template") or {}
    if t.get("path") and os.path.isfile(str(t.get("path"))):
        template["path"] = str(t["path"])
        template["mode"] = str(t.get("mode") or "layout")
        tpl_audit_path = work / "template_audit.json"
        tpl_audit = read_json(tpl_audit_path) if tpl_audit_path.is_file() else {}
        tf = (tpl_audit.get("theme") or {}).get("minorFont") or {}
        template["theme_font"] = tf.get("latin") if isinstance(tf, dict) else None
        if template["mode"] in ("starter", "reuse", "edit", "adapt"):
            template["mode"] = "starter"
            start_audit_path = work / "starting_deck.json"
            start_audit = read_json(start_audit_path) if start_audit_path.is_file() else {}
            base_n = int(start_audit.get("n_slides") or 0)
            for i, sl in enumerate(slides, start=1):
                if i <= base_n and "base_slide" not in sl:
                    sl["base_slide"] = i
    style = {
        "font_family": template.get("theme_font") or "DejaVu Sans",
        "cjk_font_family": "Droid Sans Fallback",
        "title_size": 28, "body_size": 18, "small_size": 12,
        "primary": "#1F3864", "accent": "#2E75B6", "text": "#222222",
        "background": "#FFFFFF", "footer": True, "slide_numbers": True,
        "language": contract.get("language") or "en",
    }
    spec = {
        "schema_version": "1.2",
        "deck_id": str(plan.get("contract", {}).get("case_id") or "deck"),
        "title": contract.get("title") or "Research presentation",
        "audience": contract.get("audience"),
        "goal": contract.get("goal"),
        "talk_type": contract.get("talk_type"),
        "duration_min": contract.get("duration_min"),
        "target_slides": len(slides),
        "stage_slide_count": len(slides),
        "backup_slide_count": len(backup),
        "language": contract.get("language") or "en",
        "template": template,
        "style": style,
        "draft": {"generated_by": "draft_spec.py", "from": "talk_plan.json",
                  "review_required": True,
                  "note": "Claims and sources are extracted; improve wording and the narrative "
                          "if needed, but never replace a sourced claim with an invented one."},
        "slides": slides,
        "qna": plan.get("qa") or [],
    }
    ensure_dir(Path(args.out).parent)
    write_json(args.out, spec)
    backup_path = None
    if backup:
        bspec = {
            "schema_version": "1.2",
            "deck_id": str(plan.get("contract", {}).get("case_id") or "deck") + "-backup",
            "title": "Backup — " + str(contract.get("title") or "presentation"),
            "audience": contract.get("audience"),
            "duration_min": 0,
            "target_slides": len(backup),
            "language": contract.get("language") or "en",
            "template": template,
            "style": style,
            "backup": True,
            "slides": backup,
        }
        backup_path = str(Path(args.out).parent / "backup_spec.json")
        write_json(backup_path, bspec)
    print(json.dumps({"ok": True, "slides": len(slides), "backup_slides": len(backup),
                      "source": "talk_plan.json", "out": args.out,
                      "backup_spec": backup_path}, ensure_ascii=False, indent=2))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--title")
    ap.add_argument("--max-results", type=int, default=3)
    ap.add_argument("--language", default="auto")
    args = ap.parse_args()
    case = read_json(args.case)
    work = Path(args.work)
    inv = read_json(work / "inventory.json") if (work / "inventory.json").is_file() else {}
    talk_plan_path = work / "talk_plan.json"
    if talk_plan_path.is_file() and not args.language.startswith("legacy"):
        try:
            plan = read_json(talk_plan_path)
            if plan.get("stage_slides"):
                return spec_from_talk_plan(plan, inv, work, args)
        except Exception as e:
            print(f"WARN: talk_plan.json unusable ({type(e).__name__}: {e}); "
                  f"falling back to the extractive draft", file=sys.stderr)
    outline = read_json(work / "deck_outline.json") if (work / "deck_outline.json").is_file() else None
    figs_index = read_json(work / "figures" / "figures_index.json") if (
        work / "figures" / "figures_index.json").is_file() else {}
    figs = figs_index.get("figures") or []
    tpl_audit = read_json(work / "template_audit.json") if (work / "template_audit.json").is_file() else {}
    start_audit = read_json(work / "starting_deck.json") if (work / "starting_deck.json").is_file() else {}
    if outline is None:
        print("ERROR: deck_outline.json missing; run outline_paper.py first", file=sys.stderr)
        sys.exit(2)
    slides = [dict(s) for s in (outline.get("slides") or [])]
    n = len(slides)
    title = args.title or outline.get("title") or inv.get("title") or "Research presentation"
    duration = float(inv.get("duration_min") or outline.get("duration_min") or 12)
    audience = inv.get("audience") or outline.get("audience") or "academic audience"
    language = args.language
    if language == "auto":
        language = guess_language([s.get("title", "") for s in slides] +
                                  [b for s in slides for b in (s.get("bullets") or [])] +
                                  [s.get("claim") or "" for s in slides])
    # figure lookup by page
    fig_by_page = {}
    for f in figs:
        if f.get("page"):
            fig_by_page.setdefault(int(f["page"]), []).append(f)
    used_figs = set()
    roles = []
    for i, sl in enumerate(slides):
        role = role_for(sl, i, n)
        sl["role"] = role
        roles.append(role)
        # attach figures for result slides
        if role == "result":
            page = (sl.get("source") or {}).get("page")
            cands = [f for f in fig_by_page.get(page, []) if f.get("id") not in used_figs]
            if not cands:
                for p in sorted(fig_by_page):
                    cands = [f for f in fig_by_page[p] if f.get("id") not in used_figs
                             and str(f.get("label") or "").startswith("Figure")]
                    if cands:
                        break
            if cands:
                f = cands[0]
                used_figs.add(f.get("id"))
                sl["figures"] = [{
                    "path": str((work / "figures" / f["path"]).resolve()),
                    "label": f.get("label"),
                    "caption": f.get("caption"),
                    "doc": f.get("doc"), "page": f.get("page"),
                    "source": {"doc": f.get("doc"), "page": f.get("page"),
                               "caption": f.get("caption"),
                               "kind": f.get("kind")},
                }]
                if len(sl.get("bullets") or []) <= 3:
                    sl["layout"] = "bullets_figure"
    # timing budget
    weights = {"title": 0.05, "question": 0.12, "approach": 0.16, "method": 0.14,
               "result": 0.42, "conclusion": 0.08, "limitation": 0.08, "qa": 0.04,
               "content": 0.15, "section": 0.05}
    total_w = sum(weights.get(r, 0.12) for r in roles) or 1.0
    secs = [max(15, round(duration * 60 * weights.get(r, 0.12) / total_w)) for r in roles]
    diff = round(duration * 60) - sum(secs)
    if secs:
        secs[-1] += diff
    for sl, sec in zip(slides, secs):
        sl["timing_s"] = sec
    # honour the case's slide count / limit: cut optional slides first
    contract = (inv.get("output_contract") or {}).get("value") if isinstance(
        inv.get("output_contract"), dict) else None
    if not isinstance(contract, dict):
        contract = None
    target = None
    limit = None
    if contract:
        for k in ("slides", "slide_count", "pages", "num_slides", "slide_num"):
            v = contract.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                target = v
                break
        for k in ("max_slides", "slide_limit", "slides_max", "page_limit"):
            v = contract.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                limit = v
                break
    cap = target if target is not None else limit
    if cap is not None and len(slides) > cap:
        drop_order = []
        # keep exactly one approach slide, then limitations, then extra results
        approach = [i for i, s in enumerate(slides) if s.get("role") == "approach"]
        drop_order += approach[1:]
        drop_order += [i for i, s in enumerate(slides) if s.get("role") == "limitation"]
        results = [i for i, s in enumerate(slides) if s.get("role") == "result"]
        drop_order += results[1:]
        drop_order += [i for i, s in enumerate(slides) if s.get("role") == "question"]
        drop = set()
        for i in drop_order:
            if len(slides) - len(drop) <= cap:
                break
            drop.add(i)
        slides = [s for i, s in enumerate(slides) if i not in drop]
        n = len(slides)
        if target is not None and len(slides) != target:
            print(json.dumps({"warn": f"deck has {len(slides)} evidence-backed slides; "
                                      f"contract asks {target}; optional filler was not invented",
                              "slides": len(slides)}), file=sys.stderr)
        # rescale timings to the talk length
        weights = [max(0.03, float(s.get("timing_s") or 1)) for s in slides]
        tot = sum(weights) or 1.0
        for s, w in zip(slides, weights):
            s["timing_s"] = max(15, round(duration * 60 * w / tot))
    # template / starting deck
    template = {"path": None, "mode": "layout", "theme_font": None,
                "footer_policy": "preserve"}
    t = inv.get("template") or {}
    if t.get("path") and os.path.isfile(str(t.get("path"))):
        template["path"] = str(t["path"])
        template["mode"] = str(t.get("mode") or "layout")
        tf = (tpl_audit.get("theme") or {}).get("minorFont") or {}
        template["theme_font"] = tf.get("latin") if isinstance(tf, dict) else None
        if template["mode"] in ("starter", "reuse", "edit", "adapt") and start_audit:
            base_n = int(start_audit.get("n_slides") or 0)
            # Keep the starting deck as the base: retained slides inherit its
            # design; extra spec slides are added on the same layouts.
            template["mode"] = "starter"
            for i, sl in enumerate(slides, start=1):
                if i <= base_n:
                    sl["base_slide"] = i
    style = {
        "font_family": template.get("theme_font") or "DejaVu Sans",
        "cjk_font_family": "Droid Sans Fallback",
        "title_size": 28, "body_size": 18, "small_size": 12,
        "primary": "#1F3864", "accent": "#2E75B6", "text": "#222222",
        "background": "#FFFFFF", "footer": True, "slide_numbers": True,
        "language": language,
    }
    spec = {
        "schema_version": "1.1",
        "deck_id": str(inv.get("case_id") or "deck"),
        "title": title, "audience": audience, "duration_min": duration,
        "target_slides": len(slides),
        "language": language,
        "template": template,
        "style": style,
        "draft": {"generated_by": "draft_spec.py", "from": "deck_outline.json",
                  "review_required": True,
                  "note": "Bullets are extracted sentences; check the narrative, trim, and verify every number."},
        "slides": slides,
        "qna": [],
    }
    ensure_dir(Path(args.out).parent)
    write_json(args.out, spec)
    print(json.dumps({"ok": True, "slides": len(slides), "roles": roles,
                      "figures_attached": sum(1 for s in slides if s.get("figures")),
                      "template": template, "out": args.out},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
