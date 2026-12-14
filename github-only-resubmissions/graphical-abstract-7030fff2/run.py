#!/usr/bin/env python3
"""Conventional root entrypoint for harnesses that look for run.py.

Forwards to scripts/ga_run.py; all arguments are compatible.

  python3 run.py --input /input --work /app/work --out /app/output --stage all
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", "--case", dest="input", default="/input")
    ap.add_argument("--task", default=None)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--stage", default="all",
                    choices=["all", "prepare", "build", "validate", "finalize"])
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--replan", action="store_true")
    args = ap.parse_args()
    cmd = [sys.executable, str(HERE / "scripts" / "ga_run.py"),
           "--input", str(args.input), "--work", str(args.work),
           "--out", str(args.out), "--stage", args.stage, "--dpi", str(args.dpi)]
    if args.task:
        cmd += ["--task", str(args.task)]
    if args.replan:
        cmd.append("--replan")
    return subprocess.call(cmd)


if __name__ == "__main__":
    sys.exit(main())
