#!/usr/bin/env python3
"""Focused regression tests for the scoped claimtrace implementation fixes.

These tests use synthetic adversarial inputs only.  They complement, rather than
change, the original 37-check end-to-end selftest.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches

SKILL = Path(__file__).resolve().parent.parent
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit_deck as ad
import auto_plan as ap
import build_deck as bd
import deckkit as dk
import discover_inputs as di
import run_all as ra


def source_index(page_texts):
    pages = [{"page": i, "text": text} for i, text in enumerate(page_texts, 1)]
    full = "\n".join(page_texts)
    return {"sources": [{"path": "paper.md", "pages": pages, "full_text": full,
                         "captions": [], "figures": []}]}


def grounding_gate(slide_text, source, cited_page=1, quote=""):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_textbox(Inches(0.5), Inches(1.5), Inches(8), Inches(2)).text = slide_text
    evidence = {"ref": f"p.{cited_page} Results"}
    if quote:
        evidence["quote"] = quote
    aud = ad.Auditor.__new__(ad.Auditor)
    aud.prs = prs
    aud.plan = {"slides": [{"role": "bullets", "evidence": [evidence]}]}
    aud.manifest = {"slides": [{"role": "bullets", "plan_index": 1}]}
    aud.source_index = source
    aud.findings = []
    aud.gates = {}
    aud.check_grounding()
    return aud.gates["grounding"]


def rich_source():
    text = """A Novel Adaptive Monitoring Study
A. Rivera, B. Chen — Example University
Abstract
Adaptive sampling improved AUROC from 0.71 to 0.82 across 240 monitored sites.
Operators need sampling policies that respect a fixed assay budget during every week.
1 Introduction
Fixed schedules miss short contamination peaks because visits are separated by long intervals.
Operators therefore need a policy that directs limited assays toward currently risky sites.
2 Methods
We monitored 240 river sites for 12 weeks with a weekly turbidity proxy measurement.
The adaptive policy sent full laboratory assays to the highest-risk quarter of sites.
3 Results
Across 12 weeks the adaptive policy raised AUROC from 0.71 to 0.82 over the fixed schedule.
Detected contamination events rose from 9 to 14 while the total assay budget remained unchanged.
4 Discussion
Gains are concentrated in wet weeks where the risk score can respond to rapid changes.
Dry-week gains are negligible and the benefit depends on forecast quality at each site.
5 Conclusion
A cheap weekly risk score can reallocate a fixed assay budget and detect more contamination events.
The method increases detected events without requiring new laboratory capacity for operators.
"""
    return source_index([text])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", default=None)
    args = parser.parse_args()
    if args.work_root:
        base = Path(args.work_root).resolve()
        base.mkdir(parents=True, exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix="adversarial-", dir=base))
    else:
        root = Path(tempfile.mkdtemp(prefix="claimtrace-adversarial-"))
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "status": "pass" if ok else "fail", "detail": detail})

    # Exact numeric boundaries and removal of the blanket 1..10 exemption.
    src = source_index(["AUROC was 0.82 in a cohort of 12 sites."])
    gate = grounding_gate("AUROC 0.8", src)
    nums = gate["detail"]["ungrounded_numbers"]
    check("numeric_decimal_boundary", gate["status"] == "fail" and
          any(n["number"] == "0.8" for n in nums), nums)
    gate = grounding_gate("Invented cohort 2", src)
    nums = gate["detail"]["ungrounded_numbers"]
    check("numeric_small_integer_not_exempt", gate["status"] == "fail" and
          any(n["number"] == "2" for n in nums), nums)

    # A real number on the wrong cited page is still ungrounded for that slide.
    paged = source_index(["Methods describe 12 sites without the primary result.",
                          "Results report AUROC 0.82 for the adaptive policy."])
    gate = grounding_gate("AUROC 0.82", paged, cited_page=1)
    nums = gate["detail"]["ungrounded_numbers"]
    check("numeric_cited_page_scope", gate["status"] == "fail" and
          nums and nums[0].get("found_elsewhere_in_source") is True, nums)
    gate = grounding_gate("AUROC 0.82", paged, cited_page=2)
    check("numeric_exact_on_cited_page_passes", gate["status"] == "pass", gate)
    gate = grounding_gate("No numeric claim", paged, cited_page=1,
                          quote="Results report AUROC 0.82")
    check("audit_wrong_page_quote_unresolved",
          gate["status"] == "warn" and gate["detail"]["quote_issues"] == 1, gate)

    # Evidence-map generation must expose the same wrong-page failure.
    case = root / "evidence"
    case.mkdir()
    (case / "plan.json").write_text(json.dumps({
        "case_id": "wrong-page", "slides": [{"evidence": [
            {"ref": "p.1 Results", "quote": "Results report AUROC 0.82"}]}]}))
    (case / "manifest.json").write_text(json.dumps({"slides": [
        {"slide_index": 1, "plan_index": 1, "role": "bullets", "title": "A result"}]}))
    (case / "source.json").write_text(json.dumps(paged))
    proc = subprocess.run([sys.executable, str(SCRIPTS / "make_evidence.py"),
                           "--plan", str(case / "plan.json"),
                           "--manifest", str(case / "manifest.json"),
                           "--source-index", str(case / "source.json"),
                           "--out", str(case / "map.json")], capture_output=True, text=True)
    evidence = json.loads((case / "map.json").read_text()) if (case / "map.json").exists() else {}
    ev0 = ((evidence.get("slides") or [{}])[0].get("evidence") or [{}])[0]
    check("evidence_wrong_page_quote_unresolved", proc.returncode == 0 and
          evidence.get("unresolved_locators") == 1 and
          evidence.get("evidence_status") == "partial" and
          ev0.get("status") == "quote_on_other_page" and
          evidence["slides"][0]["status"] != "verified", evidence)

    # Nested constraints must control generation, even if a top-level slides list exists.
    case_json = {"title": "Nested constraints", "slides": [1, 2, 3],
                 "constraints": {"slide_count": 6}}
    constraints = di.extract_constraints(case_json, None)
    plan = ap.build_plan(case_json, rich_source(), "nested", 12)
    check("nested_slide_constraint_extraction", constraints["slide_count"] == 6, constraints)
    check("nested_slide_constraint_limits_auto_plan", len(plan["slides"]) <= 6 and
          plan["meta"]["slide_count"] == len(plan["slides"]) and len(plan["slides"]) >= 3,
          {"slides": len(plan["slides"]), "meta": plan["meta"].get("slide_count")})

    # Contract aliases copy the exact artifact, never PPTX bytes into a JSON name.
    contract_dir = root / "contract"
    contract_dir.mkdir()
    (contract_dir / "deck.pptx").write_bytes(b"PPTX-BYTES")
    (contract_dir / "slide_manifest.json").write_bytes(b'{"slide_count": 6}')
    made = ra.apply_contract_outputs(contract_dir, {
        "requested_manifest": "requested_manifest.json",
        "editable_source": "requested_deck.pptx"})
    copied = (contract_dir / "requested_manifest.json").read_bytes()
    check("output_contract_exact_manifest_mapping", copied == b'{"slide_count": 6}' and
          (contract_dir / "requested_deck.pptx").read_bytes() == b"PPTX-BYTES", made)

    # Convert and rebuild a blank-layout starting deck containing only normal text boxes.
    starter = root / "starter.pptx"
    prs = Presentation()
    for title, body in (("Starting deck title", "Starting byline and venue"),
                        ("Ordinary text box title improves monitoring",
                         "Supporting ordinary text box evidence remains editable")):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_textbox(Inches(0.6), Inches(0.4), Inches(8), Inches(0.7)).text = title
        slide.shapes.add_textbox(Inches(0.7), Inches(1.6), Inches(8), Inches(1.5)).text = body
    prs.save(starter)
    converted = root / "starter-plan.json"
    proc = subprocess.run([sys.executable, str(SCRIPTS / "deck_to_plan.py"),
                           "--deck", str(starter), "--out", str(converted),
                           "--images-dir", str(root / "starter-images")],
                          capture_output=True, text=True)
    splan = json.loads(converted.read_text()) if converted.exists() else {}
    body_texts = [b["text"] for b in splan.get("slides", [{}, {}])[1].get("bullets", [])]
    check("starting_deck_normal_textboxes_converted", proc.returncode == 0 and
          splan.get("slides", [{}, {}])[1].get("title") ==
          "Ordinary text box title improves monitoring" and
          "Supporting ordinary text box evidence remains editable" in body_texts,
          splan.get("slides", []))
    if splan:
        splan, errors, _warnings = dk.normalize_plan(splan)
        rebuilt = root / "starter-rebuilt.pptx"
        builder = bd.DeckBuilder(starter, splan, root / "starter-work", rebuilt,
                                 starter_path=str(starter))
        builder.run()
        out_prs = Presentation(rebuilt)
        visible = [sh.text for sl in out_prs.slides for sh in sl.shapes
                   if sh.has_text_frame and sh.text.strip()]
        expected = "Supporting ordinary text box evidence remains editable"
        check("starting_deck_textboxes_rebuilt_without_duplicates", not errors and
              sum(expected in text for text in visible) == 1 and
              sum("Ordinary text box title improves monitoring" in text for text in visible) == 1,
              visible)

    # Captions copied with a label must not become "Figure 1. Figure 1.".
    caption = bd._numbered_caption("Figure 1", "Figure 1. AUROC by sampling strategy")
    check("figure_caption_number_not_duplicated", caption ==
          "Figure 1. AUROC by sampling strategy", caption)

    # Figure claims prefer their own page, and front matter cannot leak into abstract evidence.
    figure_page = ("Figure 1. Accuracy by sampling strategy. "
                   "Figure 1 shows adaptive sampling improved accuracy from 0.71 to 0.82.")
    elsewhere = figure_page + " A later cohort reports accuracy for 24 sites under another policy."
    title, take = ap.claim_from_figure("Figure 1", "Figure 1. Accuracy by sampling strategy.",
                                       elsewhere, figure_page)
    check("figure_claim_prefers_cited_page", "0.71" in take and "0.82" in take and
          "24 sites" not in take, {"title": title, "takeaway": take})
    rich_plan = ap.build_plan({"title": "A Novel Adaptive Monitoring Study", "slide_count": 6},
                              rich_source(), "front-matter", 12)
    cover = rich_plan["slides"][0]
    duplicates = []
    for slide in rich_plan["slides"]:
        title_key = ap.norm_key(slide.get("title", ""))
        duplicates += [(slide.get("title"), b.get("text"))
                       for b in slide.get("bullets", [])
                       if ap.norm_key(b.get("text", "")) == title_key]
    check("auto_draft_excludes_title_byline_fragments",
          "Rivera" not in str(cover.get("takeaway")) and
          "A Novel Adaptive Monitoring Study" not in str(cover.get("takeaway")), cover)
    check("auto_draft_title_bullet_deduplication", not duplicates, duplicates)

    # Rendered text that cannot be located cannot silently pass overflow verification.
    aud = ad.Auditor.__new__(ad.Auditor)
    aud.prs = Presentation()
    aud.render = {"status": "ok", "per_slide": [{"slide": 1, "text_bbox_checks": [
        {"name": "missing", "text": "unresolved rendered text", "status": "not_located"}]}]}
    aud.findings = []
    aud.gates = {}
    aud.check_render()
    check("render_not_located_fails_overflow_gate",
          aud.gates["overflow_render"]["status"] == "fail" and
          aud.gates["overflow_render"]["detail"]["not_located"] == 1,
          aud.gates["overflow_render"])

    # Continuation slides resolve their plan slide through manifest.plan_index.
    prs = Presentation()
    for text in ("Bottom line: Adaptive accuracy improves across monitored sites",
                 "Bottom line: Adaptive accuracy improves across monitored sites",
                 "Additional discussion supports the monitoring conclusion"):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_textbox(Inches(0.6), Inches(1.4), Inches(8), Inches(1)).text = text
        slide.notes_slide.notes_text_frame.text = (
            "Explain the comparison, why it matters, and the caveat before moving onward.")
    plan = {"slides": [
        {"role": "figure", "title": "Adaptive accuracy improves across monitored sites",
         "takeaway": "Adaptive accuracy improves across monitored sites",
         "figure": {"number": "Figure 1", "caption": "Adaptive accuracy by sampling method"}},
        {"role": "bullets", "title": "Discussion identifies important monitoring limits",
         "bullets": [{"text": "Forecast quality limits performance"}]}]}
    manifest = {"slides": [
        {"plan_index": 1, "role": "figure", "title": plan["slides"][0]["title"]},
        {"plan_index": 1, "role": "figure", "continued": True,
         "title": plan["slides"][0]["title"] + " (cont.)"},
        {"plan_index": 2, "role": "bullets", "title": plan["slides"][1]["title"]}]}
    aud = ad.Auditor.__new__(ad.Auditor)
    aud.prs = prs
    aud.plan = plan
    aud.manifest = manifest
    aud.source_index = None
    aud.render = None
    aud.gates = {"text_fit": {"detail": {}}, "readability": {"detail": {}}}
    aud.findings = []
    aud.check_slide_quality()
    link = aud.per_slide_checks[2].get("figure_link")
    check("continuation_uses_manifest_plan_index", bool(link) and
          link.get("caption") == "Adaptive accuracy by sampling method" and
          aud.per_slide_checks[3].get("figure_link") is None, aud.per_slide_checks)

    summary = {"passed": sum(c["status"] == "pass" for c in checks),
               "total": len(checks), "checks": checks, "temp": str(root)}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0 if all(c["status"] == "pass" for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
