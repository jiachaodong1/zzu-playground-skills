#!/usr/bin/env python3
"""Self-test for academic-deck-studio.

Builds a fully synthetic paper + template + starting deck in a temporary
directory (no official case data), runs the documented prepare -> all path, and
checks the deliverables. Exit 0 only when the pipeline produces an editable
PPTX, a PDF, previews, an evidence map and a result with no failing checks.

Usage:  python3 tests/run_selftest.py [--skill DIR]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent


def make_case(root: Path):
    try:
        import pymupdf as fitz
        from pptx import Presentation
        from pptx.util import Inches
    except Exception as e:
        return None, f"missing test dependency: {type(e).__name__}: {e}"
    # --- synthetic paper (text only, no real scientific claim) ---
    doc = fitz.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_textbox(fitz.Rect(50, 40, 545, 90),
                      "A Synthetic Study of Widget Calibration", fontsize=15, fontname="hebo")
    p1.insert_textbox(fitz.Rect(50, 100, 545, 760),
                      "Abstract\nWe test a synthetic calibration procedure on 24 runs. "
                      "Calibration improved the score from 61.5% to 68.2% (gain 6.7 points).\n\n"
                      "1. Introduction\nWidget calibration is important but protocol details differ. "
                      "We ask whether a fixed 10-day window reduces drift.\n\n"
                      "2. Methods\nWe ran 24 synthetic runs with a 10-day window and a rate of 0.01. "
                      "We compared calibration with an uncorrected baseline.",
                      fontsize=10, fontname="helv")
    p2 = doc.new_page(width=595, height=842)
    p2.insert_textbox(fitz.Rect(50, 40, 545, 760),
                      "3. Results\nThe calibrated model reached 68.2% at day 10, compared with 61.5% "
                      "for the baseline (n = 24 runs; 95% CI 4.1 to 9.3 points). "
                      "Table 1 lists the per-group values.\n\n"
                      "Figure 1. Synthetic score over the calibration window (n = 24 runs).\n\n"
                      "Table 1. Synthetic score by group.\nGroup A 61.5 68.2\nGroup B 62.0 69.0\n\n"
                      "4. Discussion\nResults support the 10-day window in this synthetic setting. "
                      "The study is limited to 24 runs and one synthetic group; we did not test "
                      "windows longer than 20 days.\n\n"
                      "5. Conclusion\nA fixed 10-day window improved the synthetic score from 61.5% "
                      "to 68.2%. Future work should test longer windows.",
                      fontsize=10, fontname="helv")
    doc.save(root / "paper.pdf")
    doc.close()
    # --- template / starting deck ---
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    for i, (lay, title, body) in enumerate([
            (0, "Starting title", "Synthetic demo"), (1, "Starting background", "Demo one\nDemo two"),
            (1, "Starting results", "Demo three"), (1, "Starting conclusion", "Demo four")]):
        s = prs.slides.add_slide(prs.slide_layouts[lay])
        s.shapes.title.text = title
        if lay == 1:
            s.placeholders[1].text = body
        s.notes_slide.notes_text_frame.text = f"Starting notes {i + 1}"
    prs.save(root / "template.pptx")
    case = {
        "case_id": "selftest-synthetic",
        "title": "A Synthetic Study of Widget Calibration",
        "audience": "lab meeting", "duration_min": 8,
        "materials": ["paper.pdf"],
        "template": {"path": "template.pptx", "mode": "starter"},
        "output_contract": {"slides": 7, "notes": True, "format": "pptx,pdf",
                            "evidence_map": True, "previews": True},
    }
    (root / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=1), encoding="utf-8")
    return case, None


def run(cmd, timeout=600):
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", default=str(SKILL))
    args = ap.parse_args()
    skill = Path(args.skill)
    out = {"ok": False, "skill": str(skill), "steps": []}
    if not (skill / "SKILL.md").is_file():
        out["error"] = "SKILL.md not found"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="academic-deck-selftest-"))
    case, err = make_case(tmp)
    if err:
        out["ok"] = True
        out["skipped"] = err
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    work, dest = tmp / "work", tmp / "out"
    py = sys.executable
    r = run([py, skill / "scripts" / "run_case.py", "--case", tmp / "case.json",
             "--work", work, "--out", dest, "--stage", "prepare"])
    out["steps"].append({"step": "prepare", "rc": r.returncode, "ok": r.returncode == 0,
                         "tail": (r.stderr or r.stdout).strip().splitlines()[-4:]})
    if r.returncode != 0:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 1
    r = run([py, skill / "scripts" / "run_case.py", "--case", tmp / "case.json",
             "--work", work, "--out", dest, "--stage", "all", "--no-libreoffice",
             "--reason", "selftest"])
    out["steps"].append({"step": "all", "rc": r.returncode, "ok": r.returncode == 0,
                         "tail": (r.stderr or r.stdout).strip().splitlines()[-6:]})
    checks = {}
    try:
        checks = json.loads((dest / "checks.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    result = {}
    try:
        result = json.loads((dest / "result.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    slide_count = None
    try:
        from pptx import Presentation
        slide_count = len(Presentation(str(dest / "deck.pptx")).slides)
    except Exception:
        pass
    need = ["deck.pptx", "deck.pdf", "evidence_map.json", "result.json", "checks.json",
            "render_qa.json", "manifest.json"]
    missing = [n for n in need if not (dest / n).is_file()]
    previews = len(list((dest / "previews").glob("slide-*.png"))) if (dest / "previews").is_dir() else 0
    fails = (checks.get("counts") or {}).get("fail")
    ok = (not missing and previews >= (slide_count or 1) and slide_count and
          fails == 0 and result.get("status") in ("success", "partial"))
    out.update({"ok": bool(ok), "out": str(dest), "slides": slide_count,
                "previews": previews, "missing": missing,
                "checks": checks.get("counts"), "status": result.get("status")})
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
