#!/usr/bin/env python3
"""Self-test for the skill package (plumbing test, not an official score).

Checks: PDF extraction/reading order/table detection; schematic rendering;
chart rendering; source-value traceability (errors, n, cell_sources, SVG
data-* attributes, 1e-6 value match); result assembly; source-preserving SVG
edit.

Usage: run_selftest.py [WORKDIR]
"""
import json
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
SCRIPTS = SKILL / "scripts"
PY = sys.executable


def run(cmd):
    r = subprocess.run([PY] + [str(c) for c in cmd], capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def main():
    work = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="skill-selftest-"))
    work.mkdir(parents=True, exist_ok=True)
    results = []

    def check(name, cond, detail=""):
        results.append((name, bool(cond), detail))

    # 1. synthetic PDF + extraction ---------------------------------------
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

    # 2. schematic render + validate --------------------------------------
    sources_md = work / "schematic_sources.md"
    sources_md.write_text(
        "Receptor tyrosine kinase (RTK) activates RAS at the plasma membrane.\n"
        "RAS activates MAPK through a kinase cascade.\n", encoding="utf-8")
    ex_sources = work / "schematic_sources.json"
    run([SCRIPTS / "extract_sources.py", "--input", sources_md, "--out", ex_sources])
    schematic = {
        "schema_version": "1.0", "figure_id": "selftest-schematic", "kind": "schematic",
        "title": "Self-test schematic", "canvas": {"width": 1000, "height": 600},
        "style": {"base_font_size": 20},
        "layers": [{"id": "layer-main"}, {"id": "layer-legend"}],
        "nodes": [
            {"id": "n-rtk", "label": "RTK", "source": {"doc": "schematic_sources.md", "page": 1,
                                                        "block": "p1-b1",
                                                        "quote": "Receptor tyrosine kinase (RTK) activates RAS at the plasma membrane."}},
            {"id": "n-ras", "label": "RAS", "source": {"doc": "schematic_sources.md", "page": 1,
                                                        "block": "p1-b2",
                                                        "quote": "RAS activates MAPK through a kinase cascade."}},
            {"id": "n-mapk", "label": "MAPK", "source": {"doc": "schematic_sources.md", "page": 1,
                                                          "block": "p1-b2",
                                                          "quote": "RAS activates MAPK through a kinase cascade."}}],
        "edges": [
            {"id": "e1", "from": "n-rtk", "to": "n-ras", "kind": "activation",
             "source": {"doc": "schematic_sources.md", "page": 1, "block": "p1-b1",
                        "quote": "Receptor tyrosine kinase (RTK) activates RAS at the plasma membrane."}},
            {"id": "e2", "from": "n-ras", "to": "n-mapk", "kind": "activation",
             "source": {"doc": "schematic_sources.md", "page": 1, "block": "p1-b2",
                        "quote": "RAS activates MAPK through a kinase cascade."}}],
        "legend": [{"key": "activation", "label": "activation", "color": "#2E7D32",
                    "shape": "arrow"}],
        "exports": {"formats": ["svg", "png", "pdf"], "png_dpi": 300},
    }
    spec_path = work / "schematic_spec.json"
    spec_path.write_text(json.dumps(schematic), encoding="utf-8")
    ex_out = work / "schematic"
    rc, so, se = run([SCRIPTS / "build_figure.py", "--spec", spec_path, "--out", ex_out,
                      "--formats", "svg,png,pdf"])
    check("render_schematic", rc == 0 and (ex_out / "figure.svg").is_file(), se[-300:])
    rc, so, se = run([SCRIPTS / "validate_figure.py", "--spec", spec_path,
                      "--sources", ex_sources, "--out", ex_out])
    checks = json.load(open(ex_out / "checks.json"))
    check("validate_schematic", checks["overall"] in ("pass", "warn"),
          json.dumps(checks["counts"]))

    # 3. chart pipeline with errors, n and cell-level provenance ---------
    csv = work / "selftest_data.csv"
    csv.write_text("Time,Control,HFD,Control SD,HFD SD,n\n"
                   "Week 0,0,0,0.1,0.1,6\nWeek 1,2.0,4.1,0.3,0.5,6\n"
                   "Week 2,3.9,8.8,0.4,0.8,6\nWeek 3,5.1,13.2,0.6,1.1,6\n",
                   encoding="utf-8")
    case = {"case_id": "SELFTEST-NOT-A-CASE", "title": "Self-test chart",
            "task": "Bar chart with SD error bars and n.",
            "chart": {"type": "bar_grouped", "error_bar_kind": "sd", "show_n": True,
                      "x_label": "Time (weeks)", "y_label": "Body weight change (g)"},
            "output_contract": {"editable_source": "figure.svg"}}
    case_path = work / "case.json"
    case_path.write_text(json.dumps(case), encoding="utf-8")
    out = work / "chart_out"
    rc, so, se = run([SCRIPTS / "quickstart.py", "--case", case_path,
                      "--out", out, "--work", work / "chart_work"])
    check("chart_quickstart", rc == 0 and (out / "result.json").is_file(), se[-400:])
    checks = json.load(open(out / "checks.json"))
    ids = {c["id"]: c["status"] for c in checks["checks"]}
    check("chart_validate_no_fail", checks["counts"].get("fail", 1) == 0,
          json.dumps(checks["counts"]))
    check("chart_value_source_cells", ids.get("values:source_cells") == "pass",
          ids.get("values:source_cells", "missing"))
    check("chart_error_kind", ids.get("chart:error_kind") == "pass",
          ids.get("chart:error_kind", "missing"))
    check("chart_sample_size", ids.get("chart:sample_size") == "pass",
          ids.get("chart:sample_size", "missing"))
    svg = (out / "figure.svg").read_text(encoding="utf-8")
    n_attrs = svg.count("data-value=")
    check("chart_svg_traceable", n_attrs >= 6, f"data-value attrs={n_attrs}")
    fmap = json.load(open(out / "figure_map.json"))
    check("chart_figure_map", fmap["counts"]["with_source_cell"] == fmap["counts"]["values"],
          json.dumps(fmap["counts"]))
    dm = (out / "data_map.csv").read_text(encoding="utf-8")
    check("chart_data_map", "raw_cell" in dm and "Week 1" in dm, dm.splitlines()[0])
    spec = json.load(open(work / "chart_work" / "figure_spec.json"))
    check("chart_errors_parsed",
          all(s.get("errors") for s in spec["data"]["series"]),
          str([s.get("errors") for s in spec["data"]["series"]]))
    check("chart_n_parsed", bool(spec["chart"].get("sample_sizes")),
          str(spec["chart"].get("sample_sizes")))

    # 4. source-preserving edit ------------------------------------------
    svg_in = ex_out / "figure.svg"
    patch = work / "patch.json"
    patch.write_text(json.dumps({"set_text": {"layer-main__n-ras-label": "RAS (edited)"}}),
                     encoding="utf-8")
    svg_out = work / "edited.svg"
    rc, so, se = run([SCRIPTS / "edit_svg.py", "--svg", svg_in, "--patch", patch,
                      "--out", svg_out])
    edited = svg_out.read_text(encoding="utf-8") if svg_out.is_file() else ""
    a = {e.get("id") for e in ET.parse(svg_in).getroot().iter() if e.get("id")}
    b = ({e.get("id") for e in ET.parse(svg_out).getroot().iter() if e.get("id")}
         if svg_out.is_file() else set())
    check("edit_preserves_ids", rc == 0 and a == b and "RAS (edited)" in edited,
          f"missing={sorted(a - b)[:3]}")

    ok = all(r[1] for r in results)
    for name, passed, detail in results:
        print(("PASS" if passed else "FAIL"), name,
              ("- " + detail) if detail and not passed else "")
    print(json.dumps({"ok": ok, "passed": sum(1 for r in results if r[1]),
                      "failed": sum(1 for r in results if not r[1]), "work": str(work)}))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
