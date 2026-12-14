#!/usr/bin/env python3
"""Self-test wrapper: runs the two synthetic examples end to end.

Exit 0 only when both cases produce deliverable artifacts with zero failing
checks. This is the test the packaging harness runs before submission.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="ga-selftest-"))
    cmd = [sys.executable, str(ROOT / "scripts" / "ga_selfcheck.py"), "--work", str(work)]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    payload = None
    try:
        payload = json.loads(p.stdout)
    except Exception:
        pass
    ok = bool(payload and payload.get("ok")) and p.returncode == 0
    print(json.dumps({"selftest_ok": ok, "rc": p.returncode,
                      "cases": [{"case": c.get("case"), "ok": c.get("ok"),
                                 "result_status": c.get("result_status")}
                                for c in (payload or {}).get("cases") or []],
                      "tail": (p.stdout or p.stderr or "")[-1200:]},
                     ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
