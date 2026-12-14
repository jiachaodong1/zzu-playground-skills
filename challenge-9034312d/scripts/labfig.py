#!/usr/bin/env python3
"""labfig.py - command line entry point of the labfig skill.

Commands
--------
  index        inventory + text/table extraction of the actual input materials
  pdf-pages    dump the text of a PDF page by page (with page numbers)
  pdf-figure   rebuild a PDF page region as an editable layered SVG
  scaffold     heuristic first-pass IR from the materials (must be reviewed)
  check        validate an IR (structure, provenance, numbering, legend, geometry)
  build        render IR -> editable SVG + 300-dpi PNG + vector PDF + result.json
  verify       re-verify already exported artifacts
  demo         render the bundled example IRs into a directory
  selftest     environment/font/backend diagnostics

All paths are explicit; nothing depends on the author's private files.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import re
import shutil
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import checks  # noqa: E402
import render  # noqa: E402
import svgkit  # noqa: E402
from svgkit import MM_PER_PT  # noqa: E402

SKILL_NAME = "experimental-setup-figure"
SKILL_VERSION = "1.0.0"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _load_json(path: str):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _dump_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _infer_kind(ir: dict) -> str:
    fig = ir.get("figure") or {}
    k = str(fig.get("kind") or "").lower()
    if k in ("technical_route", "route", "roadmap", "workflow", "technical-route"):
        return "technical_route"
    if k in ("chart", "plot", "data"):
        return "chart"
    if ir.get("stages") and not ir.get("entities"):
        return "technical_route"
    if (ir.get("chart") or ir.get("charts")) and not ir.get("entities"):
        return "chart"
    return "graph"


def _expected_texts(res, ir: dict) -> list:
    texts = []
    for b in (res.geometry.get("boxes") or {}).values():
        for ln in (b.get("label"),):
            if ln:
                texts.append(ln)
    for st in ir.get("stages") or []:
        if st.get("title"):
            texts.append(st["title"])
    for lg in res.geometry.get("legend") or []:
        if lg.get("label"):
            texts.append(lg["label"])
    fig = ir.get("figure") or {}
    if fig.get("title"):
        texts.append(fig["title"])
    out, seen = [], set()
    for t in texts:
        t = str(t).strip()
        if len(t) >= 1 and t not in seen:
            seen.add(t)
            out.append(t)
    return out[:60]


def _legend_colors(res) -> list:
    cols = [lg.get("color") for lg in (res.geometry.get("legend") or []) if lg.get("color")]
    for b in (res.geometry.get("boxes") or {}).values():
        pass
    for panel in res.geometry.get("panels") or []:
        for s in panel.get("series") or []:
            if s.get("color"):
                cols.append(s["color"])
    return list(dict.fromkeys(cols))


def _collect_texts(svg) -> list:
    return [t for t in re.findall(r"<text[^>]*>(.*?)</text>", svg.tostring(), re.S)]


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #

def cmd_index(args):
    import extract
    paths = []
    for root in args.input:
        if os.path.isfile(root):
            paths.append(root)
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                if fn.startswith("."):
                    continue
                paths.append(os.path.join(dirpath, fn))
    idx = extract.index_sources(paths)
    idx["roots"] = [os.path.abspath(p) for p in args.input]
    _dump_json(args.out, idx)
    print(f"indexed {idx['count']} files -> {args.out}")
    for f in idx["files"]:
        print(f"  {f['name']:<38} {f['ext']:<6} {f['size_bytes']:>9} B"
              f"  text={f.get('text_chars', '-'):>7}  pages={f.get('pages', '-'):>3}"
              f"  rows={f.get('rows', '-'):>4}")
    return 0


def cmd_pdf_pages(args):
    import extract
    pages = extract.pdf_pages(args.pdf)
    if args.page:
        pages = [p for p in pages if p["page"] in args.page]
    if args.json:
        _dump_json(args.json, pages)
    for p in pages:
        print(f"===== page {p['page']} ({p.get('width_pt','?')}x{p.get('height_pt','?')} pt) =====")
        print(p.get("text", "")[: args.max_chars])
    return 0


def cmd_pdf_figure(args):
    import extract
    clip = None
    if args.clip:
        vals = [float(v) for v in re.split(r"[,\s]+", args.clip.strip()) if v]
        if len(vals) != 4:
            raise SystemExit("--clip needs x0,y0,x1,y1 in PDF points")
        clip = vals
    info = extract.pdf_figure(args.pdf, page=args.page, clip=clip,
                              out_svg=args.out_svg, out_json=args.out_json,
                              title=args.title)
    print(json.dumps({k: v for k, v in info.items() if k != "text_spans"},
                     ensure_ascii=False, indent=2))
    if info["text_spans"]:
        print("text spans (first 12):")
        for sp in info["text_spans"][:12]:
            print(f"  {sp['size_pt']:>5}pt {sp['text'][:70]!r} @ {sp['bbox_pt']}")
    return 0


def cmd_scaffold(args):
    import extract
    texts = {}
    data_files = []
    roots = args.input
    for root in roots:
        if os.path.isfile(root):
            files = [root]
        else:
            files = []
            for dirpath, _dn, fns in os.walk(root):
                files += [os.path.join(dirpath, f) for f in fns if not f.startswith(".")]
        for p in sorted(files):
            ext = os.path.splitext(p)[1].lower()
            try:
                if ext in (".md", ".txt", ".rst", ".tex", ".json"):
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        texts[os.path.basename(p)] = fh.read(200000)
                elif ext == ".pdf":
                    pages = extract.pdf_pages(p)
                    bodies = [pg.get("text", "") for pg in pages if pg.get("text", "").strip()]
                    if bodies:
                        texts[os.path.basename(p)] = "\n".join(
                            f"[page {pg['page']}]\n{pg.get('text','')}" for pg in pages)
                elif ext in (".docx",):
                    try:
                        import docx
                        d = docx.Document(p)
                        texts[os.path.basename(p)] = "\n".join(x.text for x in d.paragraphs)
                    except Exception:
                        pass
                elif ext in (".csv", ".tsv", ".xlsx"):
                    data_files.append(p)
            except Exception as exc:  # noqa: BLE001
                print(f"  ! {p}: {exc}", file=sys.stderr)
    case = {}
    if args.case and os.path.exists(args.case):
        try:
            case = _load_json(args.case)
        except Exception:
            case = {}
        texts.setdefault(os.path.basename(args.case), json.dumps(case, ensure_ascii=False)[:20000])
    ir = extract.scaffold(texts, case, data_files)
    ir["case_id"] = args.case_id or ir.get("case_id")
    _dump_json(args.out, ir)
    print(f"scaffold -> {args.out}")
    print(json.dumps(ir["_scaffold"]["counts"], indent=2))
    print("REVIEW REQUIRED: every heuristic element carries confidence='unverified'.")
    return 0


def cmd_check(args):
    ir = _load_json(args.ir)
    base = args.base_dir or os.path.dirname(os.path.abspath(args.ir))
    report = checks.validate_ir(ir, base)
    print(f"IR: {args.ir}")
    print(f"kind={report['kind']}  ok={report['ok']}  "
          f"entities={report['stats'].get('entities')} connections={report['stats'].get('connections')}")
    for e in report["errors"]:
        print(f"  ERROR   [{e['code']}] {e['message']}")
    for w in report["warnings"]:
        print(f"  WARNING [{w['code']}] {w['message']}")
    for i in report["info"]:
        print(f"  info    [{i['code']}] {i['message']}")
    if args.json:
        _dump_json(args.json, report)
    return 0 if report["ok"] else 2


def _build_one(ir_path: str, outdir: str, dpi: int, stem: str, case_id: str,
               log_lines: list) -> dict:
    ir = _load_json(ir_path)
    base = os.path.dirname(os.path.abspath(ir_path))
    kind = _infer_kind(ir)
    validation = checks.validate_ir(ir, base)
    fig = ir.get("figure") or {}
    if not fig.get("case_id") and case_id:
        ir.setdefault("figure", {})["case_id"] = case_id
    # render
    from layout import build_graph_figure, build_route_figure
    import chartkit
    if kind == "technical_route":
        svg, res = build_route_figure(ir)
    elif kind == "chart":
        svg, res = chartkit.build_chart_figure(ir, base)
    else:
        svg, res = build_graph_figure(ir)
    geo_issues = checks.check_geometry(res.geometry)
    for gi in geo_issues:
        res.issues.append(gi)
    svg_path = os.path.join(outdir, f"{stem}.svg")
    n_bytes = svg.save(svg_path)
    canvas = res.geometry.get("canvas") or {}
    w_mm = float(canvas.get("width_mm") or svg.w)
    h_mm = float(canvas.get("height_mm") or svg.h)
    png_path = os.path.join(outdir, f"{stem}.png")
    pdf_path = os.path.join(outdir, f"{stem}.pdf")
    export_log = render.export_all(svg_path, png_path, pdf_path, dpi=dpi)
    # verify
    svg_info = checks.verify_svg(svg_path)
    colors = _legend_colors(res)
    png_info = checks.verify_png(png_path, w_mm, h_mm, dpi, expect_colors=colors) \
        if os.path.exists(png_path) else {"ok": False, "problem": "PNG not produced"}
    expected = _expected_texts(res, ir)
    has_cjk = any(any("\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f" for ch in t) for t in expected)
    pdf_info = checks.verify_pdf(pdf_path, w_mm, h_mm, expected_texts=expected, has_cjk=has_cjk) \
        if os.path.exists(pdf_path) else {"ok": False, "problem": "PDF not produced"}
    cross = checks.cross_check(svg_info, pdf_info, png_info)
    # provenance
    prov_path = os.path.join(outdir, f"{stem}_provenance.csv")
    prov_n = checks.write_provenance_csv(ir, prov_path)
    # ir copy
    ir_out = os.path.join(outdir, f"{stem}_ir.json")
    _dump_json(ir_out, ir)
    # issues: merge layout issues + validation warnings
    issues = list(res.issues)
    for w in validation["warnings"]:
        issues.append({"code": w["code"], "severity": "warning", "message": w["message"],
                       "element": w.get("element")})
    for e in validation["errors"]:
        issues.append({"code": e["code"], "severity": "error", "message": e["message"],
                       "element": e.get("element")})
    n_err = sum(1 for i in issues if i.get("severity") == "error")
    ok_exports = bool(svg_info.get("ok") and png_info.get("ok") and pdf_info.get("ok"))
    status = "success" if (ok_exports and n_err == 0 and validation["ok"]) else (
        "partial" if (os.path.exists(svg_path) or os.path.exists(png_path) or os.path.exists(pdf_path)) else "failed")
    summary = {
        "stem": stem,
        "kind": kind,
        "status": status,
        "ir_path": os.path.abspath(ir_path),
        "canvas_mm": [round(w_mm, 2), round(h_mm, 2)],
        "dpi": dpi,
        "artifacts": {
            "svg": {"path": os.path.basename(svg_path), "bytes": n_bytes, "sha256": _sha(svg_path)[:16]},
            "png": ({"path": os.path.basename(png_path), "bytes": os.path.getsize(png_path),
                     "sha256": _sha(png_path)[:16]} if os.path.exists(png_path) else None),
            "pdf": ({"path": os.path.basename(pdf_path), "bytes": os.path.getsize(pdf_path),
                     "sha256": _sha(pdf_path)[:16]} if os.path.exists(pdf_path) else None),
            "provenance_csv": {"path": os.path.basename(prov_path), "rows": prov_n},
            "ir": {"path": os.path.basename(ir_out)},
        },
        "validation": {
            "ok": validation["ok"],
            "errors": validation["errors"],
            "warnings": validation["warnings"],
            "stats": validation["stats"],
            "coverage": validation["coverage"],
        },
        "export_checks": {
            "svg": svg_info,
            "png": png_info,
            "pdf": pdf_info,
            "cross_format": cross,
            "backends": export_log,
        },
        "layout_issues": res.issues,
        "geometry": {
            "boxes": len(res.geometry.get("boxes") or {}),
            "edges": len(res.geometry.get("edges") or []),
            "legend": res.geometry.get("legend") or [],
            "canvas": canvas,
        },
        "issues": issues,
    }
    log_lines.append(f"[{stem}] kind={kind} status={status} canvas={w_mm:.1f}x{h_mm:.1f}mm "
                     f"png={'ok' if png_info.get('ok') else 'FAIL'} "
                     f"pdf={'ok' if pdf_info.get('ok') else 'FAIL'} "
                     f"svg={'ok' if svg_info.get('ok') else 'FAIL'}")
    return {"summary": summary, "svg": svg, "res": res, "validation": validation,
            "export_log": export_log}


def _write_change_record(path: str, results: list, case_id: str, dpi: int):
    lines = [f"# Change record - case {case_id}", "",
             f"Skill: {SKILL_NAME} v{SKILL_VERSION}", ""]
    for r in results:
        s = r["summary"]
        lines.append(f"## Figure `{s['stem']}` ({s['kind']})")
        lines.append("")
        lines.append(f"- Status: **{s['status']}**")
        lines.append(f"- Canvas: {s['canvas_mm'][0]} x {s['canvas_mm'][1]} mm at {dpi} dpi")
        lines.append(f"- Artifacts: {', '.join(k for k in ('svg','png','pdf') if s['artifacts'].get(k))}"
                     f" + {s['artifacts']['provenance_csv']['path']} ({s['artifacts']['provenance_csv']['rows']} rows)")
        v = s["validation"]
        lines.append(f"- Entities: {v['stats'].get('entities')}, connections: {v['stats'].get('connections')}, "
                     f"entity sources: {v['stats'].get('entity_sources')}, "
                     f"connection sources: {v['stats'].get('connection_sources')}")
        cov = v.get("coverage") or {}
        se = cov.get("scientific_entities") or {}
        sr = cov.get("spatial_relations") or {}
        lines.append(f"- Six-element coverage: entities {se.get('with_source')}/{se.get('count')} sourced; "
                     f"connections {sr.get('with_source')}/{sr.get('count')} sourced; "
                     f"legend entries {cov.get('legend_mapping', {}).get('entries')}")
        lines.append("")
        errs = [i for i in s["issues"] if i.get("severity") == "error"]
        warns = [i for i in s["issues"] if i.get("severity") == "warning"]
        if errs:
            lines.append("**Errors to fix**")
            for e in errs[:20]:
                lines.append(f"- `{e.get('code')}` {e.get('message')}")
            lines.append("")
        if warns:
            lines.append("**Warnings / uncertainty**")
            for w in warns[:30]:
                lines.append(f"- `{w.get('code')}` {w.get('message')}")
            lines.append("")
        lines.append("**Export verification**")
        for fmt in ("svg", "png", "pdf"):
            info = s["export_checks"][fmt]
            lines.append(f"- {fmt.upper()}: ok={info.get('ok')}"
                         + (f" ({info.get('problem')})" if info.get("problem") else ""))
            if fmt == "pdf" and info.get("text_match"):
                tm = info["text_match"]
                lines.append(f"  - text extraction: {tm['found']}/{tm['total']} labels "
                             f"({tm['ratio']:.0%}); missing: {tm['missing']}")
            if fmt == "png" and info.get("size_px"):
                lines.append(f"  - pixels {info['size_px']} (expected {info.get('expected_px')}), "
                             f"dpi={info.get('dpi')}, ink={info.get('ink_ratio')}")
        lines.append(f"- Backends: {json.dumps(r['export_log'], ensure_ascii=False)}")
        lines.append("")
    _write_text(path, "\n".join(lines) + "\n")


def _write_text(path: str, text: str):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _case_contract(case: dict):
    if not isinstance(case, dict):
        return None
    for key in ("output_contract", "outputContract", "required_outputs", "expected_outputs"):
        if isinstance(case.get(key), (dict, list)):
            return case[key]
    return None


def _contract_filename(value):
    if isinstance(value, dict):
        value = value.get("path") or value.get("filename") or value.get("name")
    if not isinstance(value, str) or not value.strip():
        return None
    name = os.path.basename(value.strip())
    ext = os.path.splitext(name)[1].lower()
    return name if ext in (".svg", ".png", ".pdf", ".json", ".csv", ".md",
                           ".txt", ".tif", ".tiff", ".eps") else None


def _public_content_map(summaries: list) -> dict:
    content = {"figures": [], "entities": [], "connections": [], "steps": [], "stages": []}
    for summary in summaries:
        content["figures"].append({"id": summary.get("stem"), "kind": summary.get("kind"),
                                   "status": summary.get("status"),
                                   "artifacts": summary.get("artifacts", {})})
        try:
            ir = _load_json(summary["ir_path"])
        except Exception:
            continue
        for key in ("entities", "connections", "steps", "stages"):
            for item in ir.get(key) or []:
                content[key].append({"figure": summary.get("stem"), "id": item.get("id"),
                                     "label": item.get("label") or item.get("text") or item.get("title"),
                                     "source": item.get("source") or None})
    return content


def _bind_case_contract(result: dict, case: dict, outdir: str) -> None:
    """Bind list/map contracts to real labfig artifacts and honest status."""
    contract = _case_contract(case)
    summaries = result.get("figures") or []
    primary = next((s for s in summaries if (s.get("artifacts") or {}).get("svg")), {})
    artifacts = result.setdefault("artifacts", [])
    content_map = _public_content_map(summaries)
    compliance = ([{"code": x.get("code"), "status": "fail", "detail": x.get("message")}
                   for x in result.get("validation", {}).get("errors", [])]
                  + [{"code": x.get("code"), "status": "warn", "detail": x.get("message")}
                     for x in result.get("validation", {}).get("warnings", [])])
    exceptions = [dict(x, severity="fail") for x in result.get("validation", {}).get("errors", [])]
    exceptions += [dict(x, severity="warn") for x in result.get("validation", {}).get("warnings", [])]
    generated = {"content_map": "content_map.json", "compliance_checks": "compliance_checks.json",
                 "exceptions": "exceptions.json"}
    for key, filename in generated.items():
        value = {"content_map": content_map, "compliance_checks": compliance,
                 "exceptions": exceptions}[key]
        _dump_json(os.path.join(outdir, filename), value)
        if not any(a.get("path") == filename for a in artifacts):
            artifacts.append({"case_id": result.get("case_id"), "figure": None, "role": key,
                              "path": filename})
    result["editable_source"] = ((primary.get("artifacts") or {}).get("svg") or {}).get("path")
    result["export_artifact"] = (((primary.get("artifacts") or {}).get("pdf")
                                  or (primary.get("artifacts") or {}).get("png")) or {}).get("path")
    result["content_map"] = content_map
    result["compliance_checks"] = compliance
    result["exceptions"] = exceptions
    result["output_contract"] = contract
    resolved, unresolved = {}, []
    if isinstance(contract, dict):
        for key, spec in contract.items():
            filename = _contract_filename(spec)
            if not filename:
                if key in ("editable_source", "export_artifact") and spec is not None:
                    unresolved.append(key)
                continue
            if filename == "result.json" or key == "result":
                resolved[key] = "result.json"
                continue
            fmt = os.path.splitext(filename)[1].lstrip(".").lower()
            declared = spec.get("format") if isinstance(spec, dict) else None
            if declared and str(declared).lower().lstrip(".") != fmt:
                unresolved.append(key)
                continue
            src = None
            if key in generated:
                src = generated[key]
            elif key == "editable_source":
                src = ((primary.get("artifacts") or {}).get("svg") or {}).get("path")
            elif key == "export_artifact":
                src = ((primary.get("artifacts") or {}).get(fmt) or {}).get("path")
            elif key in ("ir", "figure_spec"):
                src = ((primary.get("artifacts") or {}).get("ir") or {}).get("path")
            elif key in ("provenance", "source_map"):
                src = ((primary.get("artifacts") or {}).get("provenance_csv") or {}).get("path")
            else:
                matches = [a for a in artifacts
                           if os.path.splitext(a.get("path", ""))[1].lstrip(".").lower() == fmt]
                src = matches[0].get("path") if len(matches) == 1 else None
            source_path = os.path.join(outdir, str(src or ""))
            if not src or not os.path.isfile(source_path):
                unresolved.append(key)
                continue
            target_path = os.path.join(outdir, filename)
            try:
                if os.path.abspath(source_path) != os.path.abspath(target_path):
                    shutil.copyfile(source_path, target_path)
                resolved[key] = filename
                if filename != src:
                    artifacts.append({"case_id": result.get("case_id"), "figure": primary.get("stem"),
                                      "role": "contract_alias", "path": filename, "source": src,
                                      "bytes": os.path.getsize(target_path),
                                      "sha256": _sha(target_path)[:16]})
            except Exception:
                unresolved.append(key)
    result["editable_source"] = resolved.get("editable_source") or result["editable_source"]
    result["export_artifact"] = resolved.get("export_artifact") or result["export_artifact"]
    fields = contract if isinstance(contract, list) else list(contract or {})
    missing = [str(k) for k in fields if str(k) in (
        "case_id", "status", "editable_source", "export_artifact", "content_map",
        "compliance_checks", "exceptions") and (result.get(str(k)) is None or result.get(str(k)) == "")]
    result["contract_resolved"] = resolved
    result["contract_unresolved"] = list(dict.fromkeys(unresolved + missing))
    if result["contract_unresolved"]:
        for key in result["contract_unresolved"]:
            exceptions.append({"code": "CONTRACT_UNRESOLVED", "severity": "fail",
                               "message": f"required output field/artifact unresolved: {key}"})
        result["validation"]["error_count"] = len([e for e in exceptions if e.get("severity") == "fail"])
        if result["status"] == "success":
            result["status"] = "partial"
    _dump_json(os.path.join(outdir, "exceptions.json"), exceptions)


def cmd_build(args):
    outdir = args.out
    os.makedirs(outdir, exist_ok=True)
    case = {}
    case_path = getattr(args, "case", None)
    if case_path:
        case = _load_json(case_path)
    case_id = args.case_id or str(case.get("case_id") or case.get("caseId") or case.get("id") or "")
    if not case_id:
        for p in args.ir:
            try:
                ir = _load_json(p)
                case_id = (ir.get("case_id") or (ir.get("figure") or {}).get("case_id") or "")
                if case_id:
                    break
            except Exception:
                pass
    case_id = case_id or "case"
    log_lines, results = [], []
    for i, ir_path in enumerate(args.ir):
        stem = args.stem or os.path.splitext(os.path.basename(ir_path))[0].replace("_ir", "")
        stem = re.sub(r"[^A-Za-z0-9_\-]", "_", stem)
        if stem in ("ir", "figure_ir", "draft", "case"):
            stem = f"figure_{i+1}" if len(args.ir) > 1 else "figure"
        try:
            results.append(_build_one(ir_path, outdir, args.dpi, stem, case_id, log_lines))
        except Exception as exc:  # noqa: BLE001
            tb = traceback.format_exc()
            log_lines.append(f"[{stem}] FAILED: {type(exc).__name__}: {exc}")
            print(tb, file=sys.stderr)
            results.append({"summary": {"stem": stem, "status": "failed",
                                        "error": f"{type(exc).__name__}: {exc}",
                                        "traceback": tb[-2000:], "kind": "unknown",
                                        "artifacts": {}, "validation": {"errors": [], "warnings": [],
                                                                        "stats": {}, "coverage": {}},
                                        "export_checks": {}, "issues": [
                                            {"code": "BUILD_FAILED", "severity": "error",
                                             "message": str(exc)}]},
                            "svg": None, "res": None, "validation": None, "export_log": {}})
    # aggregate result.json
    summaries = [r["summary"] for r in results]
    statuses = [s.get("status") for s in summaries]
    if all(s == "success" for s in statuses):
        overall = "success"
    elif any(s in ("success", "partial") for s in statuses):
        overall = "partial"
    else:
        overall = "failed"
    all_errors = []
    all_warnings = []
    for r in results:
        for i in (r["summary"].get("issues") or []):
            (all_errors if i.get("severity") == "error" else all_warnings).append(i)
    fonts = svgkit.font_diag()
    artifacts = []
    for s in summaries:
        for key, meta in (s.get("artifacts") or {}).items():
            if meta and isinstance(meta, dict) and meta.get("path"):
                artifacts.append({"case_id": case_id, "figure": s["stem"], "role": key,
                                  "path": meta["path"], "bytes": meta.get("bytes"),
                                  "sha256": meta.get("sha256")})
    result = {
        "case_id": case_id,
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION,
                  "entry": "scripts/labfig.py build"},
        "status": overall,
        "generated_figures": len([s for s in summaries if s.get("status") != "failed"]),
        "figures": summaries,
        "artifacts": artifacts,
        "validation": {
            "errors": all_errors,
            "warnings": all_warnings,
            "error_count": len(all_errors),
            "warning_count": len(all_warnings),
        },
        "export_checks": {s["stem"]: s.get("export_checks") for s in summaries},
        "provenance": {
            "files": sorted({a for a in (s.get("artifacts", {}).get("provenance_csv", {}).get("path", "")
                                         for s in summaries) if a}),
            "note": "Per-element source file, locator, quote and confidence are in "
                    "<stem>_provenance.csv and in each SVG element's <desc>.",
        },
        "uncertainty": [
            {"issue": w["message"], "code": w["code"], "element": w.get("element")}
            for w in all_warnings[:200]
        ],
        "change_record": f"{case_id}_change_record.md",
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "fonts": fonts,
            "backends": {s["stem"]: (s.get("export_checks", {}).get("backends") or {})
                         for s in summaries},
        },
        "checks_summary": {
            "six_elements": (summaries[0].get("validation", {}).get("coverage") if summaries else {}),
            "all_exports_verified": all(
                bool((s.get("export_checks", {}).get("svg") or {}).get("ok"))
                and bool((s.get("export_checks", {}).get("png") or {}).get("ok"))
                and bool((s.get("export_checks", {}).get("pdf") or {}).get("ok"))
                for s in summaries) if summaries else False,
        },
    }
    if case_path:
        _bind_case_contract(result, case, outdir)
        overall = result["status"]
    _dump_json(os.path.join(outdir, "result.json"), result)
    _write_change_record(os.path.join(outdir, f"{case_id}_change_record.md"), results, case_id, args.dpi)
    for ln in log_lines:
        print(ln)
    print(f"result.json -> {os.path.join(outdir, 'result.json')}  status={overall}")
    return 0 if overall == "success" else (3 if overall == "partial" else 1)


def cmd_verify(args):
    outdir = args.out
    rp = os.path.join(outdir, "result.json")
    if not os.path.exists(rp):
        raise SystemExit(f"no result.json in {outdir}")
    result = _load_json(rp)
    ok_all = True
    for s in result.get("figures") or []:
        stem = s["stem"]
        canvas = s.get("canvas_mm") or [100, 60]
        svg_p = os.path.join(outdir, f"{stem}.svg")
        info = checks.verify_svg(svg_p) if os.path.exists(svg_p) else {"ok": False, "problem": "missing"}
        print(f"{stem}: svg ok={info.get('ok')} layers={info.get('layer_count')} "
              f"texts={info.get('text_count')} images={info.get('image_count')}")
        ok_all &= bool(info.get("ok"))
    print("verified" if ok_all else "verification problems found")
    return 0 if ok_all else 3


def cmd_demo(args):
    demo_dir = os.path.join(os.path.dirname(HERE), "examples", "demo")
    if not os.path.isdir(demo_dir):
        raise SystemExit(f"demo directory not found: {demo_dir}")
    irs = sorted(os.path.join(demo_dir, f) for f in os.listdir(demo_dir)
                 if f.endswith("_ir.json") or f.endswith(".ir.json"))
    if args.all:
        irs = sorted(os.path.join(demo_dir, f) for f in os.listdir(demo_dir)
                     if f.endswith(".json") and ("ir" in f.lower()))
    if not irs:
        raise SystemExit("no demo IR files found")
    os.makedirs(args.out, exist_ok=True)
    rc = cmd_build(argparse.Namespace(ir=irs, out=args.out, dpi=args.dpi, stem=None,
                                      case_id="demo-example"))
    return rc


def cmd_selftest(args):
    print(f"{SKILL_NAME} v{SKILL_VERSION}")
    print("python:", platform.python_version(), "|", platform.platform())
    diag = svgkit.font_diag()
    print("fonts:", json.dumps(diag, ensure_ascii=False, indent=2))
    problems = []
    if not diag.get("cjk_available"):
        problems.append("no CJK font found: Chinese labels would render as tofu")
    for mod in ("cairosvg", "PIL", "pymupdf"):
        try:
            __import__(mod)
            print(f"module {mod}: ok")
        except Exception:
            print(f"module {mod}: MISSING")
    for tool in ("pdfinfo", "pdffonts", "pdftotext"):
        print(f"tool {tool}: {'ok' if shutil.which(tool) else 'missing (optional)'}")
    # round-trip a CJK label through SVG -> PDF -> text
    import tempfile
    from svgkit import SVG
    svg = SVG(60, 20, title="selftest")
    svg.rect(0, 0, 60, 20, fill="#ffffff")
    svg.text(3, 8, "中文标注 CJK test 25 °C", size_pt=8, fill="#000000")
    with tempfile.TemporaryDirectory() as td:
        sp = os.path.join(td, "t.svg")
        pp = os.path.join(td, "t.pdf")
        ng = os.path.join(td, "t.png")
        svg.save(sp)
        log = render.export_all(sp, ng, pp, 300)
        print("export:", json.dumps(log, ensure_ascii=False))
        if os.path.exists(pp):
            info = checks.verify_pdf(pp, 60, 20, ["中文标注", "25 °C"])
            print("pdf text check:", info.get("text_match"), "fonts embedded:",
                  info.get("all_fonts_embedded"))
            if not (info.get("text_match") or {}).get("ratio", 0) >= 0.99:
                problems.append("CJK text did not round-trip through the PDF")
        if os.path.exists(ng):
            pi = checks.verify_png(ng, 60, 20, 300)
            print("png check:", {k: pi.get(k) for k in ("ok", "size_px", "dpi", "ink_ratio")})
    if problems:
        print("SELFTEST PROBLEMS:")
        for p in problems:
            print(" -", p)
        return 1
    print("selftest: OK")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(prog="labfig", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("index", help="inventory + extract text/tables from input materials")
    p.add_argument("--input", nargs="+", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("pdf-pages", help="dump PDF text page by page")
    p.add_argument("--pdf", required=True)
    p.add_argument("--page", nargs="*", type=int)
    p.add_argument("--max-chars", type=int, default=6000)
    p.add_argument("--json")
    p.set_defaults(func=cmd_pdf_pages)

    p = sub.add_parser("pdf-figure", help="rebuild a PDF page region as an editable SVG")
    p.add_argument("--pdf", required=True)
    p.add_argument("--page", type=int, default=1)
    p.add_argument("--clip", help="x0,y0,x1,y1 in PDF points")
    p.add_argument("--out-svg")
    p.add_argument("--out-json")
    p.add_argument("--title", default="")
    p.set_defaults(func=cmd_pdf_figure)

    p = sub.add_parser("scaffold", help="heuristic draft IR from materials")
    p.add_argument("--input", nargs="+", required=True)
    p.add_argument("--case")
    p.add_argument("--case-id")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_scaffold)

    p = sub.add_parser("check", help="validate an IR")
    p.add_argument("--ir", required=True)
    p.add_argument("--base-dir")
    p.add_argument("--json")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("build", help="render IR -> SVG + 300dpi PNG + PDF + result.json")
    p.add_argument("--ir", nargs="+", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--dpi", type=int, default=300)
    p.add_argument("--stem")
    p.add_argument("--case-id")
    p.add_argument("--case", help="optional case.json for output-contract binding")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("verify", help="re-verify existing exports")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("demo", help="render the bundled example IRs")
    p.add_argument("--out", required=True)
    p.add_argument("--dpi", type=int, default=300)
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("selftest", help="environment diagnostics")
    p.set_defaults(func=cmd_selftest)

    args = ap.parse_args(argv)
    svgkit.init_fonts()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
