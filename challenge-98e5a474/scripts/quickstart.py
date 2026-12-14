#!/usr/bin/env python3
"""One-command pipeline: inventory -> extract -> data/relations -> seed spec
-> render -> validate -> result.json.

Designed for the case budget (900 s / 64 model requests): the agent runs this
once to get a valid, honest first deliverable, then edits the figure spec to
fix the science and re-runs build/validate/finalize.

Usage:
  quickstart.py --case /input/case.json --out /app/output --work /app/work
                [--task /input/task.md] [--spec PATH] [--formats svg,png,pdf]
                [--dpi 300] [--reuse] [--force-seed]

Exit codes: 0 = rendered + result written; 2 = no usable spec (partial result
still written with the reason); 1 = hard failure.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import ensure_dir, now_utc_iso, read_json, sha256_file, write_json


def find_contract(case):
    if not isinstance(case, dict):
        return None
    for key in ("output_contract", "outputContract", "required_outputs", "expected_outputs"):
        v = case.get(key)
        if isinstance(v, (dict, list)):
            return v
    return None

MATERIAL_EXTS = {".pdf", ".txt", ".md", ".json", ".csv", ".tsv", ".xml", ".svg",
                 ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".docx",
                 ".pptx", ".xlsx", ".tex"}


def run(cmd, timeout=300):
    try:
        r = subprocess.run([sys.executable] + [str(c) for c in cmd],
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s: {' '.join(map(str, cmd))}"


EDIT_OPS = ("set_text", "set_node_label", "set_attr", "set_style", "replace_text",
            "move", "remove", "add", "edits", "operations", "changes")


def edit_mode_of(case, task_text, materials):
    mode = str(case.get("mode") or case.get("operation") or case.get("task_type") or "").lower()
    if any(w in mode for w in ("edit", "revise", "modify", "patch")):
        return True
    has_svg = any(str(m).lower().endswith((".svg", ".pptx")) for m in materials)
    if has_svg and re.search(r"\bedit|revise|modify|preserv|patch", task_text or "", re.I):
        return True
    return False


def find_edit_patch(case, case_path):
    for key in ("edit_patch", "patch", "edits", "changes", "operations"):
        v = case.get(key) if isinstance(case, dict) else None
        if isinstance(v, dict) and any(k in v for k in EDIT_OPS):
            return v
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return {"edits": v}
    for cand in ("patch.json", "edit_patch.json", "edits.json"):
        p = Path(case_path).parent / cand
        if p.is_file():
            try:
                return read_json(p)
            except Exception:
                continue
    return None


def bind_edit_contract(result, case, out):
    """Populate the public list/map contract on the source-preserving edit path."""
    from finalize_result import (build_content_map, contract_fields, find_contract,
                                 materialize_contract_artifacts)
    result["editable_source"] = next(
        (a["path"] for a in result.get("artifacts", [])
         if a.get("role") in ("edited_source", "original_source", "editable_source")), None)
    result["export_artifact"] = next(
        (a["path"] for a in result.get("artifacts", []) if a.get("role") == "render_pdf"), None) or next(
        (a["path"] for a in result.get("artifacts", []) if a.get("role") == "render_png"), None)
    result["content_map"] = build_content_map({})
    report = result.get("checks") or {}
    result["compliance_checks"] = report.get("checks", []) if isinstance(report, dict) else []
    result["exceptions"] = [{"code": "EDIT-WARNING", "severity": "warn",
                             "message": u.get("reason") or str(u)}
                            for u in result.get("uncertainty", [])]
    if result.get("status") != "success":
        result["exceptions"].append({"code": "EDIT-PARTIAL", "severity": "warn",
                                     "message": result.get("reason") or "edit is incomplete"})
    resolved, unresolved = materialize_contract_artifacts(case, Path(out), result["artifacts"])
    result["contract_resolved"] = resolved
    result["editable_source"] = resolved.get("editable_source") or result["editable_source"]
    result["export_artifact"] = resolved.get("export_artifact") or result["export_artifact"]
    missing = [k for k in contract_fields(case)
               if k in ("case_id", "status", "editable_source", "export_artifact",
                        "content_map", "compliance_checks", "exceptions")
               and (result.get(k) is None or result.get(k) == "")]
    result["contract_unresolved"] = list(dict.fromkeys(unresolved + missing))
    if result["contract_unresolved"] and result.get("status") == "success":
        result["status"] = "partial"
        result["reason"] = "required output contract fields remain unresolved"
    result["output_contract"] = find_contract(case)
    return result


def edit_flow(case, case_path, out, work, materials, task_text):
    """Source-preserving edit: patch the original SVG, keep ids, export previews."""
    svgs = [m for m in materials if str(m).lower().endswith(".svg")]
    if not svgs:
        return False, 1, {"error": "edit mode requested but no .svg source was found"}
    base = Path(svgs[0])
    ensure_dir(out)
    ensure_dir(work)
    source_copy = out / "original_source.svg"
    source_copy.write_bytes(base.read_bytes())
    patch = find_edit_patch(case, case_path)
    info = {"base_svg": str(base), "source_copy": source_copy.name, "patch_found": bool(patch)}
    if patch is None:
        result = {
            "case_id": case.get("case_id") if isinstance(case, dict) else None,
            "task_id": case.get("task_id") if isinstance(case, dict) else None,
            "status": "partial",
            "reason": "source-preserving edit requested, but no edit patch was supplied; "
                      "the original source is preserved unchanged",
            "summary": "Original SVG preserved; no patch to apply.",
            "artifacts": [{"role": "original_source", "path": source_copy.name,
                           "sha256": sha256_file(source_copy)}],
            "evidence": [], "uncertainty": [],
            "changes": [{"action": "preserved", "detail": "copied original SVG unchanged"}],
            "output_contract": (find_contract(case) if isinstance(case, dict) else None),
        }
        result = bind_edit_contract(result, case, out)
        write_json(out / "result.json", result)
        return True, 2, info

    write_json(work / "edit_patch.json", patch)
    rc, so, se = run([HERE / "edit_svg.py", "--svg", base,
                      "--patch", work / "edit_patch.json",
                      "--out", out / "figure_edited.svg",
                      "--report", out / "edit_report.json"])
    info.update({"edit_rc": rc, "edit_stdout": so[-800:], "edit_stderr": se[-800:]})
    if rc != 0 and rc != 3:
        return True, 1, {**info, "error": "edit_svg failed"}
    rc2, so2, se2 = run([HERE / "export_svg.py", "--svg", out / "figure_edited.svg",
                         "--out", out, "--formats", "png,pdf", "--dpi", "300",
                         "--name", "figure_edited"])
    info.update({"export_rc": rc2, "export_stdout": so2[-500:], "export_stderr": se2[-500:]})

    edit_report = read_json(out / "edit_report.json") if (out / "edit_report.json").is_file() else {}
    export_report = read_json(out / "export_report.json") if (out / "export_report.json").is_file() else {}
    checks = {
        "created_at": now_utc_iso(), "overall": None,
        "checks": [
            {"id": "edit:applied", "status": "pass" if edit_report.get("applied") else "fail",
             "detail": f"{len(edit_report.get('applied') or [])} operations applied"},
            {"id": "edit:ids_preserved",
             "status": "pass" if edit_report.get("preserved_ids") else "fail",
             "detail": f"ids {edit_report.get('ids_before')} -> {edit_report.get('ids_after')}; "
                       f"removed={edit_report.get('ids_removed')}"},
            {"id": "export:png", "status": "pass" if "png" in (export_report.get("files") or {}) else "warn",
             "detail": f"dpi={export_report.get('dpi')}"},
            {"id": "export:pdf", "status": "pass" if "pdf" in (export_report.get("files") or {}) else "warn",
             "detail": "vector export"},
        ],
    }
    statuses = [c["status"] for c in checks["checks"]]
    checks["overall"] = "fail" if "fail" in statuses else ("warn" if "warn" in statuses else "pass")
    checks["counts"] = {s: statuses.count(s) for s in ("pass", "warn", "fail")}
    write_json(out / "checks.json", checks)

    artifacts = []
    for p, role in ((out / "figure_edited.svg", "edited_source"),
                    (out / "original_source.svg", "original_source"),
                    (out / "figure_edited.png", "render_png"),
                    (out / "figure_edited.pdf", "render_pdf"),
                    (out / "edit_report.json", "edit_report"),
                    (out / "export_report.json", "export_report"),
                    (out / "checks.json", "checks")):
        if p.is_file():
            art = {"role": role, "path": p.name, "bytes": p.stat().st_size,
                   "sha256": sha256_file(p)}
            if role == "render_png":
                art["dpi"] = 300
            if role == "edited_source":
                art["editable"] = True
            artifacts.append(art)
    uncertainty = []
    if edit_report.get("skipped"):
        uncertainty.append({"element_id": None, "status": "warning",
                            "reason": f"patch operations skipped: {edit_report['skipped'][:5]}"})
    for w in (export_report.get("warnings") or []):
        uncertainty.append({"element_id": None, "status": "warning", "reason": w})
    result = {
        "case_id": case.get("case_id") if isinstance(case, dict) else None,
        "task_id": case.get("task_id") if isinstance(case, dict) else None,
        "status": "success" if checks["overall"] == "pass" else "partial",
        "summary": "Source-preserving edit applied by element id; original ids retained and "
                   "PNG/PDF exports produced from the edited SVG.",
        "reason": None if checks["overall"] == "pass" else "edit validation reported warnings",
        "artifacts": artifacts,
        "evidence": [],
        "uncertainty": uncertainty,
        "changes": [{"action": "edited",
                     "detail": f"patched {base.name} -> figure_edited.svg; "
                               f"{len(edit_report.get('applied') or [])} operations applied; "
                               f"ids preserved={edit_report.get('preserved_ids')}"}],
        "checks": {"overall": checks["overall"], "counts": checks["counts"]},
        "output_contract": (find_contract(case) if isinstance(case, dict) else None),
    }
    result = bind_edit_contract(result, case, out)
    write_json(out / "result.json", result)
    info.update({"status": result["status"], "checks": checks["counts"]})
    return True, 0 if result["status"] == "success" else 2, info


def scan_case_dir(case_path, known):
    """Include every plausible material next to case.json (case key names vary)."""
    base = Path(case_path).resolve().parent
    out = list(known)
    known_resolved = {str(Path(p).resolve()) for p in known}
    for p in sorted(base.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in MATERIAL_EXTS:
            continue
        sp = str(p.resolve())
        if sp in known_resolved:
            continue
        if p.name in ("case.json", "config.json", "challenge.json", "task.md"):
            continue
        out.append(sp)
        known_resolved.add(sp)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--task", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", default=None)
    ap.add_argument("--spec", default=None)
    ap.add_argument("--formats", default="svg,png,pdf")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--reuse", action="store_true",
                    help="skip inventory/extraction when work files already exist")
    ap.add_argument("--force-seed", action="store_true",
                    help="overwrite an existing work/figure_spec.json with a fresh seed")
    args = ap.parse_args()

    case_path = Path(args.case)
    if not case_path.is_file():
        print(json.dumps({"ok": False, "stage": "input",
                          "error": f"case.json not found: {case_path}"}, indent=2))
        return 1
    work = Path(args.work or "/app/work")
    out = ensure_dir(args.out)
    ensure_dir(work)
    log = {"stages": [], "case": str(case_path), "out": str(out), "work": str(work)}

    def stage(name, rc, stdout="", stderr=""):
        log["stages"].append({"stage": name, "rc": rc,
                              "stdout": stdout[-2500:], "stderr": stderr[-2500:]})
        return rc

    case = read_json(case_path)
    inv_path = work / "inventory.json"
    if not (args.reuse and inv_path.is_file()):
        rc, so, se = run([HERE / "inventory_case.py", "--case", case_path,
                          "--out", inv_path] + (["--task", args.task] if args.task else []))
        stage("inventory", rc, so, se)
    inv = read_json(inv_path) if inv_path.is_file() else {}
    # Case schemas vary: also take every readable material next to case.json.
    materials = scan_case_dir(case_path, inv.get("materials") or [])
    for tp in ([args.task] if args.task else []) + [str(case_path.parent / "task.md")]:
        if tp and os.path.isfile(tp) and str(Path(tp).resolve()) not in materials:
            materials.insert(0, str(Path(tp).resolve()))
    inv["materials"] = materials
    write_json(inv_path, inv)

    src_path = work / "sources.json"
    if not (args.reuse and src_path.is_file()):
        if materials:
            cmd = [HERE / "extract_sources.py", "--case", case_path, "--out", src_path,
                   "--crop-figures", "--figure-dir", work / "figures",
                   "--input", *materials]
            rc, so, se = run(cmd)
            stage("extract_sources", rc, so, se)
        else:
            write_json(src_path, {"created_at": now_utc_iso(), "documents": [],
                                  "evidence_index": {}, "normalized_text_by_page": {},
                                  "materials": [],
                                  "warnings": ["no material files found next to case.json"]})
            stage("extract_sources", 0, "no materials; wrote empty sources.json", "")
    sources = read_json(src_path) if src_path.is_file() else {"documents": [], "materials": []}

    # ---- source-preserving edit branch -----------------------------------
    materials = list(sources.get("materials") or inv.get("materials") or [])
    task_text = ""
    for tp in ([args.task] if args.task else []) + [str(case_path.parent / "task.md")]:
        if tp and os.path.isfile(tp):
            try:
                task_text += Path(tp).read_text(encoding="utf-8", errors="replace") + "\n"
            except Exception:
                pass
    if edit_mode_of(case, task_text, materials):
        handled, rc, info = edit_flow(case, case_path, out, work, materials, task_text)
        if handled:
            stage("edit_flow", rc, json.dumps(info, ensure_ascii=False), "")
            log.update({"ok": rc == 0, "edit": info, "status": info.get("status"),
                        "next": ("Review edit_report.json; adjust the patch or the target ids "
                                 "if any operation was skipped, then re-run.")})
            write_json(work / "quickstart_report.json", log)
            print(json.dumps(log, ensure_ascii=False, indent=2))
            return rc

    rel_path = work / "relations.json"
    if not (args.reuse and rel_path.is_file()):
        task_for_rel = args.task if args.task and os.path.isfile(args.task) else \
            (case_path.parent / "task.md" if (case_path.parent / "task.md").is_file() else None)
        rcmd = [HERE / "extract_relations.py", "--sources", src_path,
                "--case", case_path, "--out", rel_path]
        if task_for_rel:
            rcmd += ["--task", task_for_rel]
        rc, so, se = run(rcmd)
        stage("extract_relations", rc, so, se)
    data_path = work / "data_model.json"
    if not (args.reuse and data_path.is_file()):
        rc, so, se = run([HERE / "ingest_data.py", "--sources", src_path,
                          "--case", case_path, "--out", data_path])
        stage("ingest_data", rc, so, se)

    spec_path = Path(args.spec) if args.spec else work / "figure_spec.json"
    if args.spec:
        if not Path(args.spec).is_file():
            print(json.dumps({"ok": False, "stage": "spec",
                              "error": f"spec not found: {args.spec}"}, indent=2))
            return 1
    elif not spec_path.is_file() or args.force_seed:
        rc, so, se = run([HERE / "seed_spec.py", "--case", case_path,
                          "--relations", rel_path, "--data", data_path,
                          "--out", spec_path])
        stage("seed_spec", rc, so, se)
        if rc != 0:
            # still try to finalize a partial result that explains the problem
            run([HERE / "finalize_result.py", "--case", case_path, "--work", work,
                 "--out", out, "--status", "unable",
                 "--reason", f"seed_spec failed: {se[:300]}"])
            print(json.dumps({"ok": False, "stage": "seed_spec", "log": log,
                              "error": so[-1200:] or se[-1200:]},
                             ensure_ascii=False, indent=2))
            return 2
    spec = read_json(spec_path)

    rc, so, se = run([HERE / "build_figure.py", "--spec", spec_path, "--out", out,
                      "--formats", args.formats, "--dpi", str(args.dpi)])
    stage("build_figure", rc, so, se)
    build_ok = rc == 0 and (out / "figure.svg").is_file()

    vcmd = [HERE / "validate_figure.py", "--spec", spec_path,
            "--sources", src_path, "--out", out, "--dpi", str(args.dpi),
            "--case", case_path]
    rc, so, se = run(vcmd)
    stage("validate_1", rc, so, se)
    rc, so, se = run([HERE / "finalize_result.py", "--case", case_path,
                      "--work", work, "--out", out])
    stage("finalize_1", rc, so, se)
    rc, so, se = run(vcmd)
    stage("validate_2", rc, so, se)
    rc, so, se = run([HERE / "finalize_result.py", "--case", case_path,
                      "--work", work, "--out", out])
    stage("finalize_2", rc, so, se)

    seed_report = read_json(work / "seed_report.json") if (work / "seed_report.json").is_file() else {}
    checks = read_json(out / "checks.json") if (out / "checks.json").is_file() else {}
    result = read_json(out / "result.json") if (out / "result.json").is_file() else {}
    log.update({
        "ok": build_ok and result.get("status") == "success" and rc4 == 0,
        "spec": str(spec_path),
        "seed_mode": seed_report.get("mode"),
        "needs_review": seed_report.get("needs_review", []),
        "checks": {"overall": checks.get("overall"), "counts": checks.get("counts")},
        "status": result.get("status"),
        "next": ("Review work/seed_report.json and work/relations.json; edit "
                 "work/figure_spec.json (entity names, edge kind/direction, quotes, "
                 "layout); then run build_figure.py, validate_figure.py and "
                 "finalize_result.py again."),
    })
    write_json(work / "quickstart_report.json", log)
    print(json.dumps(log, ensure_ascii=False, indent=2))
    return 0 if log["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
