# 科研数据图表生成与编辑 Skill — skill package

**Task:** 科研数据图表生成与编辑 Skill (challenge-1bd90d8a). Workorder: `source_value_chart`.

Turn source tables/data into publication charts whose values, units, error bars, legend and colors are traceable to the source, and keep an editable chart source.

This package is a self-contained skill for the DeepSeek Harness: `SKILL.md` tells the harness
what to do, the scripts extract sources, render an editable SVG plus PNG/PDF, validate
provenance and export compliance, and assemble `result.json`. It shares the proven
`editable-research-schematics` core and adds a topic playbook and topic linter.

## Pipeline

```
case + materials
  → inventory_case.py
  → extract_sources.py         (page/block text, reading order, tables, captions, OCR)
  → figure_spec.json           (agent-authored: nodes/edges/layers/legend/data + sources)
  → build_figure.py            (editable SVG, 300-DPI PNG, vector PDF)
  → validate_figure.py         (provenance, legend/data, exports, result contract)
  → topic_lint.py              (topic vocabulary and structure)
  → finalize_result.py         (result.json with contract fields, evidence, uncertainty)
```

## Topic rules (see SKILL.md for the full playbook)

- Entity vocabulary: dataset, note, annotation
- Relation vocabulary: association
- Prevent: values not matching the source table; missing or wrong units; legend categories different from data series; undefined error bars; misleading truncated axes; colorblind-unsafe palettes
- Validate: series values vs source rows (1e-6 tolerance); axis units; legend/series one-to-one; error-bar meaning; axis ranges; colorblind palette; row/column provenance

## Quick start

```bash
python3 scripts/extract_sources.py --case /input/case.json --out /app/work/sources.json
# author /app/work/figure_spec.json
python3 scripts/build_figure.py --spec /app/work/figure_spec.json --out /app/output
python3 scripts/validate_figure.py --spec /app/work/figure_spec.json \
        --sources /app/work/sources.json --out /app/output
python3 scripts/topic_lint.py --spec /app/work/figure_spec.json \
        --topic topic/config.json --out /app/output/topic_lint.json
python3 scripts/finalize_result.py --case /input/case.json --work /app/work --out /app/output
```

## Dependencies

Python 3.9+ stdlib core; optional PyMuPDF (PDF/table/OCR), matplotlib (primary renderer),
cairosvg/rsvg-convert/inkscape/chromium (SVG→PNG/PDF), tesseract (OCR). The runtime records
which path it used in `render_report.json`.

## Self-test

`tests/run_selftest.py` exercises a synthetic multi-column PDF, figure rendering,
validation, chart rendering and SVG editing. It is a plumbing test, not an official score.
