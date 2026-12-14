---
name: source-value-data-charts
description: Turn source tables/data into publication charts whose values, units, error bars, legend and colors are traceable to the source, and keep an editable chart source. Produces layered editable SVG plus 300-DPI PNG and vector PDF with per-element provenance, legend/data consistency and export checks.
---

# Source-Value Data Charts

A deterministic, source-bound pipeline for turning research materials into a figure a reviewer can check: **editable source + compliant exports + provenance for every element**.

This skill is written for an agent harness (DeepSeek Harness, Claude Code, Codex, or any tool-using agent). Run the scripts; do not hand-wave the outputs.

## Non-negotiables

1. **Never invent science.** Every entity, relation, direction, value, unit, and category must trace to a source block (document + page + quote) or be explicitly marked `inferred` / `unknown` with a reason. Fabricated gene names, concentrations, time points, or units are hard failures.
2. **Editability is part of correctness.** The primary artifact is an SVG with real `<text>` elements and stable ids/groups. A PNG screenshot is not an editable source. Never convert text to paths.
3. **The legend must match the data.** Legend keys, colors, marker shapes, and categories must be one-to-one with the figure/data categories. Changing data must change the legend through the spec, not by hand.
4. **Exports are checked, not assumed.** PNG ≥ 300 DPI; PDF vector with embedded fonts and extractable text; SVG text selectable. Report the checks.
5. **Text files only.** The submitted package contains `.md`, `.json`, `.py`, `.svg` and similar text. Never put PDF/PNG/DOCX/PPTX binaries in the submission; the runtime may produce them in `/app/output`.

## Topic playbook — 科研数据图表生成与编辑 Skill (Source-Value Data Charts)

**Workorder:** `source_value_chart`. The platform supplies three fixed cases and compares a base
agent with an agent that loads this skill.

**Entity vocabulary:** `dataset`, `note`, `annotation`

**Relation vocabulary:** `association`

**Figure types:** bar, grouped/stacked bar, line, scatter, box/violin, heatmap, dose-response

**Failure modes to prevent:** values not matching the source table; missing or wrong units; legend categories different from data series; undefined error bars; misleading truncated axes; colorblind-unsafe palettes

**Topic validation focus:** series values vs source rows (1e-6 tolerance); axis units; legend/series one-to-one; error-bar meaning; axis ranges; colorblind palette; row/column provenance

**Topic-specific rules:**

1. Every series must declare `name`, `values`, `color`, and a `source` pointing to the table/file and row range it came from.
2. Axis labels must include units; if the source uses a log scale or normalized units, state it in `chart` and `notes`.
3. Use a colorblind-safe palette and one color per series; never reuse a color for two categories.
4. If the case asks to edit an existing chart, preserve the original chart's category order, axis scale and series ids; patch the spec instead of re-deriving it.

Run the topic linter after rendering:

```bash
python3 /skills/weekly-skill/scripts/topic_lint.py \
  --spec /app/work/figure_spec.json \
  --topic /skills/weekly-skill/topic/config.json \
  --out /app/output/topic_lint.json
```

## Inputs

At evaluation time the case gives you:

- `/input/case.json` — case id, task description, material pointers, and an output contract.
- `task.md` — the full task statement (this file's sibling at the case root).
- Material files (PDF, text, JSON, CSV, images) referenced by the case.

Start by reading the actual files. Print `/input/case.json`, list the case directory, and read `task.md`. Do not infer source content from labels or filenames.

```bash
python3 - <<'PY'
import json
print(json.dumps(json.load(open('/input/case.json')), ensure_ascii=False, indent=1)[:8000])
PY
ls -la /input /app
```

If `case.json` nests an `output_contract`, preserve **all** of its fields in `result.json` and add the fields this skill defines. When an expected filename or field is named by the contract, use that name verbatim.

## Workflow

### Step 0 — inventory

```bash
python3 /skills/weekly-skill/scripts/inventory_case.py \
  --case /input/case.json --out /app/work/inventory.json
```

Resolve material paths, output-contract fields, case_id, figure id, and requested formats. If a material is missing, record it and continue with what exists — never substitute invented material.

### Step 1 — extract sources with locations

```bash
python3 /skills/weekly-skill/scripts/extract_sources.py \
  --case /input/case.json --input <material paths...> \
  --out /app/work/sources.json --ocr auto
```

This produces page/block-level text, reading order (multi-column aware), headers/footers separated, section hierarchy, tables with cells, captions, formulas with equation numbers, references, and an evidence index `block_id -> {doc, page, bbox, text}`. If the default line-based detector misses a borderless table, a fallback is attempted only below a table caption within the same column and contiguous text region; whole-page text detection is never used. Its `caption_id` and `source_blocks` use the same document-prefixed IDs as the evidence index.

- For a PDF with no text layer, OCR runs automatically (PyMuPDF render + pytesseract/tesseract). If OCR is unavailable, the page is marked `ocr_unavailable`; pass that into the result as uncertainty.
- Encrypted/corrupt files are reported, not silently skipped.

Verify the reading order on at least one page: check that block ids are monotonic, that a two-column page does not interleave columns, and that running headers are in `furniture`, not `blocks`.

### Step 2 — author the figure spec

Write `/app/work/figure_spec.json` following `schema/figure_spec.schema.json`. The spec is the editable source of truth: geometry, text, style, legend, data, sources.

If the case arrives with a structured figure description, use it. If it arrives with raw materials only, derive the spec from the extracted source blocks and keep a source reference on every element.

Rules for the spec:

- `kind`: `schematic` for entity/relation/mechanism/flow figures; `chart` for data charts.
- Every node and edge: `id` (stable, unique), `label`, `source` = `{doc, page, block, quote}` or `status: "inferred"|"unknown"` with `reason`.
- Edge `kind` is semantic and drives the glyph: `activation` (→), `inhibition` (⊣), `flow` (→), `containment` (no arrowhead), `association` (line), `phosphorylation` (→P), `transcription`/`translation` (→), `custom:<label>`.
- Never encode an inhibitory edge with a plain arrow. Never reverse upstream/downstream.
- `legend` contains one entry per category actually used; colors are unique and referenced by id, not duplicated literals.
- Charts: `data.series[]` with explicit `name`, `values`, `color`, and `source`; axis labels carry units. Categories in data and legend must match exactly.
- For an **edit** case (`mode: "edit"`), keep the original element ids, layers, and text boxes; apply a patch (`scripts/edit_svg.py`) instead of regenerating the figure from scratch.

Optional helper: `scripts/spec_lint.py --spec ...` checks structure before rendering.

### Step 3 — render editable SVG + exports

```bash
python3 /skills/weekly-skill/scripts/build_figure.py \
  --spec /app/work/figure_spec.json --out /app/output \
  --formats svg,png,pdf --dpi 300
```

The renderer prefers matplotlib (SVG text stays text with `svg.fonttype=none`; PDF embeds TrueType; PNG at 300 DPI). If matplotlib is absent it writes a native SVG and converts via cairosvg → rsvg-convert → inkscape → headless browser, in that order. It reports which path was used and any missing capability.

Outputs (names follow the output contract when it names them):

- `figure.svg` — layered, ids per node/edge/text, no `<image>`, no text outlines.
- `figure.png` — ≥300 DPI, white background, same canvas.
- `figure.pdf` — vector, fonts embedded, text extractable.
- `render_report.json` — renderer, sizes, DPI, fonts, hashes, warnings.

### Step 4 — validate and iterate

```bash
python3 /skills/weekly-skill/scripts/validate_figure.py \
  --spec /app/work/figure_spec.json --sources /app/work/sources.json \
  --out /app/output
```

Checks include: schema/ids, source presence and quote matching (normalized), edge semantics, legend↔category one-to-one, legend↔data colors/values, chart values against source data (tolerance 1e-6), SVG text/ids/no-images, PNG DPI and size, PDF font embedding and text extraction, obvious label overlap, and file presence.

Fix `fail` items and re-render. `warn` items must be disclosed in `result.json.uncertainty`, not hidden. `checks.json` is the evidence that the export was inspected.

### Step 5 — finalize the structured result

```bash
python3 /skills/weekly-skill/scripts/finalize_result.py \
  --case /input/case.json --work /app/work --out /app/output \
  --status auto
```

This merges every original `output_contract` field, sets `case_id`, lists artifacts with roles, and records evidence, uncertainty, and change history. Keep `status` honest: `success`, `partial`, `unable`, or `failed`, with a concrete reason.

## Result shape (minimum)

```json
{
  "case_id": "<from case.json>",
  "task_id": "<if provided>",
  "status": "success|partial|unable|failed",
  "summary": "one paragraph, what was produced and from what",
  "artifacts": [
    {"role": "editable_source", "path": "figure.svg", "format": "svg", "editable": true},
    {"role": "render_png", "path": "figure.png", "format": "png", "dpi": 300},
    {"role": "render_pdf", "path": "figure.pdf", "format": "pdf", "vector": true},
    {"role": "figure_spec", "path": "figure_spec.json"},
    {"role": "provenance", "path": "provenance.json"},
    {"role": "checks", "path": "checks.json"}
  ],
  "evidence": [{"element_id": "n1", "doc": "...", "page": 3, "block": "p3-b12", "quote": "..."}],
  "uncertainty": [{"element_id": "e7", "status": "unknown", "reason": "source does not state direction"}],
  "changes": [{"action": "generated|edited", "detail": "..."}],
  "output_contract": {"<all fields copied from case.json>": "..."}
}
```

## Failure handling

| Situation | Action |
|---|---|
| Missing material | Mark `partial`/`unable`; list the missing path; do not fabricate. |
| Encrypted PDF | Try empty-password open; if refused, report `unable` with the error. |
| No text layer / OCR unavailable | Report `ocr_unavailable` per page; keep image crops; never invent text. |
| Font missing (CJK/math) | Fall back to DejaVu/Noto/WenQuanYi; if glyphs are missing, warn in `checks.json` and `uncertainty`. |
| SVG→PNG/PDF converter missing | Keep SVG; create PNG via browser screenshot or `pdftoppm` after PDF; if still impossible, mark the export unavailable and say so. |
| Conflicting sources | Prefer the primary source; record both quotes and the conflict. |
| Time budget | Write a valid partial spec + SVG early; improve incrementally. |

## Minimal example

`examples/` contains a synthetic case, spec, and a text-only expected output description. Run:

```bash
python3 scripts/build_figure.py --spec examples/example_spec.json --out /tmp/ex --formats svg
python3 scripts/validate_figure.py --spec examples/example_spec.json --out /tmp/ex
```

## Files

- `scripts/inventory_case.py` — case/material discovery and output-contract capture.
- `scripts/extract_sources.py` — PDF/text/JSON/CSV extraction with page/block locations.
- `scripts/build_figure.py` — spec → SVG/PNG/PDF.
- `scripts/validate_figure.py` — provenance, legend/data, export checks.
- `scripts/edit_svg.py` — source-preserving SVG edits by element id.
- `scripts/finalize_result.py` — merge contract fields into `result.json`.
- `scripts/spec_lint.py` — fast structural checks before rendering.
- `scripts/topic_lint.py` — topic vocabulary and structure checks.
- `topic/config.json` — workorder, vocabulary and topic rules.
- `schema/figure_spec.schema.json`, `schema/result.schema.json`.
- `README.md` — usage and method notes for a human reviewer.
- `SUBMISSION.md` — task/work/effect statement (required by the challenge).

## Rules for the harness agent

- Prefer running the scripts over re-implementing them; they encode the checks the judge looks for.
- When a case is ambiguous, write the ambiguity into `result.json.uncertainty` with the exact source locations.
- Do not claim a comparison or benchmark you did not run. Local self-tests are labeled as self-tests; the platform runs the official cases.
- Keep the whole run under the case budget (900 s, 64 model requests); extraction and rendering are seconds, not minutes.
- Do not put credentials, tokens, or absolute personal paths in any submitted text file.
