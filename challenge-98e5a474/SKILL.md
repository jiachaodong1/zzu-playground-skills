---
name: editable-research-schematics
description: Generate and edit publication-ready scientific schematics, mechanism/relationship diagrams, workflows and data-driven charts from source materials, delivering a layered editable SVG plus 300-DPI PNG and vector PDF with per-element provenance, legend/data consistency and export compliance checks. Use when a case asks for a scientific figure to be created or revised from papers, tables, images or experimental data, especially when the source must remain editable and every claim must be traceable.
---

# Editable Research Schematics

A source-bound pipeline that turns research materials into a figure a reviewer
can check: **editable source + compliant exports + provenance for every element.**

This skill is written for a tool-using agent harness (DeepSeek Harness, Claude
Code, Codex, or similar). Run the scripts; do not hand-wave the outputs.

## Non-negotiables

1. **Never invent science.** Every entity, relation, direction, value, unit,
   category and time point must trace to a source block (document + page +
   verbatim quote) or be marked `inferred` / `unknown` with a reason.
   Fabricated gene names, concentrations, units or time points are hard failures.
2. **Editability is correctness.** The primary artifact is an SVG with real
   `<text>` elements and stable ids/groups. A PNG screenshot is not an editable
   source. Never outline text.
3. **The legend is generated from the data.** Legend keys, colours and marker
   shapes must be one-to-one with the categories/series actually drawn; change
   the data, re-render, and the legend changes with it.
4. **Exports are inspected, not assumed.** PNG >= 300 DPI; PDF vector with
   embedded fonts and extractable text; SVG text selectable. Report the checks.
5. **Text files only in the skill package.** Runtime outputs (`.svg`, `.png`,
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
XLSX/PPTX/images) -> data-table ingestion -> candidate entity/relation
extraction -> draft figure spec -> SVG/PNG/PDF render -> validation ->
`result.json`. It writes a valid, honest first deliverable even when the
science still needs your review. Read `/app/work/seed_report.json` and
`/app/work/relations.json` next.

If `/app/work/figure_spec.json` already exists, quickstart reuses it; pass
`--force-seed` only when you want a fresh draft. Use `--reuse` to skip
extraction when iterating.

## Inputs

At evaluation time a case provides:

- `/input/case.json` — case id, task description, material pointers, output contract.
- `/input/task.md` — the full task statement.
- Material files referenced by the case (PDF, text, JSON, CSV, DOCX, XLSX,
  PPTX, images) and possibly an original figure to edit (SVG/PPTX).

Read the actual files. Print the case and list the directory; do not infer
content from labels or filenames:

```bash
python3 -c "import json;print(json.dumps(json.load(open('/input/case.json')),ensure_ascii=False,indent=1)[:8000])"
ls -la /input /app/output /app/work 2>/dev/null
```

If `case.json` nests an `output_contract` (a field list or a field/value map),
preserve **every** field in `result.json`. List contracts are populated with the
actual `editable_source`, `export_artifact`, `content_map`, `compliance_checks`
and `exceptions`; map contracts also create exact contract-named copies where a
matching artifact exists. Unsupported or unresolved required outputs remain in
`contract_unresolved` and force `partial`, never a mislabeled substitute. Missing
material is recorded, not replaced by invented content.

## Workflow

### Step 1 — Extract with locations

`quickstart.py` already runs:

```bash
python3 "$SKILL_DIR/scripts/extract_sources.py" --case /input/case.json \
  --out /app/work/sources.json --ocr auto
```

`sources.json` contains page/block text in reading order (multi-column aware),
running headers/footers separated, section hierarchy, tables with cells,
captions ("Figure 3 ..."), formulas with equation numbers, references, and an
evidence index `block_id -> {doc, page, bbox, text}`.

Check the extraction: page count, columns, whether figure captions were found,
whether a PDF has a text layer (OCR fallback marks `ocr_unavailable` when it
cannot run). Encrypted/corrupt files are reported, never skipped silently.
Figure captions also get review crops under `/app/work/figures/`
(`figure_crops` in `sources.json`) so a figural source can be inspected.

### Step 2 — Mine the science (entities, relations, data)

```bash
python3 "$SKILL_DIR/scripts/extract_relations.py" \
  --sources /app/work/sources.json --case /input/case.json \
  --out /app/work/relations.json
python3 "$SKILL_DIR/scripts/ingest_data.py" \
  --sources /app/work/sources.json --case /input/case.json \
  --out /app/work/data_model.json
```

- `relations.json` proposes candidate entities and typed, directed relations
  (`activation`, `inhibition`, `phosphorylation`, `binding`, `expression`,
  `transport`, `containment`, `association`) with the exact sentence, page and
  block. It is a **reader assistant**, not an oracle.
- `data_model.json` normalises every table (wide/long/matrix) into categories
  and numeric series, parses units from headers (`Body weight (g)`), and writes
  `chart_spec.json` with series, colours and legend generated in one pass.

Then review them against the source: keep, correct or drop each candidate.
A relation the source does not support is worse than a missing relation.

### Step 3 — Author the figure spec

Write `/app/work/figure_spec.json` (or repair the seed). The spec is the
editable source of truth: geometry, text, style, legend, data and sources.
Full contract: `schema/figure_spec.schema.json`.

Rules:

- `kind`: `schematic` for entity/relation/mechanism/flow figures; `chart` for
  data charts.
- Every node and edge: unique stable `id`, `label`, and either
  `source: {doc, page, block, quote}` or `status: "inferred"|"unknown"` with
  `notes` explaining why.
- Edge `kind` drives the glyph: `activation` arrow, `inhibition` T-bar, `flow`
  arrow, `association`/`containment` line, `phosphorylation` arrow,
  `expression`, `transport`, `custom:<label>`.
  **Never draw an inhibition as a plain arrow. Never reverse upstream/downstream.**
- `legend` has exactly one entry per category/kind actually drawn; colours are
  referenced by the same literal used in the elements. Charts generate the
  legend from `data.series` automatically.
- Charts: `data.categories`, `data.series[]` with `name`, `values`, `color`,
  `source`; axis labels carry units. Categories and values must have equal
  length. Use `ingest_data.py` output rather than retyping numbers.
- Layout: leave `x/y/w/h` unset for automatic layered layout, or supply explicit
  geometry. Use `layout.direction: LR` for pathways, `TB` for workflows.
- For an **edit** case (`mode: "edit"`), preserve the original source file, its
  ids, groups and layers; apply a patch instead of regenerating (next section).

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

Backends: matplotlib when present (SVG text stays text, PDF embeds TrueType);
otherwise a native SVG renderer for schematics **and charts** (axes, ticks,
bars/lines/scatter, legend) with cairosvg -> rsvg-convert -> inkscape fallbacks
for PNG/PDF. No backend means no silent empty file: the failure is reported.

Outputs:

- `figure.svg` — layered, ids per node/edge/text, no `<image>`, no outlined text.
- `figure.png` — >= 300 DPI, white background, same canvas.
- `figure.pdf` — vector, fonts embedded, text extractable.
- `render_report.json` — backend, sizes, DPI, fonts, hashes, warnings.

### Step 5 — Validate and iterate

```bash
python3 "$SKILL_DIR/scripts/validate_figure.py" \
  --spec /app/work/figure_spec.json --sources /app/work/sources.json \
  --case /input/case.json --out /app/output
```

Checks: schema/ids, element id addressability, text ids, provenance presence and
verbatim quote matching **inside the cited block/document/page** (a matching quote
elsewhere is a major failure), edge semantics, legend <-> category one-to-one,
legend <-> series colour/length equality, chart numeric values, axis units,
SVG text/no-raster/layers, PNG DPI, PDF fonts/text, node overlap, text fit,
result contract fields.

Fix every `fail` and re-render. Each `warn` must be disclosed in
`result.json.uncertainty`; automatic finalization is `partial` while warnings or
failures remain. `checks.json` is the evidence that the export was inspected.

### Step 6 — Finalize the structured result

```bash
python3 "$SKILL_DIR/scripts/finalize_result.py" \
  --case /input/case.json --work /app/work --out /app/output
```

This copies the spec and a source index beside the figure, merges every original
`output_contract` field, lists artifacts with roles and hashes, records evidence,
element sources, uncertainty and changes, and writes `provenance.json`.
Keep `status` honest: `success`, `partial`, `unable`, or `failed`, with a reason.

## Source-preserving edit mode

When the case is edit-shaped (`mode: "edit"`) and references an original
SVG, `quickstart.py` copies the original to `original_source.svg`, applies a
patch supplied as `case.edit_patch` / `case.patch` / `patch.json` in the case
directory, exports previews and writes `result.json` with `preserved_ids`.
If no patch is supplied it preserves the source and reports `partial` rather
than inventing a replacement figure. You can also patch by hand:

```bash
python3 "$SKILL_DIR/scripts/edit_svg.py" --svg /input/original.svg \
  --patch /app/work/edit_patch.json --out /app/output/figure_edited.svg \
  --report /app/output/edit_report.json
```

Patch operations (all optional):

```json
{
  "set_text":        {"layer-main__n-ras-label": "RAS (GTP-bound)"},
  "set_node_label":  {"layer-main__n-ras": "RAS (GTP-bound)"},
  "set_attr":        {"layer-main__n-ras": {"fill": "#E3F2FD"}},
  "set_style":       {"layer-main__n-ras__rect": {"stroke-width": "2.4"}},
  "replace_text":    {"old label text": "new label text"},
  "move":            {"layer-main__n-ras": [20, 0]},
  "remove":          ["layer-main__old"],
  "add":             [{"tag": "text", "attrs": {"id": "note1", "x": 40, "y": 40}, "text": "note"}]
}
```

`edit_report.json` records applied/skipped ops and the id sets before and after
(`preserved_ids`). Exit code 3 means some op did not match; fix the id or pass
`--allow-missing` and disclose it. After editing, re-run the export/validation
steps on the edited SVG (or convert the edited SVG with `build_figure.py`
helpers) and cite the original file and patch in `result.json.changes`.

## Result shape (minimum)

```json
{
  "case_id": "<from case.json>",
  "task_id": "<if provided>",
  "status": "success|partial|unable|failed",
  "summary": "what was produced, from what, and how it was checked",
  "artifacts": [
    {"role": "editable_source", "path": "figure.svg", "format": "svg", "editable": true},
    {"role": "render_png", "path": "figure.png", "format": "png", "dpi": 300},
    {"role": "render_pdf", "path": "figure.pdf", "format": "pdf", "vector": true, "fonts_embedded": true},
    {"role": "figure_spec", "path": "figure_spec.json"},
    {"role": "provenance", "path": "provenance.json"},
    {"role": "checks", "path": "checks.json"}
  ],
  "evidence": [{"element_id": "n1", "doc": "...", "page": 3, "block": "p3-b12", "quote": "..."}],
  "uncertainty": [{"element_id": "e7", "status": "unknown", "reason": "source does not state direction"}],
  "changes": [{"action": "generated|edited", "detail": "..."}],
  "output_contract": {"all original fields": "..."}
}
```

## Failure handling

| Situation | Action |
|---|---|
| Missing material | Mark `partial`/`unable`; list the missing path; do not fabricate. |
| Encrypted PDF | Try empty-password open; if refused, report `unable` with the error. |
| No text layer / OCR unavailable | Report `ocr_unavailable` per page; keep captions; never invent text. |
| Font missing (CJK/math) | Fall back to DejaVu/Noto/WenQuanYi; disclose missing glyphs in `checks.json` and `uncertainty`. |
| matplotlib missing | Native SVG renderer handles schematics and charts; do not skip PNG/PDF conversion checks. |
| SVG->PNG/PDF converter missing | Keep SVG; try PDF-derived PNG (`pdftoppm`); if still impossible mark the export unavailable and say so. |
| Patch id not found | Inspect available ids (`grep -o 'id="[^"]*"' file.svg`); fix the patch; do not silently drop edits. |
| Conflicting sources | Prefer the primary source; record both quotes and the conflict. |
| Ambiguous direction ("A and B interact") | Draw an association line; do not invent an arrow direction. |
| Time budget | Keep the quickstart output; improve the spec incrementally; finalize often. |

## Files

- `scripts/quickstart.py` — one-command pipeline (also writes seed report).
- `scripts/inventory_case.py` — case/material discovery and contract capture.
- `scripts/extract_sources.py` — PDF/text/CSV/JSON/DOCX/XLSX/PPTX/image extraction with page/block locations.
- `scripts/extract_relations.py` — candidate entities and typed directed relations with quotes.
- `scripts/ingest_data.py` — table -> categories/series/units -> chart spec.
- `scripts/seed_spec.py` — draft spec from case data or extracted evidence.
- `scripts/build_figure.py` — spec -> SVG/PNG/PDF (matplotlib or native).
- `scripts/svg_chart.py` — dependency-free chart renderer.
- `scripts/validate_figure.py` — provenance, legend/data, editability, export checks.
- `scripts/edit_svg.py` — source-preserving SVG edits by element id.
- `scripts/export_svg.py` — export an existing/edited SVG to 300-DPI PNG and PDF.
- `scripts/finalize_result.py` — contract fields -> `result.json` + `provenance.json`.
- `scripts/spec_lint.py` — fast structural checks before rendering.
- `schema/figure_spec.schema.json`, `schema/result.schema.json`.
- `README.md` — usage and method notes for a human reviewer.
- `SUBMISSION.md` — task/work/effect statement (required by the challenge).

## Local verification

Run `tests/run_selftest.py` for the original synthetic pipeline checks and
`tests/run_adversarial.py` for wrong-block quotes, caption-bounded borderless
tables, list/map contracts, exact artifact names, unresolved formats and warning
status. These are synthetic self-tests, not official benchmark results.

## Rules for the harness agent

- Run the scripts; they encode the checks the judge looks for.
- Read the source before you draw. Correct the seeded draft; do not trust it.
- Prefer fewer, well-sourced elements over a rich but speculative figure.
- Write ambiguity into `result.json.uncertainty` with exact source locations.
- Do not claim a comparison or benchmark you did not run. Local self-tests are
  labelled as self-tests; the platform runs the official cases.
- Keep the run inside the case budget (900 s, 64 model requests): extraction and
  rendering take seconds; authoring the spec is where the scientific review goes.
- No credentials, tokens or personal absolute paths in any submitted text file.
