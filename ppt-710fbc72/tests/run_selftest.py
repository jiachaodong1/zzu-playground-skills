#!/usr/bin/env python3
"""Synthetic end-to-end self-test for the academic-ppt-template-adapter Skill.

It generates a throw-away 4:3 template (python-pptx's built-in master/layouts),
a small Markdown paper, and a case.json, then runs the shipped pipeline with no
authored plan (auto_plan fallback) and checks that a real, editable deck and a
result.json are produced and every audit gate is non-failing.

The fixture is synthetic and is NOT a formal case result. Run:
  python3 tests/run_selftest.py [--skill DIR] [--keep]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PAPER = """# Adaptive Sampling for Low-Cost Water Quality Monitoring

A. Rivera, B. Chen, C. Okafor — Example University

## Abstract

Fixed monitoring schedules visit each site twice per season, so short contamination
peaks are missed. We evaluate a two-stage adaptive sampler on 240 sites over 12 weeks.
Adaptive sampling improved AUROC from 0.71 to 0.82 (p = 0.003) and detected 14 of 18
contamination events, versus 9 under a fixed schedule.

## 1 Introduction

Surface-water monitoring budgets cap the number of site visits. Operators need a
sampling policy that reallocates a fixed assay budget toward the sites most likely
to be contaminated now.

## 2 Methods

We monitored 240 river sites for 12 weeks. Each week a turbidity proxy is measured at
every site. Stage 2 sends full laboratory assays to the 25% highest-risk sites; the
total assay budget is 60 samples per week.

## 3 Results

Across 12 weeks the adaptive policy raised AUROC from 0.71 (95% CI 0.66-0.76) to 0.82
(0.78-0.86); p = 0.003. Detected contamination events rose from 9 to 14 of 18, and
cost per detected event fell by 18%.

## 4 Discussion

Gains are concentrated in wet weeks (+0.14 AUROC); dry-week gains are negligible
(+0.01, 95% CI crosses zero). The benefit depends on forecast quality.

## 5 Conclusion

A cheap weekly risk score can reallocate a fixed assay budget and detect more
contamination events without new laboratory capacity.
"""


def _make_pdf_with_figure(in_dir: Path):
    """Synthetic 3-page paper with a data figure and a pipe table (if libs exist)."""
    try:
        from PIL import Image, ImageDraw
        import pymupdf as fitz
    except Exception:
        return False
    W, H = 800, 450
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.line([(60, 380), (760, 380)], fill="black", width=2)
    d.line([(60, 40), (60, 380)], fill="black", width=2)
    pts = [(60 + i * 55, 330 - (i * 14) - (i % 3) * 18) for i in range(13)]
    d.line(pts, fill=(31, 78, 121), width=4)
    for x, y in pts:
        d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=(31, 78, 121))
    d.text((250, 15), "AUROC by week: fixed (grey) vs adaptive (blue)", fill="black")
    d.text((330, 400), "week (1-12)", fill="black")
    d.text((5, 200), "AUROC", fill="black")
    img.save(in_dir / "fig1.png")

    doc = fitz.open()
    p1 = doc.new_page(width=612, height=792)
    p1.insert_textbox(fitz.Rect(50, 50, 562, 320),
                      "Adaptive Sampling for Low-Cost Water Quality Monitoring\n"
                      "A. Rivera, B. Chen, C. Okafor\n\n"
                      "Abstract\nFixed monitoring schedules visit each site twice per "
                      "season, so short contamination peaks are missed. We evaluate a "
                      "two-stage adaptive sampler on 240 sites over 12 weeks. Adaptive "
                      "sampling improved AUROC from 0.71 to 0.82 (p = 0.003) and "
                      "detected 14 of 18 contamination events, versus 9 under a fixed "
                      "schedule.\n\n1 Introduction\nSurface-water monitoring budgets "
                      "cap the number of site visits. Operators need a sampling policy "
                      "that reallocates a fixed assay budget toward the sites most "
                      "likely to be contaminated now.\n\n2 Methods\nWe monitored 240 "
                      "river sites for 12 weeks. Each week a turbidity proxy is "
                      "measured at every site. Stage 2 sends full laboratory assays to "
                      "the 25% highest-risk sites; the total assay budget is 60 "
                      "samples per week.", fontsize=10)
    p2 = doc.new_page(width=612, height=792)
    p2.insert_textbox(fitz.Rect(50, 40, 562, 120),
                      "3 Results\nAcross 12 weeks the adaptive policy raised AUROC "
                      "from 0.71 (95% CI 0.66-0.76) to 0.82 (0.78-0.86); p = 0.003. "
                      "Detected contamination events rose from 9 to 14 of 18.",
                      fontsize=10)
    p2.insert_image(fitz.Rect(80, 150, 540, 390), filename=str(in_dir / "fig1.png"))
    p2.insert_textbox(fitz.Rect(80, 400, 540, 470),
                      "Figure 1. AUROC by sampling strategy across 12 weeks. The "
                      "adaptive policy stays above the fixed schedule in 10 of 12 "
                      "weeks.", fontsize=9)
    p2.insert_textbox(fitz.Rect(80, 500, 540, 610),
                      "Table 1. Detection events by policy.\n"
                      "Policy | Events detected | Samples/week\n"
                      "Fixed | 9 of 18 | 60\nAdaptive | 14 of 18 | 60", fontsize=9)
    p3 = doc.new_page(width=612, height=792)
    p3.insert_textbox(fitz.Rect(50, 50, 562, 220),
                      "4 Discussion\nGains are concentrated in wet weeks (+0.14 "
                      "AUROC); dry-week gains are negligible (+0.01, 95% CI crosses "
                      "zero). The benefit depends on forecast quality.\n\n5 Conclusion\n"
                      "A cheap weekly risk score can reallocate a fixed assay budget "
                      "and detect more contamination events without new laboratory "
                      "capacity.", fontsize=10)
    doc.save(in_dir / "paper.pdf")
    doc.close()
    return True


def make_fixtures(root: Path):
    in_dir = root / "in"
    in_dir.mkdir(parents=True)
    made_pdf = _make_pdf_with_figure(in_dir)
    if not made_pdf:
        (in_dir / "paper.md").write_text(PAPER, encoding="utf-8")
    (in_dir / "case.json").write_text(json.dumps({
        "case_id": "selftest-synthetic",
        "title": "Adaptive Sampling for Low-Cost Water Quality Monitoring",
        "audience": "interdisciplinary seminar",
        "duration_min": 8,
        "slide_count": 8,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    from pptx import Presentation
    prs = Presentation()
    prs.save(in_dir / "template.pptx")
    return in_dir


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--static", action="store_true",
                    help="package checks only (no pptx/renderer needed)")
    args = ap.parse_args()
    skill = Path(args.skill).resolve()
    root = Path(tempfile.mkdtemp(prefix="academic-deck-selftest-"))
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "status": "pass" if ok else "fail",
                       "detail": detail})
        return ok

    # 1. package contract
    files = [p for p in skill.rglob("*") if p.is_file()
             and "__pycache__" not in p.parts and ".git" not in p.parts]
    text_ext = {".py", ".md", ".json", ".txt", ".yaml", ".yml", ".svg", ".csv", ".tex"}
    bad = [str(p.relative_to(skill)) for p in files
           if p.suffix.lower() not in text_ext or b"\x00" in p.read_bytes()[:4096]]
    check("text_only", not bad, bad[:5])
    check("file_count<=50", len(files) <= 50, len(files))
    check("total<=2MB", sum(p.stat().st_size for p in files) <= 2 * 1024 * 1024,
          sum(p.stat().st_size for p in files))
    head = (skill / "SKILL.md").read_text(encoding="utf-8")[:2000]
    check("frontmatter", head.startswith("---") and "name:" in head
          and "description:" in head)
    compile_errors = []
    for p in files:
        if p.suffix == ".py":
            try:
                compile(p.read_text(encoding="utf-8"), str(p), "exec")
            except SyntaxError as e:
                compile_errors.append(f"{p}: {e}")
    check("python_compile", not compile_errors, compile_errors[:3])

    if args.static:
        summary = {"skill": str(skill), "fixture": "synthetic", "static": True,
                   "checks": checks,
                   "passed": sum(c["status"] == "pass" for c in checks),
                   "total": len(checks)}
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        if not args.keep:
            import shutil
            shutil.rmtree(root, ignore_errors=True)
        return 0 if all(c["status"] == "pass" for c in checks) else 1

    # 2. synthetic end-to-end
    in_dir = make_fixtures(root)
    out_dir, work = root / "out", root / "work"
    cmd = [sys.executable, str(skill / "scripts" / "run_all.py"),
           "--input", str(in_dir), "--output", str(out_dir),
           "--work", str(work), "--case-id", "selftest-synthetic"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    check("pipeline_exit0", r.returncode == 0,
          (r.stdout[-600:] + r.stderr[-600:]).strip())
    result = {}
    if (out_dir / "result.json").exists():
        result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    check("result_json", bool(result.get("case_id") == "selftest-synthetic"),
          result.get("status"))
    check("deck_pptx", (out_dir / "deck.pptx").exists(),
          (out_dir / "deck.pptx").stat().st_size if (out_dir / "deck.pptx").exists() else 0)
    deck = result.get("deck") or {}
    check("slides>=5", int(deck.get("slide_count") or 0) >= 5, deck.get("slide_count"))
    gates = (result.get("checks") or {}).get("gates") or {}
    def gate_status(v):
        return v.get("status") if isinstance(v, dict) else str(v)
    fails = {k: gate_status(v) for k, v in gates.items()
             if str(gate_status(v)).lower() == "fail"}
    check("no_failing_gate", not fails, fails)
    check("readability_gate", "readability" in gates, list(gates))
    check("evidence_map", (out_dir / "evidence_map.md").exists())
    check("notes_md", (out_dir / "notes.md").exists())
    check("export_attempted", (out_dir / "render_report.json").exists(),
          (result.get("checks") or {}).get("render_status"))
    for gate in ("claim_per_slide", "notes_distinct", "figure_conclusion",
                 "text_fit", "readability", "slide_budget"):
        check(f"gate:{gate}", gate in gates, gate_status(gates.get(gate)))
    per = (result.get("checks") or {}).get("per_slide") or []
    check("per_slide_table", len(per) == int(deck.get("slide_count") or 0),
          len(per))
    for gate in ("master_layout_chain", "font_substitution", "overflow_render",
                 "batch_consistency", "figure_integrity", "layout_inheritance"):
        check(f"gate:{gate}", gate in gates, gate_status(gates.get(gate)))
    inh_path = out_dir / "inheritance.json"
    inh = json.loads(inh_path.read_text(encoding="utf-8")) if inh_path.exists() else {}
    check("inheritance_json",
          bool(inh.get("slides")) and all(s.get("status") == "pass"
                                          for s in inh.get("slides") or []),
          {"slides": len(inh.get("slides") or []),
           "problems": inh.get("problems")})
    check("inheritance_parts_identical",
          all(s.get("layout_xml_identical") and s.get("master_xml_identical")
              and s.get("theme_xml_identical") for s in inh.get("slides") or []),
          inh.get("extra_layout_parts"))
    frep_path = out_dir / "font_report.json"
    frep = json.loads(frep_path.read_text(encoding="utf-8")) if frep_path.exists() else {}
    check("font_report",
          bool(frep.get("pptx_font_inventory")) and "substitutions" in frep,
          {"fonts": len(frep.get("pptx_font_inventory") or []),
           "substitutions": len(frep.get("substitutions") or [])})
    ovp_path = out_dir / "overflow_report.json"
    ovp = json.loads(ovp_path.read_text(encoding="utf-8")) if ovp_path.exists() else {}
    checked = sum(int((r or {}).get("shape_boxes_checked") or 0)
                  for r in ovp.get("per_slide") or [])
    check("overflow_report", checked > 0, {"shape_boxes_checked": checked})
    fig_slides = [s for s in per if s.get("figure_link")]
    check("figure_conclusion_slide", len(fig_slides) >= 1,
          [s.get("slide") for s in fig_slides])
    snaps = sorted((out_dir / "versions").glob("v*")) if (out_dir / "versions").exists() else []
    check("version_snapshot", bool(snaps), [p.name for p in snaps])

    # 3. local edit -> v002 diff -> rollback (proves the iteration contract)
    if r.returncode == 0 and (out_dir / "plan.json").exists() and snaps:
        edit = subprocess.run(
            [sys.executable, str(skill / "scripts" / "edit_plan.py"),
             "--plan", str(out_dir / "plan.json"), "--out", str(out_dir / "plan.json"),
             "--slide", "2", "--set",
             "notes=Explain the fixed-schedule baseline first, then the adaptive "
             "result; name the wet-week caveat before advancing.",
             "--reason", "selftest edit"],
            capture_output=True, text=True, timeout=120)
        check("edit_plan", edit.returncode == 0, edit.stderr[-400:])
        r2 = subprocess.run(
            [sys.executable, str(skill / "scripts" / "run_all.py"),
             "--input", str(in_dir), "--output", str(out_dir), "--work", str(work),
             "--plan", str(out_dir / "plan.json"), "--case-id",
             "selftest-synthetic", "--version-note", "selftest edit"],
            capture_output=True, text=True, timeout=900)
        check("rebuild_after_edit", r2.returncode == 0,
              (r2.stdout[-400:] + r2.stderr[-400:]).strip())
        diff_path = out_dir / "versions" / "v002" / "diff_from_prev.json"
        diff = json.loads(diff_path.read_text(encoding="utf-8")) if diff_path.exists() else {}
        check("v002_diff", diff.get("changed_count", 0) >= 1,
              {"changed": diff.get("changed_count")})
        rb = subprocess.run(
            [sys.executable, str(skill / "scripts" / "version_deck.py"),
             "rollback", "--out", str(out_dir), "--version", "v001"],
            capture_output=True, text=True, timeout=120)
        check("rollback", rb.returncode == 0 and
              (out_dir / "rollback.json").exists(), rb.stderr[-300:])

    summary = {"skill": str(skill), "fixture": "synthetic", "temp": str(root),
               "checks": checks,
               "passed": sum(c["status"] == "pass" for c in checks),
               "total": len(checks),
               "result_status": result.get("status"),
               "gates": gates}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    ok = all(c["status"] == "pass" for c in checks)
    if not args.keep:
        import shutil
        shutil.rmtree(root, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
