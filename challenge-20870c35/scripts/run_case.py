#!/usr/bin/env python3
"""One-command orchestrator for the academic-deck skill.

Stages:
  prepare   inventory -> source extraction -> figure extraction -> template audit
            -> starting-deck audit -> time budget -> claim outline
  draft     build a complete draft deck_spec.json from the outline (real sources only)
  build     build_deck.py from <work>/deck_spec.json
  qa        render_qa.py (PDF/PNG export checks: pages, text coverage, fonts, images)
  validate  validate_deck.py (evidence, numbers, figures, template, contract)
  version   snapshot the built deck under <out>/versions/vNNN with a diff
  finalize  finalize_deck.py -> result.json
  all       prepare (+draft if no spec) -> build -> qa -> validate -> version -> finalize

The semantic layer (claims, narrative order, notes) is authored by the agent in
deck_spec.json. If the agent has not authored one, `all` uses the evidence-first
draft so a usable, traceable deck still exists.

Usage:
  run_case.py [--input /input] [--work /app/work] [--out /app/output]
              [--stage all|prepare|draft|build|qa|validate|version|finalize]
              [--reason "..."] [--dpi 150] [--no-libreoffice]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable


def sh(script, *args, cwd=None, timeout=900):
    cmd = [PY, str(HERE / script)] + [str(a) for a in args]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    ok = r.returncode == 0
    tail = (r.stdout or "").strip().splitlines()[-8:]
    if tail:
        print(f"[{script}] " + " | ".join(tail))
    if not ok:
        err = (r.stderr or r.stdout or "").strip().splitlines()[-10:]
        print(f"[{script}] rc={r.returncode}: " + " | ".join(err), file=sys.stderr)
    return ok


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--case", default=None, help="default <input>/case.json")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--stage", default="all",
                    choices=["all", "prepare", "draft", "build", "qa", "validate",
                             "version", "finalize"])
    ap.add_argument("--spec", default=None, help="default <work>/deck_spec.json")
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--reason", default="")
    ap.add_argument("--no-libreoffice", action="store_true")
    ap.add_argument("--no-auto-draft", action="store_true")
    args = ap.parse_args()

    case_path = Path(args.case) if args.case else Path(args.input) / "case.json"
    work = Path(args.work)
    out = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    spec = Path(args.spec) if args.spec else work / "deck_spec.json"
    status = {"stages": {}, "case": str(case_path), "work": str(work), "out": str(out)}

    inv = read_json(work / "inventory.json", {}) or {}

    def stage_prepare():
        if not case_path.is_file():
            print(f"ERROR: missing case file {case_path}", file=sys.stderr)
            return False
        ok = sh("inventory_case.py", "--case", case_path, "--out", work / "inventory.json")
        inv.update(read_json(work / "inventory.json", {}) or {})
        ok = sh("extract_sources.py", "--case", case_path, "--out", work / "sources.json") and ok
        ok = sh("extract_figures.py", "--case", case_path,
                "--sources", work / "sources.json", "--out", work / "figures") and ok
        tpl = (inv.get("template") or {}).get("path")
        if tpl:
            ok = sh("audit_deck.py", "--pptx", tpl, "--role", "template",
                    "--out", work / "template_audit.json") and ok
            if str((inv.get("template") or {}).get("mode")) in ("starter", "reuse", "edit", "adapt"):
                sh("audit_deck.py", "--pptx", tpl, "--role", "starting",
                   "--out", work / "starting_deck.json")
        duration = inv.get("duration_min") or 12
        audience = inv.get("audience") or "academic audience"
        try:
            duration = float(duration)
        except Exception:
            duration = 12.0
        sh("time_budget.py", "--duration", duration, "--audience", audience)
        sh("outline_paper.py", "--sources", work / "sources.json",
           "--out", work / "deck_outline.json", "--duration", duration,
           "--audience", audience)
        task_arg = ["--task", str(Path(args.input) / "task.md")] if (
            Path(args.input) / "task.md").is_file() else []
        ok = sh("plan_talk.py", "--case", case_path, *task_arg,
                "--work", work, "--out", work / "talk_plan.json") and ok
        return ok

    def stage_draft():
        if not (work / "deck_outline.json").is_file():
            print("ERROR: deck_outline.json missing; run --stage prepare", file=sys.stderr)
            return False
        return sh("draft_spec.py", "--case", case_path, "--work", work,
                  "--out", spec)

    def stage_build():
        if not spec.is_file():
            print(f"NEXT: author {spec} (schema/deck_spec.schema.json); "
                  f"then rerun --stage all. Sources: {work / 'sources.json'}, "
                  f"figures: {work / 'figures/figures_index.json'}.", file=sys.stderr)
            return False
        extra = ["--no-libreoffice"] if args.no_libreoffice else []
        ok = sh("build_deck.py", "--spec", spec, "--out", out, "--dpi", args.dpi, *extra)
        bspec = work / "backup_spec.json"
        if bspec.is_file():
            (out / "backup").mkdir(parents=True, exist_ok=True)
            ok = sh("build_deck.py", "--spec", bspec, "--out", out / "backup",
                    "--dpi", args.dpi, *extra) and ok
        return ok

    def stage_qa():
        extra = []
        if (out / "deck.pptx").is_file():
            extra += ["--pptx", out / "deck.pptx"]
        if (out / "deck.pdf").is_file():
            extra += ["--pdf", out / "deck.pdf"]
        ok = sh("render_qa.py", "--spec", spec, "--out", out, *extra)
        bspec = work / "backup_spec.json"
        if bspec.is_file() and (out / "backup" / "deck.pptx").is_file():
            bextra = ["--pptx", out / "backup" / "deck.pptx"]
            if (out / "backup" / "deck.pdf").is_file():
                bextra += ["--pdf", out / "backup" / "deck.pdf"]
            ok = sh("render_qa.py", "--spec", bspec, "--out", out / "backup",
                    *bextra) and ok
        return ok

    def stage_validate():
        if not spec.is_file():
            print(f"ERROR: missing spec {spec}", file=sys.stderr)
            return False
        bspec = work / "backup_spec.json"
        return sh("validate_deck.py", "--spec", spec, "--out", out,
                  "--sources", work / "sources.json", "--case", case_path,
                  "--template-audit", work / "template_audit.json",
                  "--starting-audit", work / "starting_deck.json",
                  "--work", work,
                  *(["--backup-spec", bspec] if bspec.is_file() else []))

    def stage_version():
        reason = args.reason or "build"
        return sh("version_deck.py", "--out", out, "--reason", reason)

    def stage_finalize():
        return sh("finalize_deck.py", "--case", case_path, "--work", work,
                  "--out", out, "--status", "auto")

    want = args.stage
    ok = True
    if want in ("all", "prepare"):
        ok = stage_prepare() and ok
        status["stages"]["prepare"] = ok
    if want in ("all", "draft") and not spec.is_file() and not args.no_auto_draft:
        d = stage_draft()
        status["stages"]["draft"] = d
        ok = ok and d
    if want in ("all", "build"):
        b = stage_build()
        status["stages"]["build"] = b
        ok = b and ok
        if want == "all" and not spec.is_file():
            status["stages"]["awaiting_deck_spec"] = True
            (work / "run_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2))
            return 3
    if want in ("all", "qa") and (out / "deck.pptx").is_file():
        q = stage_qa()
        status["stages"]["qa"] = q
        ok = q and ok
    if want in ("all", "validate"):
        v = stage_validate()
        status["stages"]["validate"] = v
        ok = v and ok
    if want in ("all", "version") and (out / "deck.pptx").is_file():
        sn = stage_version()
        status["stages"]["version"] = sn
        ok = sn and ok
    if want in ("all", "finalize"):
        f = stage_finalize()
        status["stages"]["finalize"] = f
        ok = f and ok
    status["ok"] = ok
    (work / "run_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps({"ok": ok, "stages": status["stages"], "out": str(out)},
                     ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
