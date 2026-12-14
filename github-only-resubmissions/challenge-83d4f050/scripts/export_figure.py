#!/usr/bin/env python3
"""Export an editable SVG to PNG (>=300 DPI) and vector PDF, with fallbacks.

Backend order:
  PNG: cairosvg -> rsvg-convert -> inkscape -> chromium -> PyMuPDF (via PDF) -> pdftoppm
  PDF: cairosvg -> rsvg-convert -> inkscape -> PyMuPDF (SVG document -> PDF)

Usage:
  export_figure.py --svg figure.svg --out OUTDIR [--formats png,pdf] [--dpi 300]
                   [--basename figure] [--width 1500 --height 950]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import ensure_dir, now_utc_iso, sha256_file, write_json


def png_set_dpi(path, dpi):
    try:
        data = bytearray(Path(path).read_bytes())
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return False
        pos = 8
        chunks = []
        while pos + 8 <= len(data):
            length = struct.unpack(">I", data[pos:pos + 4])[0]
            ctype = bytes(data[pos + 4:pos + 8])
            payload = bytes(data[pos + 8:pos + 8 + length])
            chunks.append((ctype, payload))
            pos += 12 + length
            if ctype == b"IEND":
                break
        ppu = int(round(dpi / 0.0254))
        phys = struct.pack(">IIB", ppu, ppu, 1)
        out = bytearray(b"\x89PNG\r\n\x1a\n")
        inserted = False
        for ctype, payload in chunks:
            if ctype == b"pHYs":
                payload = phys
            out += struct.pack(">I", len(payload)) + ctype + payload
            out += struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)
            if ctype == b"IHDR" and not inserted:
                out += struct.pack(">I", len(phys)) + b"pHYs" + phys
                out += struct.pack(">I", zlib.crc32(b"pHYs" + phys) & 0xFFFFFFFF)
                inserted = True
        Path(path).write_bytes(bytes(out))
        return True
    except Exception:
        return False


def run(cmd, timeout=240):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stderr or r.stdout or "")[:500]
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def svg_size(svg_path):
    try:
        from lxml import etree
        root = etree.parse(str(svg_path)).getroot()
        w = root.get("width"); h = root.get("height")
        if w and h:
            return float(str(w).replace("px", "")), float(str(h).replace("px", ""))
        vb = root.get("viewBox", "")
        parts = [float(x) for x in vb.replace(",", " ").split()]
        if len(parts) == 4:
            return parts[2], parts[3]
    except Exception:
        pass
    return 1500.0, 950.0


def svg_stats(svg_path):
    txt = Path(svg_path).read_text(encoding="utf-8", errors="replace")
    return {
        "text_elements": txt.count("<text"),
        "image_elements": txt.count("<image"),
        "g_elements": txt.count("<g "),
        "bytes": os.path.getsize(svg_path),
    }


def export_png(svg_path, out_png, dpi, W, H):
    notes = []
    target_w = max(1, int(round(W / 100.0 * dpi)))
    target_h = max(1, int(round(H / 100.0 * dpi)))
    try:
        import cairosvg  # type: ignore
        cairosvg.svg2png(url=str(svg_path), write_to=str(out_png),
                         output_width=target_w, output_height=target_h)
        if out_png.exists() and out_png.stat().st_size > 0:
            png_set_dpi(out_png, dpi)
            return True, "cairosvg", notes
    except Exception as e:
        notes.append(f"cairosvg png: {type(e).__name__}: {e}")
    if shutil.which("rsvg-convert"):
        ok, msg = run(["rsvg-convert", "-w", str(target_w), "-h", str(target_h),
                       "-o", str(out_png), str(svg_path)])
        if ok and out_png.exists():
            png_set_dpi(out_png, dpi); return True, "rsvg-convert", notes
        notes.append("rsvg-convert png failed: " + msg)
    if shutil.which("inkscape"):
        ok, msg = run(["inkscape", str(svg_path), "--export-type=png",
                       f"--export-filename={out_png}", f"--export-width={target_w}"])
        if ok and out_png.exists():
            png_set_dpi(out_png, dpi); return True, "inkscape", notes
        notes.append("inkscape png failed: " + msg)
    for browser in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        if shutil.which(browser):
            ok, msg = run([browser, "--headless", "--disable-gpu", "--no-sandbox",
                           f"--screenshot={out_png}", f"--window-size={int(W)},{int(H)}",
                           f"--force-device-scale-factor={dpi/96.0:.3f}",
                           f"file://{svg_path}"])
            if ok and out_png.exists():
                png_set_dpi(out_png, dpi); return True, browser, notes
            notes.append(f"{browser} png failed: " + msg)
    # last resort: PyMuPDF opens SVG and renders a pixmap directly
    try:
        import pymupdf as fitz  # type: ignore
        doc = fitz.open(str(svg_path))
        zoom = dpi / 72.0
        pix = doc[0].get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        pix.save(str(out_png))
        if out_png.exists() and out_png.stat().st_size > 0:
            png_set_dpi(out_png, dpi)
            return True, "pymupdf", notes
    except Exception as e:
        notes.append(f"pymupdf png: {type(e).__name__}: {e}")
    return False, None, notes


def export_pdf(svg_path, out_pdf, W, H):
    notes = []
    try:
        import cairosvg  # type: ignore
        cairosvg.svg2pdf(url=str(svg_path), write_to=str(out_pdf))
        if out_pdf.exists() and out_pdf.stat().st_size > 0:
            return True, "cairosvg", notes
    except Exception as e:
        notes.append(f"cairosvg pdf: {type(e).__name__}: {e}")
    if shutil.which("rsvg-convert"):
        ok, msg = run(["rsvg-convert", "-f", "pdf", "-o", str(out_pdf), str(svg_path)])
        if ok and out_pdf.exists():
            return True, "rsvg-convert", notes
        notes.append("rsvg-convert pdf failed: " + msg)
    if shutil.which("inkscape"):
        ok, msg = run(["inkscape", str(svg_path), "--export-type=pdf",
                       f"--export-filename={out_pdf}"])
        if ok and out_pdf.exists():
            return True, "inkscape", notes
        notes.append("inkscape pdf failed: " + msg)
    # PyMuPDF can open SVG and convert to PDF
    try:
        import pymupdf as fitz  # type: ignore
        doc = fitz.open(str(svg_path))
        pdf = doc.convert_to_pdf()
        Path(out_pdf).write_bytes(pdf)
        if out_pdf.exists() and out_pdf.stat().st_size > 0:
            return True, "pymupdf", notes
    except Exception as e:
        notes.append(f"pymupdf pdf: {type(e).__name__}: {e}")
    return False, None, notes


def inspect_pdf(pdf_path, expect_text=True):
    info = {"bytes": os.path.getsize(pdf_path), "vector": None, "text_chars": None,
            "fonts": None, "pages": None}
    try:
        import pymupdf as fitz  # type: ignore
        doc = fitz.open(str(pdf_path))
        info["pages"] = doc.page_count
        text = "".join(page.get_text() for page in doc)
        info["text_chars"] = len(text.strip())
        fonts = set()
        for page in doc:
            for f in page.get_fonts() or []:
                fonts.add(f[3] if len(f) > 3 else str(f))
        info["fonts"] = sorted(fonts)[:20]
        info["vector"] = not any(page.get_images() for page in doc)
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def inspect_png(png_path, dpi):
    info = {"bytes": os.path.getsize(png_path)}
    try:
        from PIL import Image
        im = Image.open(png_path)
        info["width"], info["height"] = im.size
        info["mode"] = im.mode
        info["dpi"] = [round(x, 1) for x in (im.info.get("dpi") or (0, 0))]
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def export_all(svg_path, out_dir, formats=("png", "pdf"), dpi=300, basename="figure"):
    ensure_dir(out_dir)
    W, H = svg_size(svg_path)
    report = {"created_at": now_utc_iso(), "svg": os.path.basename(str(svg_path)),
              "exports": {}, "backends": {}, "warnings": [], "dpi": dpi,
              "canvas": {"width": W, "height": H}}
    stats = svg_stats(svg_path)
    report["svg_stats"] = stats
    if stats["image_elements"]:
        report["warnings"].append("SVG contains <image> elements (not fully editable)")
    if stats["text_elements"] < 3:
        report["warnings"].append("SVG has very few <text> elements")
    files = {}
    png_path = Path(out_dir) / f"{basename}.png"
    pdf_path = Path(out_dir) / f"{basename}.pdf"
    if "png" in formats:
        ok, backend, notes = export_png(svg_path, png_path, dpi, W, H)
        if ok:
            report["backends"]["png"] = backend
            files["png"] = str(png_path)
            report["exports"]["png"] = inspect_png(png_path, dpi)
            d = report["exports"]["png"].get("dpi") or [0, 0]
            if d[0] and abs(float(d[0]) - dpi) > dpi * 0.15:
                report["warnings"].append(f"PNG dpi metadata {d} differs from requested {dpi}")
        else:
            report["warnings"].append("PNG export failed: " + " | ".join(notes[-3:]))
    if "pdf" in formats:
        ok, backend, notes = export_pdf(svg_path, pdf_path, W, H)
        if ok:
            report["backends"]["pdf"] = backend
            files["pdf"] = str(pdf_path)
            info = inspect_pdf(pdf_path)
            report["exports"]["pdf"] = info
            if info.get("text_chars") is not None and info["text_chars"] < 10:
                report["warnings"].append("PDF has no extractable text (text may be outlined)")
            if info.get("vector") is False:
                report["warnings"].append("PDF contains raster images")
        else:
            report["warnings"].append("PDF export failed: " + " | ".join(notes[-3:]))
    if "png" in formats and "png" not in files and "pdf" in files:
        if shutil.which("pdftoppm"):
            ok, msg = run(["pdftoppm", "-png", "-r", str(dpi), "-singlefile",
                           files["pdf"], str(png_path.with_suffix(""))])
            if ok and png_path.exists():
                png_set_dpi(png_path, dpi)
                files["png"] = str(png_path)
                report["backends"]["png"] = "pdftoppm"
                report["exports"]["png"] = inspect_png(png_path, dpi)
    report["files"] = files
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--svg", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--formats", default="png,pdf")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--basename", default="figure")
    args = ap.parse_args()
    fmts = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    report = export_all(args.svg, args.out, fmts, args.dpi, args.basename)
    write_json(Path(args.out) / "export_report.json", report)
    print(json.dumps({"ok": bool(report["files"]), "files": list(report["files"]),
                      "backends": report["backends"],
                      "warnings": report["warnings"]}, ensure_ascii=False, indent=2))
    sys.exit(0 if report["files"] else 1)


if __name__ == "__main__":
    main()
