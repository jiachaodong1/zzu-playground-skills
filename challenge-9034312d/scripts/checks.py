"""checks.py - structural validation of the IR, geometric self-checks and
independent verification of the exported SVG / PNG / PDF."""
from __future__ import annotations

import csv
import json
import math
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import unicodedata

SVG_NS = "{http://www.w3.org/2000/svg}"
INKSCAPE_NS = "{http://www.inkscape.org/namespaces/inkscape}"

CONFIDENCE = ("high", "medium", "low", "inferred", "unverified")
VALID_FLOWS = ("material", "liquid", "solution", "gas", "coolant", "energy", "heat",
               "signal", "data", "electrical", "waste", "info")


# --------------------------------------------------------------------------- #
# IR validation
# --------------------------------------------------------------------------- #

def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def has_source(item: dict) -> tuple:
    src = item.get("source") or {}
    ok = bool(src.get("file")) and bool(src.get("quote") or src.get("locator") or src.get("page"))
    return ok, src


def _quote_norm(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", " ", text).strip().casefold()


def resolve_cited_quote(src: dict, base_dir: str) -> tuple:
    """Resolve a reported quote in its cited file and, for PDFs, cited page."""
    filename = str(src.get("file") or "")
    quote = _quote_norm(src.get("quote"))
    if not quote:
        return True, ""
    candidates = []
    if os.path.isabs(filename):
        candidates.append(filename)
    else:
        candidates.extend([os.path.join(base_dir, filename),
                           os.path.join(base_dir, "materials", os.path.basename(filename)),
                           os.path.join(base_dir, os.path.basename(filename))])
    path = next((p for p in dict.fromkeys(candidates) if os.path.isfile(p)), None)
    if not path:
        return False, f"cited source file not found: {filename}"
    ext = os.path.splitext(path)[1].lower()
    locator = str(src.get("locator") or src.get("page") or "")
    try:
        if ext == ".pdf":
            from extract import pdf_pages
            pages = pdf_pages(path)
            match = re.search(r"(?:\bp(?:age)?\.?\s*|第\s*)(\d+)", locator, re.I)
            if match:
                pages = [p for p in pages if int(p["page"]) == int(match.group(1))]
            text = "\n".join(p.get("text", "") for p in pages)
        elif ext == ".docx":
            import docx
            document = docx.Document(path)
            text = "\n".join(p.text for p in document.paragraphs)
            text += "\n" + "\n".join(c.text for t in document.tables for r in t.rows for c in r.cells)
        elif ext in (".xlsx", ".xlsm"):
            from extract import _xlsx_rows
            text = "\n".join("\t".join(str(c) for c in row) for row in _xlsx_rows(path))
        else:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
    except Exception as exc:  # noqa: BLE001
        return False, f"could not read cited source {filename}: {type(exc).__name__}: {exc}"
    if not text.strip():
        return False, f"cited source location has no extractable text: {filename} {locator}"
    if quote not in _quote_norm(text):
        return False, f"quote is not verbatim in cited source: {filename} {locator}"
    return True, ""


def validate_ir(ir: dict, base_dir: str = ".") -> dict:
    errors, warnings, infos = [], [], []
    stats = {}

    def err(code, msg, element=None):
        errors.append({"code": code, "message": msg, "element": element})

    def warn(code, msg, element=None):
        warnings.append({"code": code, "message": msg, "element": element})

    def info(code, msg, element=None):
        infos.append({"code": code, "message": msg, "element": element})

    if not isinstance(ir, dict):
        return {"ok": False, "errors": [{"code": "IR_NOT_OBJECT", "message": "IR must be a JSON object"}],
                "warnings": [], "info": [], "stats": {}}
    fig = ir.get("figure") or {}
    kind = fig.get("kind") or ("technical_route" if ir.get("stages") and not ir.get("entities")
                               else ("chart" if ir.get("chart") or ir.get("charts") else "graph"))
    entities = ir.get("entities") or []
    conns = ir.get("connections") or []
    steps = ir.get("steps") or []
    stages = ir.get("stages") or []

    ids = {}
    for group, key in ((entities, "entity"), (conns, "connection"), (steps, "step"),
                       (stages, "stage")):
        for item in group:
            if not isinstance(item, dict):
                err("BAD_ITEM", f"{key} entries must be objects")
                continue
            i = item.get("id")
            if not i:
                err(f"{key.upper()}_NO_ID", f"{key} without id: {item.get('label') or item.get('text') or item}")
                continue
            if i in ids:
                err("DUPLICATE_ID", f"duplicate id {i!r} ({ids[i]} and {key})", i)
            ids[i] = key

    ent_ids = {e.get("id") for e in entities if isinstance(e, dict)}
    # entity sources
    ent_src_ok = 0
    for e in entities:
        ok, src = has_source(e)
        if ok:
            ent_src_ok += 1
        else:
            warn("ENTITY_NO_SOURCE",
                 f"entity {e.get('id')} ({e.get('label','')}) has no traceable source "
                 f"(needs file + quote/locator)", e.get("id"))
        conf = src.get("confidence")
        if conf and conf not in CONFIDENCE:
            warn("BAD_CONFIDENCE", f"entity {e.get('id')} confidence {conf!r} not in {CONFIDENCE}",
                 e.get("id"))
        if not e.get("label"):
            err("ENTITY_NO_LABEL", f"entity {e.get('id')} has no label", e.get("id"))
    # connections
    conn_src_ok = 0
    for c in conns:
        a, b = c.get("from"), c.get("to")
        if a not in ent_ids:
            err("CONN_BAD_FROM", f"connection {c.get('id')} from={a!r} is not an entity", c.get("id"))
        if b not in ent_ids:
            err("CONN_BAD_TO", f"connection {c.get('id')} to={b!r} is not an entity", c.get("id"))
        ok, src = has_source(c)
        if ok:
            conn_src_ok += 1
        else:
            warn("CONN_NO_SOURCE", f"connection {c.get('id')} ({a}->{b}) has no traceable source",
                 c.get("id"))
        flow = (c.get("flow") or "material").lower()
        if flow not in VALID_FLOWS:
            warn("UNKNOWN_FLOW", f"connection {c.get('id')} flow {flow!r} not in the standard "
                 f"vocabulary; it will be drawn with the default style", c.get("id"))
        if c.get("direction") not in (None, "forward", "both", "bidirectional", "two-way"):
            warn("BAD_DIRECTION", f"connection {c.get('id')} direction={c.get('direction')!r}",
                 c.get("id"))
    # steps
    if steps:
        orders = [s.get("order") for s in steps]
        nums = [o for o in orders if isinstance(o, int)]
        if len(nums) != len(steps):
            warn("STEP_ORDER_MISSING", "some steps have no integer order")
        if nums:
            if sorted(nums) != list(range(1, len(nums) + 1)):
                err("STEP_ORDER_NOT_CONTIGUOUS",
                    f"step order values {sorted(nums)} are not 1..N; numbering would not match the text")
        for s in steps:
            if not s.get("text"):
                warn("STEP_NO_TEXT", f"step {s.get('id')} has no text", s.get("id"))
            for dep in (s.get("after") or []):
                if dep not in ids:
                    warn("STEP_BAD_AFTER", f"step {s.get('id')} after={dep!r} not found", s.get("id"))
            refs = s.get("entity_ref") or []
            for r in refs:
                if r not in ent_ids:
                    warn("STEP_BAD_ENTITY", f"step {s.get('id')} references unknown entity {r!r}",
                         s.get("id"))
        step_ids = {s.get("id") for s in steps}
        for e in entities:
            sn = e.get("step_no")
            if sn not in (None, ""):
                match = [s for s in steps if str(s.get("order")) == str(sn)]
                if not match:
                    warn("BADGE_WITHOUT_STEP",
                         f"entity {e.get('id')} shows step badge {sn} but no step has order {sn}",
                         e.get("id"))
        stats["steps"] = len(steps)
        stats["step_numbers_contiguous"] = bool(nums) and sorted(nums) == list(range(1, len(nums) + 1))
    # stages
    for s in stages:
        if not s.get("title"):
            err("STAGE_NO_TITLE", f"stage {s.get('id')} has no title", s.get("id"))
        ok, src = has_source(s)
        if not ok:
            warn("STAGE_NO_SOURCE", f"stage {s.get('id')} has no traceable source", s.get("id"))
        for dep in (s.get("depends_on") or []):
            if dep not in {x.get("id") for x in stages}:
                warn("STAGE_BAD_DEP", f"stage {s.get('id')} depends_on unknown {dep!r}", s.get("id"))
    if stages:
        st_orders = [s.get("order") for s in stages if isinstance(s.get("order"), int)]
        if st_orders and sorted(st_orders) != list(range(1, len(stages) + 1)):
            warn("STAGE_ORDER", f"stage orders {sorted(st_orders)} are not 1..N")
        stage_src_ok = sum(1 for s in stages if has_source(s)[0])
        stats["stages"] = len(stages)
        stats["stage_sources"] = stage_src_ok

    # Reported scientific claims must resolve at their cited source, not merely
    # somewhere in a global corpus. Inferred/unverified drafts remain reviewable.
    for group, key in ((entities, "entity"), (conns, "connection"),
                       (steps, "step"), (stages, "stage")):
        for item in group:
            if not isinstance(item, dict):
                continue
            src = item.get("source") or {}
            confidence = str(src.get("confidence") or "high").lower()
            if not src.get("quote") or confidence in ("inferred", "unverified"):
                continue
            resolved, reason = resolve_cited_quote(src, base_dir)
            if not resolved:
                code = "SOURCE_FILE_MISSING" if "file not found" in reason else "SOURCE_QUOTE_MISMATCH"
                err(code, f"{key} {item.get('id')}: {reason}", item.get("id"))

    # chart
    charts = ([ir["chart"]] if ir.get("chart") else []) + list(ir.get("charts") or [])
    chart_issues = []
    for ci, ch in enumerate(charts):
        if not (ch.get("data_inline") or ch.get("data_file")):
            err("CHART_NO_DATA", f"chart {ci+1} has neither data_inline nor data_file")
        if ch.get("data_file"):
            p = ch["data_file"]
            cands = [p, os.path.join(base_dir, p),
                     os.path.join(base_dir, "materials", os.path.basename(p))]
            if not any(os.path.exists(x) for x in cands):
                err("CHART_FILE_MISSING", f"chart data file not found: {p}")
        if not (ch.get("x_title") or ch.get("x_label")):
            warn("CHART_NO_XTITLE", f"chart {ci+1} has no x-axis title (units?)")
        if not (ch.get("y_title") or ch.get("y_label")):
            warn("CHART_NO_YTITLE", f"chart {ci+1} has no y-axis title (units?)")
        if not has_source(ch)[0]:
            warn("CHART_NO_SOURCE", f"chart {ci+1} has no data source record")
        for panel in (ch.get("panels") or []):
            if not (panel.get("y_title") or panel.get("y_label")):
                warn("CHART_PANEL_NO_YTITLE", "chart panel without y-axis title/units")

    # legend consistency
    legend = ir.get("legend") or []
    legend_checks = []
    used_flows = {}
    for c in conns:
        f = (c.get("flow") or "material").lower()
        used_flows.setdefault(f, c.get("color"))
    if legend:
        for item in legend:
            key = (item.get("key") or "").lower()
            if key in used_flows:
                legend_checks.append({"key": key, "status": "ok"})
        legend_keys = {(i.get("key") or "").lower() for i in legend}
        missing = sorted(set(used_flows) - legend_keys)
        if missing:
            warn("LEGEND_MISSING_FLOWS",
                 f"flows used but not in the legend: {missing}; auto-legend will add them",
                 None)
        else:
            info("LEGEND_COMPLETE", "all flows used in the figure are present in the legend")
        extra = sorted(legend_keys - set(used_flows) - {""})
        if extra:
            warn("LEGEND_UNUSED", f"legend entries never used in the figure: {extra}")
    elif conns:
        info("LEGEND_AUTO", "no explicit legend in IR; legend derived from flows used")

    # six-element coverage (matches the task rubric)
    n_ent = len(entities)
    n_conn = len(conns)
    coverage = {
        "scientific_entities": {"count": n_ent, "with_source": ent_src_ok,
                                "ratio": round(ent_src_ok / n_ent, 3) if n_ent else None},
        "spatial_relations": {"count": n_conn, "with_source": conn_src_ok,
                              "with_ports": sum(1 for c in conns if c.get("from_port") or c.get("to_port")),
                              "ratio": round(conn_src_ok / n_conn, 3) if n_conn else None},
        "data_encoding": {"charts": len(charts),
                          "inline_or_file_data": sum(1 for c in charts if c.get("data_inline") or c.get("data_file")),
                          "annotations": len(ir.get("annotations") or [])},
        "legend_mapping": {"entries": len(legend), "flows_used": len(used_flows),
                           "missing": sorted(set(used_flows) - {(i.get("key") or "").lower() for i in legend}) if legend else []},
        "editable_source": {"planned_layers": 9, "format": "SVG 1.1 (Inkscape layers, live text)"},
        "export_formats": {"planned": ["svg", "png@300dpi", "pdf"]},
    }
    stats.update({"entities": n_ent, "connections": n_conn, "entity_sources": ent_src_ok,
                  "connection_sources": conn_src_ok, "kind": kind,
                  "legend_entries": len(legend)})
    return {"ok": not errors, "kind": kind, "errors": errors, "warnings": warnings,
            "info": infos, "stats": stats, "coverage": coverage}


# --------------------------------------------------------------------------- #
# geometry self-checks
# --------------------------------------------------------------------------- #

def check_geometry(geom: dict) -> list:
    issues = []
    canvas = geom.get("canvas") or {}
    W = float(canvas.get("width_mm") or 0)
    H = float(canvas.get("height_mm") or 0)
    boxes = geom.get("boxes") or {}
    items = list(boxes.items())
    for i in range(len(items)):
        a_id, a = items[i]
        ax, ay, aw, ah = a["x"], a["y"], a["w"], a["h"]
        if ax < -0.01 or ay < -0.01 or ax + aw > W + 0.01 or ay + ah > H + 0.01:
            issues.append({"code": "BOX_OUT_OF_CANVAS", "severity": "error",
                           "element": a_id,
                           "message": f"box {a_id} ({ax:.1f},{ay:.1f},{aw:.1f}x{ah:.1f}) "
                                      f"outside canvas {W:.1f}x{H:.1f}"})
        for j in range(i + 1, len(items)):
            b_id, b = items[j]
            ox = min(ax + aw, b["x"] + b["w"]) - max(ax, b["x"])
            oy = min(ay + ah, b["y"] + b["h"]) - max(ay, b["y"])
            if ox > 0.5 and oy > 0.5:
                issues.append({"code": "BOX_OVERLAP", "severity": "error",
                               "element": f"{a_id}/{b_id}",
                               "message": f"boxes {a_id} and {b_id} overlap by "
                                          f"{ox:.1f}x{oy:.1f} mm"})
    for e in geom.get("edges") or []:
        for p in e.get("points") or []:
            if p[0] < -0.01 or p[1] < -0.01 or p[0] > W + 0.01 or p[1] > H + 0.01:
                issues.append({"code": "EDGE_OUT_OF_CANVAS", "severity": "error",
                               "element": e.get("id"),
                               "message": f"edge {e.get('id')} leaves the canvas at {p}"})
                break
    return issues


# --------------------------------------------------------------------------- #
# export verification
# --------------------------------------------------------------------------- #

def _run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as exc:  # noqa: BLE001
        return 127, "", str(exc)


def verify_svg(path: str) -> dict:
    out = {"ok": False, "path": os.path.basename(path)}
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        out["width_attr"] = root.get("width")
        out["height_attr"] = root.get("height")
        out["viewBox"] = root.get("viewBox")
        layers = [g for g in root.iter(f"{SVG_NS}g")
                  if g.get(INKSCAPE_NS + "groupmode") == "layer"]
        out["layers"] = [g.get(INKSCAPE_NS + "label") for g in layers]
        out["layer_count"] = len(layers)
        texts = [t for t in root.iter(f"{SVG_NS}text")]
        out["text_count"] = len(texts)
        out["text_sample"] = ["".join(t.itertext()) for t in texts[:8]]
        images = list(root.iter(f"{SVG_NS}image"))
        out["image_count"] = len(images)
        out["external_refs"] = [im.get("href") or im.get("{http://www.w3.org/1999/xlink}href")
                                for im in images]
        fonts = set()
        for el in root.iter():
            fam = el.get("font-family")
            if fam:
                fonts.add(fam)
        out["fonts"] = sorted(fonts)
        out["has_title"] = bool(root.find(f"{SVG_NS}title") is not None)
        out["metadata"] = root.find(f"{SVG_NS}metadata") is not None
        out["entities"] = len([g for g in root.iter(f"{SVG_NS}g")
                               if g.get("data-entity")])
        out["connections"] = len([g for g in root.iter(f"{SVG_NS}g")
                                  if g.get("data-conn")])
        out["ok"] = (out["layer_count"] >= 3 and out["text_count"] >= 3
                     and out["image_count"] == 0)
        if out["image_count"]:
            out["problem"] = "SVG embeds raster images; not fully editable"
    except Exception as exc:  # noqa: BLE001
        out["problem"] = f"{type(exc).__name__}: {exc}"
    return out


def verify_png(path: str, w_mm: float, h_mm: float, dpi: int = 300,
               expect_colors: list | None = None) -> dict:
    out = {"ok": False, "path": os.path.basename(path), "dpi_requested": dpi}
    try:
        from PIL import Image
        import numpy as np
        im = Image.open(path)
        out["size_px"] = list(im.size)
        out["mode"] = im.mode
        out["dpi"] = list(im.info.get("dpi") or [])
        exp_w = int(round(w_mm / 25.4 * dpi))
        exp_h = int(round(h_mm / 25.4 * dpi))
        out["expected_px"] = [exp_w, exp_h]
        out["size_ok"] = abs(im.size[0] - exp_w) <= 2 and abs(im.size[1] - exp_h) <= 2
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        flat = Image.alpha_composite(bg, rgba).convert("RGB")
        arr = np.asarray(flat).astype(np.int16)
        nonwhite = (np.abs(arr - 255).sum(axis=2) > 24)
        out["ink_ratio"] = round(float(nonwhite.mean()), 5)
        out["unique_colors"] = int(len(np.unique(arr.reshape(-1, 3), axis=0)))
        ys, xs = np.where(nonwhite)
        if len(xs):
            out["ink_bbox_px"] = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
            out["ink_bbox_mm"] = [round(float(xs.min()) / dpi * 25.4, 2),
                                  round(float(ys.min()) / dpi * 25.4, 2),
                                  round(float(xs.max()) / dpi * 25.4, 2),
                                  round(float(ys.max()) / dpi * 25.4, 2)]
        colors_found = {}
        if expect_colors:
            flat_arr = np.asarray(flat)
            for c in expect_colors[:24]:
                try:
                    h = str(c).lstrip("#")
                    if len(h) != 6:
                        continue
                    rgb = np.array([int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)])
                    dist = np.abs(flat_arr.astype(np.int16) - rgb).max(axis=2)
                    colors_found[c] = int((dist <= 12).sum())
                except Exception:
                    continue
            out["palette_pixels"] = colors_found
        out["ok"] = (out["size_ok"] and 0.002 <= out["ink_ratio"] <= 0.92
                     and out["unique_colors"] >= 6)
        if not out["ok"]:
            out["problem"] = ("blank or nearly blank render" if out["ink_ratio"] < 0.002
                              else "unexpected image geometry")
    except Exception as exc:  # noqa: BLE001
        out["problem"] = f"{type(exc).__name__}: {exc}"
    return out


def verify_pdf(path: str, w_mm: float, h_mm: float, expected_texts: list | None = None,
               has_cjk: bool = False) -> dict:
    out = {"ok": False, "path": os.path.basename(path)}
    try:
        rc, info, _ = _run(["pdfinfo", path])
        if rc == 0:
            for line in info.splitlines():
                if line.startswith("Pages:"):
                    out["pages"] = int(line.split(":")[1].strip())
                if line.startswith("Page size:"):
                    m = re.search(r"([\d.]+)\s*x\s*([\d.]+)\s*pts", line)
                    if m:
                        pw, ph = float(m.group(1)), float(m.group(2))
                        out["page_pt"] = [round(pw, 2), round(ph, 2)]
                        out["page_mm"] = [round(pw / 72 * 25.4, 2), round(ph / 72 * 25.4, 2)]
                        out["size_ok"] = (abs(pw / 72 * 25.4 - w_mm) < 0.6
                                          and abs(ph / 72 * 25.4 - h_mm) < 0.6)
        # fonts
        rc, fonts, _ = _run(["pdffonts", path])
        rows = []
        if rc == 0:
            lines = [l for l in fonts.splitlines() if l.strip()]
            for ln in lines[2:]:
                parts = ln.split()
                if len(parts) >= 7:
                    rows.append({"name": parts[0], "type": parts[1],
                                 "embedded": parts[-5] == "yes" if len(parts) >= 7 else None,
                                 "raw_tail": parts[-5:]})
                else:
                    rows.append({"raw": ln})
        out["fonts"] = rows
        out["all_fonts_embedded"] = bool(rows) and all(r.get("embedded") for r in rows if "raw" not in r)
        names = " ".join((r.get("name", "") + " " + r.get("raw", "")) for r in rows).lower()
        out["cjk_font_embedded"] = any(k in names for k in ("droid", "noto", "source", "han",
                                                          "hei", "song", "yahei", "wqy", "uming"))
        # text
        rc, txt, _ = _run(["pdftotext", "-enc", "UTF-8", path, "-"])
        if rc != 0:
            txt = ""
        out["text_chars"] = len(txt)
        if expected_texts:
            hay = _norm(txt)
            found = 0
            missing = []
            for t in expected_texts:
                nt = _norm(t)
                if not nt:
                    continue
                if nt in hay:
                    found += 1
                else:
                    missing.append(str(t)[:60])
            total = max(1, len([t for t in expected_texts if _norm(t)]))
            out["text_match"] = {"found": found, "total": total,
                                 "ratio": round(found / total, 3), "missing": missing[:12]}
        out["ok"] = bool(out.get("pages") == 1 and out.get("size_ok", False)
                         and out.get("all_fonts_embedded", False)
                         and (not has_cjk or out.get("cjk_font_embedded"))
                         and (not expected_texts or out["text_match"]["ratio"] >= 0.6))
        if not out["ok"]:
            probs = []
            if out.get("pages") != 1:
                probs.append("page count != 1")
            if not out.get("size_ok"):
                probs.append("page size mismatch")
            if not out.get("all_fonts_embedded"):
                probs.append("fonts not embedded")
            if has_cjk and not out.get("cjk_font_embedded"):
                probs.append("CJK font not embedded (Chinese would render as boxes)")
            if expected_texts and out.get("text_match", {}).get("ratio", 0) < 0.6:
                probs.append("text not extractable/complete")
            out["problem"] = "; ".join(probs)
    except Exception as exc:  # noqa: BLE001
        out["problem"] = f"{type(exc).__name__}: {exc}"
    return out


def cross_check(svg_info: dict, pdf_info: dict, png_info: dict) -> dict:
    res = {"ok": True, "issues": []}
    if not svg_info.get("ok"):
        res["issues"].append("SVG verification failed: " + str(svg_info.get("problem", "")))
    if not png_info.get("ok"):
        res["issues"].append("PNG verification failed: " + str(png_info.get("problem", "")))
    if not pdf_info.get("ok"):
        res["issues"].append("PDF verification failed: " + str(pdf_info.get("problem", "")))
    tm = pdf_info.get("text_match") or {}
    if tm.get("ratio") is not None and tm["ratio"] < 0.6:
        res["issues"].append(f"only {tm['ratio']:.0%} of SVG labels are extractable from the PDF")
    res["ok"] = not res["issues"]
    return res


# --------------------------------------------------------------------------- #
# provenance table
# --------------------------------------------------------------------------- #

def provenance_rows(ir: dict) -> list:
    rows = []
    for key, typ in (("entities", "entity"), ("connections", "connection"),
                     ("steps", "step"), ("stages", "stage"),
                     ("annotations", "annotation"), ("zones", "zone")):
        for item in (ir.get(key) or []):
            src = item.get("source") or {}
            ok = bool(src.get("file")) and bool(src.get("quote") or src.get("locator") or src.get("page"))
            label = (item.get("label") or item.get("text") or item.get("title")
                     or item.get("name") or "")
            if typ == "connection":
                label = f"{item.get('from')} -> {item.get('to')}" + (f" [{label}]" if label else "")
            rows.append({
                "element_id": item.get("id", ""),
                "element_type": typ,
                "label": str(label)[:160],
                "source_file": src.get("file", ""),
                "source_locator": src.get("locator") or src.get("page") or "",
                "source_quote": str(src.get("quote", ""))[:300],
                "confidence": src.get("confidence", ""),
                "status": "sourced" if ok else ("inferred" if src.get("confidence") == "inferred" else "UNSOURCED"),
                "note": str(src.get("note", ""))[:200],
            })
    for chart_i, ch in enumerate(([ir["chart"]] if ir.get("chart") else []) + list(ir.get("charts") or [])):
        src = ch.get("source") or {}
        rows.append({
            "element_id": ch.get("id") or f"chart{chart_i+1}",
            "element_type": "chart",
            "label": ch.get("y_title") or ch.get("title") or "data chart",
            "source_file": src.get("file") or ch.get("data_file", ""),
            "source_locator": src.get("locator", ""),
            "source_quote": str(src.get("note", ""))[:300],
            "confidence": src.get("confidence", "high" if src.get("file") else "unverified"),
            "status": "sourced" if (src.get("file") or ch.get("data_file")) else "UNSOURCED",
            "note": str(ch.get("data_format", "wide")),
        })
    return rows


def write_provenance_csv(ir: dict, path: str) -> int:
    rows = provenance_rows(ir)
    fields = ["element_id", "element_type", "label", "source_file", "source_locator",
              "source_quote", "confidence", "status", "note"]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return len(rows)
