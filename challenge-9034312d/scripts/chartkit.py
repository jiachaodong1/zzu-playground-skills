"""chartkit.py - data-driven charts from the same IR (actual source data, not decoration).

Supports wide/long CSV, TSV and XLSX tables, grouped/stacked bars, line and scatter
plots, optional error bars, multi-panel layouts, legends and source notes.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import zipfile
import xml.etree.ElementTree as ET

from svgkit import (MM_PER_PT, SVG, attr, contrast_text, darken, esc, fmt_tick,
                    lighten, measure, nice_ticks, text_width, wrap)

SERIES_COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00",
                 "#56B4E9", "#8C564B", "#7F7F7F", "#B8860B", "#6A3D9A"]
GRID = "#e4e9ee"
AXIS = "#33414d"
TEXT = "#1b2733"
MUTED = "#5b6770"
CHART_PT = 5.9
LABEL_PT = 6.0


# --------------------------------------------------------------------------- #
# tabular data loading
# --------------------------------------------------------------------------- #

def _to_num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    if s == "" or s.lower() in ("na", "nan", "null", "-", "—"):
        return None
    try:
        return float(s)
    except ValueError:
        m = re.match(r"^([-+]?\d*\.?\d+)\s*[eE]([-+]?\d+)$", s)
        if m:
            return float(m.group(1)) * 10 ** int(m.group(2))
        return None


def _col_index(ref: str) -> int:
    m = re.match(r"([A-Z]+)", ref or "")
    if not m:
        return 0
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_xlsx(path: str, sheet: int = 0) -> list:
    z = zipfile.ZipFile(path)
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall(f"{ns}si"):
            shared.append("".join(t.text or "" for t in si.iter(f"{ns}t")))
    names = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    if not names:
        raise ValueError("xlsx has no worksheets")
    name = names[min(sheet, len(names) - 1)]
    root = ET.fromstring(z.read(name))
    rows = []
    for row in root.iter(f"{ns}row"):
        vals = {}
        for c in row.findall(f"{ns}c"):
            ty = c.get("t")
            v = c.find(f"{ns}v")
            if ty == "s" and v is not None:
                val = shared[int(v.text)] if v.text and int(v.text) < len(shared) else ""
            elif ty == "inlineStr":
                val = "".join(t.text or "" for t in c.iter(f"{ns}t"))
            elif v is not None:
                val = v.text
            else:
                val = None
            vals[_col_index(c.get("r", "A1"))] = val
        if vals:
            width = max(vals) + 1
            rows.append([vals.get(i) for i in range(width)])
    return rows


def read_table(path: str, sheet: int = 0) -> list:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        return read_xlsx(path, sheet)
    if ext in (".tsv", ".tab"):
        with open(path, encoding="utf-8-sig", newline="") as fh:
            return [row for row in csv.reader(fh, delimiter="\t")]
    if ext == ".json":
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list) and data and isinstance(data[0], dict):
            keys = list(data[0].keys())
            return [keys] + [[r.get(k) for k in keys] for r in data]
        raise ValueError("unsupported JSON table layout")
    with open(path, encoding="utf-8-sig", newline="") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        delim = ";" if sample.count(";") > sample.count(",") else ","
        return [row for row in csv.reader(fh, delimiter=delim)]


def _header_index(header, name, default=None):
    if name is None:
        return default
    for i, h in enumerate(header):
        if str(h).strip().lower() == str(name).strip().lower():
            return i
    raise KeyError(f"column {name!r} not found in header {header!r}")


def load_chart_data(chart: dict, base_dir: str = ".") -> dict:
    """Return {'categories': [...], 'series': [{'name','values','errors'}], 'x_numeric': bool}."""
    if chart.get("data_inline"):
        d = chart["data_inline"]
        cats = d.get("categories") or d.get("x") or []
        series = []
        for s in d.get("series") or []:
            series.append({"name": s.get("name", "series"),
                           "values": [_to_num(v) for v in (s.get("values") or [])],
                           "errors": [_to_num(v) for v in (s.get("errors") or [])] or None,
                           "color": s.get("color")})
        return {"categories": cats, "series": series,
                "x_numeric": all(_to_num(c) is not None for c in cats) and len(cats) > 0,
                "source": chart.get("source") or {"file": "<inline>", "locator": "data_inline"}}
    path = chart.get("data_file")
    if not path:
        raise ValueError("chart has neither data_inline nor data_file")
    full = path if os.path.isabs(path) else os.path.join(base_dir, path)
    if not os.path.exists(full):
        for alt in (os.path.join(base_dir, "materials", os.path.basename(path)),
                    os.path.join(base_dir, os.path.basename(path))):
            if os.path.exists(alt):
                full = alt
                break
    if not os.path.exists(full):
        raise FileNotFoundError(f"chart data file not found: {path}")
    rows = read_table(full, int(chart.get("sheet", 0)))
    rows = [r for r in rows if any(str(v).strip() for v in r if v is not None)]
    if not rows:
        raise ValueError(f"empty data table: {full}")
    header = [str(h).strip() if h is not None else "" for h in rows[0]]
    body = rows[1:]
    fmt = chart.get("data_format", "wide")
    series = []
    if fmt == "long":
        cat_i = _header_index(header, chart.get("category_col"), 0)
        ser_i = _header_index(header, chart.get("series_col"), 1)
        val_i = _header_index(header, chart.get("value_col"), 2)
        err_i = _header_index(header, chart.get("error_col"), None)
        cats, order = [], []
        table = {}
        for r in body:
            if cat_i >= len(r):
                continue
            c = r[cat_i]
            sname = r[ser_i] if ser_i < len(r) else "series"
            v = _to_num(r[val_i]) if val_i < len(r) else None
            e = _to_num(r[err_i]) if (err_i is not None and err_i < len(r)) else None
            c = str(c)
            if c not in cats:
                cats.append(c)
            key = str(sname)
            if key not in table:
                table[key] = {}
                order.append(key)
            table[key][c] = (v, e)
        for name in order:
            vals = [table[name].get(c, (None, None))[0] for c in cats]
            errs = [table[name].get(c, (None, None))[1] for c in cats]
            series.append({"name": name, "values": vals,
                           "errors": errs if any(x is not None for x in errs) else None})
    else:
        cat_i = _header_index(header, chart.get("category_col"), 0)
        cats = [str(r[cat_i]) if cat_i < len(r) else "" for r in body]
        for i, h in enumerate(header):
            if i == cat_i or not h:
                continue
            vals = [_to_num(r[i]) if i < len(r) else None for r in body]
            if all(v is None for v in vals):
                continue
            errs = None
            if re.search(r"(_err|_sd|_se|error|std|stdev)$", h, re.I):
                if series:
                    series[-1]["errors"] = vals
                continue
            series.append({"name": h, "values": vals, "errors": errs})
    # explicit error columns: "<series>_err"
    for s in series:
        if s.get("errors") is None:
            for cand in (s["name"] + "_err", s["name"] + "_sd", s["name"] + "_se"):
                if cand in header:
                    j = header.index(cand)
                    s["errors"] = [_to_num(r[j]) if j < len(r) else None for r in body]
                    break
    x_numeric = all(_to_num(c) is not None for c in cats) and len(cats) > 0
    return {"categories": cats, "series": series, "x_numeric": x_numeric,
            "source": chart.get("source") or {"file": os.path.basename(full),
                                              "locator": "table header + all rows"}}


# --------------------------------------------------------------------------- #
# panel rendering
# --------------------------------------------------------------------------- #

def _fmt(v, step=None):
    if v is None:
        return "n/a"
    if step:
        return fmt_tick(v, step)
    return f"{v:g}"


class PanelResult:
    def __init__(self):
        self.geometry = {"series": [], "plot": None, "ticks": []}


def draw_panel(svg: SVG, chart: dict, data: dict, x: float, y: float, w: float, h: float,
               res: PanelResult, base_dir: str = ".", panel_label: str | None = None,
               show_legend: bool = True, cjk: bool = True):
    ctype = str(chart.get("type", "bar")).lower()
    if ctype in ("grouped", "bar_grouped"):
        ctype = "grouped_bar"
    if ctype in ("stacked", "bar_stacked"):
        ctype = "stacked_bar"
    cats = data["categories"]
    series = data["series"]
    if not cats or not series:
        raise ValueError("chart data has no categories or no numeric series")
    n = len(cats)
    nser = max(1, len(series))
    # value range
    vals = []
    for s in series:
        vals.extend(v for v in s["values"] if v is not None)
    if not vals:
        raise ValueError("chart series contain no numeric values")
    vmin, vmax = min(vals), max(vals)
    for s in series:
        for v, e in zip(s["values"], s.get("errors") or [None] * len(s["values"])):
            if v is not None and e:
                vmin = min(vmin, v - abs(e))
                vmax = max(vmax, v + abs(e))
    if ctype in ("bar", "grouped_bar", "stacked_bar") or chart.get("y_from_zero", True):
        vmin = min(0.0, vmin)
        vmax = max(0.0, vmax)
    if vmax == vmin:
        vmax = vmin + 1.0
    pad = (vmax - vmin) * 0.06
    ticks, step = nice_ticks(vmin - (pad if vmin < 0 else 0), vmax + pad,
                             int(chart.get("y_ticks", 5)))
    tmin, tmax = ticks[0], ticks[-1]
    if tmax == tmin:
        tmax = tmin + 1.0

    # margins
    ylabels = [fmt_tick(t, step) for t in ticks]
    ylab_w = max(text_width(s, CHART_PT) for s in ylabels) + 2.4
    ytitle = chart.get("y_title") or chart.get("y_label") or ""
    xtitle = chart.get("x_title") or chart.get("x_label") or ""
    left = 2.0 + ylab_w + (4.6 if ytitle else 0.0) + 1.0
    bottom = 6.0 + (5.0 if xtitle else 0.0)
    top = 3.0
    # x label widths
    xlabels = []
    if data["x_numeric"]:
        xnums = [_to_num(c) for c in cats]
        xlabels = [f"{v:g}" for v in xnums]
    else:
        xlabels = [str(c) for c in cats]
    max_xl = max((text_width(s, CHART_PT) for s in xlabels), default=0)
    band_est = max(8.0, (w - left - 4.0) / max(1, n))
    rotate_x = max_xl > band_est * 1.05 and n > 4
    if rotate_x:
        bottom += min(14.0, max_xl * 0.62)
    if show_legend and series:
        legend_h = 5.6
        top += legend_h
    px0, px1 = x + left, x + w - 3.0
    py0, py1 = y + top, y + h - bottom
    if px1 - px0 < 8 or py1 - py0 < 8:
        raise ValueError("chart panel too small")
    plot_h = py1 - py0
    plot_w = px1 - px0

    def ymap(v):
        return py1 - (v - tmin) / (tmax - tmin) * plot_h

    # background + grid + axes
    svg.group("panel-border", label="Panel border")
    svg.rect(px0, py0, plot_w, plot_h, fill="#ffffff", stroke="#cfd8e0", sw=0.3)
    svg.end()
    for t in ticks:
        yy = ymap(t)
        svg.line(px0, yy, px1, yy, stroke=GRID, sw=0.22)
        svg.line(px0 - 1.2, yy, px0, yy, stroke=AXIS, sw=0.35)
        svg.text(px0 - 1.8, yy, fmt_tick(t, step), size_pt=CHART_PT, anchor="end",
                 fill=MUTED)
        res.geometry["ticks"].append(t)
    svg.line(px0, py0, px0, py1, stroke=AXIS, sw=0.45)
    svg.line(px0, py1, px1, py1, stroke=AXIS, sw=0.45)
    if ytitle:
        svg.text(x + 2.7, (py0 + py1) / 2, ytitle, size_pt=LABEL_PT, anchor="middle",
                 fill=TEXT, rotate=-90)
    if xtitle:
        svg.text((px0 + px1) / 2, py1 + bottom - 1.0, xtitle, size_pt=LABEL_PT,
                 anchor="middle", fill=TEXT)
    if panel_label:
        svg.text(x + 1.0, y + 3.2, panel_label, size_pt=7.4, fill=TEXT, weight="bold")

    # x scale
    band = plot_w / n
    if data["x_numeric"]:
        xnums = [_to_num(c) for c in cats]
        xmin, xmax = min(xnums), max(xnums)
        if xmax == xmin:
            xmax = xmin + 1.0
        def xmap(v):
            return px0 + (v - xmin) / (xmax - xmin) * plot_w
        centers = [xmap(v) for v in xnums]
    else:
        centers = [px0 + band * (i + 0.5) for i in range(n)]

    # x tick labels
    label_every = 1
    if not data["x_numeric"] and len(xlabels) > 12:
        label_every = int(math.ceil(len(xlabels) / 12))
    for i, s in enumerate(xlabels):
        if i % label_every:
            continue
        if rotate_x:
            svg.text(centers[i], py1 + 2.2, s, size_pt=CHART_PT, anchor="end",
                     fill=MUTED, rotate=-35)
        else:
            svg.text(centers[i], py1 + 2.4, s, size_pt=CHART_PT, anchor="middle",
                     fill=MUTED)

    # series
    for si, s in enumerate(series):
        color = s.get("color") or SERIES_COLORS[si % len(SERIES_COLORS)]
        name = s.get("name", f"S{si+1}")
        svg.group(f"series-{si+1}", label=f"Series {name}", title=name)
        if ctype in ("bar", "grouped_bar"):
            group_w = band * 0.74
            bw = group_w / nser
            for i, v in enumerate(s["values"]):
                if v is None:
                    continue
                bx = centers[i] - group_w / 2 + si * bw
                yv = ymap(v)
                ytop = min(yv, ymap(0.0))
                hh = abs(ymap(0.0) - yv)
                svg.rect(bx + 0.12, ytop, max(0.6, bw - 0.24), hh, fill=color,
                         stroke=darken(color, 0.15), sw=0.15)
                err = (s.get("errors") or [None] * n)[i] if s.get("errors") else None
                if err:
                    cx = bx + bw / 2
                    y1, y2 = ymap(v - abs(err)), ymap(v + abs(err))
                    svg.line(cx, y1, cx, y2, stroke=darken(color, 0.25), sw=0.35)
                    svg.line(cx - 0.9, y1, cx + 0.9, y1, stroke=darken(color, 0.25), sw=0.35)
                    svg.line(cx - 0.9, y2, cx + 0.9, y2, stroke=darken(color, 0.25), sw=0.35)
        elif ctype == "stacked_bar":
            group_w = band * 0.66
            pos = [0.0] * n
            neg = [0.0] * n
            for j in range(si + 1):
                sj = series[j]
                for i, v in enumerate(sj["values"]):
                    if v is None:
                        continue
                    base = pos[i] if v >= 0 else neg[i]
                    top_v = base + v
                    y_a, y_b = ymap(base), ymap(top_v)
                    if j == si:
                        svg.rect(centers[i] - group_w / 2, min(y_a, y_b), group_w,
                                 max(0.4, abs(y_b - y_a)), fill=color,
                                 stroke=darken(color, 0.15), sw=0.15)
                    if v >= 0:
                        pos[i] = top_v
                    else:
                        neg[i] = top_v
        else:  # line / scatter
            pts = [(centers[i], ymap(v)) for i, v in enumerate(s["values"]) if v is not None]
            if ctype != "scatter" and len(pts) > 1:
                svg.polyline(pts, stroke=color, sw=0.6, fill="none")
            for i, (px, py) in enumerate([(centers[i], ymap(v)) for i, v in enumerate(s["values"]) if v is not None]):
                svg.circle(px, py, 1.05, fill=color, stroke="#ffffff", sw=0.25)
            if s.get("errors"):
                for i, v in enumerate(s["values"]):
                    err = s["errors"][i]
                    if v is None or not err:
                        continue
                    cx = centers[i]
                    y1, y2 = ymap(v - abs(err)), ymap(v + abs(err))
                    svg.line(cx, y1, cx, y2, stroke=darken(color, 0.2), sw=0.35)
                    svg.line(cx - 0.8, y1, cx + 0.8, y1, stroke=darken(color, 0.2), sw=0.35)
                    svg.line(cx - 0.8, y2, cx + 0.8, y2, stroke=darken(color, 0.2), sw=0.35)
        svg.end()
        res.geometry["series"].append({"name": name, "color": color, "n": n})
        # data labels for bars
        if chart.get("show_values") and ctype in ("bar", "grouped_bar"):
            for i, v in enumerate(s["values"]):
                if v is None:
                    continue
                bx = centers[i] - (band * 0.74) / 2 + si * (band * 0.74 / nser) + (band * 0.74 / nser) / 2
                yv = ymap(v)
                svg.text(bx, yv - 1.0 if v >= 0 else yv + 3.4, _fmt(v, None),
                         size_pt=5.0, anchor="middle", fill=darken(color, 0.2))

    # legend
    if show_legend and series:
        lx = px0
        ly = y + top - 3.4
        for si, s in enumerate(series):
            color = s.get("color") or SERIES_COLORS[si % len(SERIES_COLORS)]
            name = s.get("name", f"S{si+1}")
            tw = text_width(name, 5.8)
            if lx + tw + 7.0 > px1 and lx > px0:
                break
            svg.rect(lx, ly - 1.6, 3.2, 2.2, fill=color, stroke="none", rx=0.4)
            svg.text(lx + 4.2, ly, name, size_pt=5.8, fill=TEXT)
            lx += tw + 8.0
    res.geometry["plot"] = {"x": px0, "y": py0, "w": plot_w, "h": plot_h,
                            "vmin": tmin, "vmax": tmax}
    return res


def build_chart_figure(ir: dict, base_dir: str = ".") -> tuple:
    fig = ir.get("figure") or {}
    from layout import FigureResult, _draw_title, _finish_canvas, _draw_source_note
    res = FigureResult()
    margin = float((fig.get("canvas") or {}).get("margin_mm", 10.0))
    charts = []
    if ir.get("chart"):
        charts.append(ir["chart"])
    for p in (ir.get("charts") or []):
        charts.append(p)
    panels = []
    for ch in charts:
        if ch.get("panels"):
            for p in ch["panels"]:
                merged = dict(ch)
                merged.update(p)
                merged.pop("panels", None)
                panels.append(merged)
        else:
            panels.append(ch)
    if not panels:
        raise ValueError("IR has no chart specification")

    columns = int(fig.get("chart_columns", 1 if len(panels) == 1 else 2))
    columns = max(1, min(columns, len(panels)))
    rows = int(math.ceil(len(panels) / columns))
    canvas_w = float((fig.get("canvas") or {}).get("width_mm") or 170.0)
    content_w = canvas_w - 2 * margin
    panel_w = (content_w - 6.0 * (columns - 1)) / columns
    panel_h = float(fig.get("panel_height_mm") or (62.0 if len(panels) == 1 else 52.0))

    title = fig.get("title") or ""
    title_h = 0.0
    if title:
        title_h += len(wrap(title, content_w, 10.0)) * 10.0 * MM_PER_PT * 1.25
    if fig.get("subtitle"):
        title_h += len(wrap(fig["subtitle"], content_w, 7.4)) * 7.4 * MM_PER_PT * 1.2 + 0.6
    if title or fig.get("subtitle"):
        title_h += 2.6
    note = fig.get("source_note")
    note_h = 0.0
    if note:
        note_h = len(wrap(note, content_w, 5.5)) * 5.5 * MM_PER_PT * 1.28 + 2.0

    svg_w = max(canvas_w, 90.0)
    svg_h = margin + title_h + rows * panel_h + (rows - 1) * 5.0 + note_h + margin
    W, H = _finish_canvas(svg_w, svg_h, fig, res)
    svg = SVG(W, H, title=title)
    files = []
    for p in panels:
        src = p.get("source") or {}
        if src.get("file") and src["file"] not in files:
            files.append(src["file"])
        if p.get("data_file") and p["data_file"] not in files:
            files.append(os.path.basename(p["data_file"]))
    svg.meta.update({"generator": "labfig", "ir_version": ir.get("ir_version", "1.0"),
                     "case_id": ir.get("case_id", ""), "figure_kind": "chart",
                     "panels": len(panels), "source_files": files})
    svg.rect(0, 0, W, H, fill=fig.get("background", "#ffffff"))
    _draw_title(svg, ir, W, margin, margin + 3.2, content_w, res)
    svg.layer("03_entities", "03 Chart panels")
    y = margin + title_h
    for i, p in enumerate(panels):
        r, c = divmod(i, columns)
        x = margin + c * (panel_w + 6.0)
        yy = y + r * (panel_h + 5.0)
        try:
            src = p.get("source") or {}
            desc = " | ".join(x for x in [
                str(src.get("file", "")), str(src.get("locator", "")),
                ('"%s"' % str(src.get("quote", ""))[:180]) if src.get("quote") else "",
                ("confidence=%s" % src["confidence"]) if src.get("confidence") else "",
                ("data_file=%s" % p["data_file"]) if p.get("data_file") else "",
            ] if x) or "no source recorded"
            svg.group(f"panel-{i+1}", label=f"Panel {i+1}",
                      title=str(p.get("y_title") or p.get("title") or ""), desc=desc)
            data = load_chart_data(p, base_dir)
            pr = PanelResult()
            label = p.get("label") or (f"({chr(ord('a') + i)})" if len(panels) > 1 else None)
            draw_panel(svg, p, data, x, yy, panel_w, panel_h, pr, base_dir,
                       panel_label=label, show_legend=p.get("show_legend", True))
            res.geometry.setdefault("panels", []).append(pr.geometry)
            res.geometry.setdefault("data_sources", []).append(data.get("source"))
            svg.end()
        except Exception as exc:
            res.issue("CHART_DATA_ERROR", f"panel {i+1}: {exc}", "error")
            svg.rect(x, yy, panel_w, panel_h, fill="#fff5f5", stroke="#c62828",
                     sw=0.4, dash="2,1")
            svg.text(x + panel_w / 2, yy + panel_h / 2, f"panel {i+1}: data unavailable",
                     size_pt=7, anchor="middle", fill="#c62828")
            svg.end()
    if note:
        _draw_source_note(svg, ir, margin, y + rows * panel_h + (rows - 1) * 5.0 + 2.0,
                          content_w, res)
    res.geometry["canvas"] = {"width_mm": round(W, 2), "height_mm": round(H, 2),
                              "requested": {"width_mm": (fig.get("canvas") or {}).get("width_mm"),
                                            "height_mm": (fig.get("canvas") or {}).get("height_mm")}}
    return svg, res
