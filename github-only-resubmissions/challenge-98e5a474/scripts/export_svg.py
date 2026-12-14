#!/usr/bin/env python3
"""Export an arbitrary existing SVG to PNG (>= DPI) and PDF without altering it.

Used for source-preserving edit cases: the edited SVG keeps its original ids
and layers, and this script only rasterises/vectorises it for inspection.

Usage:
  export_svg.py --svg figure_edited.svg --out /app/output [--formats png,pdf]
                [--dpi 300] [--name figure_edited] [--bg white]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ensure_dir, now_utc_iso, sha256_file
from svg_chart import ensure_png_dpi


def svg_size(path):
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    w = h = None
    m = re.search(r'<svg[^>]*\bwidth="([0-9.]+)(px)?"', text)
    if m:
        w = float(m.group(1))
    m = re.search(r'<svg[^>]*\bheight="([0-9.]+)(px)?"', text)
    if m:
        h = float(m.group(1))
    if w is None or h is None:
        m = re.search(r'viewBox="[0-9.\-]+\s+[0-9.\-]+\s+([0-9.]+)\s+([0-9.]+)"', text)
        if m:
            w = w or float(m.group(1))
            h = h or float(m.group(2))
    return w, h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--svg", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--formats", default="png,pdf")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--name", default=None)
    ap.add_argument("--bg", default="white")
    args = ap.parse_args()

    src = Path(args.svg)
    if not src.is_file():
        print(json.dumps({"ok": False, "error": f"missing SVG: {src}"}, indent=2))
        return 2
    out = ensure_dir(args.out)
    formats = [x.strip().lower() for x in args.formats.split(",") if x.strip()]
    name = args.name or src.stem
    w, h = svg_size(src)
    warnings = []
    written = {}
    if "png" in formats:
        png = out / f"{name}.png"
        pw = int(round((w or 1200) / 100.0 * args.dpi))
        ph = int(round((h or 800) / 100.0 * args.dpi))
        ok = False
        try:
            import cairosvg
            cairosvg.svg2png(url=str(src), write_to=str(png), output_width=pw,
                             output_height=ph, background_color=args.bg)
            ok = png.is_file()
        except Exception as e:
            warnings.append(f"cairosvg PNG failed: {type(e).__name__}: {e}")
        if ok:
            ensure_png_dpi(png, args.dpi)
            written["png"] = str(png)
        else:
            warnings.append("PNG export unavailable (no cairosvg/rsvg/inkscape)")
    if "pdf" in formats:
        pdf = out / f"{name}.pdf"
        ok = False
        try:
            import cairosvg
            cairosvg.svg2pdf(url=str(src), write_to=str(pdf))
            ok = pdf.is_file()
        except Exception as e:
            warnings.append(f"cairosvg PDF failed: {type(e).__name__}: {e}")
        if ok:
            written["pdf"] = str(pdf)
        else:
            warnings.append("PDF export unavailable (no cairosvg/rsvg/inkscape)")
    report = {
        "created_at": now_utc_iso(),
        "source_svg": str(src.resolve()),
        "source_sha256": sha256_file(src),
        "source_px": [w, h],
        "dpi": args.dpi,
        "files": {k: {"path": Path(v).name, "bytes": os.path.getsize(v),
                      "sha256": sha256_file(v)} for k, v in written.items()},
        "warnings": warnings,
    }
    Path(out / "export_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": bool(written), "files": list(written),
                      "warnings": warnings}, ensure_ascii=False, indent=2))
    return 0 if written else 2


if __name__ == "__main__":
    sys.exit(main())
