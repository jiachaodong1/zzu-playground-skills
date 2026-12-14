# Editable Research Schematics — skill package

**Task:** 科研示意图生成与编辑 (challenge-98e5a474). A skill that turns source
materials into a publication-ready, editable research figure, with every
scientific claim traceable and every export inspected.

**Contents:** `SKILL.md` (the harness-facing instructions), a deterministic
Python toolchain, a JSON figure specification with schemas, validators, an SVG
editor, and a synthetic example. Everything here is UTF-8 text (`.md`, `.json`,
`.py`, `.svg`); the package is far below the 50-file / 500 KB-per-file / 2 MB
Harbor skill limits.

## Why this problem is hard

Agents asked to "draw a mechanism figure" usually produce a picture that fails
review:

- an inhibition is drawn as a plain arrow, or upstream/downstream is reversed;
- gene names, concentrations, time points or units appear that are not in the source;
- the legend says four categories while the data says five, or colours do not match;
- the result is a flat PNG: no selectable text, no layers, no editable source;
- exports miss journal requirements (resolution, embedded fonts, vector output).

This skill makes those failures **machine-checkable before submission**: every
element carries a source quote or an explicit `inferred/unknown` status, the
legend is generated from the same category/series list as the drawing, and the
rendered files are inspected for text editability, DPI and font embedding.

## Pipeline

```
case + materials
   │  inventory_case.py        case id, output contract, material paths
   │  extract_sources.py       page/block text, columns, headers/footers, sections,
   │                           tables, captions (+ review crops), formulas, OCR
   ▼
sources.json
   │  extract_relations.py     candidate entities and typed directed relations
   │  ingest_data.py           tables -> categories/series/units -> chart spec
   ▼
figure_spec.json               nodes, edges, layers, legend, data, per-element source
   │  seed_spec.py / agent     status = reported | inferred | unknown + reason
   ▼
figure.svg / .png / .pdf       editable SVG first; 300-DPI PNG; vector PDF with
   │  build_figure.py          embedded fonts (matplotlib, else native SVG chart/
   │                           schematic + cairosvg/rsvg/inkscape fallbacks)
   ▼
checks.json                    provenance, legend<->data colours/counts, SVG text,
   │  validate_figure.py       ids, PNG DPI, PDF fonts/text, overlap, text fit,
   │                           output-contract fields
   ▼
result.json                    contract fields + artifacts + evidence + uncertainty
      finalize_result.py       + element_sources + provenance.json
```

Source-preserving edits are a first-class path: `edit_svg.py` patches an
existing SVG by element id (text, attributes, style, move, remove, add,
`replace_text`) and records the id sets before/after; `export_svg.py` renders
the edited SVG to PNG/PDF without regenerating it. `quickstart.py` detects edit
cases, preserves `original_source.svg`, applies `case.edit_patch` /
`case.patch` / `patch.json`, and reports `partial` instead of inventing a patch
when none was supplied.

## Quick start (evaluation image)

```bash
SKILL_DIR=/skills/weekly-skill       # set to wherever the skill is mounted

# one command: inventory -> extract -> relations/data -> seed spec -> render
#              -> validate -> result.json (+ a draft an agent then reviews)
python3 "$SKILL_DIR/scripts/quickstart.py" \
  --case /input/case.json --task /input/task.md \
  --out /app/output --work /app/work

# after reviewing/editing /app/work/figure_spec.json:
python3 "$SKILL_DIR/scripts/build_figure.py" --spec /app/work/figure_spec.json \
        --out /app/output --formats svg,png,pdf --dpi 300
python3 "$SKILL_DIR/scripts/validate_figure.py" --spec /app/work/figure_spec.json \
        --sources /app/work/sources.json --case /input/case.json --out /app/output
python3 "$SKILL_DIR/scripts/finalize_result.py" --case /input/case.json \
        --work /app/work --out /app/output
```

Local demo (synthetic, clearly an example):

```bash
python3 scripts/quickstart.py --case examples/example_case.json \
        --spec examples/example_spec.json --out /tmp/ex --work /tmp/exwork
```

## Figure spec (short version)

See `schema/figure_spec.schema.json` for the full contract.

- `canvas` — width/height in units where `units_per_inch` (default 100) sets physical size.
- `layers` — ordered; every node/edge may name one. Ids are prefixed `layer-<name>__`
  in the SVG, so a layer is selectable without an Inkscape-specific group.
- `nodes` — `id`, `label`, `shape` (box/rounded/ellipse/diamond/note), optional
  `x,y,w,h` (auto-laid out when absent), `style`, and `source` or `status`+`notes`.
- `edges` — `from`, `to`, `kind` (`activation`, `inhibition`, `flow`, `containment`,
  `association`, `phosphorylation`, `binding`, `expression`, `transcription`,
  `translation`, `transport`, `catalysis`, `custom[:label]`). The glyph follows
  the kind: arrow, T-bar, line. Never draw an inhibition as a plain arrow.
- `legend` — one entry per category/kind actually drawn; `key` matches node `role`
  or edge `kind`; colors are literal-equal to the elements.
- `data` + `chart` — series with explicit values, colors and sources; categories
  and values must have equal length; axis labels carry units.
- `exports` — `svg,png,pdf`, `png_dpi: 300`, embedded PDF fonts.

## Validation (what `checks.json` proves)

| Check | Failure mode it catches |
|---|---|
| `evidence:presence` / `evidence:quotes` | an element with no source, or a quote not found in the extracted text |
| `legend:coverage` / `chart_series` / `chart_count` | legend and figure/data categories drifting apart |
| `legend:chart_colors` | legend swatch and plotted series colour differing |
| `chart:length` / `chart:numeric` | a series whose values do not match its categories / are not numeric |
| `svg:text_elements` / `no_raster` | text converted to paths or the figure flattened into an image |
| `svg:unique_ids` / `element_ids` / `text_ids` | broken editability, unaddressable elements |
| `svg:layers` | declared layers missing from the SVG |
| `png:dpi` / `png:size` | low-resolution export |
| `pdf:fonts` / `pdf:text` | non-embedded fonts, outlined text |
| `layout:overlap` / `layout:text_fit` | boxes or labels colliding/overflowing |
| `result:*` / `result:contract` | missing `case_id`, invalid status, no artifacts, contract fields not carried |

`warn` items are not hidden: `finalize_result.py` copies them into
`result.json.uncertainty`, so a reviewer sees exactly what could not be verified.

## Failure handling

- Missing material → `partial`/`unable`, path listed, no invented content.
- Encrypted PDF → empty-password attempt, then explicit error.
- No text layer → OCR (PyMuPDF render + pytesseract/tesseract); if unavailable,
  the page is marked `ocr_unavailable`.
- No matplotlib → dependency-free native SVG renderer for schematics **and**
  charts (axes, ticks, bars/lines/scatter, legend); PNG/PDF via cairosvg or
  rsvg-convert/inkscape; otherwise the SVG is kept and the missing export is reported.
- No material file at all → empty `sources.json`, a draft spec with an explicit
  "no source-derived elements" status, and an honest partial result.
- CJK/math glyphs → font fallback chain; missing-glyph risk is reported.
- Conflicting sources → both quotes recorded; primary source preferred.
- Patch id not found → `edit_svg.py` exits 3 with applied/skipped ops; no silent drop.

## Dependencies and portability

Required: Python 3.9+ (core is standard library only).

Optional, detected at runtime and recorded in `render_report.json`:

- PyMuPDF (`pymupdf`/`fitz`) — PDF extraction, table detection, figure crops, OCR rendering;
- matplotlib — primary renderer (SVG text stays text, PDF fonts embedded);
- cairosvg — native-SVG → PNG/PDF; fallbacks `rsvg-convert`, `inkscape`,
  `chromium`, `pdftoppm`;
- pytesseract + tesseract — OCR;
- python-docx / openpyxl / python-pptx — DOCX/XLSX/PPTX materials;
- PIL — image materials.

The evaluation image lists `scientific-python`, `pdf-text-tool`, `pdf-render-tool`,
`ocr-tool`, `latex-compiler`, `office-renderer`, `browser-automation`,
`font-discovery`; every capability is probed and the used path is recorded.

## Local self-test (synthetic, not an official result)

`tests/run_selftest.py` builds a synthetic two-column PDF and checks 14 things:
header/footer/page-number separation, reading order (title → authors → abstract →
left column → right column, no interleaving), table detection, schematic
render/validate/finalize, chart render/validate, and id-preserving SVG edits.

Current status: **14/14 checks pass** in this workspace. The self-test only
exercises the plumbing; the platform runs the real fixed cases, and this package
does not contain any formal answer or pre-generated case result.

## Reuse

- The schema and validators are topic-agnostic: any node/edge or chart figure can use them.
- `sources.json` keeps page/block/bbox for every text unit, so downstream QA can
  jump back to the PDF; `figure_crops` keeps caption bands for visual review.
- `edit_svg.py` gives a reproducible, non-destructive revision workflow for SVG
  sources. For PPTX/DOCX, use the office renderer to export an SVG first (see
  `extract_sources.py` for PPTX text/table extraction and `SKILL.md` for guidance).
- `ingest_data.py` turns CSV/TSV/XLSX/PDF tables into a chart spec with units and
  legend generated from the same table, so data updates are a re-run, not a redraw.

## Known limits

- Very unusual layouts (three+ columns, text wrapped around figures, vertical CJK)
  may need explicit node coordinates or a manual reading-order override; the skill
  reports warnings rather than silently guessing.
- Formula reconstruction is structural (Unicode/font cues), not full LaTeX
  semantics; equation numbers and page/bbox are preserved for review.
- Relation extraction is heuristic and deliberately conservative; candidates are
  evidence prompts, not answers, and must be checked against their quotes.
- A PDF with no text layer and no OCR engine can only be reported as partial.
