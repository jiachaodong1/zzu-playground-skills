#!/usr/bin/env python3
"""One-command orchestration for the editable graphical-abstract skill.

Stages:
  prepare   inventory -> discover /input/artifacts -> extract sources
            -> plan.json (+ auto spec if absent); edit cases are detected here
  build     render spec -> editable SVG + PNG/PDF (or export an edited SVG)
  validate  provenance/data/legend/layout/export checks (edit checks in edit mode)
  finalize  merge output_contract fields into result.json
  all       prepare -> build -> validate -> finalize (default)

Usage:
  ga_run.py --input /input --work /app/work --out /app/output [--stage all]
  ga_run.py --doctor

An existing work/figure_spec.json is never overwritten; delete it or pass
--replan to regenerate the automatic draft. The runner is idempotent.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import ensure_dir, now_utc_iso, read_json, write_json

PY = sys.executable
SVG_NS = "http://www.w3.org/2000/svg"

MATERIAL_EXTS = {".pdf", ".txt", ".md", ".tex", ".csv", ".tsv", ".json", ".xml",
                 ".svg", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp",
                 ".docx", ".pptx", ".xlsx", ".xls"}
WORKORDER_HINTS = ("workorder", "figure", "diagram", "spec", "artifact", "chart", "edit")
DEFAULT_CONTRACT = {"editable_source": "figure.svg", "export_artifact": "figure.pdf",
                    "content_map": "content_map.json", "compliance_checks": "checks.json",
                    "result": "result.json"}


def run(args, cwd=None, timeout=600):
    try:
        p = subprocess.run([PY] + [str(a) for a in args], capture_output=True, text=True,
                           timeout=timeout, cwd=cwd)
        return {"rc": p.returncode, "stdout": p.stdout[-8000:], "stderr": p.stderr[-4000:]}
    except Exception as e:
        return {"rc": 127, "stdout": "", "stderr": f"{type(e).__name__}: {e}"}


def tail(text, n=600):
    text = (text or "").strip()
    return text[-n:]


def doctor():
    import importlib
    report = {"python": sys.version.split()[0], "packages": {}, "binaries": {},
              "fonts": {}, "writable": {}, "ok": True}
    for mod in ("cairosvg", "PIL", "fitz", "pymupdf", "numpy", "matplotlib",
                "pandas", "openpyxl", "docx", "pytesseract"):
        try:
            importlib.import_module(mod)
            report["packages"][mod] = True
        except Exception:
            report["packages"][mod] = False
    for exe in ("pdftotext", "pdftoppm", "pdffonts", "pdfinfo", "rsvg-convert",
                "inkscape", "soffice", "fc-match", "fc-list", "tesseract"):
        report["binaries"][exe] = shutil.which(exe) or None
    for fam in ("DejaVu Sans", "Noto Sans CJK SC", "Droid Sans Fallback", "WenQuanYi Zen Hei"):
        path = None
        if shutil.which("fc-match"):
            try:
                p = subprocess.run(["fc-match", "-f", "%{file}", fam], capture_output=True,
                                   text=True, timeout=10)
                path = (p.stdout or "").strip() or None
            except Exception:
                path = None
        report["fonts"][fam] = path
    for d in ("/app/work", "/app/output", "."):
        try:
            Path(d).mkdir(parents=True, exist_ok=True)
            probe = Path(d) / ".ga_write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            report["writable"][d] = True
        except Exception:
            report["writable"][d] = False
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


# ----------------------------------------------------------------- input discovery
def _case_contract(case):
    if not isinstance(case, dict):
        return {}
    for key in ("output_contract", "outputContract", "expected_outputs",
                "required_outputs", "contract", "outputs"):
        v = case.get(key)
        if isinstance(v, dict):
            return dict(v)
        if isinstance(v, list):
            return {str(x): "" for x in v if isinstance(x, (str, int))}
    return {}


def discover_inputs(input_dir, case_path, task_path):
    """Resolve real material files and workorder JSONs from the input tree.

    The evaluator supplies /input/case.json, /input/task.md, material files and
    optionally /input/artifacts/*.json (figure-workorder). Never trust labels:
    every returned material is an existing file on disk.
    """
    root = Path(input_dir)
    case = read_json(case_path) if Path(case_path).is_file() else {}
    materials, workorders = [], []
    skip = {Path(case_path).resolve() if Path(case_path).is_file() else None,
            Path(task_path).resolve() if task_path and Path(task_path).is_file() else None}
    # 1) declared materials first
    try:
        from common import guess_material_paths
        materials = [m for m in guess_material_paths(case, Path(case_path).parent) if Path(m).is_file()]
    except Exception:
        materials = []
    # 2) everything real under /input that is not task/case metadata
    for f in sorted(root.rglob("*")):
        if not f.is_file():
            continue
        try:
            rf = f.resolve()
        except Exception:
            continue
        if rf in skip:
            continue
        low = f.name.lower()
        if f.suffix.lower() == ".json" and any(k in low for k in WORKORDER_HINTS):
            try:
                workorders.append({"path": str(rf), "name": f.name, "content": read_json(rf)})
            except Exception as e:
                workorders.append({"path": str(rf), "name": f.name,
                                   "error": f"{type(e).__name__}: {e}"})
            continue
        if f.suffix.lower() in MATERIAL_EXTS and str(rf) not in materials:
            materials.append(str(rf))
    # 3) task.md is evidence only when no real content material exists
    return materials, workorders


def enrich_case(case, workorders, inventory):
    """Merge workorder declarations into the case object (case wins on conflicts)."""
    enriched = copy.deepcopy(case) if isinstance(case, dict) else {}
    contract = _case_contract(enriched)
    merged_from = []
    for wo in workorders:
        w = wo.get("content")
        if not isinstance(w, dict):
            continue
        merged_from.append(wo.get("name"))
        for k in ("figure_id", "figure_type", "mode", "task", "title"):
            if w.get(k) and not enriched.get(k):
                enriched[k] = w[k]
        for source_key, target_key in (("chart", "chart"), ("chart_spec", "chart"),
                                       ("plot", "chart"), ("figure", "figure")):
            v = w.get(source_key)
            if isinstance(v, dict) and not enriched.get(target_key):
                enriched[target_key] = v
        for k in ("entities", "relations", "panels", "edits", "ops", "operations",
                  "patch", "annotations"):
            if w.get(k) and not enriched.get(k):
                enriched[k] = w[k]
        wc = _case_contract(w)
        for k, v in wc.items():
            if k not in contract or not contract[k]:
                contract[k] = v
    if contract and not _case_contract(enriched):
        enriched["output_contract"] = contract
    elif contract:
        # keep the case contract values, fill missing keys from workorders
        enriched["output_contract"] = contract
    return enriched, merged_from


def case_id_of(case, case_path):
    if isinstance(case, dict):
        for key in ("case_id", "caseId", "id"):
            if case.get(key):
                return case[key]
    return Path(case_path).stem if case_path else "case"


# ----------------------------------------------------------------- edit helpers
def _svg_texts(root):
    """[(element_id, text_element, text)] for every text node, inheriting group ids."""
    parent, texts = {}, []
    for p in root.iter():
        for c in p:
            parent[c] = p
    for el in root.iter():
        if el.tag == f"{{{SVG_NS}}}text":
            txt = "".join(el.itertext()).strip()
            if not txt:
                continue
            eid, cur = el.get("id"), el
            while not eid and cur in parent:
                cur = parent[cur]
                eid = cur.get("id")
            texts.append((eid, el, txt))
    return texts


def ops_to_patch(root, ops):
    """Convert a workorder ops list/dict into edit_svg patch form."""
    patch = {"set_text": {}, "set_attr": {}, "set_style": {}, "move": {},
             "remove": [], "add": []}
    applied = []
    texts = _svg_texts(root)
    if isinstance(ops, dict):
        ops_list = []
        for eid, spec in ops.items():
            if isinstance(spec, dict):
                op = dict(spec)
                op.setdefault("id", eid)
                ops_list.append(op)
            elif isinstance(spec, str):
                ops_list.append({"op": "set_text", "id": eid, "value": spec})
    else:
        ops_list = list(ops or [])
    for op in ops_list:
        if not isinstance(op, dict):
            continue
        kind = str(op.get("op") or op.get("operation") or op.get("type") or "").lower()
        eid = op.get("id") or op.get("element_id") or op.get("target")
        if not eid and op.get("old"):
            old = str(op["old"]).strip()
            for i, _el, t in texts:
                if i and (t == old or old in t):
                    eid = i
                    break
        new = op.get("text", op.get("value", op.get("new")))
        if kind in ("set_text", "text", "rename", "label", "set_label"):
            if eid and new is not None:
                patch["set_text"][eid] = str(new)
                applied.append({"op": "set_text", "id": eid, "value": str(new)})
        elif kind in ("replace_text", "replace", "substitute") or (op.get("old") and new is not None):
            old = str(op.get("old", ""))
            new_s = str(new if new is not None else "")
            hits = 0
            for i, _el, t in texts:
                if i and old and old in t:
                    patch["set_text"][i] = t.replace(old, new_s)
                    applied.append({"op": "replace_text", "id": i, "old": old, "new": new_s})
                    hits += 1
            if not hits and eid:
                patch["set_text"][eid] = new_s
                applied.append({"op": "set_text", "id": eid, "value": new_s})
        elif kind in ("set_attr", "attr", "attribute", "set_style", "style", "color", "colour"):
            if eid:
                attrs = op.get("attrs") or op.get("attributes") or op.get("style") or {}
                if kind in ("set_style", "style", "color", "colour"):
                    vals = op.get("value") if isinstance(op.get("value"), dict) else {}
                    if "color" in op or "colour" in op:
                        vals = {"fill": op.get("color") or op.get("colour")}
                    patch["set_style"].setdefault(eid, {}).update(vals or {})
                else:
                    patch["set_attr"].setdefault(eid, {}).update(attrs or {})
                applied.append({"op": kind or "set_attr", "id": eid})
        elif kind in ("move", "translate"):
            if eid:
                d = op.get("delta") or op.get("dxdy") or op.get("value") or [0, 0]
                if isinstance(d, dict):
                    d = [d.get("dx", 0), d.get("dy", 0)]
                patch["move"][eid] = list(d)
                applied.append({"op": "move", "id": eid, "delta": list(d)})
        elif kind in ("remove", "delete"):
            if eid:
                patch["remove"].append(eid)
                applied.append({"op": "remove", "id": eid})
    return patch, applied


def auto_patch_from_task(root, task_text):
    """Best-effort label/colour edit from an explicit natural-language workorder."""
    patch = {"set_text": {}, "set_attr": {}, "set_style": {}, "move": {},
             "remove": [], "add": []}
    applied = []
    text = re.sub(r"\s+", " ", task_text or "").strip()
    pairs = []
    verb = r"(?:change|rename|replace|set|update|relabel)"
    target = r"(?:the\s+)?(?:axis\s+label|label|text|title|name)?\s*"
    # quoted old -> quoted new
    for m in re.finditer(verb + r"\s+" + target + r"(?P<q1>[\"'“”])(?P<old>.+?)(?P=q1)\s+"
                         r"(?:to|with|into|by)\s*(?P<q2>[\"'“”])(?P<new>.+?)(?P=q2)",
                         text, re.I):
        pairs.append((m.group("old"), m.group("new")))
    # quoted old -> unquoted new (stop at sentence punctuation)
    for m in re.finditer(verb + r"\s+" + target + r"(?P<q1>[\"'“”])(?P<old>.+?)(?P=q1)\s+"
                         r"(?:to|with|into|by)\s*(?P<new>[^,.;]+)",
                         text, re.I):
        pairs.append((m.group("old"), m.group("new").strip()))
    # unquoted old -> unquoted new
    for m in re.finditer(verb + r"\s+" + target + r"(?P<old>[A-Za-z0-9][^,.;]{1,50}?)\s+"
                         r"(?:to|with|into|by)\s*(?P<new>[^,.;]+)", text, re.I):
        pairs.append((m.group("old").strip(), m.group("new").strip()))
    # Chinese
    for m in re.finditer(r"(?:把|将)\s*[\"'“”]?(?P<old>.+?)[\"'“”]?\s*"
                         r"(?:改为|改成|替换为|换成)\s*[\"'“”]?(?P<new>.+?)[\"'“”]?(?=[,。；]|$)",
                         text):
        pairs.append((m.group("old").strip(), m.group("new").strip()))
    seen = set()
    texts = _svg_texts(root)
    for old, new in pairs:
        key = old.lower()
        if key in seen or not old or not new or old.lower() == new.lower():
            continue
        seen.add(key)
        hits = 0
        for i, _el, t in texts:
            if i and old.lower() in t.lower():
                patch["set_text"][i] = re.sub(re.escape(old), new, t, flags=re.I)
                applied.append({"op": "replace_text", "id": i, "old": old, "new": new,
                                "origin": "task_text"})
                hits += 1
        if hits:
            continue
    colour = re.search(r"(?:color|colour|fill)\s+(?:of\s+)?[\"']?(?P<id>[A-Za-z0-9_.:-]+)[\"']?"
                       r"\s+(?:to|as|=)\s*(?P<hex>#[0-9a-fA-F]{3,8})", text)
    if colour:
        patch["set_style"].setdefault(colour.group("id"), {})["fill"] = colour.group("hex")
        applied.append({"op": "set_style", "id": colour.group("id"),
                        "fill": colour.group("hex"), "origin": "task_text"})
    return patch, applied


def find_original_svg(materials, input_dir, case):
    """The supplied source SVG of an edit case (never our own exports)."""
    candidates = []
    for m in materials:
        p = Path(m)
        if p.suffix.lower() == ".svg" and p.is_file():
            candidates.append(p)
    for key in ("original_svg", "source_svg", "svg", "original"):
        v = case.get(key) if isinstance(case, dict) else None
        if isinstance(v, str):
            p = Path(v)
            if not p.is_absolute():
                p = Path(input_dir) / p
            if p.is_file() and p.suffix.lower() == ".svg":
                candidates.append(p)
    for f in sorted(Path(input_dir).rglob("*.svg")):
        if f not in candidates:
            candidates.append(f)
    return candidates[0] if candidates else None


def is_edit_case(case, task_text, materials, workorders):
    mode = str((case or {}).get("mode") or (case or {}).get("figure_type") or "").lower()
    if "edit" in mode or "revise" in mode or "modify" in mode:
        return True
    for wo in workorders:
        w = wo.get("content") or {}
        if isinstance(w, dict):
            if str(w.get("mode") or w.get("figure_type") or "").lower().find("edit") >= 0:
                return True
            if w.get("edits") or w.get("ops") or w.get("operations") or w.get("patch"):
                return True
    if case and (case.get("edits") or case.get("ops") or case.get("operations") or case.get("patch")):
        return True
    return bool(re.search(r"\bedit\b|\brevise\b|\bpreserv|保持原|修改|编辑", task_text or "", re.I)) and \
        any(Path(m).suffix.lower() == ".svg" for m in materials)


def extract_edit_ops(case, workorders):
    ops = None
    if isinstance(case, dict):
        for k in ("edits", "ops", "operations", "patch", "changes", "modifications"):
            if case.get(k):
                ops = case[k]
                break
    if ops is None:
        for wo in workorders:
            w = wo.get("content") or {}
            if isinstance(w, dict):
                for k in ("edits", "ops", "operations", "patch", "changes", "modifications"):
                    if w.get(k):
                        ops = w[k]
                        break
            if ops is not None:
                break
    return ops


def find_patch_file(input_dir):
    root = Path(input_dir)
    for cand in ("patch.json", "edit.json", "changes.json", "ops.json"):
        p = root / cand
        if p.is_file():
            return p
    for f in sorted(root.rglob("*patch*.json")):
        if f.is_file():
            return f
    return None


def summarize_native_patch(patch):
    applied = []
    for op in ("set_text", "set_attr", "set_style", "move"):
        for eid, val in (patch.get(op) or {}).items():
            applied.append({"op": op, "id": eid, "value": val})
    for eid in patch.get("remove") or []:
        applied.append({"op": "remove", "id": eid})
    for item in patch.get("add") or []:
        applied.append({"op": "add", "item": item})
    return applied


def edit_prepare(input_dir, work, out, case_path, task_path, case, materials, workorders):
    """Detect and execute the source-preserving edit path. Returns a summary."""
    original = find_original_svg(materials, input_dir, case)
    summary = {"stage": "edit", "original_svg": str(original) if original else None,
               "steps": []}
    if original is None:
        summary["error"] = "edit case without a supplied SVG"
        return summary
    work = ensure_dir(work)
    out = ensure_dir(out)
    orig_copy = work / "edit_original.svg"
    shutil.copyfile(original, orig_copy)
    root = ET.parse(orig_copy).getroot()
    ops = extract_edit_ops(case, workorders)
    task_text = task_path.read_text(encoding="utf-8", errors="replace") if Path(task_path).is_file() else ""
    if isinstance(case, dict) and str(case.get("task") or "").strip():
        extra = str(case.get("task"))
        if extra.strip() and extra.strip() not in task_text:
            task_text = (task_text + " " + extra).strip()
    applied, patch, origin = [], None, "task_text"
    if ops is not None:
        patch, applied = ops_to_patch(root, ops)
        origin = "declared_ops"
    else:
        pf = find_patch_file(input_dir)
        if pf is not None:
            data = read_json(pf)
            if isinstance(data, dict) and any(k in data for k in
                                              ("set_text", "set_attr", "set_style", "move",
                                               "remove", "add")):
                patch = data
                applied = summarize_native_patch(patch)
                origin = f"patch_file:{pf.name}"
            elif isinstance(data, (list, dict)):
                patch, applied = ops_to_patch(root, data)
                origin = f"ops_file:{pf.name}"
    if patch is None:
        patch, applied = auto_patch_from_task(root, task_text)
        origin = "task_text"
    patch_path = work / "edit_patch.json"
    write_json(patch_path, patch)
    out_svg = out / "figure.svg"
    rep = run([HERE / "ga_edit.py", "--svg", orig_copy, "--patch", patch_path,
               "--out", out_svg, "--report", out / "edit_report.json"], timeout=120)
    summary["steps"].append({"step": "apply_patch", "origin": origin,
                             "applied": len(applied), "rc": rep["rc"],
                             "tail": tail(rep["stderr"], 400)})
    edit_report = read_json(out / "edit_report.json") if (out / "edit_report.json").is_file() else {}
    stats = edit_report.get("stats") or {}
    applied = stats.get("applied") if isinstance(stats.get("applied"), list) else applied
    edit_report["mode"] = "edit"
    edit_report["ops_origin"] = origin
    edit_report["ops_declared"] = len(applied)
    edit_report["ops_applied"] = applied
    if not applied:
        edit_report["note"] = ("No edit operation could be inferred from the case; "
                               "the source SVG is preserved unchanged.")
    write_json(work / "edit_report.json", edit_report)
    write_json(out / "edit_report.json", edit_report)
    # minimal spec so the standard finalizer can run in edit mode
    spec = {"schema_version": "1.1", "figure_id": case_id_of(case, case_path),
            "kind": "graphical_abstract", "mode": "edit",
            "title": (case or {}).get("title") or "Source-preserving figure edit",
            "headline": "", "canvas": {"width": 2100, "height": 1400, "background": "#FFFFFF"},
            "panels": [], "metadata": {"edit_mode": True,
                                       "original_svg": str(original),
                                       "ops_origin": origin},
            "source_svg": str(original)}
    write_json(work / "figure_spec.json", spec)
    shutil.copyfile(work / "figure_spec.json", out / "figure_spec.json")
    # export PNG/PDF from the edited SVG
    b = run([HERE / "ga_build.py", "--from-svg", out_svg, "--out", out,
             "--dpi", "300", "--formats", "png,pdf"], timeout=600)
    summary["steps"].append({"step": "export", "rc": b["rc"], "tail": tail(b["stdout"], 600)})
    # edit checks
    checks = edit_checks(orig_copy, out_svg, out)
    write_json(out / "checks.json", checks)
    summary["checks"] = {"overall": checks["overall"], "counts": checks["counts"]}
    return summary


def edit_checks(original_svg, edited_svg, out):
    checks = []
    def add(cid, status, detail, weight="major"):
        checks.append({"id": cid, "status": status, "detail": detail, "weight": weight})
    try:
        before = {el.get("id") for el in ET.parse(original_svg).getroot().iter() if el.get("id")}
        after_root = ET.parse(edited_svg).getroot()
        after = {el.get("id") for el in after_root.iter() if el.get("id")}
        preserved = len(before & after)
        pct = round(100.0 * preserved / max(1, len(before)), 2)
        add("edit:svg", "pass", "edited SVG parsed")
        add("edit:ids", "pass" if preserved == len(before) else "fail",
            f"{preserved}/{len(before)} ids preserved ({pct}%)")
        add("edit:raster", "pass" if not list(after_root.iter(f"{{{SVG_NS}}}image")) else "fail",
            "no raster image elements" if not list(after_root.iter(f"{{{SVG_NS}}}image")) else "raster image present")
        add("edit:text", "pass" if list(after_root.iter(f"{{{SVG_NS}}}text")) else "fail",
            f"{len(list(after_root.iter(f'{{{SVG_NS}}}text')))} live text elements")
    except Exception as e:
        add("edit:svg", "fail", f"{type(e).__name__}: {e}")
    render = read_json(out / "render_report.json") if (out / "render_report.json").is_file() else {}
    png = (render.get("exports") or {}).get("png") or {}
    pdf = (render.get("exports") or {}).get("pdf") or {}
    add("edit:png", "pass" if png.get("ok") or png.get("path") else "warn",
        f"png={png.get('path')} dpi={png.get('dpi')} pixels={png.get('pixels')}")
    add("edit:pdf", "pass" if pdf.get("header_ok") else "warn",
        f"pdf={pdf.get('path')} text_chars={pdf.get('text_chars')} fonts_embedded={pdf.get('fonts_embedded')}")
    counts = {s: sum(1 for c in checks if c["status"] == s) for s in ("pass", "warn", "fail")}
    overall = "fail" if counts["fail"] else ("warn" if counts["warn"] else "pass")
    return {"created_at": now_utc_iso(), "mode": "edit", "overall": overall,
            "counts": counts, "checks": checks}


# ----------------------------------------------------------------- generation
def fallback_sources(case_path, task_path, materials, work):
    """Build a minimal sources.json when extraction produced nothing."""
    docs = []
    for i, p in enumerate(materials):
        p = Path(p)
        if not p.is_file() or p.suffix.lower() not in (".md", ".txt", ".json", ".csv"):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        blocks = []
        for j, para in enumerate([x.strip() for x in text.split("\n\n") if x.strip()], 1):
            blocks.append({"id": f"d{i + 1}-p1-b{j}", "page": 1, "doc": p.name,
                           "bbox": [0, 0, 0, 0], "text": para, "font_size": 0,
                           "fonts": [], "bold": False, "char_count": len(para),
                           "page_width": 612, "page_height": 792, "type": "body"})
        docs.append({"name": p.name, "path": str(p), "kind": "text", "metadata": {},
                     "pages": [{"page": 1, "doc": p.name, "width": 612, "height": 792,
                                "n_blocks": len(blocks), "n_images": 0,
                                "text_chars": sum(len(b["text"]) for b in blocks), "ocr": None}],
                     "blocks": blocks, "furniture": [], "tables": [], "formulas": [],
                     "captions": [], "sections": [], "references": [], "warnings": [],
                     "char_count": sum(len(b["text"]) for b in blocks), "doc_index": i + 1})
    sources = {"created_at": now_utc_iso(), "materials": [str(p) for p in materials],
               "documents": docs, "warnings": ["fallback text extraction was used"],
               "evidence_index": {b["id"]: {"doc": d["name"], "page": 1, "bbox": [0, 0, 0, 0],
                                            "text": b["text"], "type": "body"}
                                  for d in docs for b in d["blocks"]}}
    write_json(work / "sources.json", sources)
    return sources


def minimal_spec(case, note="No source-derived spec could be generated."):
    cid = "case"
    if isinstance(case, dict):
        cid = case.get("case_id") or case.get("caseId") or case.get("id") or "case"
    placeholder = {"status": "unknown", "reason": note}
    panels = []
    for i, role in enumerate(("problem", "method", "result", "conclusion")):
        panels.append({
            "id": f"p{i + 1}", "role": role,
            "title": {"problem": "The question", "method": "Approach",
                      "result": "Key result", "conclusion": "Conclusion"}[role],
            "entities": [{"id": f"{role}-placeholder", "shape": "note",
                          "label": f"{role.title()} not extracted from the materials",
                          "sublabel": note, "color_key": role, "source": placeholder}],
        })
    return {"schema_version": "1.1", "figure_id": str(cid), "kind": "graphical_abstract",
            "mode": "generate", "title": str(cid),
            "headline": "Awaiting content extracted from the source materials",
            "canvas": {"width": 2100, "height": 1400, "background": "#FFFFFF", "dpi": 300},
            "style": {"font_family": "DejaVu Sans", "cjk_font_family": "Droid Sans Fallback",
                      "title_px": 58, "headline_px": 30, "panel_title_px": 36,
                      "body_px": 32, "small_px": 24, "min_px": 21,
                      "palette": {"problem": "#D55E00", "method": "#0072B2",
                                  "result": "#009E73", "conclusion": "#CC79A7"}},
            "layout": {"template": "linear4", "margin_px": 46, "gutter_px": 26},
            "panels": panels,
            "legend": {"labels": {"problem": "Question", "method": "Method",
                                  "result": "Result", "conclusion": "Conclusion"}},
            "metadata": {"auto_draft": True, "placeholder": True, "note": note}}


def prepare(input_dir, work, out, case_path=None, task_path=None, replan=False):
    input_dir = Path(input_dir)
    summary = {"stage": "prepare", "steps": []}
    case_path = Path(case_path) if case_path else input_dir / "case.json"
    task_path = Path(task_path) if task_path else input_dir / "task.md"
    generated_case = False
    if not case_path.is_file():
        task_text = task_path.read_text(encoding="utf-8", errors="replace") if task_path.is_file() else ""
        case = {"case_id": input_dir.name or "case",
                "task": task_text[:4000],
                "materials": sorted(str(p) for p in input_dir.rglob("*")
                                    if p.is_file() and p.name not in ("case.json", "task.md")
                                    and p.suffix.lower() in MATERIAL_EXTS),
                "output_contract": dict(DEFAULT_CONTRACT)}
        case_path = work / "case.generated.json"
        write_json(case_path, case)
        generated_case = True
        summary["steps"].append({"step": "case", "note": "generated case.json from the task directory"})
    case = read_json(case_path) if Path(case_path).is_file() else {}
    # inventory (records case ids, declared materials, contract, warnings)
    inv_args = [HERE / "inventory_case.py", "--case", case_path, "--out", work / "inventory.json"]
    if task_path.is_file():
        inv_args += ["--task", task_path]
    inv = run(inv_args)
    summary["steps"].append({"step": "inventory", "rc": inv["rc"], "tail": tail(inv["stderr"])})
    inventory = read_json(work / "inventory.json") if (work / "inventory.json").is_file() else {}
    # discover the real input tree (materials + /input/artifacts workorders)
    materials, workorders = discover_inputs(input_dir, case_path, task_path)
    write_json(work / "workorders.json",
               {"workorders": [{"path": w["path"], "name": w["name"],
                                "keys": sorted((w.get("content") or {}).keys())
                                if isinstance(w.get("content"), dict) else [],
                                "error": w.get("error")} for w in workorders]})
    enriched, merged_from = enrich_case(case, workorders, inventory)
    if task_path.is_file() and not str(enriched.get("task") or "").strip():
        enriched["task"] = task_path.read_text(encoding="utf-8", errors="replace")[:12000]
    enriched_path = work / "case.enriched.json"
    write_json(enriched_path, enriched)
    effective_case_path = enriched_path
    summary["inputs"] = {"declared_materials": len(inventory.get("materials") or []),
                         "discovered_materials": len(materials),
                         "workorders": [w["name"] for w in workorders]}
    # ---- edit routing -------------------------------------------------------
    task_text = task_path.read_text(encoding="utf-8", errors="replace") if Path(task_path).is_file() else ""
    if is_edit_case(enriched, task_text, materials, workorders):
        es = edit_prepare(input_dir, work, out, envelope_case_path(case_path, enriched_path),
                          task_path, enriched, materials, workorders)
        summary["edit"] = es
        summary["mode"] = "edit"
        summary["case_path"] = str(effective_case_path)
        summary["inventory"] = {"case_id": case_id_of(enriched, case_path),
                                "materials": len(materials),
                                "contract": bool(_case_contract(enriched))}
        return summary
    summary["mode"] = "generate"
    summary["case_path"] = str(effective_case_path)
    # ---- extraction --------------------------------------------------------
    content_materials = [m for m in materials if Path(m).name.lower() not in ("task.md", "task.txt")]
    tabular_only = bool(content_materials) and all(
        Path(m).suffix.lower() in (".csv", ".tsv", ".xlsx", ".xls") for m in content_materials)
    extract_materials = list(content_materials)
    if task_path.is_file() and (not content_materials or tabular_only):
        extract_materials.append(str(task_path.resolve()))
    extract_materials = extract_materials or materials
    if not extract_materials:
        summary["steps"].append({"step": "materials", "note": "no material files found"})
    src_path = work / "sources.json"
    if replan or not src_path.is_file():
        ex_args = [HERE / "extract_sources.py", "--case", effective_case_path,
                   "--out", src_path, "--ocr", "auto"]
        if extract_materials:
            ex_args += ["--input"] + extract_materials
        ex = run(ex_args, timeout=600)
        summary["steps"].append({"step": "extract", "rc": ex["rc"], "tail": tail(ex["stderr"], 400)})
        if ex["rc"] != 0 or not src_path.is_file():
            fallback_sources(effective_case_path, task_path, extract_materials, work)
            summary["steps"].append({"step": "extract_fallback", "note": "used task/text fallback"})
    sources = read_json(src_path) if src_path.is_file() else {}
    # ---- planning ----------------------------------------------------------
    plan_path = work / "plan.json"
    spec_path = work / "figure_spec.json"
    if replan or not plan_path.is_file():
        pl = run([HERE / "ga_plan.py", "--case", effective_case_path, "--sources", src_path,
                  "--out", plan_path] + (["--spec", spec_path] if (replan or not spec_path.is_file()) else []))
        summary["steps"].append({"step": "plan", "rc": pl["rc"], "tail": tail(pl["stdout"], 500)})
        if pl["rc"] != 0:
            summary["steps"].append({"step": "plan_error", "tail": tail(pl["stderr"])})
    if not spec_path.is_file():
        pl = run([HERE / "ga_plan.py", "--case", effective_case_path, "--sources", src_path,
                  "--out", plan_path, "--spec", spec_path])
        summary["steps"].append({"step": "auto_spec", "rc": pl["rc"], "tail": tail(pl["stderr"])})
    if not spec_path.is_file():
        write_json(spec_path, minimal_spec(enriched, "source extraction produced no usable content"))
        summary["steps"].append({"step": "placeholder_spec", "note": "wrote a four-panel placeholder spec"})
    summary["inventory"] = {"case_id": case_id_of(enriched, case_path),
                            "materials": len(materials),
                            "contract": bool(_case_contract(enriched))}
    summary["sources"] = {"documents": len(sources.get("documents") or []),
                          "blocks": sum(len(d.get("blocks") or []) for d in sources.get("documents") or []),
                          "tables": sum(len(d.get("tables") or []) for d in sources.get("documents") or [])}
    summary["plan"] = str(plan_path) if plan_path.is_file() else None
    summary["spec"] = str(spec_path) if spec_path.is_file() else None
    return summary


def envelope_case_path(original_case_path, enriched_path):
    """Finalizer should read the enriched case, but keep the original case_id."""
    return enriched_path if Path(enriched_path).is_file() else original_case_path


def build(work, out, dpi=300):
    spec = work / "figure_spec.json"
    if not spec.is_file():
        return {"stage": "build", "rc": 1, "error": "no figure_spec.json"}
    edit_report = work / "edit_report.json"
    if edit_report.is_file() and (out / "figure.svg").is_file():
        res = run([HERE / "ga_build.py", "--from-svg", out / "figure.svg", "--out", out,
                   "--dpi", dpi, "--formats", "png,pdf"], timeout=600)
        report = read_json(out / "render_report.json") if (out / "render_report.json").is_file() else {}
        return {"stage": "build", "rc": res["rc"], "mode": "edit",
                "tail": tail(res["stdout"], 1200), "stderr": tail(res["stderr"], 600),
                "exports": {k: {"path": (v or {}).get("path"), "ok": (v or {}).get("ok"),
                                "header_ok": (v or {}).get("header_ok")}
                            for k, v in (report.get("exports") or {}).items()}}
    res = run([HERE / "ga_build.py", "--spec", spec, "--out", out, "--dpi", dpi], timeout=600)
    report = read_json(out / "render_report.json") if (out / "render_report.json").is_file() else {}
    return {"stage": "build", "rc": res["rc"], "tail": tail(res["stdout"], 1200),
            "stderr": tail(res["stderr"], 600),
            "exports": {k: {"path": (v or {}).get("path"), "ok": (v or {}).get("ok"),
                            "header_ok": (v or {}).get("header_ok")}
                        for k, v in (report.get("exports") or {}).items()}}


def validate(work, out, case_path):
    if (work / "edit_report.json").is_file():
        report = read_json(out / "checks.json") if (out / "checks.json").is_file() else {}
        return {"stage": "validate", "mode": "edit", "rc": 0,
                "overall": report.get("overall"), "counts": report.get("counts")}
    res = run([HERE / "ga_validate.py", "--spec", work / "figure_spec.json",
               "--sources", work / "sources.json", "--out", out, "--case", case_path], timeout=600)
    report = read_json(out / "checks.json") if (out / "checks.json").is_file() else {}
    return {"stage": "validate", "rc": res["rc"], "tail": tail(res["stdout"], 1600),
            "overall": report.get("overall"), "counts": report.get("counts")}


def finalize(work, out, case_path, status="auto", reason=""):
    args = [HERE / "ga_finalize.py", "--case", case_path, "--work", work, "--out", out,
            "--status", status]
    if reason:
        args += ["--reason", reason]
    res = run(args, timeout=300)
    result = read_json(out / "result.json") if (out / "result.json").is_file() else {}
    return {"stage": "finalize", "rc": res["rc"], "tail": tail(res["stdout"], 1000),
            "status": result.get("status"), "summary": result.get("summary")}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--case", default=None)
    ap.add_argument("--task", default=None)
    ap.add_argument("--stage", default="all",
                    choices=["all", "prepare", "build", "validate", "finalize"])
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--replan", action="store_true", help="regenerate plan and automatic spec")
    ap.add_argument("--doctor", action="store_true")
    args = ap.parse_args()
    if args.doctor:
        return doctor()
    work = ensure_dir(args.work)
    out = ensure_dir(args.out)
    case_path = Path(args.case) if args.case else Path(args.input) / "case.json"
    task_path = Path(args.task) if args.task else Path(args.input) / "task.md"
    results = {"created_at": now_utc_iso(), "input": str(args.input),
               "work": str(work), "out": str(out), "stage": args.stage, "steps": []}
    if args.stage in ("all", "prepare"):
        prep = prepare(args.input, work, out, args.case, args.task, args.replan)
        results["steps"].append(prep)
        if prep.get("case_path"):
            case_path = Path(prep["case_path"])
        if not case_path.is_file() and (work / "case.generated.json").is_file():
            case_path = work / "case.generated.json"
        if prep.get("mode") == "edit":
            # prepare already rendered the edited SVG, exports and checks
            if args.stage == "all":
                results["steps"].append(validate(work, out, case_path))
                results["steps"].append(finalize(work, out, case_path))
            result_path = out / "result.json"
            if result_path.is_file():
                result = read_json(result_path)
                results["result"] = {"status": result.get("status"),
                                     "summary": result.get("summary"),
                                     "checks": result.get("checks"),
                                     "artifacts": [a.get("path") for a in result.get("artifacts") or []],
                                     "uncertainty": len(result.get("uncertainty") or [])}
            print(json.dumps(results, ensure_ascii=False, indent=2))
            status = (results.get("result") or {}).get("status")
            return 0 if status in ("success", "partial") else 1
    if args.stage in ("all", "build"):
        results["steps"].append(build(work, out, args.dpi))
    if args.stage in ("all", "validate", "finalize"):
        results["steps"].append(validate(work, out, case_path))
    if args.stage in ("all", "finalize"):
        results["steps"].append(finalize(work, out, case_path))
    result_path = out / "result.json"
    if result_path.is_file():
        result = read_json(result_path)
        results["result"] = {"status": result.get("status"), "summary": result.get("summary"),
                             "checks": result.get("checks"),
                             "artifacts": [a.get("path") for a in result.get("artifacts") or []],
                             "uncertainty": len(result.get("uncertainty") or [])}
    print(json.dumps(results, ensure_ascii=False, indent=2))
    status = (results.get("result") or {}).get("status")
    if args.stage == "all" and status not in ("success", "partial"):
        return 1
    if args.stage in ("build", "validate", "finalize"):
        step = results["steps"][-1]
        if step.get("rc") not in (0, None):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
