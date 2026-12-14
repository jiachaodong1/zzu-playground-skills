# Validation record (local self-tests, not platform scores)

All results below were produced on the authoring machine with the scripts in
this package. They are plumbing/accuracy self-tests, not official case results;
the platform runs the fixed cases itself.

## 1. `tests/run_selftest.py` — 21/21 pass

```
PASS make_test_pdf                 PASS chart_quickstart
PASS extract_sources               PASS chart_validate_no_fail
PASS furniture_header_separated    PASS chart_value_source_cells
PASS furniture_page_number         PASS chart_error_kind
PASS table_detected                PASS chart_sample_size
PASS order_title_first             PASS chart_svg_traceable
PASS order_left_column             PASS chart_figure_map
PASS order_columns_left_before_right  PASS chart_data_map
PASS render_schematic              PASS chart_errors_parsed
PASS validate_schematic            PASS chart_n_parsed
                                   PASS edit_preserves_ids
```

## 2. End-to-end chart case (synthetic CSV, grouped bars)

Input: 4 time points x 2 groups, `± SD` supplied as separate columns, `n=6`.
Result: `checks.json` 37 pass / 0 warn / 0 fail (first run with a real case
shape); 8/8 drawn values carry a source cell; SVG contains 8 `data-value`
marks and semantic text ids; `figure_map.json` maps 8 elements to 8 source
cells; `data_map.csv` has one row per plotted value.

## 3. Chart types exercised

| type | backend | outcome |
|---|---|---|
| grouped bar + SD error bars + n strip | matplotlib | PNG/PDF/SVG produced, data attrs injected |
| grouped bar + error bars | native SVG | SVG produced, 8 data attrs, 8 error-bar groups |
| stacked bar | matplotlib / native | rendered |
| heatmap (2x4 matrix) | matplotlib / native | rendered with colour bar |
| box (4 replicates per category) | matplotlib / native | rendered |
| CJK title with mixed Latin text | matplotlib | real `<text>` retained; glyph fallback through the font list |
| line/scatter with numeric x | both | rendered |

## 4. Source-preserving edit

Rendered chart SVG (108 ids) patched by element id: axis title text changed,
one bar fill changed. `edit_report.json`: 2 applied, 0 skipped, 108 -> 108 ids,
PNG/PDF re-exported. No ids were lost.

## 5. Interpreter / dependency paths

- `python3` on the authoring machine has no scientific stack; `build_figure.py`
  found a conda interpreter with matplotlib and re-executed there
  (`FIGURE_MPL_REEXEC=1`), producing the matplotlib backend.
- With the native renderer forced, all chart types above still produce SVG.
- `PNG/PDF` conversion on the authoring machine used the matplotlib path for
  charts; the SVG-export path uses cairosvg/rsvg/inkscape/LibreOffice and
  reports when none is available.

## Known limitations

- The platform's three fixed cases are not visible to the author; no claim is
  made about their content or about any platform score.
- Table detection from PDFs depends on the real text/table layer; scanned
  tables need OCR or disclosed manual transcription.
- `box` requires replicate-level data; `dose-response` is a line/scatter spec
  with `log_x`.
- Style presets are generic publication shapes, not official journal
  templates.
