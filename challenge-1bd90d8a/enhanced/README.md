# Source-Value Data Charts - skill package

**Task:** 科研数据图表生成与编辑 Skill / A Skill for Creating and Editing
Scientific Data Figures (workorder `source_value_chart`).

Turn source tables/data into publication charts whose values, units, error
bars, legend and colours are traceable to the source, and keep an editable
chart source.

This package is a self-contained skill for the DeepSeek Harness (and any
tool-using agent): `SKILL.md` tells the harness what to do, the scripts extract
sources, ingest tables with cell-level provenance, render an editable SVG plus
PNG/PDF, validate provenance and export compliance, and assemble `result.json`.

## Pipeline

```
case + materials
  → inventory_case.py
  → extract_sources.py           (page/block text, reading order, tables, captions, OCR)
  → ingest_data.py               (wide/long/xy/matrix -> categories, series, errors, n,
                                  units, cell_sources -> chart_specs/*.json)
  → figure_spec.json             (agent-reviewed: data + chart + legend + style)
  → build_figure.py              (editable SVG + data-* provenance + 300-DPI PNG + vector PDF)
  → validate_figure.py           (values vs source cells, geometry vs values, units,
                                  error bars, legend, sample size, palette, exports)
  → topic_lint.py                (workorder vocabulary/structure)
  → finalize_result.py           (result.json + provenance.json + figure_map.json + data_map.csv)
```

`quickstart.py` runs the whole mechanical chain in one command.

## What makes the chart traceable

- `ingest_data.py` keeps `cell_sources` for every value: document, page, table
  id, 1-based row/column, header, raw cell text, parsed value and error.
- `build_figure.py` embeds those references in the editable SVG itself:
  `data-value`, `data-error`, `data-category`, `data-source-doc`,
  `data-source-table`, `data-source-row`, `data-source-col`,
  `data-source-raw` on each bar/point/heatmap cell.
- `validate_figure.py` re-reads the SVG and checks (a) every drawn value equals
  its source cell within 1e-6, (b) every `data-value` equals the spec, and
  (c) bar heights / point positions track the values linearly (R² >= 0.995).
- `finalize_result.py` writes `figure_map.json` (element id -> cell plus a
  `source_to_elements` reverse index) and `data_map.csv` (one row per plotted
  value, Excel/pandas friendly).

## Dependencies

- Python 3.9+ standard library core.
- Optional: matplotlib + numpy (primary renderer; `build_figure.py` auto-finds
  an interpreter that has them, including conda), PyMuPDF (PDF text/table/OCR),
  python-docx / openpyxl / python-pptx (office formats), PIL, cairosvg or
  rsvg-convert/inkscape (SVG -> PNG/PDF), LibreOffice + poppler-utils
  (`pdftoppm`, `pdfinfo`, `pdffonts`) as extra export/verification paths,
  tesseract (OCR).
- Every optional dependency is detected at runtime and the chosen path is
  recorded in `render_report.json`; nothing is silently assumed.

## Colour, fonts and style

- Series colours default to the Okabe-Ito colour-blind-safe palette
  (`styles/palettes.json` also includes Paul Tol bright/muted and grayscale).
- The matplotlib font list falls back through DejaVu Sans -> Noto Sans CJK SC
  -> Source Han Sans SC -> WenQuanYi -> Droid Sans Fallback -> SimHei ->
  Microsoft YaHei, so Chinese labels keep real glyphs where a CJK font exists.
- `styles/journal-nature.json`, `styles/journal-cell.json` and
  `styles/slide-16x9.json` are generic, reusable presets applied with
  `scripts/apply_style.py`. They are **not** official journal templates; check
  the target journal's current author guidelines.

## Self-test

```bash
python3 tests/run_selftest.py
```

It exercises a synthetic multi-column PDF, table detection/reading order,
schematic and chart rendering, validation, result assembly and source-preserving
SVG editing. Additional end-to-end charts (grouped bars with SD error bars and
`n`, stacked bars, heatmap, box with replicates, CJK labels) are documented in
`VALIDATION.md`. These are plumbing/self-tests, not an official score.

## Scope and limitations

- The skill renders what the spec says; it does not choose the statistical test
  or recompute significance. `significance` annotations are carried from the
  case/source, never invented.
- Table detection depends on the PDF's real structure or a good text layer; a
  scanned table without OCR must be transcribed (and disclosed) by the agent.
- The style presets are publication-shaped approximations, not licensed
  journal templates.
- Exact per-cell provenance requires the data to come from a parsed table or
  case-embedded data; values typed in by hand must carry `status: "inferred"`
  and a reason.
- Box plots need replicate-level data; means alone produce a bar/point chart,
  not a box plot.
