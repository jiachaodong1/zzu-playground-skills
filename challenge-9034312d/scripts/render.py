"""render.py - export the editable SVG to 300-dpi PNG and vector PDF, with a
documented fallback chain so a missing converter degrades instead of failing."""
from __future__ import annotations

import os
import shutil
import subprocess


def _run(cmd, timeout=180):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as exc:  # noqa: BLE001
        return 127, "", str(exc)


def _png_finalise(src: str, dst: str, dpi: int) -> None:
    """Flatten on white and stamp the physical resolution into the PNG."""
    from PIL import Image
    im = Image.open(src)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im).convert("RGB")
    else:
        im = im.convert("RGB")
    im.save(dst, format="PNG", dpi=(dpi, dpi), optimize=True)
    if os.path.abspath(src) != os.path.abspath(dst):
        try:
            os.remove(src)
        except OSError:
            pass


def svg_to_png(svg_path: str, out_png: str, dpi: int = 300) -> dict:
    log = {"format": "png", "dpi": dpi, "attempts": [], "backend": None}
    tmp = out_png + ".raw.png"
    # 1) CairoSVG (best: honours fonts through fontconfig)
    try:
        import cairosvg
        cairosvg.svg2png(url=svg_path, write_to=tmp, scale=dpi / 96.0,
                         background_color="white")
        _png_finalise(tmp, out_png, dpi)
        log["backend"] = "cairosvg"
        log["attempts"].append({"tool": "cairosvg", "status": "ok"})
        return log
    except Exception as exc:  # noqa: BLE001
        log["attempts"].append({"tool": "cairosvg", "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
    # 2) PyMuPDF opens SVG directly
    try:
        import pymupdf
        doc = pymupdf.open(svg_path)
        pix = doc[0].get_pixmap(dpi=dpi, alpha=False)
        pix.save(tmp)
        _png_finalise(tmp, out_png, dpi)
        log["backend"] = "pymupdf"
        log["attempts"].append({"tool": "pymupdf", "status": "ok"})
        return log
    except Exception as exc:  # noqa: BLE001
        log["attempts"].append({"tool": "pymupdf", "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
    # 3) Inkscape
    if shutil.which("inkscape"):
        rc, _, er = _run(["inkscape", svg_path, "-o", tmp, f"--export-dpi={dpi}"])
        if rc == 0 and os.path.exists(tmp):
            _png_finalise(tmp, out_png, dpi)
            log["backend"] = "inkscape"
            log["attempts"].append({"tool": "inkscape", "status": "ok"})
            return log
        log["attempts"].append({"tool": "inkscape", "status": "failed", "error": er[:300]})
    # 4) via PDF + pdftoppm / PyMuPDF
    pdf_tmp = out_png + ".via.pdf"
    plog = svg_to_pdf(svg_path, pdf_tmp)
    if plog.get("backend"):
        if shutil.which("pdftoppm"):
            rc, _, er = _run(["pdftoppm", "-r", str(dpi), "-png", "-singlefile", pdf_tmp, out_png + ".ppm"])
            if rc == 0 and os.path.exists(out_png + ".ppm.png"):
                _png_finalise(out_png + ".ppm.png", out_png, dpi)
                log["backend"] = "pdftoppm"
                log["attempts"].append({"tool": "pdftoppm", "status": "ok"})
                try:
                    os.remove(pdf_tmp)
                except OSError:
                    pass
                return log
            log["attempts"].append({"tool": "pdftoppm", "status": "failed", "error": er[:300]})
        try:
            import pymupdf
            doc = pymupdf.open(pdf_tmp)
            pix = doc[0].get_pixmap(dpi=dpi, alpha=False)
            pix.save(tmp)
            _png_finalise(tmp, out_png, dpi)
            log["backend"] = "pdf+pymupdf"
            log["attempts"].append({"tool": "pdf+pymupdf", "status": "ok"})
            try:
                os.remove(pdf_tmp)
            except OSError:
                pass
            return log
        except Exception as exc:  # noqa: BLE001
            log["attempts"].append({"tool": "pdf+pymupdf", "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        try:
            os.remove(pdf_tmp)
        except OSError:
            pass
    log["backend"] = None
    log["error"] = "no PNG backend available"
    return log


def svg_to_pdf(svg_path: str, out_pdf: str) -> dict:
    log = {"format": "pdf", "attempts": [], "backend": None}
    try:
        import cairosvg
        cairosvg.svg2pdf(url=svg_path, write_to=out_pdf)
        log["backend"] = "cairosvg"
        log["attempts"].append({"tool": "cairosvg", "status": "ok"})
        return log
    except Exception as exc:  # noqa: BLE001
        log["attempts"].append({"tool": "cairosvg", "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
    try:
        import pymupdf
        doc = pymupdf.open(svg_path)
        pdfbytes = doc.convert_to_pdf()
        doc2 = pymupdf.open("pdf", pdfbytes)
        doc2.save(out_pdf)
        log["backend"] = "pymupdf"
        log["attempts"].append({"tool": "pymupdf", "status": "ok"})
        return log
    except Exception as exc:  # noqa: BLE001
        log["attempts"].append({"tool": "pymupdf", "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
    if shutil.which("inkscape"):
        rc, _, er = _run(["inkscape", svg_path, "-o", out_pdf])
        if rc == 0 and os.path.exists(out_pdf):
            log["backend"] = "inkscape"
            log["attempts"].append({"tool": "inkscape", "status": "ok"})
            return log
        log["attempts"].append({"tool": "inkscape", "status": "failed", "error": er[:300]})
    if shutil.which("soffice"):
        outdir = os.path.dirname(os.path.abspath(out_pdf)) or "."
        rc, _, er = _run(["soffice", "--headless", "--convert-to", "pdf", svg_path,
                          "--outdir", outdir], timeout=240)
        base = os.path.splitext(os.path.basename(svg_path))[0] + ".pdf"
        cand = os.path.join(outdir, base)
        if rc == 0 and os.path.exists(cand):
            if os.path.abspath(cand) != os.path.abspath(out_pdf):
                shutil.move(cand, out_pdf)
            log["backend"] = "libreoffice"
            log["attempts"].append({"tool": "libreoffice", "status": "ok"})
            return log
        log["attempts"].append({"tool": "libreoffice", "status": "failed", "error": er[:300]})
    log["backend"] = None
    log["error"] = "no PDF backend available"
    return log


def export_all(svg_path: str, out_png: str, out_pdf: str, dpi: int = 300) -> dict:
    png_log = svg_to_png(svg_path, out_png, dpi)
    pdf_log = svg_to_pdf(svg_path, out_pdf)
    return {"png": png_log, "pdf": pdf_log,
            "ok": bool(png_log.get("backend")) and bool(pdf_log.get("backend"))}
