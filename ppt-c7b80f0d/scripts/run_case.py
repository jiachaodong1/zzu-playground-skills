#!/usr/bin/env python3
"""One-command orchestrator for the paper-to-academic-deck skill.

Stages:
  prepare   inventory -> source extraction -> figure extraction -> time budget -> outline draft
  build     build_deck.py from <work>/deck_spec.json
  validate  validate_deck.py (with sources.json)
  finalize  finalize_deck.py -> result.json
  all       prepare, then build/validate/finalize if deck_spec.json exists

The agent still authors deck_spec.json (the semantic layer: claims, figures,
notes, sources). This script never invents scientific content.

Usage:
  run_case.py [--input /input] [--work /app/work] [--out /app/output]
              [--stage all|prepare|build|validate|finalize] [--dpi 150]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable


def sh(script, *args, cwd=None, timeout=900):
    cmd = [PY, str(HERE / script)] + [str(a) for a in args]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    ok = r.returncode == 0
    tail = (r.stdout or "").strip().splitlines()[-6:]
    if tail:
        print(f"[{script}] " + " | ".join(tail))
    if not ok:
        err = (r.stderr or r.stdout or "").strip().splitlines()[-8:]
        print(f"[{script}] FAILED rc={r.returncode}: " + " | ".join(err), file=sys.stderr)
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
                    choices=["all", "prepare", "build", "validate", "finalize"])
    ap.add_argument("--spec", default=None, help="default <work>/deck_spec.json")
    ap.add_argument("--dpi", type=int, default=150)
    args = ap.parse_args()

    case_path = Path(args.case) if args.case else Path(args.input) / "case.json"
    work = Path(args.work)
    out = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    spec = Path(args.spec) if args.spec else work / "deck_spec.json"
    status = {"stages": {}, "case": str(case_path), "work": str(work), "out": str(out)}

    def stage_prepare():
        if not case_path.is_file():
            print(f"ERROR: missing case file {case_path}", file=sys.stderr)
            return False
        inv = work / "inventory.json"
        ok = sh("inventory_case.py", "--case", case_path, "--out", inv)
        ok = sh("extract_sources.py", "--case", case_path, "--out", work / "sources.json") and ok
        ok = sh("extract_figures.py", "--case", case_path,
                "--sources", work / "sources.json", "--out", work / "figures") and ok
        meta = read_json(inv, {}) or {}
        duration = meta.get("duration_min")
        audience = meta.get("audience") or "academic audience"
        if duration:
            try:
                duration = float(duration)
            except Exception:
                duration = None
        if duration:
            sh("time_budget.py", "--duration", duration, "--audience", audience)
            sh("outline_paper.py", "--sources", work / "sources.json",
               "--out", work / "deck_outline.json", "--duration", duration,
               "--audience", audience)
        return ok

    def stage_build():
        if not spec.is_file():
            print(f"NEXT: author {spec} (schema/deck_spec.schema.json); "
                  f"then rerun --stage all. Sources: {work/'sources.json'}, "
                  f"figures: {work/'figures/figures_index.json'}.", file=sys.stderr)
            return False
        return sh("build_deck.py", "--spec", spec, "--out", out, "--dpi", args.dpi)

    def stage_validate():
        if not spec.is_file():
            print(f"ERROR: missing spec {spec}", file=sys.stderr)
            return False
        return sh("validate_deck.py", "--spec", spec, "--out", out,
                  "--sources", work / "sources.json", "--case", case_path)

    def stage_finalize():
        return sh("finalize_deck.py", "--case", case_path, "--work", work, "--out", out)

    want = args.stage
    ok = True
    if want in ("all", "prepare"):
        ok = stage_prepare() and ok
        status["stages"]["prepare"] = ok
    if want in ("all", "build"):
        ok = stage_build() and ok
        status["stages"]["build"] = ok
        if want == "all" and not spec.is_file():
            status["stages"]["awaiting_deck_spec"] = True
            (work / "run_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2))
            return 3
    if want in ("all", "validate"):
        ok = stage_validate() and ok
        status["stages"]["validate"] = ok
    if want in ("all", "finalize"):
        ok = stage_finalize() and ok
        status["stages"]["finalize"] = ok
    status["ok"] = ok
    (work / "run_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2))
    print(json.dumps({"ok": ok, "stages": status["stages"], "out": str(out)},
                     ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
