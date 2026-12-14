#!/usr/bin/env python3
"""Turn source tables (CSV/TSV/JSON/XLSX/PDF tables) into a chart spec whose
series values can be traced back to the exact source cell.

The chart spec is generated from the *same* table that is cited as the source:
series names, values, errors, colours and legend entries are produced in one
pass, so a legend cannot silently disagree with the data. Units are parsed from
column headers such as "Body weight (g)" and carried into the axis labels.

For every value we keep a `cell_sources` entry (doc, page, table, 1-based row,
1-based column, header, raw cell text, parsed value/error). Downstream
renderers embed this in the SVG (`data-source`, `data-value`), and
validate_figure.py re-reads it to prove that each drawn element matches its
source cell (1e-6 tolerance) - the source_value_chart workorder's core check.

Cell conventions understood:
  "12.3"            value
  "12.3 ± 0.4"      value + error (±, +/-, +- ; also "12.3 (0.4)")
  separate columns  Mean | SD/SEM/SE/CI/Error  (attached to the value column)
  separate columns  n / sample size / N        (attached as sample sizes)

Usage:
  ingest_data.py --sources /app/work/sources.json --out /app/work/data_model.json
                 [--case /input/case.json] [--chart-type bar|line|scatter|bar_stacked|box|heatmap]
Writes: <out> and <out_dir>/chart_spec.json (plus chart_specs/<table>.json).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ensure_dir, now_utc_iso, read_json, write_json

# Okabe-Ito colour-blind-safe palette (first six are the canonical set).
COLORS = ["#0072B2", "#D55E00", "#009E73", "#E69F00", "#CC79A7", "#56B4E9",
          "#F0E442", "#000000", "#999999", "#666666"]
CAT_NAMES = {"condition", "conditions", "group", "groups", "treatment", "treatments",
             "time", "timepoint", "time_point", "day", "days", "dose", "genotype",
             "sample", "samples", "category", "categories", "x", "label", "strain",
             "week", "weeks", "month", "months", "hour", "hours", "minute",
             "minutes", "min", "mins", "concentration",
             "species", "cell", "cell_line", "cellline", "tissue", "organ"}
VAL_NAMES = {"value", "values", "mean", "measurement", "response", "expression",
             "signal", "intensity", "count", "counts", "rate", "level", "levels",
             "y", "score", "abundance", "concentration", "viability", "survival",
             "weight", "volume", "tumour", "tumor", "growth", "activity", "fold"}
ERROR_NAMES = {"sd", "s.d.", "std", "stdev", "stddev", "sem", "s.e.", "s.e.m.",
               "se", "error", "err", "ci", "95% ci", "95ci", "confidence"}
N_NAMES = {"n", "n=", "no.", "number", "sample size", "samples", "n_samples",
           "n samples", "replicates", "n_replicates"}
UNIT_RE = re.compile(r"[\(\[]\s*([^\)\]]{1,24})\s*[\)\]]")
NUM_RE = re.compile(r"^[−–-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?%?$")
ERR_SPLIT_RE = re.compile(r"\s*(?:±|\+/-|\+-|±)\s*")
PAREN_ERR_RE = re.compile(r"^([−–-]?\d+(?:\.\d+)?)\s*[\(（]\s*([0-9.]+)\s*[\)）]\s*$")


def _clean_num(s):
    s = str(s).strip().replace(",", "").replace("−", "-").replace("–", "-")
    s = s.replace(" ", "").replace(" ", " ").strip()
    if s.endswith("%"):
        s = s[:-1].strip()
    return s


def cell_value(raw):
    """Parse a cell into a float, or None."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    s = _clean_num(raw)
    if not s or not NUM_RE.match(s):
        return None
    try:
        return float(s.rstrip("%"))
    except Exception:
        return None


def parse_cell(raw):
    """Return (value, error, error_kind) from a raw cell.

    error_kind is one of 'sd', 'sem', 'ci', 'unknown' when an error is parsed
    from a ± expression; None otherwise.
    """
    if raw is None:
        return None, None, None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw), None, None
    s = str(raw).strip()
    if not s:
        return None, None, None
    # "12.3 (0.4)" (APA-style) - only when the parenthesised part is a number
    m = PAREN_ERR_RE.match(s)
    if m and cell_value(m.group(1)) is not None:
        return cell_value(m.group(1)), cell_value(m.group(2)), "unknown"
    parts = ERR_SPLIT_RE.split(s)
    if len(parts) >= 2:
        v = cell_value(parts[0])
        e = cell_value(parts[1])
        if v is not None and e is not None:
            return v, abs(e), "unknown"
        return v, None, None
    v = cell_value(s)
    return v, None, None


def split_unit(header):
    h = str(header or "").strip()
    m = UNIT_RE.search(h)
    unit = m.group(1).strip() if m else ""
    name = UNIT_RE.sub("", h).strip() or h
    return name, unit


def norm_name(h):
    return re.sub(r"[^a-z0-9%]+", " ", str(h or "").lower()).strip()


def col_role(header):
    """Classify a header as category / value / error / n / series / other."""
    raw = str(header or "").strip()
    low = norm_name(split_unit(raw)[0])
    if not low:
        return "other"
    # exact-ish error tokens (also "x sd", "x sem")
    tokens = low.split()
    if low in ERROR_NAMES or tokens[-1:] and tokens[-1] in ERROR_NAMES:
        return "error"
    if re.search(r"\b(?:95\s*%\s*ci|confidence interval)\b", low):
        return "error"
    if low in N_NAMES or re.fullmatch(r"n\s*=?\s*\d*", low):
        return "n"
    if low in CAT_NAMES:
        return "category"
    if low in ("series", "variable", "metric", "gene", "protein", "metabolite",
               "analyte", "compound", "treatment_group"):
        return "series"
    return "value"


def base_name(header):
    """Strip unit and error token: 'Tumour volume (mm3) SD' -> 'tumour volume'."""
    name, _ = split_unit(header)
    low = norm_name(name)
    for tok in sorted(ERROR_NAMES, key=len, reverse=True):
        t = norm_name(tok)
        if low.endswith(" " + t):
            low = low[: -len(t)].strip()
            break
    return low


def error_kind_of(header):
    """Infer the error meaning from a column header."""
    low = norm_name(header)
    if re.search(r"\bsem\b|s\.?e\.?m", low):
        return "sem"
    if re.search(r"\bsd\b|\bstd\b|stdev|stddev", low):
        return "sd"
    if re.search(r"\bci\b|confidence", low):
        return "ci"
    return "unknown"


def _table_rows(doc, table):
    rows = table.get("rows") or []
    return [[("" if c is None else str(c)) for c in r] for r in rows]


def _header_and_body(rows):
    """Detect header row and return (header, body, body_row_offset_0based)."""
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if len(rows) < 2:
        return None, [], 0
    ncol = max(len(r) for r in rows)
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    header_i = 0
    for ri in range(min(3, len(rows) - 1)):
        probe = rows[ri]
        nonnum = sum(1 for c in probe if str(c).strip() and cell_value(c) is None)
        nums_below = sum(1 for r in rows[ri + 1:] for c in r if cell_value(c) is not None)
        if probe and nonnum >= max(1, ncol // 3) and nums_below >= 2:
            header_i = ri
            break
    header = rows[header_i]
    body = rows[header_i + 1:]
    return header, body, header_i + 1


def table_to_dataset(rows, doc, table):
    """Convert one table (list of rows) into a categories/series dataset with
    per-cell provenance. Returns None when the table is not chartable."""
    header, body, body_offset = _header_and_body(rows)
    if header is None:
        return None
    ncol = len(header)
    names = [split_unit(h) for h in header]
    roles = [col_role(h) for h in header]

    # ---- long format: category + series + value --------------------------
    cat_i = next((i for i, r in enumerate(roles) if r == "category"), None)
    if cat_i is None:
        # first mostly-text column with >=2 distinct values is the category
        for ci in range(ncol):
            vals = [r[ci] for r in body if str(r[ci]).strip()]
            if len(vals) >= 2 and sum(1 for v in vals if cell_value(v) is None) >= max(2, len(vals) * 0.8):
                cat_i = ci
                break
    series_i = next((i for i, r in enumerate(roles) if r == "series"), None)
    val_i = next((i for i, r in enumerate(roles)
                  if r == "value" and i != cat_i), None)
    if cat_i is not None and series_i is not None and val_i is not None:
        err_i = next((i for i, r in enumerate(roles) if r == "error" and i != cat_i), None)
        n_i = next((i for i, r in enumerate(roles) if r == "n" and i != cat_i), None)
        cats, order, data = [], [], {}
        row_of = {}
        for ri, r in enumerate(body):
            c = r[cat_i].strip()
            sname = r[series_i].strip() or "value"
            v, e, ek = parse_cell(r[val_i])
            if not c or v is None:
                continue
            if e is None and err_i is not None:
                e = cell_value(r[err_i])
                ek = error_kind_of(header[err_i]) if e is not None else None
            if c not in data.setdefault(sname, {}):
                row_of[(sname, c)] = ri
            data[sname][c] = (v, e, ek)
            if c not in cats:
                cats.append(c)
        out_series = []
        for si, (sname, mapping) in enumerate(data.items()):
            vals = [mapping.get(c, (None, None, None))[0] for c in cats]
            if sum(1 for v in vals if v is not None) < 1:
                continue
            errs = [mapping.get(c, (None, None, None))[1] for c in cats]
            cell_sources = []
            for c in cats:
                ri = row_of.get((sname, c))
                raw = body[ri][val_i] if ri is not None else ""
                cell_sources.append({
                    "doc": doc.get("name"), "page": table.get("page"),
                    "table": table.get("id"), "row": (body_offset + ri + 1) if ri is not None else None,
                    "col": val_i + 1, "header": header[val_i], "raw": raw,
                    "value": mapping.get(c, (None, None, None))[0],
                    "error": mapping.get(c, (None, None, None))[1],
                    **({"error_col": err_i + 1, "error_header": header[err_i],
                        "error_raw": body[ri][err_i]}
                       if err_i is not None and ri is not None and
                       mapping.get(c, (None, None, None))[1] is not None else {}),
                    "series_header": header[series_i], "category_value": c,
                    **({"n": cell_value(body[ri][n_i])} if n_i is not None and ri is not None else {}),
                })
            out_series.append({
                "name": sname, "values": vals,
                **({"errors": errs} if any(x is not None for x in errs) else {}),
                **({"error_kind": next((mapping[c][2] for c in cats
                                        if mapping.get(c) and mapping[c][2]), "unknown")}
                   if any(x is not None for x in errs) else {}),
                "color": COLORS[si % len(COLORS)],
                "unit": names[val_i][1],
                "source": {"doc": doc.get("name"), "table": table.get("id"),
                           "page": table.get("page"),
                           "columns": [header[cat_i], header[series_i], header[val_i]]},
                "cell_sources": cell_sources,
            })
        if out_series:
            return {"categories": cats, "series": out_series,
                    "x_name": names[cat_i][0], "x_unit": names[cat_i][1],
                    "y_name": names[val_i][0], "y_unit": names[val_i][1],
                    "format": "long", "table": table,
                    "row_map": {c: (body_offset + i + 1) for i, c in enumerate(cats)}}

    # ---- helper: group value columns with their error/n columns ----------
    value_cols = [i for i, r in enumerate(roles)
                  if r == "value" and i != cat_i]
    if not value_cols:
        return None
    groups = []  # [(col_index, err_index|None, n_index|None)]
    used = set()
    for ci in value_cols:
        err_i = n_i = None
        b = base_name(header[ci])
        for ei, er in enumerate(roles):
            if er != "error" or ei in used or ei == ci:
                continue
            eb = base_name(header[ei])
            if eb == b or (b and (eb.endswith(" " + b) or b.endswith(" " + eb) or eb == "")):
                err_i = ei
                used.add(ei)
                break
        for ni, nr in enumerate(roles):
            if nr != "n" or ni in used or ni == ci:
                continue
            nb = base_name(header[ni])
            if nb in ("", "n"):
                n_i = ni          # a generic n column applies to every group
                break
            if nb == b or (b and nb.endswith(" " + b)):
                n_i = ni
                used.add(ni)
                break
        groups.append((ci, err_i, n_i))

    # ---- numeric x axis (time/dose) --------------------------------------
    first_num = [cell_value(r[0]) for r in body]
    first_numeric = (len(body) >= 2 and sum(1 for v in first_num if v is not None) >=
                     max(2, int(len(body) * 0.8)))
    if first_numeric:
        x_name, x_unit = names[0]
        xs = [v if v is not None else i for i, v in enumerate(first_num)]
        series = []
        for ci, err_i, n_i in groups:
            if ci == 0:
                continue          # the first column is the numeric x axis
            vals, errs, cell_sources, ns = [], [], [], []
            for ri, r in enumerate(body):
                v, e, ek = parse_cell(r[ci])
                if e is None and err_i is not None:
                    e = cell_value(r[err_i])
                vals.append(v)
                errs.append(e)
                ns.append(cell_value(r[n_i]) if n_i is not None else None)
                cell_sources.append({"doc": doc.get("name"), "page": table.get("page"),
                                     "table": table.get("id"), "row": body_offset + ri + 1,
                                     "col": ci + 1, "header": header[ci], "raw": r[ci],
                                     "value": v, "error": e,
                                     **({"error_raw": r[err_i], "error_col": err_i + 1,
                                         "error_header": header[err_i]}
                                        if e is not None and err_i is not None else {}),
                                     "x_raw": r[0], "x": xs[ri]})
            if sum(1 for v in vals if v is not None) < 1:
                continue
            nm, unit = names[ci]
            s = {"name": nm or f"column {ci + 1}", "header": header[ci],
                 "unit": unit, "values": vals,
                 "color": COLORS[len(series) % len(COLORS)],
                 "source": {"doc": doc.get("name"), "table": table.get("id"),
                            "page": table.get("page"), "column": header[ci]},
                 "cell_sources": cell_sources}
            if any(e is not None for e in errs):
                s["errors"] = errs
                s["error_kind"] = (error_kind_of(header[err_i])
                                   if err_i is not None else "unknown")
            if any(n is not None for n in ns):
                s["sample_sizes"] = ns
            series.append(s)
        if series:
            return {"categories": [str(x) for x in xs], "x_values": xs,
                    "series": series, "x_name": x_name, "x_unit": x_unit,
                    "y_name": "", "y_unit": series[0].get("unit", ""),
                    "format": "xy", "table": table,
                    "row_map": {str(x): body_offset + i + 1 for i, x in enumerate(xs)}}

    # ---- wide format: category column + value columns --------------------
    first_col_text = sum(1 for r in body if r[0].strip() and cell_value(r[0]) is None)
    if cat_i is None and first_col_text >= max(2, len(body) // 2):
        cat_i = 0
    if cat_i is None:
        return None
    cats = [r[cat_i].strip() for r in body]
    series = []
    for ci, err_i, n_i in groups:
        if ci == cat_i:
            continue
        vals, errs, ns, cell_sources = [], [], [], []
        for ri, r in enumerate(body):
            v, e, ek = parse_cell(r[ci])
            if e is None and err_i is not None:
                e = cell_value(r[err_i])
            vals.append(v)
            errs.append(e)
            ns.append(cell_value(r[n_i]) if n_i is not None else None)
            cell_sources.append({"doc": doc.get("name"), "page": table.get("page"),
                                 "table": table.get("id"), "row": body_offset + ri + 1,
                                 "col": ci + 1, "header": header[ci], "raw": r[ci],
                                 "value": v, "error": e,
                                 **({"error_raw": r[err_i], "error_col": err_i + 1,
                                     "error_header": header[err_i]}
                                    if e is not None and err_i is not None else {}),
                                 "category_value": r[cat_i]})
        if sum(1 for v in vals if v is not None) < 1:
            continue
        name, unit = names[ci]
        s = {"name": name or f"column {ci + 1}", "header": header[ci],
             "unit": unit, "values": vals,
             "color": COLORS[len(series) % len(COLORS)],
             "source": {"doc": doc.get("name"), "table": table.get("id"),
                        "page": table.get("page"), "column": header[ci]},
             "cell_sources": cell_sources}
        if any(e is not None for e in errs):
            s["errors"] = errs
            s["error_kind"] = (error_kind_of(header[err_i])
                               if err_i is not None else "unknown")
        if any(n is not None for n in ns):
            s["sample_sizes"] = ns
        series.append(s)
    if series:
        return {"categories": cats, "series": series,
                "x_name": names[cat_i][0], "x_unit": names[cat_i][1],
                "y_name": "", "y_unit": series[0].get("unit", ""),
                "format": "wide", "table": table,
                "row_map": {c: body_offset + i + 1 for i, c in enumerate(cats)}}

    # ---- numeric-only matrix (heatmap input) -----------------------------
    num_cols = [i for i in range(ncol)
                if sum(1 for r in body if cell_value(r[i]) is not None) >= 2]
    if num_cols:
        series = []
        for ci in num_cols:
            name, unit = names[ci]
            s = {"name": name or f"series {len(series) + 1}", "unit": unit,
                 "values": [cell_value(r[ci]) for r in body],
                 "color": COLORS[len(series) % len(COLORS)],
                 "source": {"doc": doc.get("name"), "table": table.get("id"),
                            "page": table.get("page"), "column": header[ci]},
                 "cell_sources": [{"doc": doc.get("name"), "page": table.get("page"),
                                   "table": table.get("id"), "row": body_offset + ri + 1,
                                   "col": ci + 1, "header": header[ci], "raw": r[ci],
                                   "value": cell_value(r[ci])}
                                  for ri, r in enumerate(body)]}
            series.append(s)
        return {"categories": [str(i + 1) for i in range(len(body))],
                "series": series, "x_name": "index", "x_unit": "",
                "y_name": "", "y_unit": series[0].get("unit", ""),
                "format": "matrix", "table": table,
                "row_map": {str(i + 1): body_offset + i + 1 for i in range(len(body))}}
    return None


def dataset_to_spec(ds, title, chart_type=None, fig_id="figure", chart_cfg=None):
    cats = ds["categories"]
    chart_cfg = chart_cfg if isinstance(chart_cfg, dict) else {}
    series = []
    for s in ds["series"]:
        out = {k: v for k, v in s.items() if k not in ("header", "unit")}
        series.append(out)
    if ds.get("x_values") and chart_type in ("line", "scatter", "scatter_line"):
        for s in series:
            s["values"] = [[x, y] for x, y in zip(ds["x_values"], s.get("values") or [])
                           if y is not None]
            if s.get("errors"):
                s["errors"] = [e for x, y, e in zip(ds["x_values"], s["values"],
                                                    s["errors"]) if y is not None]
    if chart_type is None:
        chart_type = chart_cfg.get("type")
    if chart_type is None:
        time_like = any(re.search(r"time|hour|day|week|min|dose|concentration",
                                  str(c), re.I) for c in cats[:6])
        n_series = len(series)
        chart_type = "line" if (time_like or ds.get("x_values")) else \
            ("bar_grouped" if n_series > 1 else "bar")
    x_lab = ds.get("x_name") or ""
    y_lab = ds.get("y_name") or ""
    if ds.get("x_unit"):
        x_lab = f"{x_lab} ({ds['x_unit']})" if x_lab else f"({ds['x_unit']})"
    if ds.get("y_unit"):
        y_lab = f"{y_lab} ({ds['y_unit']})" if y_lab else f"({ds['y_unit']})"
    x_lab = chart_cfg.get("x_label") or x_lab
    y_lab = chart_cfg.get("y_label") or y_lab
    has_errors = any(s.get("errors") for s in series)
    error_kind = next((s.get("error_kind") for s in series if s.get("errors")), None)
    sample_sizes = None
    for s in series:
        if s.get("sample_sizes"):
            sample_sizes = s["sample_sizes"]
            break
    chart = {"type": chart_type, "x_label": x_lab, "y_label": y_lab,
             "grid": chart_cfg.get("grid", True),
             "show_legend": chart_cfg.get("show_legend", True)}
    if has_errors or chart_cfg.get("error_bars"):
        chart["error_bars"] = True
        chart["error_bar_kind"] = chart_cfg.get("error_bar_kind") or error_kind or "unknown"
    if sample_sizes:
        chart["sample_sizes"] = sample_sizes
        chart["show_n"] = chart_cfg.get("show_n", True)
    for k in ("significance", "reference_lines", "x_tick_rotation", "log_x", "log_y",
              "y_min", "y_max", "value_labels", "show_n", "panels"):
        if k in chart_cfg:
            chart[k] = chart_cfg[k]
    spec = {
        "schema_version": "1.0",
        "figure_id": fig_id,
        "kind": "chart",
        "title": title or "",
        "canvas": {"width": 1200, "height": 800, "background": "#FFFFFF",
                   "units_per_inch": 100},
        "style": {"font_family": "DejaVu Sans, Noto Sans CJK SC, sans-serif",
                  "base_font_size": 18, "dpi": 300, "palette": "okabe-ito"},
        "layers": [{"id": "layer-main", "z": 1}, {"id": "layer-legend", "z": 9}],
        "legend": [{"key": s["name"], "label": s["name"], "color": s["color"],
                    "shape": "line" if chart_type in ("line", "scatter") else "box"}
                   for s in series],
        "data": {"categories": cats, "series": series,
                 **({"x_unit": ds["x_unit"]} if ds.get("x_unit") else {}),
                 **({"y_unit": ds["y_unit"]} if ds.get("y_unit") else {}),
                 **({"row_map": ds["row_map"]} if ds.get("row_map") else {}),
                 **({"significance": chart_cfg["significance"]}
                    if chart_cfg.get("significance") else {})},
        "chart": chart,
        "exports": {"formats": ["svg", "png", "pdf"], "png_dpi": 300},
        "provenance": {"table": ds.get("table", {}).get("id"),
                       "doc": ds.get("table", {}).get("doc"),
                       "page": ds.get("table", {}).get("page"),
                       "format": ds.get("format")},
    }
    # Propagate errors into the top-level series copies as well.
    for s in spec["data"]["series"]:
        if s.get("errors"):
            pass
    return spec


def find_case_datasets(case):
    """Accept pre-structured chart data embedded in case.json."""
    out = []
    if not isinstance(case, dict):
        return out
    for key in ("chart_data", "chart", "data"):
        d = case.get(key)
        if isinstance(d, dict) and isinstance(d.get("series"), list):
            cats = d.get("categories") or []
            series = []
            for i, s in enumerate(d["series"]):
                if isinstance(s, dict) and isinstance(s.get("values"), list):
                    item = {"name": s.get("name") or f"series {i + 1}",
                            "values": s["values"],
                            "color": s.get("color") or COLORS[i % len(COLORS)],
                            "source": s.get("source") or {"case": key}}
                    for k in ("errors", "error_kind", "sample_sizes", "cell_sources"):
                        if s.get(k):
                            item[k] = s[k]
                    series.append(item)
            if series:
                out.append({"categories": cats, "series": series,
                            "x_name": d.get("x") or "", "x_unit": d.get("x_unit") or "",
                            "y_name": d.get("y") or "", "y_unit": d.get("y_unit") or "",
                            "format": "case", "table": {"id": f"case:{key}"}})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources")
    ap.add_argument("--case")
    ap.add_argument("--out", required=True)
    ap.add_argument("--chart-type",
                    choices=["bar", "line", "scatter", "bar_stacked", "bar_grouped",
                             "box", "heatmap"])
    ap.add_argument("--title", default="")
    args = ap.parse_args()

    sources = read_json(args.sources) if args.sources and os.path.isfile(args.sources) else {}
    case = read_json(args.case) if args.case and os.path.isfile(args.case) else {}
    datasets = []
    warnings = []

    for ds in find_case_datasets(case):
        datasets.append(ds)
    for doc in sources.get("documents", []):
        if doc.get("kind") == "csv" and doc.get("csv_rows"):
            ds = table_to_dataset(doc["csv_rows"], doc,
                                  {"id": f"{doc.get('doc_index', 1)}-csv",
                                   "page": 1, "doc": doc.get("name")})
            if ds:
                datasets.append(ds)
        for t in doc.get("tables", []) or []:
            ds = table_to_dataset(t.get("rows") or [], doc, t)
            if ds:
                datasets.append(ds)
        j = doc.get("json")
        if isinstance(j, dict) and isinstance(j.get("series"), list):
            for ds in find_case_datasets({"data": j}):
                datasets.append(ds)

    out_dir = Path(args.out).parent
    specs_dir = out_dir / "chart_specs"
    specs = []
    for i, ds in enumerate(datasets):
        title = args.title or (case.get("title") if isinstance(case, dict) else "") or ""
        fig_id = f"chart-{i + 1}"
        chart_cfg = case.get("chart") if isinstance(case, dict) else None
        if not isinstance(chart_cfg, dict):
            chart_cfg = {}
        if args.chart_type:
            chart_cfg = {**chart_cfg, "type": args.chart_type}
        spec = dataset_to_spec(ds, title, chart_cfg.get("type"), fig_id=fig_id,
                               chart_cfg=chart_cfg)
        sp = specs_dir / f"{fig_id}.json"
        ensure_dir(specs_dir)
        write_json(sp, spec)
        n_err = sum(1 for s in spec["data"]["series"] if s.get("errors"))
        specs.append({"spec": str(sp), "series": len(ds["series"]),
                      "categories": len(ds["categories"]),
                      "series_with_errors": n_err,
                      "table": ds.get("table", {}).get("id"),
                      "doc": ds.get("table", {}).get("doc")})
        if i == 0:
            write_json(out_dir / "chart_spec.json", spec)

    model = {
        "created_at": now_utc_iso(),
        "datasets": [{"categories": ds["categories"], "series": ds["series"],
                      "format": ds.get("format"), "table": ds.get("table", {}).get("id"),
                      "doc": ds.get("table", {}).get("doc"),
                      "page": ds.get("table", {}).get("page"),
                      "row_map": ds.get("row_map")}
                     for ds in datasets],
        "specs": specs,
        "warnings": warnings,
    }
    write_json(args.out, model)
    print(json.dumps({"out": args.out, "datasets": len(datasets),
                      "specs": specs, "warnings": warnings},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
