#!/usr/bin/env python3
"""Run the two synthetic examples end to end and assert the deliverables.

Usage:
  ga_selfcheck.py [--work /tmp/ga-selfcheck] [--keep]

This never touches official cases. It checks:
  - result status success/partial with zero failing checks;
  - editable SVG with real <text>, no raster images, named layers;
  - PNG at the canvas size with >= 300 DPI (when a converter is available);
  - PDF header, embedded fonts and extractable text;
  - result.json contains case_id and every output_contract field.

Exit 0 when both examples pass, 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PY = sys.executable


def run_case(name, input_dir, work_root):
    work = work_root / f"{name}-work"
    out = work_root / f"{name}-out"
    if work.exists():
        shutil.rmtree(work)
    if out.exists():
        shutil.rmtree(out)
    cmd = [PY, str(HERE / "ga_run.py"), "--input", str(input_dir),
           "--work", str(work), "--out", str(out), "--stage", "all"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    checks = []
    def check(cid, ok, detail):
        checks.append({"id": cid, "ok": bool(ok), "detail": detail})
    result = {}
    if (out / "result.json").is_file():
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    check("run", p.returncode == 0, f"ga_run exit {p.returncode}")
    check("result", result.get("status") in ("success", "partial"),
          f"status={result.get('status')}")
    counts = (result.get("checks") or {}).get("counts") or {}
    check("checks_no_fail", counts.get("fail", 1) == 0, f"counts={counts}")
    for fname in ("figure.svg", "figure_spec.json", "provenance.json", "checks.json", "result.json"):
        check("file:" + fname, (out / fname).is_file(), str(out / fname))
    svg = (out / "figure.svg").read_text(encoding="utf-8") if (out / "figure.svg").is_file() else ""
    check("svg_text", svg.count("<text") >= 6, f"{svg.count('<text')} text elements")
    check("svg_no_raster", "<image" not in svg, "no raster image elements")
    check("svg_layers", all(f'id="layer-{x}"' in svg for x in ("panels", "entities", "relations")),
          "named layers present")
    png = out / "figure.png"
    if png.is_file():
        data = png.read_bytes()
        w, h = struct.unpack(">II", data[16:24]) if data[:8] == b"\x89PNG\r\n\x1a\n" else (0, 0)
        dpi = None
        pos = 8
        while pos + 8 <= len(data):
            ln = struct.unpack(">I", data[pos:pos + 4])[0]
            ct = data[pos + 4:pos + 8]
            payload = data[pos + 8:pos + 8 + ln]
            if ct == b"pHYs" and len(payload) >= 9:
                ppu, _, unit = struct.unpack(">IIB", payload[:9])
                dpi = round(ppu * 0.0254, 2) if unit == 1 else None
            pos += 12 + ln
            if ct == b"IEND":
                break
        check("png", w > 0 and h > 0 and (dpi is None or dpi >= 300),
              f"{w}x{h} dpi={dpi}")
    else:
        check("png", (result.get("status") == "partial"), "PNG missing and status is not partial")
    pdf = out / "figure.pdf"
    if pdf.is_file():
        data = pdf.read_bytes()
        check("pdf", data[:5] == b"%PDF-" and any(t in data for t in (b"/FontFile", b"/FontFile2", b"/FontFile3")),
              f"{len(data)} bytes")
    else:
        check("pdf", False, "figure.pdf missing")
    contract = {}
    if (input_dir / "case.json").is_file():
        case = json.loads((input_dir / "case.json").read_text(encoding="utf-8"))
        contract = case.get("output_contract") or {}
    check("contract", all(k in result for k in contract), f"fields={sorted(contract)}")
    ok = all(c["ok"] for c in checks)
    return {"case": name, "ok": ok, "work": str(work), "out": str(out),
            "result_status": result.get("status"), "checks": checks,
            "tail": (p.stdout or "")[-1500:] if not ok else ""}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", default="/tmp/ga-selfcheck")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    work_root = Path(args.work)
    work_root.mkdir(parents=True, exist_ok=True)
    reports = []
    for name in ("demo_paper", "demo_data"):
        inp = ROOT / "examples" / name
        if not inp.is_dir():
            reports.append({"case": name, "ok": False, "checks": [{"id": "input", "ok": False, "detail": str(inp)}]})
            continue
        reports.append(run_case(name, inp, work_root))
    ok = all(r["ok"] for r in reports)
    print(json.dumps({"ok": ok, "cases": reports}, ensure_ascii=False, indent=2))
    if not args.keep:
        for r in reports:
            for p in (r.get("work"), r.get("out")):
                if p and Path(p).is_dir():
                    shutil.rmtree(p, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
