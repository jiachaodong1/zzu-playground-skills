#!/usr/bin/env python3
"""Minimal invocation example for this skill (synthetic example, not an official case).

Usage:
  python3 scripts/quickstart.py --case examples/example_case.json \
      --out /tmp/ga-out --work /tmp/ga-work

It stages the example case into a temporary /input-like tree, runs the same
one-command pipeline used at evaluation time, and prints the resulting status.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def stage_case(case_src: Path, stage: Path) -> Path:
    case = json.loads(case_src.read_text(encoding="utf-8"))
    case_dir = case_src.parent
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "materials").mkdir(parents=True)
    staged = []
    for m in case.get("materials") or []:
        rel = m if isinstance(m, str) else (m.get("path") or "")
        src = (case_dir / rel).resolve()
        if not src.is_file():
            continue
        dst = stage / "materials" / src.name
        shutil.copyfile(src, dst)
        staged.append(f"materials/{src.name}")
    case["materials"] = staged
    task = case.get("task_file")
    task_src = (case_dir / task).resolve() if task else (case_dir / "task.md")
    if task_src.is_file():
        shutil.copyfile(task_src, stage / "task.md")
    (stage / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
    return case_src


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True)
    args = ap.parse_args()
    work = Path(args.work).resolve()
    stage = work / "quickstart_input"
    stage_case(Path(args.case).resolve(), stage)
    cmd = [sys.executable, str(HERE / "ga_run.py"), "--input", str(stage),
           "--work", str(work), "--out", str(Path(args.out).resolve()), "--stage", "all"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    result = {}
    rp = Path(args.out).resolve() / "result.json"
    if rp.is_file():
        result = json.loads(rp.read_text(encoding="utf-8"))
    print(json.dumps({"ok": p.returncode == 0 and result.get("status") in ("success", "partial"),
                      "rc": p.returncode, "status": result.get("status"),
                      "summary": result.get("summary"),
                      "artifacts": [a.get("path") for a in result.get("artifacts") or []],
                      "stderr_tail": (p.stderr or "")[-800:]},
                     ensure_ascii=False, indent=2))
    return 0 if p.returncode == 0 and result.get("status") in ("success", "partial") else 1


if __name__ == "__main__":
    sys.exit(main())
