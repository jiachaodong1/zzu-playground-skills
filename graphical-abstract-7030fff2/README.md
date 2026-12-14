# editable-graphical-abstract

A source-bound Agent Skill that turns research materials into a **single-page
graphical abstract** with a fully editable source and checked exports:

```
/input/case.json + task.md + materials + artifacts/*.json
  → source spans → plan.json → figure_spec.json
  → layered editable SVG → 300-DPI PNG + vector PDF
  → checks.json + provenance.json + content_map.json → result.json
```

The figure states **problem → method → key result → conclusion**, and every
entity, relation, value and legend entry traces back to a document block, a table
cell, the declared workorder, or an explicit `derived/inferred/unknown` status.

## Install

Copy this directory to the harness's skill root (the evaluator installs it at
`/skills/weekly-skill`). The code is **Python 3.8+ standard library only**; no
pip install and no network access are required. Optional helpers improve
fidelity and are probed at runtime:

| Helper | Used for | If missing |
|---|---|---|
| PyMuPDF (`fitz`) | PDF text/blocks, OCR page render, SVG render fallback | poppler `pdftotext`/`pdftoppm`, then text fallback |
| CairoSVG / `rsvg-convert` / Inkscape / LibreOffice / PyMuPDF | SVG → PNG/PDF | next backend in the chain; SVG still delivered |
| `tesseract` | OCR of image-only pages | page marked `ocr_unavailable` |
| `fc-match` / fontconfig | CJK fallback font discovery | DejaVu/Droid names in the spec |

Run `python3 scripts/ga_run.py --doctor` to print the resolved tools, packages,
fonts and writable directories.

## Use

```bash
# one command: inventory → discover artifacts → extract → plan → render → validate → result.json
python3 /skills/weekly-skill/scripts/ga_run.py --input /input \
  --work /app/work --out /app/output --stage all

# self-test on two synthetic examples (not official case answers)
python3 /skills/weekly-skill/scripts/ga_selfcheck.py
python3 tests/run_selftest.py            # packaging wrapper, same checks
python3 tests/run_adversarial.py         # bad numbers/cells/locators/contracts/edit/table

# minimal invocation example
python3 scripts/quickstart.py --case examples/example_case.json \
  --out /tmp/ga-out --work /tmp/ga-work
```

`--stage all` is idempotent. An existing `/app/work/figure_spec.json` is
authoritative and is never overwritten; delete it or pass `--replan` to re-draft.
Individual stages (`prepare`, `build`, `validate`, `finalize`) are available, and
the underlying scripts can be run separately. `run.py` (skill root) and
`scripts/cli.py` are thin aliases of `scripts/ga_run.py` for harnesses that look
for those conventional entrypoint names.

## Inputs

At evaluation time:

- `/input/case.json` — `case_id`, `task`, `materials`, `output_contract` (map,
  list of field names, or JSON-schema `properties`), optional `mode`, `figure`,
  `chart`, `panels`, `edits`.
- `/input/task.md` — the workorder.
- `/input/artifacts/*.json` — optional `figure-workorder.json` (figure type,
  chart declaration, entities/relations, edit operations). Every JSON whose name
  contains `workorder`, `figure`, `diagram`, `spec`, `artifact`, `chart` or
  `edit` is discovered and merged.
- `/input/materials/*` — the real PDF/CSV/TSV/XLSX/TXT/JSON/SVG. Files are read
  from the input tree, never inferred from labels or filenames.

## Outputs (in `/app/output`)

| File | Meaning |
|---|---|
| `figure.svg` | layered editable source: live `<text>`, stable ids, named layers, no raster images |
| `figure.png` | preview at the canvas size (2100×1400 by default) with 300-DPI metadata |
| `figure.pdf` | vector export with extractable text |
| `figure_spec.json` / `plan.json` | geometry/semantic sources of truth |
| `provenance.json` | element → evidence (`doc/page/block/quote` or table cell) |
| `content_map.json` | element/series → source mapping, including edit operations |
| `checks.json` / `render_report.json` | pass/warn/fail checks and export inspection |
| `edit_report.json` | only in edit mode: applied ops, preserved ids, changed texts |
| `result.json` | `case_id`, `task_id`, `figure_id`, `status`, `editable_source`, `export_artifact`, `content_map`, `compliance_checks`, `chart_evidence`, `exceptions`, all original contract fields, `rubric_map`, evidence, uncertainty and change history |

Contract-named files (e.g. `Figure3.svg`, `figure_edited.svg`) are materialised
as copies of the canonical artifacts. The contract merge understands map, list
and JSON-schema forms and reports unresolved fields instead of dropping them.

## Method

1. **Intake** (`inventory_case.py`, `ga_run.py`): resolve case ids, materials,
   workorders and the output contract; probe the real input tree.
2. **Extraction** (`extract_sources.py`): PDF via PyMuPDF with page/block/bbox
   and multi-column reading order, poppler fallback, OCR when available; CSV/TSV
   tables with cells; DOCX/XLSX/text/JSON/captions. Physical PDF lines are joined
   with spaces and de-hyphenated so relation cues survive line wrapping. A
   caption-bound text-strategy fallback recovers borderless tables without
   treating whole pages of two-column prose as tables.
3. **Planning** (`ga_plan.py`): declared workorder structure wins; otherwise the
   planner scores sentences for the four GA roles (EN+ZH cue lexicons), extracts
   key numbers with units and exact quotes, proposes entities/relations with
   clause-scoped direction and passive-voice reversal, and pivots wide **and**
   tidy long tables into chart specs from real cells. A declared chart spec
   (`x`, `series`, `y_unit`, `error_bar_kind`, `significance`, `show_n`) is
   applied to the actual table.
4. **Rendering** (`ga_build.py`): a native SVG layout engine (no matplotlib):
   4-panel linear/2×2/free templates, entity cards/icons/pills/stats/notes, 28
   science icons, semantic relation glyphs (filled arrow, T-bar, open circle, P
   badge), bar/grouped/stacked/dot/line/heatmap charts, error bars,
   significance marks, an auto legend generated from the drawing objects,
   header/headline/footer/source note, per-script CJK/Latin `<tspan>` runs, named
   layers and `data-source` attributes. Text is always real `<text>`.
5. **Edit mode** (`ga_edit.py`, `edit_svg.py`): a supplied SVG, `mode: edit`, or
   declared `edits/ops/patch` is routed automatically; a native `patch.json` or
   an ops list is applied by element id (with label matching), every untouched
   id is preserved, and the edited SVG is re-exported and verified.
6. **Validation** (`ga_validate.py`): 40+ checks across spec/GA structure,
   provenance presence, document/page/block-local quote resolution, entity occurrence,
   element-local numeric claims and units, chart values vs table cells (1e-6),
   chart categories vs the declared source column, legend coverage, text volume, print font
   size, SVG editability/layers/overflow/overlap (anchor-aware), PNG size/DPI,
   PDF fonts/text/page size, contract fields, and byte-identical determinism on
   rebuild.
7. **Finalisation** (`ga_finalize.py`): provenance, content map, evidence,
   uncertainty/exceptions, change history, artifact hashes, rubric coverage and
   the output-contract merge; unresolved fields downgrade the status to `partial`
   rather than disappearing.

Fresh runs on the same input are byte-identical for `figure.svg` and
`figure_spec.json` (the volatile plan timestamp is intentionally not copied into
the spec).

## Examples

`examples/demo_paper` (synthetic paper text + dose table) and
`examples/demo_data` (tidy tumour-volume table + task) are **synthetic smoke
tests**, not official case answers. `examples/example_case.json` +
`scripts/quickstart.py` show the minimal invocation. No official-case output is
shipped.

## Limits and honest status

- Scientific truth (entity identity, direction, causality) is the
  author's/reviewer's responsibility; the tooling enforces traceability,
  consistency and export compliance, not interpretation.
- Auto-extracted relations are candidates; passive voice and negation are handled
  conservatively but should be reviewed against the quote.
- Scanned PDFs need OCR or visual inspection; unavailable OCR is reported.
- If no SVG→PNG/PDF backend works, the SVG is still delivered and the status is
  `partial` with the backend errors recorded.
- The skill contains no official-case outputs and claims no benchmark score.

Version 1.3.0. MIT licence for the skill code; no third-party data is bundled.
