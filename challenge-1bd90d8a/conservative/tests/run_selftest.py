#!/usr/bin/env python3
"""Self-test for the skill (not part of the submitted package).

Generates a synthetic two-column PDF and checks extraction order, header/footer
separation, table detection, schematic rendering, chart rendering, validation,
final result assembly and source-preserving SVG edits.

Usage: run_selftest.py [WORKDIR]
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
SCRIPTS = SKILL / "scripts"
PY = sys.executable


def run(cmd, expect=0):
    r = subprocess.run([PY] + [str(c) for c in cmd], capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def main():
    work = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="skill-selftest-"))
    work.mkdir(parents=True, exist_ok=True)
    results = []

    def check(name, cond, detail=""):
        results.append((name, bool(cond), detail))

    # 1. synthetic PDF + extraction
    pdf = work / "test.pdf"
    rc, so, se = run([HERE / "make_test_pdf.py", pdf])
    check("make_test_pdf", rc == 0, se[-300:])
    sources_path = work / "sources.json"
    rc, so, se = run([SCRIPTS / "extract_sources.py", "--input", pdf, "--out", sources_path])
    check("extract_sources", rc == 0, se[-300:])
    src = json.load(open(sources_path))
    doc = src["documents"][0]
    body_texts = [b["text"] for b in doc["blocks"]]
    furn = [b["text"] for b in doc["furniture"]]
    joined = " || ".join(body_texts)
    check("furniture_header_separated",
          any("Synthetic Preprint" in f for f in furn) and "Synthetic Preprint" not in joined,
          f"furniture={furn[:2]}")
    check("furniture_page_number", any("Page 1" in f for f in furn), f"furniture={furn[:4]}")
    check("table_detected", len(doc["tables"]) >= 1, f"tables={len(doc['tables'])}")

    def idx(needle):
        for i, t in enumerate(body_texts):
            if needle in t:
                return i
        return -1

    i_title, i_auth, i_abs = idx("Synthetic Two-Column Paper"), idx("A. Author"), idx("Abstract")
    i_intro, i_meas, i_methods = idx("Introduction"), idx("We measured the response"), idx("Methods")
    i_results = idx("Results")
    check("order_title_first", 0 <= i_title < i_auth < i_abs,
          f"title={i_title} author={i_auth} abstract={i_abs}")
    check("order_left_column", 0 <= i_intro < i_meas < i_methods,
          f"intro={i_intro} measured={i_meas} methods={i_methods}")
    check("order_columns_left_before_right", i_methods < i_results,
          f"methods={i_methods} results={i_results}")

    # 2. schematic render + validate + result
    spec = SKILL / "examples" / "example_spec.json"
    ex_out = work / "schematic"
    rc, so, se = run([SCRIPTS / "build_figure.py", "--spec", spec, "--out", ex_out,
                      "--formats", "svg,png,pdf"])
    check("render_schematic", rc == 0 and (ex_out / "figure.svg").is_file(), se[-300:])
    # the example quotes come from the example document, not the generated PDF
    ex_sources = work / "example_sources.json"
    run([SCRIPTS / "extract_sources.py", "--input", SKILL / "examples" / "example_sources.md",
         "--out", ex_sources])
    rc, so, se = run([SCRIPTS / "validate_figure.py", "--spec", spec,
                      "--sources", ex_sources, "--out", ex_out])
    checks = json.load(open(ex_out / "checks.json"))
    check("validate_schematic", checks["overall"] in ("pass", "warn"),
          json.dumps(checks["counts"]))
    rc, so, se = run([SCRIPTS / "finalize_result.py", "--case",
                      SKILL / "examples" / "example_case.json", "--work", ex_out,
                      "--out", ex_out])
    result = json.load(open(ex_out / "result.json"))
    check("finalize_result", result["status"] in ("success", "partial") and result["case_id"],
          result["status"])

    # 3. chart render + validate
    chart_spec = work / "chart_spec.json"
    chart_spec.write_text(json.dumps({
        "schema_version": "1.0", "figure_id": "selftest-chart", "kind": "chart",
        "title": "Self-test chart", "canvas": {"width": 900, "height": 600},
        "layers": [{"id": "layer-main"}, {"id": "layer-legend"}],
        "nodes": [], "edges": [],
        "legend": [{"key": "A", "label": "A", "color": "#1f77b4", "shape": "box"},
                   {"key": "B", "label": "B", "color": "#d62728", "shape": "box"}],
        "data": {"categories": ["x", "y"], "x_unit": "uM", "y_unit": "a.u.",
                 "series": [{"name": "A", "values": [1, 2], "color": "#1f77b4"},
                            {"name": "B", "values": [2, 3], "color": "#d62728"}]},
        "chart": {"type": "bar", "x_label": "x (uM)", "y_label": "y (a.u.)"},
        "exports": {"formats": ["svg", "png", "pdf"], "png_dpi": 300}
    }, ensure_ascii=False), encoding="utf-8")
    ch_out = work / "chart"
    rc, so, se = run([SCRIPTS / "build_figure.py", "--spec", chart_spec,
                      "--out", ch_out, "--formats", "svg,png,pdf"])
    check("render_chart", rc == 0 and (ch_out / "figure.png").is_file(), se[-300:])
    rc, so, se = run([SCRIPTS / "validate_figure.py", "--spec", chart_spec, "--out", ch_out])
    checks = json.load(open(ch_out / "checks.json"))
    check("validate_chart", checks["overall"] in ("pass", "warn"),
          json.dumps(checks["counts"]))

    # 4. source-preserving edit
    svg_in = ex_out / "figure.svg"
    patch = work / "patch.json"
    patch.write_text(json.dumps({"set_text": {"layer-title__title": "Edited dose response"}}),
                     encoding="utf-8")
    svg_out = work / "edited.svg"
    rc, so, se = run([SCRIPTS / "edit_svg.py", "--svg", svg_in, "--patch", patch,
                      "--out", svg_out])
    edited = svg_out.read_text(encoding="utf-8") if svg_out.is_file() else ""
    import xml.etree.ElementTree as ET
    a = {e.get("id") for e in ET.parse(svg_in).getroot().iter() if e.get("id")}
    b = {e.get("id") for e in ET.parse(svg_out).getroot().iter() if e.get("id")} if svg_out.is_file() else set()
    check("edit_preserves_ids", rc == 0 and a == b and "Edited dose response" in edited,
          f"missing={sorted(a - b)[:3]}")

    ok = all(r[1] for r in results)
    for name, passed, detail in results:
        print(("PASS" if passed else "FAIL"), name, ("— " + detail) if detail and not passed else "")
    print(json.dumps({"ok": ok, "passed": sum(1 for r in results if r[1]),
                      "failed": sum(1 for r in results if not r[1]), "work": str(work)}))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
