#!/usr/bin/env python3
"""Conventional scripts/cli.py entrypoint; alias of ga_run.py.

Some harnesses look for `<skill>/scripts/cli.py ...`; the arguments are the
same as ga_run.py so either invocation produces identical artifacts.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ga_run  # noqa: E402

if __name__ == "__main__":
    sys.exit(ga_run.main())
