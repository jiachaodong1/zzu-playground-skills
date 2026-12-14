---
name: source-value-data-charts
description: Generate and edit publication-ready scientific data charts from actual source tables, with every bar/point/cell traceable to a source cell (document, table, row, column), error-bar meaning, units, sample sizes, significance annotations, legend/data alignment, and real editable SVG plus 300-DPI PNG and vector PDF exports. Use for bar/grouped/stacked bar, line, scatter, box, heatmap, dose-response and multi-panel figures built from CSV/TSV/XLSX/PDF tables or JSON data, and for source-preserving chart edits.
---

# Source-Value Data Charts

A source-bound pipeline for turning research data into a figure a reviewer can
check: **editable source + compliant exports + a cell-level map from every
graphical element back to the table it came from.**

This skill is written for a tool-using agent harness (DeepSeek Harness, Claude
Code, Codex, or similar). Run the scripts; do not hand-wave the outputs.

**Workorder:** `source_value_chart`. The platform runs the same fixed cases
with and without this skill; the judge checks scientific correctness, source
traceability and editability, not decoration.

## Non-negotiables

1. **Never invent data.** Every category, series, value, error, unit, sample
   size, significant difference and axis range must come from the actual case
   materials (or be marked `inferred` / `unknown` with a reason). Fabricated
   numbers or gene/compound names are hard failures.
2. **The legend is generated from the same series list as the plot.** Change the
   data and re-render; the legend, colours and markers change with it.
3. **One colour per series, from a colour-blind-safe palette.** Never reuse a
   colour for two categories; never encode a value only by hue where a label
   can carry it.
4. **Error bars have a stated meaning.** SD / SEM / 95% CI / range must be
   declared in the spec and visible in the caption or axis note; an unexplained
   error bar is a failure.
5. **Bars start at zero** unless the source or the task explicitly says
   otherwise. A truncated bar axis is misleading.
6. **Editability is part of correctness.** The primary artifact is an SVG with
   real `<text>` elements and stable ids; matplotlib text is never outlined
   (`svg.fonttype=none`) and PDF fonts are embedded (Type 42).
7. **Text files only in the skill package.** Runtime outputs (`.svg`, `.png`,
   `.pdf`) are produced under `/app/output`, not shipped inside the skill.

## Start here (one command)

Set the skill directory once (the evaluator installs it at `/skills/weekly-skill`;
if it is mounted elsewhere, point `SKILL_DIR` there):

```bash
SKILL_DIR=/skills/weekly-skill
[ -f "$SKILL_DIR/SKILL.md" ] || SKILL_DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"
```

Then run the full mechanical pipeline:

```bash
python3 "$SKILL_DIR/scripts/quickstart.py" \
  --case /input/case.json --task /input/task.md \
  --out /app/output --work /app/work
```

`quickstart.py` does: inventory -> source extraction (PDF/text/CSV/JSON/DOCX/
XLSX/PPTX/images) -> table ingestion with cell-level provenance -> draft
`figure_spec.json` -> SVG/PNG/PDF render -> validation -> `result.json`.
It writes a valid, honest first deliverable even when the science still needs
your review. Read `/app/work/seed_report.json` and `/app/work/data_model.json`
next.

If `/app/work/figure_spec.json` already exists, quickstart reuses it; pass
`--force-seed` only when you want a fresh draft. Use `--reuse` to skip
extraction when iterating.

**Interpreter note.** `build_figure.py` looks for any interpreter that can
import matplotlib (including a conda Python) and re-executes itself there, so a
bare `python3` without the scientific stack still renders through the
high-fidelity backend. If no matplotlib exists at all it falls back to the
dependency-free native SVG chart renderer and says so in `render_report.json`.

## Inputs

At evaluation time a case provides:

- `/input/case.json` — case id, task description, material pointers, output contract.
- `/input/task.md` — the full task statement.
- Material files referenced by the case (CSV/TSV/XLSX, PDF, text, JSON, images)
  and possibly an original figure to edit (SVG).

Read the actual files. Print the case and list the directory; do not infer
content from labels or filenames:

```bash
python3 -c "import json;print(json.dumps(json.load(open('/input/case.json')),ensure_ascii=False,indent=1)[:8000])"
ls -la /input /app/output /app/work 2>/dev/null
```

If `case.json` nests an `output_contract`, preserve **every** field in
`result.json`; when the contract names a file, use that filename (the finalizer
creates contract-named copies where it can). Missing material is recorded, not
replaced by invented content.

## Workflow

### Step 1 — Inventory and extract sources

```bash
python3 "$SKILL_DIR/scripts/inventory_case.py" --case /input/case.json \
  --out /app/work/inventory.json
python3 "$SKILL_DIR/scripts/extract_sources.py" --case /input/case.json \
  --out /app/work/sources.json --ocr auto
```

`sources.json` contains page/block text in reading order (multi-column aware),
running headers/footers separated, section hierarchy, tables with cells,
captions, formulas, references, and an evidence index
`block_id -> {doc, page, bbox, text}`. If the default line-based detector misses
a borderless table, a fallback is attempted only below a table caption within
the same column and contiguous text region; whole-page text detection is never
used. Its `caption_id` and `source_blocks` use the same document-prefixed IDs as
the evidence index. Check the page count, whether the PDF had a text layer (OCR
fallback marks `ocr_unavailable`), and whether the table you need was actually
detected. Encrypted/corrupt files are reported, never skipped silently.

### Step 2 — Ingest tables into a chart data model

```bash
python3 "$SKILL_DIR/scripts/ingest_data.py" \
  --sources /app/work/sources.json --case /input/case.json \
  --out /app/work/data_model.json
```

`ingest_data.py` recognises wide, long, numeric-x (time/dose) and matrix
formats, parses units from headers (`Body weight (g)`), parses errors from
`12.3 ± 0.4` cells **and** from separate `SD`/`SEM`/`SE`/`CI` columns, picks up
`n` / sample-size columns, and writes `chart_specs/*.json` plus
`data_model.json`. Every value keeps a `cell_sources` entry:

```json
{"doc": "data.csv", "page": 1, "table": "1-csv", "row": 3, "col": 2,
 "header": "Vehicle", "raw": "100 ± 8", "value": 100.0, "error": 8.0}
```

Then **review it against the source**: the right table, the right header row,
units, error meaning (SD vs SEM), category order, missing cells. Fix the data
model before drawing if anything is wrong.

### Step 3 — Author or repair the figure spec

Write `/app/work/figure_spec.json` (or repair the seeded one). The spec is the
editable source of truth: data, geometry, text, style, legend and provenance.
Full contract: `schema/figure_spec.schema.json`.

Chart spec essentials:

```json
{
  "kind": "chart",
  "data": {
    "categories": ["Day 0", "Day 7"],
    "x_unit": "days", "y_unit": "mm3",
    "series": [{
      "name": "Vehicle", "values": [100, 240], "errors": [8, 20],
      "error_kind": "sd", "sample_sizes": [6, 6], "color": "#0072B2",
      "cell_sources": [{"doc": "data.csv", "table": "1-csv", "row": 2,
                        "col": 2, "raw": "100 ± 8", "value": 100, "error": 8}]
    }]
  },
  "chart": {
    "type": "bar_grouped", "x_label": "Time (days)",
    "y_label": "Tumour volume (mm3)", "error_bars": true,
    "error_bar_kind": "sd", "show_n": true,
    "significance": [{"group1": "Day 7", "group2": "Day 7", "label": "**",
                      "p": 0.004}],
    "significance_note": "Two-way ANOVA with Tukey post-hoc; ** p<0.01"
  },
  "legend": [{"key": "Vehicle", "label": "Vehicle", "color": "#0072B2",
              "shape": "box"}]
}
```

Rules:

- `chart.type`: `bar`, `bar_grouped`, `bar_stacked`, `line`, `scatter`, `box`,
  `heatmap`. Dose-response is `line`/`scatter` with `"log_x": true`.
- `data.categories` and each `series.values` must have equal length; use
  `null` for a missing point (it is not drawn and must be disclosed).
- `data.x_unit`/`y_unit` come from the source headers; the axis labels must
  contain the unit. If the source normalises values, say so in `chart.notes`.
- `errors` + `error_bars: true` + `error_bar_kind` are required together.
- `sample_sizes` (or per-series `sample_sizes`) drives the `n=` strip.
- `significance` brackets reference category labels (or 0-based indices) and
  must carry `label` (stars) or `p`; `significance_note` states the test.
- **Never type numbers from memory.** Copy them from `data_model.json`
  (`chart_specs/chart-1.json` already contains values, errors, colours, legend
  and `cell_sources` in one pass).
- For a **box** plot, `series.replicates` (list of replicate lists per
  category) is required; means alone are not a box plot.
- For an **edit** case (`mode: "edit"`), preserve the original source file, its
  ids, groups and layers; apply a patch instead of regenerating (see below).

Optional fast lint before rendering:

```bash
python3 "$SKILL_DIR/scripts/spec_lint.py" --spec /app/work/figure_spec.json
```

### Step 4 — Render editable SVG + exports

```bash
python3 "$SKILL_DIR/scripts/build_figure.py" \
  --spec /app/work/figure_spec.json --out /app/output \
  --formats svg,png,pdf --dpi 300
```

Backends: matplotlib when importable (real `<text>`, embedded fonts); otherwise
the dependency-free native SVG renderer (axes, ticks, bars, stacked bars, lines,
scatter, box, heatmap, error bars, significance brackets, `n=` strip). PNG/PDF
conversion tries cairosvg -> rsvg-convert -> inkscape -> LibreOffice ->
PDF-derived raster. No backend means no silent empty file: the failure is
reported.

Outputs:

- `figure.svg` — layered, real `<text>` with stable ids, no `<image>`, and
  **`data-*` provenance attributes on every bar/point/cell**
  (`data-value`, `data-error`, `data-category`, `data-source-doc`,
  `data-source-table`, `data-source-row`, `data-source-col`,
  `data-source-raw`). The vector file itself is auditable.
- `figure.png` — >= 300 DPI, white background (pHYs metadata written).
- `figure.pdf` — vector, fonts embedded, text extractable.
- `render_report.json` — backend, sizes, DPI, fonts, hashes, warnings.

### Step 5 — Validate and iterate

```bash
python3 "$SKILL_DIR/scripts/validate_figure.py" \
  --spec /app/work/figure_spec.json --sources /app/work/sources.json \
  --data /app/work/data_model.json --case /input/case.json --out /app/output
```

Checks include: schema/ids, element id addressability, text ids, provenance
presence and quote matching, legend <-> category one-to-one, legend <-> series
colour/length equality, **drawn values vs source cells (1e-6)**, **SVG
data-value attributes vs spec**, **drawn bar heights / point positions vs
values (linear fit R² >= 0.995)**, error-bar meaning, bar baseline, axis units,
sample sizes, significance references, colour-blind palette, SVG text/no-raster,
PNG DPI, PDF fonts/text, overlap, and result contract fields.

Fix every `fail` and re-render. Each `warn` must be disclosed in
`result.json.uncertainty`. `checks.json` is the evidence that the export was
inspected; `figure_map.json` + `data_map.csv` are the bidirectional
element <-> source-cell index.

### Step 6 — Finalize the structured result

```bash
python3 "$SKILL_DIR/scripts/finalize_result.py" \
  --case /input/case.json --work /app/work --out /app/output
```

This copies the spec beside the figure, writes `figure_map.json` (element id ->
value/error/source cell, plus `source_to_elements` reverse index) and
`data_map.csv` (one row per plotted value, openable in Excel/pandas), merges
every original `output_contract` field, lists artifacts with roles and hashes,
records evidence/uncertainty/changes, and writes `provenance.json`. Keep
`status` honest: `success`, `partial`, `unable`, or `failed`, with a reason.

## Source-preserving edit mode

When the case is edit-shaped (`mode: "edit"`) and references an original SVG,
`quickstart.py` copies the original to `original_source.svg`, applies a patch
supplied as `case.edit_patch` / `case.patch` / `patch.json` in the case
directory, exports previews and writes `result.json` with `preserved_ids`.

Patch operations (all optional):

```json
{
  "set_text":       {"layer-main__xlabel": "Time (days, revised)"},
  "set_node_label": {"layer-main__n-ras": "RAS (GTP-bound)"},
  "set_attr":       {"layer-main__bar-0-0": {"fill": "#009E73"}},
  "set_style":      {"layer-main__bar-0-0": {"stroke-width": "2.4"}},
  "replace_text":   {"old label text": "new label text"},
  "move":           {"layer-main__n-ras": [20, 0]},
  "remove":         ["layer-main__old"],
  "add":            [{"tag": "text", "attrs": {"id": "note1", "x": 40, "y": 40}, "text": "note"}]
}
```

`edit_report.json` records applied/skipped operations and the id sets before and
after (`preserved_ids`). Exit code 3 means some op did not match; inspect
available ids (`grep -o 'id="[^"]*"' file.svg`), fix the patch, and never
silently drop edits. For a chart-edit case where only the data/style changes,
edit `figure_spec.json` (values, labels, palette, canvas) and re-render; the
data mapping, category order and ids are preserved.

## Style presets (reusable, not one-off hand tuning)

`styles/journal-nature.json`, `styles/journal-cell.json`,
`styles/slide-16x9.json` and `styles/palettes.json` are generic
publication-shaped presets. Merge one without touching the data:

```bash
python3 "$SKILL_DIR/scripts/apply_style.py" --spec /app/work/figure_spec.json \
  --style "$SKILL_DIR/styles/journal-nature.json" --out /app/work/figure_spec.styled.json
```

The preset only replaces `canvas`/`style`/`exports`; `data`, `chart` and
`provenance` are untouched, so a restyle cannot change the data-to-element
mapping. These are not official journal templates - check the target journal's
current author guidelines.

## Result shape (minimum)

```json
{
  "case_id": "<from case.json>",
  "task_id": "<if provided>",
  "status": "success|partial|unable|failed",
  "summary": "what was produced, from what, and how it was checked",
  "figure": {"figure_id": "...", "kind": "chart", "title": "..."},
  "artifacts": [
    {"role": "editable_source", "path": "figure.svg", "format": "svg", "editable": true},
    {"role": "render_png", "path": "figure.png", "format": "png", "dpi": 300},
    {"role": "render_pdf", "path": "figure.pdf", "format": "pdf", "vector": true, "fonts_embedded": true},
    {"role": "figure_spec", "path": "figure_spec.json"},
    {"role": "source_map", "path": "figure_map.json"},
    {"role": "data_map", "path": "data_map.csv"},
    {"role": "provenance", "path": "provenance.json"},
    {"role": "checks", "path": "checks.json"}
  ],
  "evidence": [{"element_id": "layer-main__bar-0-0", "doc": "data.csv", "page": 1,
                "block": "table 1-csv row 2 col 2", "quote": "100 ± 8"}],
  "uncertainty": [{"element_id": "layer-main__bar-1-3", "status": "unknown",
                   "reason": "value has no cell-level source reference"}],
  "changes": [{"action": "generated|edited", "detail": "..."}],
  "output_contract": {"all original fields": "..."}
}
```

## Failure handling

| Situation | Action |
|---|---|
| Missing material | Mark `partial`/`unable`; list the missing path; do not fabricate. |
| Encrypted PDF | Try empty-password open; if refused, report `unable` with the error. |
| No text layer / OCR unavailable | Report `ocr_unavailable` per page; keep image crops; never invent text. |
| Scanned table | Prefer a digital source; if only the image exists, transcribe with `status: "inferred"`, cite the page/crop, and disclose the manual transcription. |
| Missing column | Record the field as absent; do not interpolate a value; mark affected series partial. |
| Null / empty cell | Leave the value `null`; the renderer skips it; disclose the gap. |
| Unit missing in header | Use the unit stated in the task/caption; if none, mark `unit unknown` and disclose. |
| Magnitude anomaly (10x/100x) | Re-check the source cell; do not "fix" silently; record the raw value and the decision. |
| Long labels | `x_tick_rotation` and a wider canvas; check `layout:text_fit`/overlap. |
| CJK font missing | Font list falls back through Noto/WenQuanYi/Droid; missing glyphs are reported in `render_report.json` warnings and `uncertainty`. |
| matplotlib missing | Native SVG renderer handles every chart type; PNG/PDF via LibreOffice/pdftoppm; do not skip the export checks. |
| SVG->PNG/PDF converter missing | Keep SVG; try PDF-derived PNG (`pdftoppm`); if still impossible, mark the export unavailable and say so. |
| Patch id not found | Inspect available ids; fix the patch; do not silently drop edits. |
| Conflicting sources | Prefer the primary source; record both quotes and the conflict. |
| Time budget | Keep the quickstart output; improve the spec incrementally; finalize often. |

## Files

- `scripts/quickstart.py` — one-command pipeline (also writes seed report).
- `scripts/inventory_case.py` — case/material discovery and contract capture.
- `scripts/extract_sources.py` — PDF/text/CSV/JSON/DOCX/XLSX/PPTX/image extraction with page/block locations.
- `scripts/ingest_data.py` — tables -> categories/series/errors/n/units + cell-level provenance -> chart spec.
- `scripts/seed_spec.py` — draft spec from case data or extracted evidence.
- `scripts/build_figure.py` — spec -> SVG/PNG/PDF (matplotlib or native; injects data-* provenance and text ids).
- `scripts/svg_chart.py` — dependency-free chart renderer (bars/stacked/lines/scatter/box/heatmap/error bars/significance).
- `scripts/validate_figure.py` — provenance, value-vs-source, geometry, legend/data, editability, export checks.
- `scripts/edit_svg.py` — source-preserving SVG edits by element id.
- `scripts/export_svg.py` — export an existing/edited SVG to PNG/PDF.
- `scripts/finalize_result.py` — contract fields -> `result.json` + `provenance.json` + `figure_map.json` + `data_map.csv`.
- `scripts/apply_style.py` — merge a reusable style preset without touching data.
- `scripts/topic_lint.py` — workorder-specific structure/vocabulary checks.
- `scripts/spec_lint.py` — fast structural checks before rendering.
- `schema/figure_spec.schema.json`, `schema/result.schema.json`.
- `styles/*.json` — reusable publication/presentation presets and palettes.
- `topic/config.json` — workorder, vocabulary and topic rules.
- `README.md` — usage and method notes for a human reviewer.
- `SUBMISSION.md` — task/work/effect statement (required by the challenge).
- `VALIDATION.md` — self-test evidence and limitations.

## Rules for the harness agent

- Run the scripts; they encode the checks the judge looks for.
- Read the source before you draw. Correct the seeded draft; do not trust it.
- Prefer fewer, well-sourced series over a rich but speculative figure.
- Re-run `validate_figure.py` after every material change; a stale
  `checks.json` is not evidence.
- Write ambiguity into `result.json.uncertainty` with exact source locations.
- Do not claim a comparison or benchmark you did not run. Local self-tests are
  labelled as self-tests; the platform runs the official cases.
- Keep the run inside the case budget (900 s, 64 model requests): extraction and
  rendering take seconds; authoring/reviewing the spec is where the scientific
  care goes.
- No credentials, tokens or personal absolute paths in any submitted text file.
