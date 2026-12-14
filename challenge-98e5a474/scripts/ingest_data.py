#!/usr/bin/env python3
"""Turn source tables (CSV/TSV/JSON/XLSX/PDF tables) into a chart spec.

The chart spec is generated from the *same* table that is cited as the source:
series names, values, colours and legend entries are produced in one pass, so a
legend cannot silently disagree with the data. Units are parsed from column
headers such as "Body weight (g)" and carried into the axis labels.

Usage:
  ingest_data.py --sources /app/work/sources.json --out /app/work/data_model.json
                 [--case /input/case.json] [--chart-type bar|line|scatter]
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

COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
          "#8c564b", "#e377c2", "#17becf", "#7f7f7f", "#bcbd22"]
CAT_NAMES = {"condition", "conditions", "group", "groups", "treatment", "treatments",
             "time", "timepoint", "time_point", "day", "days", "dose", "genotype",
             "sample", "samples", "category", "categories", "x", "label"}
VAL_NAMES = {"value", "values", "mean", "measurement", "response", "expression",
             "signal", "intensity", "count", "counts", "rate", "level", "levels",
             "y", "score", "abundance", "concentration"}
UNIT_RE = re.compile(r"[\(\[]\s*([^\)\]]{1,24})\s*[\)\]]")


def cell_num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip().replace(",", "")
    s = re.sub(r"\s*[±+\-]\s*\d+(?:\.\d+)?\s*$", "", s)  # strip "12.3 ± 0.4" error
    m = re.match(r"^[−-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$", s)
    if not m:
        return None
    try:
        return float(s.replace("−", "-"))
    except Exception:
        return None


def split_unit(header):
    h = str(header or "").strip()
    m = UNIT_RE.search(h)
    unit = m.group(1).strip() if m else ""
    name = UNIT_RE.sub("", h).strip() or h
    return name, unit


def table_to_dataset(rows, doc, table):
    rows = [[("" if c is None else str(c)).strip() for c in r] for r in rows]
    rows = [r for r in rows if any(c for c in r)]
    if len(rows) < 2:
        return None
    ncol = max(len(r) for r in rows)
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    # header detection: first non-empty row with mostly text and numeric data below
    header = None
    for ri in range(min(3, len(rows) - 1)):
        probe = rows[ri]
        nonnum = sum(1 for c in probe if c and cell_num(c) is None)
        nums_below = sum(1 for r in rows[ri + 1:] for c in r if cell_num(c) is not None)
        if probe and nonnum >= max(1, ncol // 3) and nums_below >= 2:
            header = probe
            body = rows[ri + 1:]
            break
    if header is None:
        header = [f"col{i + 1}" for i in range(ncol)]
        body = rows
    names = [split_unit(h) for h in header]
    # long format?
    low = [n.lower() for n, _ in names]
    cat_i = next((i for i, n in enumerate(low) if n in CAT_NAMES), None)
    val_i = next((i for i, n in enumerate(low) if n in VAL_NAMES), None)
    series_col = next((i for i, n in enumerate(low) if n in ("series", "variable", "metric", "gene", "protein")), None)
    if cat_i is not None and val_i is not None and series_col is not None:
        cats, series = [], {}
        for r in body:
            c = r[cat_i]
            s = r[series_col] or "value"
            v = cell_num(r[val_i])
            if not c or v is None:
                continue
            if c not in cats:
                cats.append(c)
            series.setdefault(s, {})[c] = v
        out_series = []
        for si, (sname, mapping) in enumerate(series.items()):
            vals = [mapping.get(c) for c in cats]
            if sum(1 for v in vals if v is not None) < 2:
                continue
            out_series.append({"name": sname, "values": vals,
                               "color": COLORS[si % len(COLORS)],
                               "source": {"doc": doc.get("name"),
                                          "table": table.get("id"),
                                          "page": table.get("page"),
                                          "columns": [header[cat_i], header[series_col], header[val_i]]}})
        if out_series:
            return {"categories": cats, "series": out_series,
                    "x_name": names[cat_i][0], "x_unit": names[cat_i][1],
                    "y_name": names[val_i][0], "y_unit": names[val_i][1],
                    "format": "long", "table": table}
    # numeric x-axis: first column is a time/dose/index axis, other columns are
    # measured series. Keep the raw x values so the chart can use a real axis.
    first_col_nums = [cell_num(r[0]) for r in body]
    first_numeric = (sum(1 for v in first_col_nums if v is not None) >= max(2, len(body) * 0.8)
                     and any(cell_num(r[ci]) is not None for r in body
                             for ci in range(1, ncol)))
    if first_numeric:
        x_name, x_unit = names[0]
        xs = [v if v is not None else i for i, v in enumerate(first_col_nums)]
        series = []
        for ci in range(1, ncol):
            vals = [cell_num(r[ci]) for r in body]
            if sum(1 for v in vals if v is not None) < 2:
                continue
            nm, unit = names[ci]
            series.append({"name": nm or f"column {ci + 1}", "header": header[ci],
                           "unit": unit, "values": vals,
                           "color": COLORS[len(series) % len(COLORS)],
                           "source": {"doc": doc.get("name"), "table": table.get("id"),
                                      "page": table.get("page"), "column": header[ci]}})
        if series:
            return {"categories": [str(x) for x in xs], "x_values": xs,
                    "series": series, "x_name": x_name, "x_unit": x_unit,
                    "y_name": "", "y_unit": series[0].get("unit", ""),
                    "format": "xy", "table": table}
    # wide format: first text-ish column = categories, numeric columns = series
    first_col_text = sum(1 for r in body if r[0] and cell_num(r[0]) is None)
    if first_col_text >= max(2, len(body) // 2):
        cats = [r[0] for r in body]
        series = []
        for ci in range(1, ncol):
            vals = [cell_num(r[ci]) for r in body]
            ok = sum(1 for v in vals if v is not None)
            if ok < 2:
                continue
            name, unit = names[ci]
            series.append({"name": name or f"column {ci + 1}",
                           "header": header[ci], "unit": unit,
                           "values": vals, "color": COLORS[len(series) % len(COLORS)],
                           "source": {"doc": doc.get("name"), "table": table.get("id"),
                                      "page": table.get("page"), "column": header[ci]}})
        if series:
            return {"categories": cats, "series": series,
                    "x_name": names[0][0], "x_unit": names[0][1],
                    "y_name": "", "y_unit": series[0].get("unit", ""),
                    "format": "wide", "table": table}
    # numeric-only matrix (e.g. correlation / heatmap input)
    num_cols = [ci for ci in range(ncol)
                if sum(1 for r in body if cell_num(r[ci]) is not None) >= 2]
    if len(num_cols) >= 1:
        series = []
        for ci in num_cols:
            name, unit = names[ci]
            series.append({"name": name or f"series {len(series) + 1}", "unit": unit,
                           "values": [cell_num(r[ci]) for r in body],
                           "color": COLORS[len(series) % len(COLORS)],
                           "source": {"doc": doc.get("name"), "table": table.get("id"),
                                      "page": table.get("page"), "column": header[ci]}})
        return {"categories": [str(i + 1) for i in range(len(body))],
                "series": series, "x_name": "index", "x_unit": "",
                "y_name": "", "y_unit": series[0].get("unit", ""),
                "format": "matrix", "table": table}
    return None


def dataset_to_spec(ds, title, chart_type=None, fig_id="figure", chart_cfg=None):
    cats = ds["categories"]
    chart_cfg = chart_cfg if isinstance(chart_cfg, dict) else {}
    series = [{k: v for k, v in s.items() if k not in ("header", "unit")}
              for s in ds["series"]]
    if ds.get("x_values"):
        # line/scatter with a numeric x axis: emit (x, y) pairs
        for s in series:
            s["values"] = [[x, y] for x, y in zip(ds["x_values"], s.get("values") or [])
                           if y is not None]
    if chart_type is None:
        chart_type = chart_cfg.get("type")
    if chart_type is None:
        time_like = any(re.search(r"time|hour|day|week|min", str(c), re.I) for c in cats[:6])
        chart_type = "line" if time_like else "bar"
    x_lab = ds.get("x_name") or ""
    y_lab = ds.get("y_name") or ""
    if ds.get("x_unit"):
        x_lab = f"{x_lab} ({ds['x_unit']})" if x_lab else f"({ds['x_unit']})"
    if ds.get("y_unit"):
        y_lab = f"{y_lab} ({ds['y_unit']})" if y_lab else f"({ds['y_unit']})"
    x_lab = chart_cfg.get("x_label") or x_lab
    y_lab = chart_cfg.get("y_label") or y_lab
    return {
        "schema_version": "1.0",
        "figure_id": fig_id,
        "kind": "chart",
        "title": title or "",
        "canvas": {"width": 1200, "height": 800, "background": "#FFFFFF",
                   "units_per_inch": 100},
        "style": {"font_family": "DejaVu Sans", "base_font_size": 18},
        "layers": [{"id": "layer-main", "z": 1}, {"id": "layer-legend", "z": 9}],
        "legend": [{"key": s["name"], "label": s["name"], "color": s["color"],
                    "shape": "line" if chart_type in ("line", "scatter") else "box"}
                   for s in series],
        "data": {"categories": cats, "series": series},
        "chart": {"type": chart_type, "x_label": x_lab, "y_label": y_lab,
                  "grid": True, "show_legend": True},
        "exports": {"formats": ["svg", "png", "pdf"], "png_dpi": 300},
        "provenance": {"table": ds.get("table", {}).get("id"),
                       "doc": ds.get("table", {}).get("doc"),
                       "page": ds.get("table", {}).get("page"),
                       "format": ds.get("format")},
    }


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
                    series.append({"name": s.get("name") or f"series {i + 1}",
                                   "values": s["values"],
                                   "color": s.get("color") or COLORS[i % len(COLORS)],
                                   "source": s.get("source") or {"case": key}})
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
    ap.add_argument("--chart-type", choices=["bar", "line", "scatter", "bar_stacked"])
    ap.add_argument("--title", default="")
    args = ap.parse_args()

    sources = read_json(args.sources) if args.sources and os.path.isfile(args.sources) else {}
    case = read_json(args.case) if args.case and os.path.isfile(args.case) else {}
    datasets = []
    warnings = []

    # 1) case-embedded data
    for ds in find_case_datasets(case):
        datasets.append(ds)
    # 2) documents / tables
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
        # JSON documents that already contain a series list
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
        specs.append({"spec": str(sp), "series": len(ds["series"]),
                      "categories": len(ds["categories"]),
                      "table": ds.get("table", {}).get("id"),
                      "doc": ds.get("table", {}).get("doc")})
        if i == 0:
            write_json(out_dir / "chart_spec.json", spec)

    model = {
        "created_at": now_utc_iso(),
        "datasets": [{"categories": ds["categories"], "series": ds["series"],
                      "format": ds.get("format"), "table": ds.get("table", {}).get("id"),
                      "doc": ds.get("table", {}).get("doc"),
                      "page": ds.get("table", {}).get("page")}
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
