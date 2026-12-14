# biological-mechanism-pathways

An Agent-callable Skill that turns source material (a paper PDF, a text excerpt,
a table, or a supplied SVG) into a **source-traceable, editable biological
mechanism/pathway figure**: layered SVG with real text and stable ids, 300-DPI
PNG, vector PDF, per-element provenance, a generated legend that matches the
drawing, and `result.json` with the platform's contract fields.

## Install

Copy this directory to the Skill location used by the harness, e.g.
`/skills/weekly-skill`. No build step is required. The core is Python 3.9+
standard library; optional packages (`pymupdf`, `cairosvg`, `pillow`, `lxml`,
`pytesseract`) improve PDF/OCR/export fidelity and are probed at runtime:

```bash
pip install -r requirements.txt   # optional
```

## Run

```bash
python3 /skills/weekly-skill/scripts/run_case.py \
  --input /input --work /app/work --out /app/output
```

Inputs: `/input/case.json`, `/input/task.md`, material files and (when present)
`/input/artifacts/figure-workorder.json`. The case may also declare a structured
`figure`/`chart`/`evidence` block; any JSON under `/input` with
`entities`/`relations`/`chart`/`edits` is honoured.

Outputs in `/app/output`:

| File | Meaning |
|---|---|
| `figure.svg` | layered editable source: `<text>` stays text; ids per node/edge/compartment; `data-source-*` provenance |
| `figure.pdf` | vector export, fonts embedded, text extractable |
| `figure.png` | preview at the contract DPI (default 300) with DPI metadata |
| `figure_spec.json` / `plan.json` | geometry and semantic editable sources (change one label, rebuild) |
| `entity_relations.json` | ledger of every entity/relation + source quote |
| `source_map.json` / `content_map.json` | element→source and data-cell→mark map |
| `verification_report.json` / `export_report.json` | pass/warn/fail checks and export inspection |
| `result.json` / `result.md` | contract fields (`case_id`, `status`, `editable_source`, `export_artifact`, `content_map`, `compliance_checks`, `exceptions`) + evidence, uncertainty, changes |

If the contract names specific files (`Figure3.svg`, …) they are produced
verbatim as copies.

## Method

1. **Intake** — resolve case ids, materials, workorder and output contract; read
   the actual files (never infer content from filenames).
2. **Extraction** — page/block/quote evidence from PDF/text/CSV/JSON/DOCX/XLSX,
   multi-column reading order, tables, captions; OCR fallback for image-only PDFs.
3. **Plan** — declared entities/relations win; otherwise a conservative,
   clause-based extractor proposes entities/relations with verb→glyph semantics,
   passive-voice reversal, compartment cues, chart ingestion and edit operations.
   The plan is the editable semantic source.
4. **Render** — native SVG: compartment bands (extracellular → membrane →
   cytoplasm → nucleus), membrane receptors straddling the membrane, activation
   arrowheads, inhibition T-bars, binding plain lines, P/Ub badges, dashed
   transport, feedback routing, auto-generated legend, native charts.
5. **Export** — cairosvg → rsvg-convert → inkscape → chromium → PyMuPDF →
   pdftoppm fallback chain; PNG DPI metadata; PDF text extraction inspected.
6. **Validate and report** — provenance, invented-label, direction, glyph,
   compartment, legend, data-value and export checks; honest status.

## Applicability and limits

- Good for: receptor→nucleus signalling, metabolic/regulatory pathways,
  cell-cell interaction schematics, mechanism summaries, data charts from source
  tables, and source-preserving SVG edits.
- Not for: statistical inference, experimental design, paper layout/beautification.
  The skill plots supplied values only; it never computes summary statistics or
  p-values.
- Hidden official cases are not shipped. `examples/` is synthetic and labelled.
- Scientific judgement (which edge is real, which entity is a gene vs a protein)
  remains with the source and the curating agent; the skill records assumptions
  in `uncertainty`/`exceptions` rather than silently inventing.

## Files

`SKILL.md` (agent instructions), `scripts/` (pipeline), `assets/`
(palettes, relation vocabulary, topic config), `reference/` (workflow, schema,
export specs, troubleshooting), `examples/` (synthetic inputs and example
outputs), `SUBMISSION.md` (method statement).

## Maintenance

- Python 3.9+; no network access needed.
- Re-run `scripts/run_case.py` on `examples/*_case/input` after changes; the
  expected outcome is `status: success` with zero `fail` checks.
- Version: 1.1.0 (2026-12-11). See `reference/TROUBLESHOOTING.md` for failure
  modes and recovery.
