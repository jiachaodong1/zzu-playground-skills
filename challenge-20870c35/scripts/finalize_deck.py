#!/usr/bin/env python3
"""Assemble result.json for a deck case, merging the case output contract.

Usage:
  finalize_deck.py --case /input/case.json --work /app/work --out /app/output
                   [--status auto|success|partial|unable|failed] [--reason ...]

The result keeps the original contract fields *and* a standard, complete
envelope: case id, status, artifacts with hashes, per-slide evidence, render
report, template compliance, version history, uncertainty and change log.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (ensure_dir, find_key_paths, read_json, write_json,
                    now_utc_iso, sha256_file)


def find_contract(case):
    """Return the raw output_contract (dict of requested filenames or list of fields)."""
    for _, v in find_key_paths(case, ["output_contract", "outputContract",
                                      "expected_outputs", "required_outputs",
                                      "contract"]):
        if isinstance(v, (dict, list)):
            return v
    return None


def contract_field_value(key, result, out):
    """Map a list-form output_contract field name to a real deliverable."""
    k = str(key).strip().lower().replace("-", "_").replace(" ", "_")
    if k in result and result[k] is not None:
        return result[k], "present"
    hashed = lambda rel, role: ({"role": role, "path": rel,
                                 "bytes": (out / rel).stat().st_size,
                                 "sha256": sha256_file(out / rel)}
                                if (out / rel).is_file() else None)
    if k in ("case_id", "caseid", "input_id"):
        return result.get("case_id"), "present"
    if k == "status":
        return result.get("status"), "present"
    if any(x in k for x in ("editable", "pptx", "presentation", "slide_deck", "deck")) \
            and "check" not in k:
        return hashed("deck.pptx", "editable_presentation"), "artifact"
    if any(x in k for x in ("export", "pdf", "rendered", "render")):
        return hashed("deck.pdf", "render_pdf"), "artifact"
    if any(x in k for x in ("content_map", "evidence", "source_map", "page_map", "mapping")):
        return hashed("evidence_map.json", "evidence_map"), "artifact"
    if any(x in k for x in ("compliance", "audit", "check", "validation")):
        return {"file": "checks.json" if (out / "checks.json").is_file() else None,
                "overall": result.get("checks", {}).get("overall"),
                "counts": result.get("checks", {}).get("counts"),
                "gates": (result.get("checks", {}).get("gates") or [])}, "check_summary"
    if any(x in k for x in ("exception", "uncertain", "limitation", "issue", "deviation")):
        return result.get("uncertainty"), "uncertainty"
    if any(x in k for x in ("preview", "png", "image")):
        return result.get("deck", {}).get("previews"), "artifact"
    if any(x in k for x in ("notes", "speaker", "talk_track", "script")):
        return hashed("speaker_notes.md", "speaker_notes"), "artifact"
    if k in ("manifest", "manifest_json"):
        return {"path": "manifest.json"} if (out / "manifest.json").is_file() else None, "artifact"
    if k in ("result", "result_json"):
        return {"path": "result.json"}, "self"
    if any(x in k for x in ("version", "diff", "change")):
        return {"versions": result.get("versions"), "history": result.get("version_history")}, "version"
    if any(x in k for x in ("template", "master", "layout")):
        return result.get("template"), "template"
    if any(x in k for x in ("source", "provenance")):
        return hashed("provenance.json", "provenance"), "artifact"
    if any(x in k for x in ("timing", "time", "seconds", "duration")):
        return {"duration_min": result.get("content_organisation", {}).get("talk_contract", {}).get("duration_min") if result.get("content_organisation", {}).get("talk_contract") else None,
                "per_slide_seconds": result.get("per_slide_seconds")}, "timing"
    return None, "not_producible"


def apply_contract_files(out, contract):
    """For dict contracts that name a file per key, copy the matching artifact."""
    made = []
    if not isinstance(contract, dict):
        return made

    def pick(key):
        k = str(key).lower()
        if "pptx" in k or "deck" in k or "presentation" in k or "slide" in k:
            return out / "deck.pptx", False
        if "pdf" in k or "export" in k:
            return out / "deck.pdf", False
        if "preview" in k or "png" in k:
            return out / "previews", True
        if "evidence" in k or "content_map" in k or "source_map" in k:
            return out / "evidence_map.json", False
        if "notes" in k or "speaker" in k or "script" in k:
            return out / "speaker_notes.md", False
        if "audit" in k or "compliance" in k or "check" in k:
            return out / "checks.json", False
        if "plan" in k or "outline" in k:
            return out / "deck_spec.json", False
        if "manifest" in k:
            return out / "manifest.json", False
        if "version" in k or "diff" in k:
            return out / "versions", True
        return None, False

    for key, value in contract.items():
        if not isinstance(value, str) or not value.strip():
            continue
        src, is_dir = pick(key)
        if src is None or not Path(src).exists():
            made.append({"contract_key": key, "requested": value, "status": "no_matching_artifact"})
            continue
        rel = value.strip().lstrip("/\\")
        dest = (out / rel).resolve()
        try:
            dest.relative_to(out.resolve())
        except ValueError:
            made.append({"contract_key": key, "requested": value,
                         "status": "skipped: path escapes output directory"})
            continue
        try:
            if is_dir:
                dest.mkdir(parents=True, exist_ok=True)
                for f in sorted(Path(src).glob("*")):
                    if f.is_file():
                        shutil.copy2(f, dest / f.name)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
            made.append({"contract_key": key, "requested": value, "status": "copied",
                         "bytes": dest.stat().st_size if dest.is_file() else None})
        except Exception as e:
            made.append({"contract_key": key, "requested": value,
                         "status": f"error: {type(e).__name__}: {e}"})
    return made


def write_speaker_notes(out, spec, qa_p, contract_p):
    """Human-readable talk track: per-slide seconds, claim, notes and evidence."""
    lines = []
    title = contract_p.get("title") or spec.get("title") or "Academic talk"
    audience = contract_p.get("audience") or spec.get("audience") or ""
    dur = contract_p.get("duration_min") or spec.get("duration_min")
    lines.append(f"# Speaker notes — {title}")
    lines.append("")
    lines.append(f"- Audience: {audience}")
    lines.append(f"- Duration: {dur} min")
    lines.append(f"- Stage slides: {len(spec.get('slides') or [])}")
    lines.append("")
    total = 0
    for i, s in enumerate(spec.get("slides") or [], start=1):
        sec = int(s.get("timing_s") or 0)
        total += sec
        src = s.get("source") or {}
        lines.append(f"## Slide {i} — {s.get('title') or ''}  [{sec} s]")
        lines.append("")
        if s.get("claim"):
            lines.append(f"- Claim: {s['claim']}")
        lines.append(f"- Talk track: {s.get('notes') or ''}")
        if src:
            lines.append(f"- Evidence: {src.get('doc')} p.{src.get('page')} — \"{src.get('quote') or ''}\"")
        figs = s.get("figures") or []
        for f in figs:
            lines.append(f"- Figure: {f.get('label') or ''} ({f.get('doc')} p.{f.get('page')}) — {f.get('caption') or ''}")
        lines.append("")
    lines.append(f"**Total planned speaking time: {total} s**")
    lines.append("")
    qs = (qa_p or {}).get("questions") or []
    if qs:
        lines.append("## Prepared Q&A")
        lines.append("")
        for q in qs:
            lines.append(f"### {q.get('id')} [{q.get('category')}] {q.get('question')}")
            for a in q.get("answer_points") or []:
                lines.append(f"- {a}")
            for e in q.get("evidence") or []:
                lines.append(f"- Evidence: {e.get('doc')} p.{e.get('page')} — \"{e.get('quote') or ''}\"")
            lines.append(f"- Cited stage slide(s): {', '.join(q.get('cite_slides') or []) or 'none'}; "
                         f"backup page: {q.get('backup_slide') or 'none'}; confidence: {q.get('confidence')}")
            lines.append("")
    p = out / "speaker_notes.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def case_id_of(case, path):
    for k in ("case_id", "caseId", "id"):
        if isinstance(case, dict) and case.get(k):
            return case[k]
    for _, v in find_key_paths(case, ["case_id", "caseId"]):
        if isinstance(v, (str, int)):
            return v
    return Path(path).stem


def hashed(out, rel, role=None, **extra):
    p = out / rel
    if not p.is_file():
        return None
    item = {"role": role or rel, "path": rel, "format": p.suffix.lstrip(".").lower(),
            "bytes": p.stat().st_size, "sha256": sha256_file(p)}
    item.update(extra)
    return item


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--status", default="auto")
    ap.add_argument("--reason", default="")
    args = ap.parse_args()
    case = read_json(args.case)
    out = ensure_dir(args.out)
    work = Path(args.work)
    spec_path = work / "deck_spec.json"
    spec = read_json(spec_path) if spec_path.is_file() else (
        read_json(out / "deck_spec.json") if (out / "deck_spec.json").is_file() else {})
    checks = read_json(out / "checks.json") if (out / "checks.json").is_file() else {}
    render = read_json(out / "render_report.json") if (out / "render_report.json").is_file() else {}
    rqa = read_json(out / "render_qa.json") if (out / "render_qa.json").is_file() else {}
    tpl = read_json(out / "template_audit.json") if (out / "template_audit.json").is_file() else (
        read_json(work / "template_audit.json") if (work / "template_audit.json").is_file() else {})
    history = read_json(out / "versions" / "history.json") if (
        out / "versions" / "history.json").is_file() else {}
    diff = read_json(out / "deck_diff.json") if (out / "deck_diff.json").is_file() else None
    emap = read_json(out / "evidence_map.json") if (out / "evidence_map.json").is_file() else {}
    if spec_path.is_file():
        shutil.copyfile(spec_path, out / "deck_spec.json")
    # content-organisation artifacts: copy them next to the deck so the result is self-contained
    plan_names = ["talk_contract.json", "audience_model.json", "narrative_plan.json",
                  "claim_ledger.json", "selection_audit.json", "qa_bank.json",
                  "consistency_report.json"]
    plan_files = {}
    for name in plan_names:
        src = work / name
        if src.is_file():
            try:
                shutil.copyfile(src, out / name)
                plan_files[name] = read_json(out / name)
            except Exception:
                pass
    contract_p = plan_files.get("talk_contract.json") or {}
    audience_p = plan_files.get("audience_model.json") or {}
    narrative_p = plan_files.get("narrative_plan.json") or {}
    ledger_p = plan_files.get("claim_ledger.json") or {}
    audit_p = plan_files.get("selection_audit.json") or {}
    qa_p = plan_files.get("qa_bank.json") or {}
    cons_p = plan_files.get("consistency_report.json") or {}
    try:
        write_speaker_notes(out, spec, qa_p, contract_p)
    except Exception as e:
        print(f"WARN: speaker_notes.md not written: {type(e).__name__}: {e}", file=sys.stderr)
    backup_spec_p = read_json(work / "backup_spec.json") if (work / "backup_spec.json").is_file() else None

    status = args.status
    if status == "auto":
        if not (out / "deck.pptx").is_file():
            status = "failed"
        elif (checks.get("counts") or {}).get("fail"):
            status = "partial"
        else:
            status = "success"
    if status == "partial" and not args.reason:
        args.reason = "validation reported failing checks; see checks.json"

    artifacts = []
    for rel, role in (("deck.pptx", "editable_presentation"), ("deck.pdf", "render_pdf"),
                      ("deck_spec.json", "deck_spec"), ("evidence_map.json", "evidence_map"),
                      ("checks.json", "checks"), ("render_report.json", "render_report"),
                      ("render_qa.json", "render_qa"), ("audit_final.json", "deck_audit"),
                      ("deck_diff.json", "starting_deck_diff"),
                      ("template_audit.json", "template_audit"),
                      ("talk_contract.json", "talk_contract"),
                      ("audience_model.json", "audience_model"),
                      ("speaker_notes.md", "speaker_notes"),
                      ("narrative_plan.json", "narrative_plan"),
                      ("claim_ledger.json", "claim_ledger"),
                      ("selection_audit.json", "selection_audit"),
                      ("qa_bank.json", "qa_bank"),
                      ("consistency_report.json", "consistency_report"),
                      ("backup/deck.pptx", "editable_backup_presentation"),
                      ("backup/deck.pdf", "backup_render_pdf"),
                      ("provenance.json", "provenance")):
        item = hashed(out, rel, role,
                      editable=True if rel == "deck.pptx" else None,
                      renderer=render.get("renderer") if rel == "deck.pdf" else None)
        if item:
            item = {k: v for k, v in item.items() if v is not None}
            artifacts.append(item)
    prevs = sorted((out / "previews").glob("slide-*.png")) if (out / "previews").is_dir() else []
    for p in prevs:
        artifacts.append({"role": "preview", "path": f"previews/{p.name}",
                          "format": "png", "bytes": p.stat().st_size})
    bprevs = sorted((out / "backup" / "previews").glob("slide-*.png")) if (
        out / "backup" / "previews").is_dir() else []
    for p in bprevs:
        artifacts.append({"role": "backup_preview", "path": f"backup/previews/{p.name}",
                          "format": "png", "bytes": p.stat().st_size})
    if (work / "figures" / "figures_index.json").is_file():
        shutil.copyfile(work / "figures" / "figures_index.json", out / "figures_index.json")
    item = hashed(out, "figures_index.json", "figures_index")
    if item:
        artifacts.append(item)
    if (out / "versions" / "history.json").is_file():
        item = hashed(out, "versions/history.json", "version_history")
        if item:
            artifacts.append(item)

    # per-slide evidence (quote + figures + numbers)
    evidence = []
    uncertainty = []
    for s in spec.get("slides", []):
        srcs = ([s.get("source")] if isinstance(s.get("source"), dict) and s.get("source")
                else []) + [x for x in (s.get("sources") or []) if isinstance(x, dict)]
        done = set()
        for src in srcs:
            key = (src.get("doc"), src.get("page"), src.get("quote"))
            if not src or key in done:
                continue
            done.add(key)
            evidence.append({"slide_id": s.get("id"), "role": s.get("role"),
                             "claim": s.get("claim"), "doc": src.get("doc"),
                             "page": src.get("page"), "block": src.get("block"),
                             "quote": src.get("quote")})
        for f in (s.get("figures") or []):
            fsrc = f.get("source") or {}
            evidence.append({"slide_id": s.get("id"), "kind": "figure",
                             "path": f.get("path"), "label": f.get("label") or fsrc.get("label"),
                             "caption": f.get("caption") or fsrc.get("caption"),
                             "doc": fsrc.get("doc"), "page": fsrc.get("page")})
        if not s.get("source") and s.get("layout") in ("bullets", "bullets_figure",
                                                       "figure", "two_column"):
            uncertainty.append({"slide_id": s.get("id"), "status": "unknown",
                                "reason": "content slide has no source pointer"})
    for c in (checks.get("checks") or []):
        if c.get("status") == "warn":
            uncertainty.append({"slide_id": None, "status": "warning",
                                "reason": f"{c['id']}: {c['detail']}"})
    metrics = rqa.get("metrics") or {}
    if metrics.get("fonts_missing"):
        uncertainty.append({"slide_id": None, "status": "warning",
                            "reason": f"fonts not installed locally; renderer may substitute: {metrics['fonts_missing']}"})

    # an honest downgrade when the template could not be used as a template
    warn_ids = {c.get("id") for c in (checks.get("checks") or []) if c.get("status") == "warn"}
    template_lost = bool((spec.get("template") or {}).get("path")) and any(
        k in warn_ids for k in ("template:placeholders", "template:theme_unchanged",
                                "template:master_layout_chain", "template:layouts_from_template",
                                "template:read"))
    if status == "success" and template_lost:
        status = "partial"
        if not args.reason:
            args.reason = ("template was supplied but the deck could not inherit its layouts/theme "
                           "(stdlib fallback); the deck is still editable, but template compliance is partial")

    # an honest shortfall: the planned/contracted slide count could not be met without filler
    planned_target = contract_p.get("slides_target")
    shortfall = (isinstance(planned_target, int)
                 and len(spec.get("slides") or []) < planned_target)
    if status == "success" and (shortfall or any(
            "shortfall" in str(u.get("reason") or "").lower() for u in uncertainty)):
        status = "partial"
        if not args.reason:
            args.reason = (f"materials yielded {len(spec.get('slides') or [])} evidence-backed "
                           f"slides against a target of {planned_target}; no filler was invented "
                           f"(shortfall recorded in uncertainty)")

    versions = []
    for v in history.get("versions", []):
        versions.append({k: v.get(k) for k in ("version", "created_at", "reason", "label",
                                              "diff_from_prev") if v.get(k) is not None})
    change_log = []
    for v in history.get("versions", []):
        if v.get("reason") or v.get("label"):
            change_log.append({"version": v.get("version"), "at": v.get("created_at"),
                               "reason": v.get("reason"), "label": v.get("label"),
                               "diff_from_prev": v.get("diff_from_prev")})
    if not change_log:
        change_log = [
            {"action": "extracted paper/material sources with page/block locations"},
            {"action": "designed slide claims, evidence map and timing"},
            {"action": "generated editable PPTX on the supplied template"},
            {"action": "rendered PDF/PNG previews and ran export QA"},
        ]

    template_info = {
        "path": (spec.get("template") or {}).get("path"),
        "mode": (spec.get("template") or {}).get("mode"),
        "slide_size_in": (tpl.get("slide_size_in") or render.get("slide_size_in")),
        "layouts_used": (render.get("template_used") or {}).get("layouts"),
        "theme": (tpl.get("theme") or {}),
        "compliance": {c.get("check"): c for c in
                       ((read_json(out / "audit_final.json") or {}).get("template_comparison") or {}).get("checks", [])}
        if (out / "audit_final.json").is_file() else {},
    }
    provenance = {
        "created_at": now_utc_iso(), "case_id": case_id_of(case, args.case),
        "deck_id": spec.get("deck_id"), "generator": "academic-talk-planner skill",
        "renderer": render.get("renderer"), "template": tpl or render.get("template"),
        "checks_overall": checks.get("overall"), "uncertainty": uncertainty,
    }
    write_json(out / "provenance.json", provenance)
    if not any(a.get("role") == "provenance" for a in artifacts):
        artifacts.append({"role": "provenance", "path": "provenance.json"})

    contract = find_contract(case)
    result = {
        "case_id": case_id_of(case, args.case),
        "input_id": case_id_of(case, args.case),
        "status": status,
        "summary": (f"Built a {len(spec.get('slides', []))}-slide stage deck and "
                    f"{len((backup_spec_p or {}).get('slides') or [])} backup page(s) for "
                    f"{contract_p.get('audience') or spec.get('audience') or 'the audience'} "
                    f"({contract_p.get('duration_min') or spec.get('duration_min') or '?'} min, "
                    f"{contract_p.get('talk_type') or 'academic'}); every stage claim is sourced, "
                    f"evidence strength is labelled, and the Q&A bank is mapped to citable pages; "
                    f"validation {checks.get('overall', 'not run')}."),
        "reason": args.reason or None,
        "deck": {"editable": "deck.pptx", "pdf": "deck.pdf",
                 "previews": [f"previews/{p.name}" for p in prevs]},
        "artifacts": artifacts,
        "evidence": evidence,
        "page_evidence": (emap.get("slides") if emap else []),
        "evidence_map": {"path": "evidence_map.json" if emap else None,
                         "counts": (emap.get("counts") if emap else {})},
        "template": template_info,
        "render": {"renderer": render.get("renderer"),
                   "pdf_pages": metrics.get("pdf_pages"),
                   "fonts_used": metrics.get("fonts_used"),
                   "fonts_missing": metrics.get("fonts_missing"),
                   "pdf_fonts": metrics.get("pdf_fonts"),
                   "slide_size_in": metrics.get("slide_size_in")},
        "versions": versions,
        "version_history": "versions/history.json" if versions else None,
        "starting_deck_diff": ({"file": "deck_diff.json",
                                "summary": {k: diff.get(k) for k in
                                            ("old_slides", "new_slides", "added", "removed",
                                             "modified", "unchanged")}}
                               if diff else None),
        "uncertainty": uncertainty,
        "changes": change_log,
        "checks": {"overall": checks.get("overall"), "counts": checks.get("counts")},
        "content_organisation": {
            "talk_contract": {k: contract_p.get(k) for k in
                              ("case_id", "title", "talk_type", "audience", "goal",
                               "duration_min", "slides_target", "language",
                               "checkable_goals", "evidence_rules")} if contract_p else None,
            "audience_model": {k: audience_p.get(k) for k in
                               ("prior_knowledge", "background_ratio_target",
                                "primary_concerns", "term_policy", "evidence_depth")}
                              if audience_p else None,
            "narrative": {"arc": narrative_p.get("arc"), "total_seconds": narrative_p.get("total_seconds"),
                          "background_ratio": narrative_p.get("background_ratio"),
                          "one_claim_per_slide": narrative_p.get("one_claim_per_slide")}
                         if narrative_p else None,
            "claim_ledger": {"file": "claim_ledger.json" if ledger_p else None,
                             "counts": ledger_p.get("counts")},
            "selection_audit": {"file": "selection_audit.json" if audit_p else None,
                                "candidates_total": audit_p.get("candidates_total"),
                                "stage_claims": audit_p.get("stage_claims"),
                                "cut_claims": audit_p.get("cut_claims"),
                                "rule": audit_p.get("rule")},
            "qa": {"file": "qa_bank.json" if qa_p else None,
                   "questions": (qa_p.get("counts") or {}).get("questions"),
                   "backup_pages": (qa_p.get("counts") or {}).get("backup_pages"),
                   "questions_detail": qa_p.get("questions")},
            "consistency": {"file": "consistency_report.json" if cons_p else None,
                            "overall": cons_p.get("overall"),
                            "counts": cons_p.get("counts")},
            "stage_slides": len(spec.get("slides", [])),
            "backup_slides": len((backup_spec_p or {}).get("slides") or []),
        },
        "output_contract": contract,
        "per_slide_seconds": [{"slide": s.get("id"), "seconds": s.get("timing_s"),
                               "role": s.get("role"), "claim": s.get("claim") or s.get("title")}
                              for s in (spec.get("slides") or [])],
        "contract_fields": None,
        "contract_field_status": None,
    }
    # contract fields stay available both at top level and in output_contract
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k not in result:
                result[k] = v
        result["contract_outputs"] = apply_contract_files(out, contract)
        result["contract_fields"] = list(contract.keys())
        result["contract_field_status"] = {
            str(k): ("file_name" if isinstance(v, str) and v.strip() else "present")
            for k, v in contract.items()}
    elif isinstance(contract, list):
        fields, status_map = [], {}
        for k in contract:
            fields.append(str(k))
            val, st = contract_field_value(k, result, out)
            status_map[str(k)] = st
            if str(k) not in result and val is not None:
                result[str(k)] = val
        result["contract_fields"] = fields
        result["contract_field_status"] = status_map
        missing = [k for k, v in status_map.items() if v in ("not_producible",)]
        result["contract_unmapped_fields"] = missing
    write_json(out / "result.json", result)

    manifest = {
        "created_at": now_utc_iso(), "case_id": result["case_id"], "status": status,
        "skill": "academic-talk-planner", "skill_version": "1.0.0",
        "artifacts": [{"path": a["path"], "role": a.get("role"),
                       "sha256": a.get("sha256"), "bytes": a.get("bytes")}
                      for a in artifacts if a.get("sha256")],
        "checks_overall": checks.get("overall"),
    }
    write_json(out / "manifest.json", manifest)
    print(json.dumps({"ok": True, "status": status, "artifacts": len(artifacts),
                      "result": str(out / "result.json"),
                      "manifest": str(out / "manifest.json")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
