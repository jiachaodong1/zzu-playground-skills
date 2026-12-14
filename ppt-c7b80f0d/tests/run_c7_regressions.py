#!/usr/bin/env python3
"""Adversarial regression tests for the scoped c7 evidence/export fixes."""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
from common import contains_quote, norm_text  # noqa: E402
import build_deck  # noqa: E402
import extract_figures  # noqa: E402

PY = sys.executable
TMP_ROOT = Path(__file__).resolve().parents[3] / "evaluation" / "tmp" / "impl-c7"
TMP_ROOT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="regression-", dir=str(TMP_ROOT)))
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
RESULTS = []


def record(name, condition, detail=""):
    RESULTS.append((name, bool(condition), detail))


def run(script, *args):
    return subprocess.run([PY, str(SCRIPTS / script)] + [str(a) for a in args],
                          capture_output=True, text=True, env=ENV)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def check_by_id(report, cid):
    return next(c for c in report["checks"] if c["id"] == cid)


def main():
    # Complete normalized quotes match; real prefixes/fragments plus invented
    # suffixes do not.  This directly exercises the former permissive fallback.
    source = "The intervention reduced response by 80 percent in mice."
    record("normalized_complete_quote", contains_quote(norm_text("  THE intervention\nreduced response by 80 percent in mice. "), source))
    record("fabricated_sentence_suffix", not contains_quote(norm_text(source), source + " Survival doubled in every animal."))
    long_source = "A carefully measured treatment response was observed across the complete cohort."
    record("fabricated_40char_suffix", not contains_quote(norm_text(long_source), long_source[:45] + " and this fabricated suffix must fail"))

    # A provided image must be indexed under the actual copied filename.
    case_dir = WORK / "direct"
    case_dir.mkdir()
    png_data = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    (case_dir / "provided.png").write_bytes(png_data)
    case_path = case_dir / "case.json"
    case_path.write_text(json.dumps({"case_id": "direct", "materials": ["provided.png"]}), encoding="utf-8")
    fig_out = case_dir / "figures"
    proc = run("extract_figures.py", "--case", case_path, "--out", fig_out)
    index = read(fig_out / "figures_index.json") if (fig_out / "figures_index.json").is_file() else {}
    direct = (index.get("figures") or [{}])[0]
    direct_ok = (proc.returncode == 0 and direct.get("path") == "direct-1-provided.png"
                 and (fig_out / direct.get("path", "missing")).is_file())
    record("direct_image_recorded_path", direct_ok, proc.stderr[-300:])

    # Table crops include the detected body and caption, never caption alone.
    cap = {"bbox": [50, 100, 200, 20]}
    clip, detected = extract_figures.table_clip(
        cap, [{"bbox": [50, 130, 250, 250]}], 600, 800)
    table_ok = detected and clip[0] <= 50 and clip[1] <= 100 and clip[2] >= 250 and clip[3] >= 250
    fallback_clip, fallback_detected = extract_figures.table_clip(cap, [], 600, 800)
    record("table_crop_contains_body", table_ok and not fallback_detected
           and fallback_clip[3] - fallback_clip[1] > 60)

    # The last-resort Pillow renderer contains and centres a wide image in a
    # square box instead of stretching it to the box dimensions.
    from PIL import Image
    wide = case_dir / "wide.png"
    Image.new("RGB", (200, 100), (255, 0, 0)).save(wide)
    aspect_out = WORK / "aspect"
    model = [{"background": "#FFFFFF", "shapes": [
        {"kind": "image", "path": str(wide), "x": 1, "y": 1, "w": 2, "h": 2}]}]
    build_deck.render_previews_pil(model, aspect_out, 4, 4, dpi=20, write_pdf=False)
    preview = Image.open(aspect_out / "previews" / "slide-01.png").convert("RGB")
    record("pillow_aspect_ratio", preview.getpixel((40, 25)) == (255, 255, 255)
           and preview.getpixel((40, 40)) == (255, 0, 0)
           and preview.getpixel((40, 55)) == (255, 255, 255))

    # Build one real deck, then verify figure evidence and page-scoped numbers.
    deck_dir = WORK / "deck"
    deck_dir.mkdir()
    spec = {
        "schema_version": "1.0", "deck_id": "c7-regression", "title": "Regression",
        "duration_min": 2, "target_slides": 1,
        "slides": [{
            "id": "s1", "layout": "bullets_figure", "title": "Result",
            "claim": "Treatment association", "bullets": ["The reported value was 99 units."],
            "notes": "Discuss only the cited result and its limitations.", "timing_s": 120,
            "source": {"doc": "paper.pdf", "page": 1,
                       "quote": "The control value was 10 units."},
            "figures": [{"path": str(wide), "caption": "Figure 1. Experimental setup.",
                         "label": "Figure 1",
                         "source": {"doc": "paper.pdf", "page": 1,
                                    "caption": "Figure 1. Experimental setup."}}],
        }],
    }
    spec_path = deck_dir / "deck_spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    sources = {"documents": [{
        "name": "paper.pdf",
        "blocks": [{"page": 1, "text": "The control value was 10 units."},
                   {"page": 2, "text": "The treated value was 99 units."}],
        "tables": [],
        "captions": [{"page": 1, "text": "Figure 1. Experimental setup."}],
    }]}
    sources_path = deck_dir / "sources.json"
    sources_path.write_text(json.dumps(sources), encoding="utf-8")
    out = deck_dir / "out"
    proc = run("build_deck.py", "--spec", spec_path, "--out", out, "--no-libreoffice")
    evidence = read(out / "evidence_map.json").get("evidence", []) if (out / "evidence_map.json").is_file() else []
    figure_evidence = [e for e in evidence if e.get("kind") == "figure"]
    record("figure_evidence_in_build_map", proc.returncode == 0 and len(figure_evidence) == 1
           and figure_evidence[0].get("doc") == "paper.pdf"
           and figure_evidence[0].get("page") == 1
           and figure_evidence[0].get("path") == str(wide), proc.stderr[-300:])

    proc = run("validate_deck.py", "--spec", spec_path, "--out", out, "--sources", sources_path)
    report = read(out / "checks.json")
    number_check = check_by_id(report, "numbers:source")
    record("wrong_page_number_rejected", number_check["status"] == "warn"
           and "s1:99" in number_check["detail"] and "paper.pdf p1" in number_check["detail"],
           json.dumps(number_check))

    # A suffix that is absent from the cited page must fail the validator too.
    bad_spec = dict(spec)
    bad_spec["slides"] = [dict(spec["slides"][0])]
    bad_spec["slides"][0]["source"] = dict(spec["slides"][0]["source"])
    bad_spec["slides"][0]["source"]["quote"] += " Fabricated survival benefit."
    bad_path = deck_dir / "bad_quote.json"
    bad_path.write_text(json.dumps(bad_spec), encoding="utf-8")
    proc = run("validate_deck.py", "--spec", bad_path, "--out", out, "--sources", sources_path)
    bad_report = read(out / "checks.json")
    record("validator_fabricated_suffix", proc.returncode == 1
           and check_by_id(bad_report, "evidence:quote")["status"] == "fail")

    # A prose claim without a source pointer remains an evidence warning.
    no_source = dict(spec)
    no_source["slides"] = [dict(spec["slides"][0])]
    no_source["slides"][0].pop("source")
    no_source_path = deck_dir / "no_source.json"
    no_source_path.write_text(json.dumps(no_source), encoding="utf-8")
    run("validate_deck.py", "--spec", no_source_path, "--out", out, "--sources", sources_path)
    no_source_report = read(out / "checks.json")
    record("claim_is_not_source", check_by_id(no_source_report, "evidence:source")["status"] == "warn")

    # Auto and explicitly requested success both downgrade on major warnings.
    final_work = WORK / "final"
    final_out = final_work / "out"
    final_out.mkdir(parents=True)
    (final_work / "deck_spec.json").write_text(json.dumps(spec), encoding="utf-8")
    (final_out / "deck.pptx").write_bytes(b"test artifact")
    final_case = final_work / "case.json"
    final_case.write_text(json.dumps({"case_id": "c7-final"}), encoding="utf-8")
    warning_report = {"overall": "warn", "counts": {"pass": 0, "warn": 1, "fail": 0},
                      "checks": [{"id": "numbers:source", "status": "warn",
                                  "detail": "wrong-page numeric token"}]}
    (final_out / "checks.json").write_text(json.dumps(warning_report), encoding="utf-8")
    proc = run("finalize_deck.py", "--case", final_case, "--work", final_work, "--out", final_out)
    result = read(final_out / "result.json")
    auto_ok = proc.returncode == 0 and result["status"] == "partial" and "numbers:source" in (result.get("reason") or "")
    warning_report["checks"] = [{"id": "pdf:exists", "status": "warn", "detail": "missing export"}]
    (final_out / "checks.json").write_text(json.dumps(warning_report), encoding="utf-8")
    proc = run("finalize_deck.py", "--case", final_case, "--work", final_work, "--out", final_out,
               "--status", "success")
    result = read(final_out / "result.json")
    record("warning_aware_finalization", auto_ok and proc.returncode == 0
           and result["status"] == "partial" and "pdf:exists" in (result.get("reason") or ""))

    ok = all(passed for _, passed, _ in RESULTS)
    for name, passed, detail in RESULTS:
        print(("PASS" if passed else "FAIL"), name, "" if passed else detail)
    print(json.dumps({"ok": ok, "tests": len(RESULTS), "work": str(WORK)}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
