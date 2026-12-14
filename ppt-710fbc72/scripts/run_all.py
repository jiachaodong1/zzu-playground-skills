#!/usr/bin/env python3
"""End-to-end driver: inputs -> template profile -> source index -> plan -> build ->
render -> audit -> evidence map -> result.json.

It is deterministic and does not call an LLM. The agent (or a user) must supply a
content plan for the paper path; the starting-deck path can generate one
automatically. Every step's command, return code and stderr is recorded.

Usage:
  python3 run_all.py --input /input --output /app/output --work /app/work \
      --plan /app/work/plan.json [--template t.pptx] [--starting-deck old.pptx]
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deckkit as dk

HERE = Path(__file__).resolve().parent


def call(script, args, env=None):
    cmd = [sys.executable, str(HERE / script)] + [str(a) for a in args]
    rec = dk.run(cmd, timeout=600, env=env)
    rec["script"] = script
    return rec


def discover_case_id(input_dir, case_json):
    if case_json:
        for key in ("case_id", "id", "caseId"):
            if case_json.get(key):
                return str(case_json[key])
    return Path(input_dir).resolve().name or "case"


def write_notes_md(out, plan, manifest):
    """Write the speaker script as a standalone, reviewable Markdown file."""
    lines = [f"# Speaker notes — {plan.get('case_id')}", ""]
    meta = plan.get("meta") or {}
    lines.append(f"Audience: {meta.get('audience') or 'not specified'} · "
                 f"Duration: {meta.get('duration_min') or 'not specified'} min · "
                 f"Slides: {len(manifest.get('slides', []))}")
    lines += ["", "Each slide: claim → talk track → evidence locators. "
              "The talk track is the `[Speaker notes]` block; it is written not to "
              "repeat the slide body.", ""]
    plan_slides = plan.get("slides") or []
    for rec in manifest.get("slides", []):
        pi = rec.get("plan_index")
        ps = plan_slides[pi - 1] if isinstance(pi, int) and 0 < pi <= len(plan_slides) else {}
        lines.append(f"## Slide {rec.get('slide_index')} — {rec.get('title', '')}")
        lines.append("")
        lines.append(f"- Role: `{rec.get('role')}` · layout: `{rec.get('layout')}`")
        if ps.get("takeaway"):
            lines.append(f"- On-slide conclusion: {ps['takeaway']}")
        notes = rec.get("notes") or ps.get("notes") or ""
        talk = notes
        try:
            sys.path.insert(0, str(HERE))
            import quality as ql
            talk, _take, _ev = ql.split_notes(notes)
        except Exception:
            pass
        if talk:
            lines.append("")
            lines.append(talk)
        evs = ps.get("evidence") or rec.get("evidence") or []
        if evs:
            lines.append("")
            lines.append("Evidence:")
            for ev in evs:
                if isinstance(ev, dict):
                    lines.append(f"- `{ev.get('ref', '')}` — {ev.get('quote', '')}")
                else:
                    lines.append(f"- {ev}")
        if ps.get("figure"):
            f = ps["figure"]
            lines.append(f"- Figure: {f.get('number', '')} · {f.get('ref', '')} · "
                         f"{str(f.get('caption', ''))[:200]}")
        lines.append("")
    path = Path(out) / "notes.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def apply_contract_outputs(out, contract):
    """Honour output_contract filenames by copying the artifact to that name."""
    import shutil as _sh
    out = Path(out)

    def pick(key):
        import re as _re
        k = _re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")
        # Exact semantic keys take precedence over filename-like substrings.  In
        # particular, requested_manifest must never be classified as a slide deck
        # merely because the key contains "requested" or a generic slide alias.
        exact = {
            "editable_source": ("deck.pptx", False),
            "pptx": ("deck.pptx", False), "deck": ("deck.pptx", False),
            "deck_pptx": ("deck.pptx", False),
            "presentation": ("deck.pptx", False),
            "presentation_file": ("deck.pptx", False),
            "export_artifact": ("deck.pdf", False), "pdf": ("deck.pdf", False),
            "deck_pdf": ("deck.pdf", False), "rendered_pdf": ("deck.pdf", False),
            "preview": ("previews", True), "previews": ("previews", True),
            "previews_dir": ("previews", True), "png_previews": ("previews", True),
            "evidence": ("evidence_map.json", False),
            "evidence_map": ("evidence_map.json", False),
            "content_map": ("evidence_map.json", False),
            "source_map": ("evidence_map.json", False),
            "notes": ("notes.md", False), "speaker_notes": ("notes.md", False),
            "notes_md": ("notes.md", False), "script": ("notes.md", False),
            "audit": ("audit.json", False), "audit_json": ("audit.json", False),
            "compliance_checks": ("audit.json", False),
            "plan": ("plan.json", False), "content_plan": ("plan.json", False),
            "outline": ("plan.json", False),
            "manifest": ("slide_manifest.json", False),
            "slide_manifest": ("slide_manifest.json", False),
            "requested_manifest": ("slide_manifest.json", False),
            "versions": ("versions", True), "version_history": ("versions", True),
            "diff": ("versions", True),
        }
        if k in exact:
            name, is_dir = exact[k]
            return out / name, is_dir
        # Conservative compatibility for additional case-specific aliases.  The
        # most specific artifact classes are tested before generic slide/deck.
        if "manifest" in k:
            return out / "slide_manifest.json", False
        if "evidence" in k or "content_map" in k or "source_map" in k:
            return out / "evidence_map.json", False
        if "compliance" in k or "audit" in k or "check" in k:
            return out / "audit.json", False
        if "preview" in k or "png" in k:
            return out / "previews", True
        if "plan" in k or "outline" in k:
            return out / "plan.json", False
        if "notes" in k or "script" in k:
            return out / "notes.md", False
        if "version" in k or "diff" in k:
            return out / "versions", True
        if "pptx" in k or "deck" in k or "presentation" in k or "slide" in k:
            return out / "deck.pptx", False
        if "pdf" in k or "export" in k:
            return out / "deck.pdf", False
        return None, False

    made = []
    if not isinstance(contract, dict):
        return made
    for key, value in contract.items():
        if not isinstance(value, str) or not value.strip():
            continue
        src, is_dir = pick(key)
        if src is None or not Path(src).exists():
            continue
        rel = value.strip().lstrip("/\\")
        dest = (out / rel).resolve()
        try:
            dest.relative_to(out.resolve())
        except ValueError:
            made.append({"contract_key": key, "requested": value,
                         "status": "skipped: path escapes output directory"})
            continue
        if dest == Path(src).resolve():
            made.append({"contract_key": key, "requested": value,
                         "status": "already at contract path"})
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if is_dir and Path(src).is_dir():
                if dest.exists():
                    _sh.rmtree(dest)
                _sh.copytree(src, dest)
            else:
                _sh.copy2(src, dest)
            made.append({"contract_key": key, "requested": value,
                         "source": str(src), "status": "copied",
                         "bytes": dest.stat().st_size if dest.is_file() else None})
        except Exception as e:
            made.append({"contract_key": key, "requested": value,
                         "status": f"failed: {e}"})
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--plan", default=None)
    ap.add_argument("--template", default=None)
    ap.add_argument("--starting-deck", default=None)
    ap.add_argument("--source-index", default=None)
    ap.add_argument("--soffice", default=None)
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--skip-render", action="store_true")
    ap.add_argument("--version-note", default="build")
    ap.add_argument("--no-version", action="store_true")
    args = ap.parse_args()
    out = Path(args.output)
    work = Path(args.work)
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if args.soffice:
        env["PPTX_SOFFICE"] = args.soffice
    steps = []
    warnings = []

    # 1. discovery
    rec = call("discover_inputs.py", ["--input", args.input,
                                      "--out", work / "inputs.json",
                                      "--case-id", args.case_id or ""])
    steps.append(rec)
    inputs = dk.jload(work / "inputs.json", {}) or {}
    case_json = inputs.get("case_json") or {}
    constraints = inputs.get("constraints") or {}
    case_id = args.case_id or discover_case_id(args.input, case_json)
    if rec["returncode"] != 0:
        warnings.append("input discovery failed; see inputs.json/logs")

    template = args.template
    if not template and inputs.get("template"):
        template = inputs["template"]["path"]
    starting = args.starting_deck
    if not starting and inputs.get("starting_deck"):
        starting = inputs["starting_deck"]["path"]
    if not template and starting:
        template = starting
        warnings.append("no template identified; using the starting deck's layouts "
                        "as the target template")
    template_synthesized = False
    if not template:
        # No template in the case: build on a clean default Office master so a
        # usable deck is still produced, and record the synthesis as a limitation.
        from pptx import Presentation as _P
        default_tpl = work / "default_template.pptx"
        _P().save(str(default_tpl))
        template = str(default_tpl)
        template_synthesized = True
        warnings.append("no .pptx template found: synthesized a clean default "
                        "Office theme; record as partial, not template-compliant")

    # 2. template profile
    steps.append(call("template_introspect.py",
                      ["--template", template, "--out", work / "template_profile.json",
                       "--md-out", work / "template_profile.md"]))

    # 3. source index
    sources = [p["path"] for p in inputs.get("pdfs", [])]
    for t in inputs.get("texts", []):
        name = Path(t["path"]).name.lower()
        if name in ("task.md", "case.json", "readme.md", "instructions.md"):
            continue
        if Path(t["path"]).suffix.lower() in (".md", ".tex", ".txt", ".docx", ".csv"):
            sources.append(t["path"])
    if args.source_index:
        si_path = Path(args.source_index)
        steps.append({"script": "source_index.py", "returncode": 0,
                      "stdout": "using supplied source index", "stderr": ""})
    else:
        si_path = work / "source_index.json"
        si_args = ["--input", args.input, "--out", si_path,
                   "--text-out", work / "source_text.md",
                   "--figures-dir", work / "figures", "--case-id", case_id]
        if sources:
            si_args += ["--sources"] + sources
            steps.append(call("source_index.py", si_args))
        else:
            dk.jdump(si_path, {"case_id": case_id, "sources": [],
                               "caption_count": 0, "figure_count": 0,
                               "note": "no source documents found in the input"})
            steps.append({"script": "source_index.py", "returncode": 0,
                          "stdout": "no source documents; wrote empty index",
                          "stderr": ""})

    # 4. plan
    plan_path = Path(args.plan) if args.plan else (work / "plan.json")
    if args.plan and Path(args.plan).exists():
        dk.jdump(work / "plan.used.json", dk.jload(args.plan))
    elif plan_path.exists() and not args.plan:
        pass
    elif starting:
        steps.append(call("deck_to_plan.py",
                          ["--deck", starting, "--out", plan_path,
                           "--images-dir", work / "deck_images",
                           "--case-id", case_id]))
    else:
        # No authored plan and no starting deck: write an extractive, source-located
        # draft so the pipeline always yields a deck. The agent can then edit
        # plan.json and re-run; auto_plan never invents text.
        auto_args = ["--input", args.input, "--inputs", work / "inputs.json",
                     "--source-index", si_path, "--out", plan_path,
                     "--case-id", case_id]
        if constraints.get("slide_count"):
            auto_args += ["--max-slides", constraints["slide_count"]]
        steps.append(call("auto_plan.py", auto_args))
        if plan_path.exists():
            warnings.append("no authored plan: built from auto_plan.py extractive "
                            "draft; review claims and figures against the source")
        else:
            result = {"case_id": case_id, "status": "failed", "summary":
                      "No content plan and auto_plan produced none. Author "
                      "work/plan.json from the indexed source "
                      "(see references/content-plan.md) or pass --plan.",
                      "steps": steps, "warnings": warnings,
                      "source_index": str(si_path)}
            dk.jdump(out / "result.json", result)
            print("failed: no plan (see references/content-plan.md)", file=sys.stderr)
            sys.exit(1)

    # 4a. merge case/task constraints into plan.meta only where the plan is silent
    plan_obj = dk.jload(plan_path, None)
    if isinstance(plan_obj, dict):
        meta = plan_obj.setdefault("meta", {})
        merged = []
        if (constraints.get("slide_count") and
                (not meta.get("slide_count") or meta.get("source_kind") == "auto_draft")):
            meta["slide_count"] = constraints["slide_count"]
            merged.append("slide_count")
        if constraints.get("audience") and not meta.get("audience"):
            meta["audience"] = constraints["audience"]
            merged.append("audience")
        if constraints.get("duration_min") and not meta.get("duration_min"):
            meta["duration_min"] = constraints["duration_min"]
            merged.append("duration_min")
        if constraints.get("language") and not meta.get("language"):
            meta["language"] = constraints["language"]
            merged.append("language")
        if merged:
            norm_plan = work / "plan.normalized.json"
            dk.jdump(norm_plan, plan_obj)
            plan_path = norm_plan
            warnings.append("plan.meta filled from case constraints: " + ", ".join(merged))

    # 4b. resolve figure/image paths relative to the input directory (case
    #     materials often reference "figures/fig1.png"); record any rewrite.
    path_resolutions = []
    plan_obj = dk.jload(plan_path, None)
    if isinstance(plan_obj, dict):
        for si, s in enumerate(plan_obj.get("slides", []), start=1):
            figs = []
            if isinstance(s.get("figure"), dict):
                figs.append(s["figure"])
            for im in s.get("images") or []:
                if isinstance(im, dict):
                    figs.append(im)
            for fig in figs:
                pth = fig.get("path")
                if not pth:
                    continue
                pp = Path(pth)
                if pp.exists():
                    if not pp.is_absolute():
                        fig["path"] = str(pp.resolve())
                        path_resolutions.append({"slide": si, "from": pth,
                                                 "to": fig["path"]})
                    continue
                cand = Path(args.input) / pth
                if cand.exists():
                    fig["path"] = str(cand.resolve())
                    path_resolutions.append({"slide": si, "from": pth,
                                             "to": fig["path"]})
                else:
                    path_resolutions.append({"slide": si, "from": pth,
                                             "to": None,
                                             "status": "not_found"})
        if path_resolutions:
            resolved_plan = work / "plan.resolved.json"
            dk.jdump(resolved_plan, plan_obj)
            plan_path = resolved_plan

    # 5. build
    starter_mode = bool(starting and Path(starting).resolve() == Path(template).resolve())
    build_args = ["--template", template, "--plan", plan_path,
                  "--output", out / "deck.pptx", "--work", work,
                  "--manifest", work / "slide_manifest.json",
                  "--log", work / "build_log.json"]
    if starter_mode:
        build_args += ["--starter", starting]
    build = call("build_deck.py", build_args)
    steps.append(build)
    deck_exists = (out / "deck.pptx").exists()

    # 6. render
    render_ok = False
    if deck_exists and not args.skip_render:
        render = call("render_export.py",
                      ["--pptx", out / "deck.pptx", "--outdir", out,
                       "--work", work, "--plan", plan_path,
                       "--manifest", work / "slide_manifest.json",
                       "--out", work / "render_report.json"])
        steps.append(render)
        render_ok = render["returncode"] == 0
    else:
        steps.append({"script": "render_export.py", "returncode": 124,
                      "stdout": "", "stderr": "skipped"})
        warnings.append("export rendering skipped; PPTX is not export-verified")

    # 7. audit
    if deck_exists:
        audit = call("audit_deck.py",
                     ["--pptx", out / "deck.pptx", "--template", template,
                      "--plan", plan_path, "--manifest", work / "slide_manifest.json",
                      "--build-log", work / "build_log.json",
                      "--source-index", si_path,
                      "--render-report", work / "render_report.json",
                      "--out", work / "audit.json", "--md-out", work / "audit.md",
                      "--work", work])
    else:
        audit = {"script": "audit_deck.py", "returncode": 1,
                 "stdout": "", "stderr": "skipped: deck.pptx missing"}
    steps.append(audit)
    audit_obj = dk.jload(work / "audit.json", {}) or {}
    # dedicated inheritance + font evidence files (reviewable on their own)
    inheritance = audit_obj.get("inheritance") or {}
    dk.jdump(out / "inheritance.json", inheritance)
    render_now = dk.jload(work / "render_report.json", {}) or {}
    font_report = {
        "case_id": case_id,
        "gates": {k: (audit_obj.get("gates", {}) or {}).get(k)
                  for k in ("theme_preserved", "font_substitution")},
        "pptx_font_inventory": (render_now or {}).get("font_inventory", []),
        "pdf_fonts": (render_now or {}).get("fonts", []),
        "substitutions": (render_now or {}).get("font_substitutions")
                         or (render_now or {}).get("substitutions", []),
        "per_slide": [{"slide": rec.get("slide"), "fonts": rec.get("fonts"),
                       "replacement_chars": rec.get("replacement_chars")}
                      for rec in (render_now or {}).get("per_slide", []) or []],
        "note": "The PPTX keeps the template/theme fonts. The PDF font list is "
                "read back and every substitution is listed here; text loss / "
                "replacement glyphs fail the font_substitution gate.",
    }
    dk.jdump(out / "font_report.json", font_report)
    overflow_report = {
        "case_id": case_id,
        "gate": (audit_obj.get("gates", {}) or {}).get("overflow_render"),
        "per_slide": [{"slide": rec.get("slide"),
                       "shape_boxes_checked": len(rec.get("text_bbox_checks") or []),
                       "bbox_overflows": rec.get("bbox_overflows", []),
                       "pictures": rec.get("pictures", [])}
                      for rec in (render_now or {}).get("per_slide", []) or []],
        "note": "Per-shape text bboxes from the exported PDF compared with the "
                "saved PPTX shape rectangles; picture aspect ratios compared with "
                "intrinsic pixels.",
    }
    dk.jdump(out / "overflow_report.json", overflow_report)

    # 8. evidence map
    if not (work / "slide_manifest.json").exists():
        dk.jdump(work / "slide_manifest.json", {"slides": [], "slide_count": 0})
    steps.append(call("make_evidence.py",
                      ["--plan", plan_path, "--manifest", work / "slide_manifest.json",
                       "--source-index", si_path, "--audit", work / "audit.json",
                       "--out", work / "evidence_map.json",
                       "--md-out", work / "evidence_map.md"]))
    notes_path = write_notes_md(out, dk.jload(plan_path, {}) or {},
                                dk.jload(work / "slide_manifest.json", {}) or {})

    # 9. copy evidence/version artifacts next to the deck
    for name in ("evidence_map.json", "evidence_map.md", "audit.json", "audit.md",
                 "build_log.json", "slide_manifest.json", "render_report.json",
                 "source_index.json", "source_text.md", "template_profile.json",
                 "template_profile.md", "inputs.json", "inheritance.json",
                 "font_report.json", "overflow_report.json"):
        srcf = work / name
        if srcf.exists():
            (out / name).write_bytes(srcf.read_bytes())
    if plan_path.exists():
        (out / "plan.json").write_bytes(plan_path.read_bytes())
    import shutil as _shutil
    for sub in ("figures", "deck_images"):
        srcd = work / sub
        if srcd.exists() and any(srcd.iterdir()):
            dstd = out / sub
            if dstd.exists():
                _shutil.rmtree(dstd)
            _shutil.copytree(srcd, dstd)

    # 10. assemble result
    manifest = dk.jload(work / "slide_manifest.json", {}) or {}
    build_log = dk.jload(work / "build_log.json", {}) or {}
    render = dk.jload(work / "render_report.json", {}) or {}
    evidence = dk.jload(work / "evidence_map.json", {}) or {}
    gates = audit_obj.get("gates", {})
    fail_gates = [k for k, v in gates.items() if v.get("status") == "fail"]
    warn_gates = [k for k, v in gates.items() if v.get("status") == "warn"]
    status = "success"
    if not deck_exists:
        status = "failed"
    elif fail_gates or render.get("status") == "failed":
        status = "partial"
    elif warn_gates or warnings or (audit_obj.get("counts", {}).get("warnings", 0) > 0):
        status = "partial"
    deck_info = {"slide_count": manifest.get("slide_count"),
                 "slides": [{"index": s.get("slide_index"), "title": s.get("title"),
                             "role": s.get("role"), "layout": s.get("layout")}
                            for s in manifest.get("slides", [])],
                 "layouts_used": sorted({s.get("layout") for s in manifest.get("slides", [])}),
                 "continuation_slides": build_log.get("continuation_slides", 0)}
    artifacts = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name != "result.json":
            artifacts.append({"path": str(p.relative_to(out)),
                              "bytes": p.stat().st_size,
                              "sha256": dk.sha256_file(p)})
    result = {
        "case_id": case_id,
        "status": status,
        "summary": (f"{deck_info['slide_count']} slides built from "
                    f"{len(manifest.get('slides', []))} plan slides; "
                    f"audit {audit_obj.get('status', 'not_run')}; "
                    f"export {render.get('status', 'not_run')}."),
        "inputs": {"input_dir": args.input, "template": template,
                   "template_synthesized": template_synthesized,
                   "starting_deck": starting, "sources": sources,
                   "constraints": constraints,
                   "case_json": inputs.get("case_json")},
        "outputs": {"pptx": str(out / "deck.pptx"),
                    "pdf": render.get("pdf"),
                    "previews_dir": render.get("previews_dir"),
                    "notes_md": str(notes_path),
                    "evidence_map_json": str(out / "evidence_map.json"),
                    "evidence_map_md": str(out / "evidence_map.md"),
                    "audit_json": str(out / "audit.json"),
                    "build_log": str(out / "build_log.json"),
                    "render_report": str(out / "render_report.json"),
                    "inheritance": str(out / "inheritance.json"),
                    "font_report": str(out / "font_report.json"),
                    "overflow_report": str(out / "overflow_report.json"),
                    "source_index": str(out / "source_index.json"),
                    "template_profile": str(out / "template_profile.json"),
                    "result_json": str(out / "result.json")},
        "deck": deck_info,
        "checks": {"gates": gates, "audit_status": audit_obj.get("status"),
                   "errors": audit_obj.get("counts", {}).get("errors"),
                   "warnings": audit_obj.get("counts", {}).get("warnings"),
                   "render_status": render.get("status"),
                   "renderer": render.get("renderer"),
                   "render_pages": render.get("page_count"),
                   "font_substitutions": render.get("substitutions", []),
                   "font_inventory": render.get("font_inventory", []),
                   "font_substitution_gate": gates.get("font_substitution"),
                   "master_layout_chain_gate": gates.get("master_layout_chain"),
                   "overflow_render_gate": gates.get("overflow_render"),
                   "inheritance": {"slides": inheritance.get("slides", []),
                                   "extra_layout_parts": inheritance.get("extra_layout_parts"),
                                   "missing_layout_parts": inheritance.get("missing_layout_parts"),
                                   "template": inheritance.get("template"),
                                   "output": inheritance.get("output")},
                   "bbox_overflows": [
                       {"slide": rec.get("slide"), "overflows": rec.get("bbox_overflows")}
                       for rec in (render or {}).get("per_slide", []) or []
                       if rec.get("bbox_overflows")],
                   "per_slide": (audit_obj.get("slide_quality") or {}).get("per_slide", []),
                   "slide_quality_summary":
                       (audit_obj.get("slide_quality") or {}).get("summary", {})},
        "evidence": {"slide_count": evidence.get("slide_count"),
                     "unresolved_locators": evidence.get("unresolved_locators"),
                     "status": evidence.get("evidence_status")},
        "sources": [{"path": p, "sha256": dk.sha256_file(p)}
                    for p in sources if Path(p).exists()],
        "uncertainties": list(dict.fromkeys(
            (inputs.get("warnings") or []) + warnings +
            [s.get("message") for s in build_log.get("warnings", [])][:20] +
            [f"{f['area']}: {f['message']}" for f in audit_obj.get("findings", [])
             if f.get("severity") in ("error", "warn")][:30])),
        "changes": {"plan_path_resolutions": path_resolutions,
                    "build_decisions": build_log.get("decisions", []),
                    "removed_template_slides": build_log.get("removed_template_slides"),
                    "theme_unchanged": build_log.get("theme_unchanged")},
        "deviations": [
            {"slide": f.get("slide"), "area": f.get("area"),
             "severity": f.get("severity"), "message": f.get("message"),
             "evidence": f.get("evidence")}
            for f in audit_obj.get("findings", [])
            if f.get("severity") in ("error", "warn")],
        "artifacts": artifacts,
        "steps": [{"script": s.get("script"), "returncode": s.get("returncode"),
                   "stderr_tail": (s.get("stderr") or "")[-800:]} for s in steps],
        "limitations": [],
    }
    if not render_ok:
        result["limitations"].append("PPTX not export-verified in this environment")
    if render.get("status") == "degraded":
        result["limitations"].append(
            "LibreOffice/Impress was unavailable: PDF/PNG come from the bundled "
            "pymupdf fallback renderer and are approximate; re-run with the "
            "office-renderer for delivery")
    if template_synthesized:
        result["limitations"].append(
            "no template was supplied: a clean default Office theme was synthesized; "
            "this deck is not template-compliant")
    if not evidence.get("source_index_used"):
        result["limitations"].append("no source index: evidence locators unverified")
    contract = ((inputs.get("case_json") or {}).get("output_contract")
                or constraints.get("output_contract"))
    exceptions = []
    if template_synthesized:
        exceptions.append({"kind": "template_synthesized",
                           "detail": "no .pptx template was supplied"})
    if render.get("status") == "degraded":
        exceptions.append({"kind": "export_degraded",
                           "detail": "LibreOffice/Impress unavailable; approximate "
                                     "pymupdf fallback PDF/PNG produced"})
    if render.get("status") == "failed":
        exceptions.append({"kind": "export_failed",
                           "detail": "PPTX kept; PDF export not verified"})
    for sub in render.get("substitutions") or []:
        exceptions.append({"kind": "font_substitution",
                           "detail": f"{sub.get('role')}: {sub.get('family')}"})
    if not evidence.get("source_index_used"):
        exceptions.append({"kind": "no_source_index",
                           "detail": "evidence locators could not be verified"})
    result["exceptions"] = exceptions
    if contract is not None:
        result["output_contract_source"] = contract
        if isinstance(contract, dict):
            for k, v in contract.items():
                result.setdefault(k, v)
            result["contract_outputs"] = apply_contract_outputs(out, contract)
            requested = {str(k).lower() for k in contract.keys()}
        else:
            # materialise every requested field name, even when this Skill has
            # no matching value: an explicit null is honest, a missing key is not.
            for k in contract:
                if isinstance(k, str) and k not in result:
                    result[k] = None
            result["output_contract_fields"] = [k for k in contract if isinstance(k, str)]
            requested = {str(k).lower() for k in contract if isinstance(k, str)}
        # standard deliverable names used by the fixed cases
        if "editable_source" in requested:
            result["editable_source"] = str(out / "deck.pptx")
        if "export_artifact" in requested:
            result["export_artifact"] = str(out / "deck.pdf")
        if "content_map" in requested:
            result["content_map"] = str(out / "evidence_map.json")
        if "compliance_checks" in requested:
            result["compliance_checks"] = str(out / "audit.json")
        if "exceptions" in requested:
            result["exceptions"] = exceptions
        if "notes" in requested:
            result["notes"] = str(notes_path)
        if "previews" in requested:
            result["previews"] = str(render.get("previews_dir"))
        if "versions" in requested:
            result.setdefault("versions_path", "versions/index.json")
    dk.jdump(out / "result.json", result)
    if not args.no_version and deck_exists:
        sys.path.insert(0, str(HERE))
        import version_deck
        vdir = version_deck.snapshot(out, work, note=args.version_note)
        index = dk.jload(out / "versions" / "index.json", {}) or {}
        result["versions"] = {
            "current": index.get("current"),
            "count": len(index.get("versions", [])),
            "index": "versions/index.json",
            "snapshot": str(Path(vdir).relative_to(out)),
            "diff_from_prev": str(Path(vdir).relative_to(out) / "diff_from_prev.json"),
        }
        dk.jdump(out / "result.json", result)
    print(f"status={status} slides={deck_info['slide_count']} "
          f"audit={audit_obj.get('status')} render={render.get('status')} -> "
          f"{out / 'result.json'}")
    if status == "failed":
        sys.exit(1)


if __name__ == "__main__":
    main()
