---
name: experimental-setup-figure
description: >-
  Build publication-ready, fully editable experimental apparatus diagrams, numbered
  process flowcharts, material/energy flow maps and multi-stage technical-route
  diagrams (plus data charts) from papers, methods sections, equipment lists and
  measurement tables. Use when a task asks for 实验装置图、技术路线图、流程图、物料流向图、
  装置示意/机制图, or requires an editable SVG plus 300-DPI PNG and vector PDF with
  per-element source provenance. Produces layered SVG (live, editable text), a
  300-dpi PNG, a vector PDF with embedded fonts, an IR JSON, a provenance CSV,
  machine-checked export verification and an honest result.json.
---

# Experimental setup & technical-route figures (labfig)

Turn source materials into a figure a reader can trust and an editor can change:
every box, arrow and number is traceable to a quoted source span, the layout is
deterministic, and the exports are verified rather than assumed.

## When to use / when not

Use for: apparatus structure, assembly/interface diagrams, numbered process
flowcharts (branches, loops, terminal conditions), material/energy/signal flows,
technical routes with stages and milestones, and data charts that must carry real
source data.

Do not use for: data analysis or curve fitting, judging whether a protocol is
scientifically sound, journal typesetting/submission formatting, or photo-realistic
illustration. If the material does not state a connection, do not invent it — mark
it `inferred` with a note.

## Inputs

- `/input/case.json` and `/input/task.md` (the work order), plus whatever materials
  they reference (PDF/MD/TXT/DOCX/XLSX/CSV/images). Read the actual files; never
  assume content from a file name or a domain label.
- Optional: an existing figure PDF page to edit (use `pdf-figure` to rebuild it as
  an editable layered SVG first).

## Output contract (per case)

Work under `/app/work`; write deliverables to `/app/output`:

| file | what it is |
|---|---|
| `<stem>.svg` | editable source: Inkscape layers, live text (no outlined glyphs), `<desc>` provenance on every entity/connection |
| `<stem>.png` | 300 dpi raster, white background, DPI stamped |
| `<stem>.pdf` | vector PDF, page size = canvas, all fonts embedded and subset |
| `<stem>_ir.json` | frozen intermediate representation (entities/connections/steps/stages/legend/provenance) |
| `<stem>_provenance.csv` | one row per element: source file, locator, quote, confidence, status |
| `result.json` | status, artifacts, validation, export checks, uncertainty, change record pointer |
| `<case_id>_change_record.md` | human-readable record of what was produced and what is uncertain |

For several figures per case, build them in one invocation (`--ir a.json --ir b.json`)
so `result.json` stays a single aggregated record.

## Workflow (do this in order)

1. **Inventory the real inputs.**
   `python3 scripts/labfig.py index --input /input --out /app/work/source_index.json`
   PDF entries include caption-bounded borderless tables with document-namespaced
   caption/source-block provenance. Read every preview; open PDFs page by page when needed:
   `python3 scripts/labfig.py pdf-pages --pdf <file> --json /app/work/pages.json`.

2. **Draft the structured representation.** Either write the IR yourself from the
   sources (preferred — you are the scientific reader) or start from the heuristic
   draft and correct it:
   `python3 scripts/labfig.py scaffold --input /input --case /input/case.json --out /app/work/ir.draft.json`
   The draft is a checklist, not an answer: every heuristic element is
   `confidence: "unverified"`.

3. **Fill the IR with evidence.** For each entity/connection/step/stage require
   `source: {file, locator, quote, confidence}`. Quote the exact sentence or table
   cell. Reported quotes are matched only inside the cited file (and cited PDF page
   when specified); a quote elsewhere in the corpus is a validation error. Mark
   inference `confidence: "inferred"` rather than presenting a paraphrase as a quote.
   If a value is missing, put `null` and add an entry to `uncertainties` — do
   not guess. Keep numbering 1..N identical to the text order; set `step_no` on the
   entity boxes that carry a number.

4. **Validate before drawing.**
   `python3 scripts/labfig.py check --ir /app/work/ir.json --json /app/work/check.json`
   Fix every `ERROR`; treat `WARNING` as a decision to be recorded (accept with a
   note, or fix). Only then build.

5. **Build and verify.**
   `python3 scripts/labfig.py build --ir /app/work/ir.json --out /app/output --case-id <id>`
   Add `--case /input/case.json` to bind list/map `output_contract` fields and
   materialize exact contract-named artifacts. Unsupported required formats remain
   unresolved and produce `partial` plus a nonzero exit. This writes SVG+PNG+PDF,
   runs independent export verification (SVG structure and
   layers, PNG pixel size/DPI/ink, PDF page size/embedded fonts/CJK font present/
   text extraction of every label), writes the provenance CSV and `result.json`.
   A `partial` status is honest and allowed; never hand-edit `result.json` to say
   `success`.

6. **Inspect the record.** Read `<case_id>_change_record.md`; for every warning
   either fix the IR and rebuild, or add it to `uncertainty` in the IR
   (`uncertainties: [{id, issue, resolution, status}]`).

## IR in one page

```jsonc
{
  "ir_version": "1.0", "case_id": "...",
  "figure": {"kind": "graph|technical_route|chart", "title": "...", "subtitle": "...",
             "number": "3", "language": "zh|en",
             "canvas": {"width_mm": 180, "height_mm": 120, "dpi": 300, "margin_mm": 10},
             "source_note": "Zhang et al. 2021, Fig. 3 / Methods §2.2"},
  "entities": [{"id": "E01", "label": "反应釜", "sub": "300 mL", "kind": "reactor|vessel|pump|valve|sensor|instrument|column|heater|waste|decision|terminal|note",
                "details": ["25 ± 0.5 °C"], "params": {"catalyst": "0.1 g TiO2"},
                "step_no": 2, "level": 0, "row": 0,
                "source": {"file": "paper.pdf", "locator": "p.4 §2.2 L8",
                           "quote": "kept at 25 ± 0.5 °C", "confidence": "high"}}],
  "connections": [{"id": "C01", "from": "E01", "to": "E02", "flow": "material|gas|liquid|coolant|energy|heat|signal|electrical|waste",
                   "label": "CO2 20 mL/min", "from_port": "right", "to_port": "left",
                   "direction": "forward|both", "source": {...}}],
  "steps": [{"id": "S1", "order": 1, "text": "...", "entity_ref": ["E01"], "after": [], "terminal": false, "source": {...}}],
  "stages": [{"id": "T1", "order": 1, "title": "...", "goal": "...", "methods": ["..."],
              "inputs": ["..."], "outputs": ["..."], "deliverables": ["..."],
              "milestone": "...", "depends_on": [], "source": {...}}],
  "legend": [{"key": "gas", "label": "气体流", "color": "#0f9bb0", "dash": "2.2,1.1"}],
  "zones": [{"id": "Z1", "label": "配气区", "entities": ["E01", "E02"]}],
  "annotations": [{"id": "A1", "text": "...", "at": {"x_mm": 40, "y_mm": 20}, "arrow_to": "E03"}],
  "chart": {"type": "bar|grouped_bar|stacked_bar|line|scatter", "data_file": "materials/data.csv",
            "data_format": "wide|long", "x_title": "Time (min)", "y_title": "Yield (µmol g⁻¹ h⁻¹)",
            "show_values": true, "source": {...}},
  "uncertainties": [{"id": "U1", "issue": "...", "resolution": "...", "status": "open|resolved"}]
}
```

Full schema: `references/ir-schema.md`. Conventions (ports, numbering, legend,
colours): `references/figure-conventions.md`. Export rules and verification:
`references/export-and-checks.md`. Failure handling: `references/failure-playbook.md`.

## Quality gates the skill enforces

- source coverage: every entity/connection/step/stage has file + quote/locator, or
  is explicitly `inferred` and listed as uncertainty;
- numbering: step orders contiguous 1..N and every `step_no` badge resolves;
- flow semantics: known vocabulary, direction recorded, loops routed as return
  paths, no dangling endpoints, no arrow crossing a box;
- legend: every flow style used has a matching legend entry with the same colour
  and dash pattern;
- layout: no box overlap, nothing outside the canvas (canvas auto-expands and the
  fact is recorded), text fitted to boxes;
- export: fonts embedded (a CJK-capable face is required whenever Chinese text is
  present), PNG exactly `mm/25.4*dpi` pixels with DPI metadata, PDF page size equal
  to the canvas, and every visible label extractable from the PDF.

## Exception handling (see the playbook)

- **Missing component/parameter** → keep the entity, set the value `null`, add an
  uncertainty; never fill in typical values.
- **Ambiguous connection direction** → draw `direction: "both"` and record it as
  ambiguous; do not silently choose a direction.
- **Conflicting sources** → prefer the primary source, record the conflict in
  `uncertainties`, and cite both.
- **No CJK font** → the build still succeeds; the PDF check reports
  `cjk_font_embedded: false` and the result is `partial` with the reason.
- **Canvas overflow** → content is never clipped: the canvas expands and
  `CANVAS_EXPANDED` is logged (info).
- **Converter missing** → the export chain falls back (cairosvg → PyMuPDF →
  Inkscape → LibreOffice → pdftoppm) and the backend used is recorded.

## Minimal example

See `examples/demo/` (synthetic, clearly labelled as an example — not a case
result) with three IRs and materials; run:

```bash
python3 scripts/labfig.py demo --out /app/work/demo_out
```

Expected: `apparatus.{svg,png,pdf}`, `route.{svg,png,pdf}`, `chart.{svg,png,pdf}`,
provenance CSVs and a `result.json` with `status: success` (or `partial` plus the
reason if the environment lacks a converter or a CJK font).

## Local verification

Run `python3 scripts/labfig.py selftest`, `python3 scripts/labfig.py demo --out
<tmp>`, and `python3 scripts/adversarial_selftest.py`. The last suite covers
caption-bounded borderless tables, cited-file quote rejection, list/map output
contracts, custom names and unresolved-format partial/nonzero behavior.

## Limits

- Does not decide whether a protocol is correct; it represents what the sources say.
- Does not perform OCR on raster-only figures; use `pdf-figure` for vector PDF
  figures, or add the content to the IR manually with the image as the source.
- Automatic layout is layered left-to-right; use explicit `level`/`row` or
  `size/at` when a specific arrangement matters.
- Always verify visually in Inkscape/Illustrator before submission; the automated
  checks cover geometry, fonts and text, not aesthetic judgement.
