#!/usr/bin/env python3
"""Adversarial regression tests for source-bound graphical abstracts.

The fixtures are synthetic and created at run time.  They exercise local quote
locators, displayed-number provenance, chart cells/categories, output-contract
materialisation and the edit/re-export path without using official cases.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
DEFAULT_ROOT = HERE.parent
PY = sys.executable


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run(cmd, timeout=180):
    return subprocess.run([str(x) for x in cmd], capture_output=True, text=True, timeout=timeout)


def sources_fixture():
    def block(doc, bid, page, text):
        return {"id": bid, "doc": doc, "page": page, "text": text,
                "bbox": [0, 0, 100, 20], "type": "body"}
    paper_blocks = [
        block("paper.md", "d1-p1-b1", 1, "The system was studied with a validated assay."),
        block("paper.md", "d1-p1-b2", 1, "Treatment reduced response by 80% in cells."),
        block("paper.md", "d1-p2-b1", 2, "An unrelated control reported 5000% in another experiment."),
    ]
    other_blocks = [block("other.md", "d2-p1-b1", 1, "A separate document describes other cells.")]
    table = {"id": "d3-p1-t1", "doc": "data.csv", "page": 1,
             "rows": [["condition", "value"], ["A", "1"], ["B", "2"]],
             "n_rows": 3, "n_cols": 2}
    docs = []
    for name, blocks in (("paper.md", paper_blocks), ("other.md", other_blocks)):
        pages = sorted({b["page"] for b in blocks})
        docs.append({"name": name, "kind": "text", "blocks": blocks, "captions": [], "tables": [],
                     "pages": [{"page": p, "doc": name} for p in pages], "warnings": []})
    docs.append({"name": "data.csv", "kind": "csv", "blocks": [], "captions": [], "tables": [table],
                 "pages": [{"page": 1, "doc": "data.csv"}], "warnings": []})
    return {"documents": docs, "materials": ["paper.md", "other.md", "data.csv"], "warnings": []}


def spec_fixture():
    q_problem = "The system was studied with a validated assay."
    q_result = "Treatment reduced response by 80% in cells."

    def src(quote=q_problem):
        return {"doc": "paper.md", "page": 1,
                "block": "d1-p1-b1" if quote == q_problem else "d1-p1-b2", "quote": quote}

    def note(eid, label, source=None):
        return {"id": eid, "label": label, "shape": "note", "color_key": "entity",
                "source": source or src()}

    per_cells = [
        {"doc": "data.csv", "table": "d3-p1-t1", "page": 1, "row": 2, "column": "value"},
        {"doc": "data.csv", "table": "d3-p1-t1", "page": 1, "row": 3, "column": "value"},
    ]
    series_source = {"doc": "data.csv", "table": "d3-p1-t1", "page": 1,
                     "rows": "2-3", "column": "value"}
    return {
        "schema_version": "1.1", "figure_id": "adversarial-figure", "kind": "graphical_abstract",
        "title": "Synthetic source binding test", "headline": "Treatment reduced response by 80%.",
        "canvas": {"width": 1200, "height": 900, "background": "#FFFFFF", "dpi": 300},
        "style": {"body_px": 30, "small_px": 22, "min_px": 18},
        "layout": {"template": "grid4", "margin_px": 35, "gutter_px": 20},
        "panels": [
            {"id": "p1", "role": "problem", "entities": [note("problem", q_problem)], "relations": []},
            {"id": "p2", "role": "method", "entities": [note("method", q_problem)], "relations": []},
            {"id": "p3", "role": "result", "entities": [], "relations": [],
             "chart": {"id": "chart-main", "type": "bar", "title": "Response",
                       "data": {"categories": ["A", "B"], "x_column": "condition",
                                "x_label": "Condition", "y_label": "Value", "unit": "au",
                                "series": [{"name": "Value", "values": [1.0, 2.0],
                                            "source": series_source, "sources": per_cells}]},
                       "source": {"doc": "data.csv", "table": "d3-p1-t1", "page": 1,
                                  "column": "condition"}}},
            {"id": "p4", "role": "conclusion", "relations": [],
             "entities": [{"id": "main-stat", "label": "80%", "sublabel": "reported response",
                           "shape": "stat", "color_key": "result", "source": src(q_result)}]},
        ],
        "legend": {"labels": {"entity": "Source statement", "result": "Result"}},
    }


def check_by_id(checks, cid):
    return next((c for c in checks.get("checks") or [] if c.get("id") == cid), None)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="skill package to test")
    ap.add_argument("--work", default=None)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    scripts = root / "scripts"
    temp = Path(args.work).resolve() if args.work else Path(tempfile.mkdtemp(prefix="ga-adversarial-"))
    temp.mkdir(parents=True, exist_ok=True)
    results = []

    def record(name, ok, detail):
        results.append({"test": name, "ok": bool(ok), "detail": detail})

    base = temp / "base"
    work = base / "work"
    out = base / "out"
    work.mkdir(parents=True, exist_ok=True)
    spec = spec_fixture()
    write_json(work / "figure_spec.json", spec)
    write_json(work / "sources.json", sources_fixture())
    case = {"case_id": "adversarial-base", "task_id": "adversarial-task",
            "output_contract": {"editable_source": "figure.svg", "export_artifact": "figure.pdf",
                                "preview_png": "figure.png", "compliance_checks": "checks.json",
                                "content_map": "content_map.json", "result": "result.json"}}
    write_json(work / "case.json", case)
    build = run([PY, scripts / "ga_build.py", "--spec", work / "figure_spec.json",
                 "--out", out, "--dpi", "300"], timeout=300)
    record("fixture_build", build.returncode == 0 and (out / "figure.svg").is_file(),
           {"rc": build.returncode, "tail": (build.stdout + build.stderr)[-500:]})
    if build.returncode != 0:
        print(json.dumps({"ok": False, "tests": results}, indent=2))
        return 1

    def exercise(name, mutate, expected_fail=(), contract=None):
        case_dir = temp / name
        w = case_dir / "work"
        o = case_dir / "out"
        shutil.copytree(work, w)
        shutil.copytree(out, o)
        mutated = copy.deepcopy(spec)
        if mutate:
            mutate(mutated)
        write_json(w / "figure_spec.json", mutated)
        case_obj = copy.deepcopy(case)
        case_obj["case_id"] = "adversarial-" + name
        if contract is not None:
            case_obj["output_contract"] = contract
        write_json(w / "case.json", case_obj)
        write_json(w / "inventory.json", {"case_id": case_obj["case_id"],
                                          "task_id": "adversarial-task",
                                          "figure_id": "adversarial-figure"})
        val = run([PY, scripts / "ga_validate.py", "--spec", w / "figure_spec.json",
                   "--sources", w / "sources.json", "--out", o, "--case", w / "case.json",
                   "--no-determinism"], timeout=300)
        checks = read_json(o / "checks.json")
        statuses = {cid: (check_by_id(checks, cid) or {}).get("status") for cid in expected_fail}
        fin = run([PY, scripts / "ga_finalize.py", "--case", w / "case.json", "--work", w,
                   "--out", o, "--status", "auto"], timeout=180)
        result = read_json(o / "result.json") if (o / "result.json").is_file() else {}
        ok = all(status == "fail" for status in statuses.values())
        if expected_fail:
            ok = ok and result.get("status") == "partial"
        else:
            ok = ok and val.returncode == 0 and result.get("status") == "success"
        record(name, ok, {"validator_rc": val.returncode, "expected_fail": statuses,
                          "status": result.get("status"), "fin_rc": fin.returncode,
                          "fails": [c["id"] for c in checks.get("checks") or [] if c.get("status") == "fail"]})
        return w, o, result, checks

    exercise("valid", None)
    exercise("bad_number", lambda s: s["panels"][3]["entities"][0].update({"label": "5000%"}),
             ("evidence:numbers",))
    exercise("bad_chart", lambda s: s["panels"][2]["chart"]["data"]["series"][0].update({"values": [999, 999]}),
             ("data:chart_values",))
    exercise("bad_category", lambda s: s["panels"][2]["chart"]["data"].update({"categories": ["A", "WRONG"]}),
             ("data:chart_categories",))

    def wrong_page(s):
        s["panels"][3]["entities"][0]["source"]["page"] = 2
    exercise("wrong_page", wrong_page, ("evidence:quotes", "evidence:locators"))

    def wrong_block(s):
        s["panels"][3]["entities"][0]["source"].update({"page": 2, "block": "d1-p1-b2"})
    exercise("wrong_block", wrong_block, ("evidence:quotes", "evidence:locators"))

    custom_map = {
        "editable_source": "Odd Source.svg", "preview_png": "Odd Preview.png",
        "vector_export": "Odd Print.pdf", "compliance_checks": "Odd Checks.json",
        "content_map": "Odd Map.json", "result": "Odd Result.json",
        "task_id": "", "figure_id": "", "chart_evidence": "",
    }
    w, o, result, checks = exercise("custom_map", None, contract=custom_map)
    expected_files = [v for v in custom_map.values() if isinstance(v, str) and "." in v]
    files_ok = all((o / name).is_file() for name in expected_files)
    identifiers_ok = (result.get("task_id") == "adversarial-task"
                      and result.get("figure_id") == "adversarial-figure"
                      and bool(result.get("chart_evidence")))
    custom_checks = read_json(o / "Odd Checks.json") if (o / "Odd Checks.json").is_file() else {}
    checks_current = custom_checks.get("counts") == read_json(o / "checks.json").get("counts")
    record("custom_map_materialisation", files_ok and identifiers_ok and not result.get("contract_unresolved")
           and checks_current,
           {"files": {name: (o / name).is_file() for name in expected_files},
            "task_id": result.get("task_id"), "figure_id": result.get("figure_id"),
            "chart_evidence_count": len(result.get("chart_evidence") or []),
            "unresolved": result.get("contract_unresolved"), "custom_checks_current": checks_current})

    custom_list = [
        "task_id", "figure_id", "evidence", "data_mapping",
        {"name": "editable", "path": "List Source.svg"},
        {"field": "raster", "file": "List Preview.png"},
        {"id": "vector", "path": "List Print.pdf"},
        {"name": "checks", "path": "List Checks.json"},
        {"name": "content_map", "path": "List Map.json"},
        {"name": "result", "path": "List Result.json"},
    ]
    w, o, result, checks = exercise("custom_list", None, contract=custom_list)
    list_files = ["List Source.svg", "List Preview.png", "List Print.pdf", "List Checks.json",
                  "List Map.json", "List Result.json"]
    list_ok = (all((o / name).is_file() for name in list_files)
               and result.get("task_id") == "adversarial-task"
               and result.get("figure_id") == "adversarial-figure"
               and bool(result.get("evidence")) and bool(result.get("data_mapping"))
               and not result.get("contract_unresolved"))
    record("custom_list_materialisation", list_ok,
           {"files": {name: (o / name).is_file() for name in list_files},
            "unresolved": result.get("contract_unresolved")})
    sys.path.insert(0, str(scripts))
    import ga_finalize as finalize_module
    import ga_run as run_module
    enriched, _ = run_module.enrich_case({"case_id": "contract-list", "output_contract": custom_list}, [], {})
    enriched_contract = finalize_module.contract_of(enriched)
    expected_contract = finalize_module.contract_of({"output_contract": custom_list})
    record("runner_list_contract_preservation", enriched_contract == expected_contract,
           {"expected_fields": sorted(expected_contract), "actual_fields": sorted(enriched_contract)})

    # Caption-bound text-strategy fallback recovers a borderless PDF table and
    # keeps its caption/block provenance namespaced in the evidence index.
    border_dir = temp / "borderless"
    border_dir.mkdir(parents=True, exist_ok=True)
    border_pdf = border_dir / "borderless.pdf"
    try:
        import pymupdf as fitz
        pdf = fitz.open()
        page = pdf.new_page(width=612, height=792)
        page.insert_text((50, 50), "Table 1. Borderless response data", fontsize=11)
        for y, text in zip((90, 120, 150, 180), ("Group Value", "A 1", "B 2", "C 3")):
            left, right = text.split()
            page.insert_text((50, y), left, fontsize=10)
            page.insert_text((150, y), right, fontsize=10)
        pdf.save(border_pdf)
        pdf.close()
        extracted = run([PY, scripts / "extract_sources.py", "--input", border_pdf,
                         "--out", border_dir / "sources.json"], timeout=180)
        border_sources = read_json(border_dir / "sources.json")
        tables = border_sources["documents"][0].get("tables") or []
        fallback = next((t for t in tables if t.get("detection") == "text_caption_fallback"), {})
        refs = [fallback.get("caption_id")] + list(fallback.get("source_blocks") or [])
        border_ok = (extracted.returncode == 0
                     and fallback.get("rows") == [["Group", "Value"], ["A", "1"], ["B", "2"], ["C", "3"]]
                     and all(str(r).startswith("d1-") for r in refs if r)
                     and all(r in (border_sources.get("evidence_index") or {}) for r in refs if r))
        record("borderless_table", border_ok, {"rc": extracted.returncode,
                                               "rows": fallback.get("rows"), "refs": refs})
    except Exception as exc:
        record("borderless_table", False, {"error": f"{type(exc).__name__}: {exc}"})

    # Existing edit path: one id target, all ids retained, real PNG/PDF re-export.
    edit_dir = temp / "edit"
    edit_in = edit_dir / "input"
    edit_work = edit_dir / "work"
    edit_out = edit_dir / "out"
    edit_in.mkdir(parents=True, exist_ok=True)
    (edit_in / "source.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 400">'
        '<g id="layer-main"><text id="title" x="20" y="50" font-size="24">Old label</text>'
        '<rect id="box" x="20" y="80" width="200" height="80" fill="#ffffff" stroke="#000000"/>'
        '</g></svg>', encoding="utf-8")
    write_json(edit_in / "case.json", {"case_id": "edit-test", "mode": "edit",
               "materials": ["source.svg"],
               "edits": [{"op": "set_text", "id": "title", "value": "New label"}],
               "output_contract": {"editable_source": "Edited.svg", "preview_png": "Edited.png",
                                   "export_artifact": "Edited.pdf", "result": "Edited.json"}})
    (edit_in / "task.md").write_text("Edit the supplied SVG and preserve ids.", encoding="utf-8")
    edited = run([PY, scripts / "ga_run.py", "--input", edit_in, "--work", edit_work,
                  "--out", edit_out, "--stage", "all"], timeout=300)
    edit_result = read_json(edit_out / "result.json") if (edit_out / "result.json").is_file() else {}
    edit_svg = (edit_out / "figure.svg").read_text(encoding="utf-8") if (edit_out / "figure.svg").is_file() else ""
    edit_ok = (edited.returncode == 0 and "New label" in edit_svg and 'id="box"' in edit_svg
               and (edit_out / "figure.png").is_file() and (edit_out / "figure.pdf").is_file()
               and (edit_out / "Edited.svg").is_file() and (edit_out / "Edited.json").is_file()
               and edit_result.get("status") in ("success", "partial"))
    record("edit_reexport", edit_ok, {"rc": edited.returncode, "status": edit_result.get("status"),
                                      "tail": (edited.stdout + edited.stderr)[-500:]})

    ok = all(r["ok"] for r in results)
    print(json.dumps({"ok": ok, "root": str(root), "work": str(temp), "tests": results},
                     ensure_ascii=False, indent=2))
    if not args.keep and ok:
        shutil.rmtree(temp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
