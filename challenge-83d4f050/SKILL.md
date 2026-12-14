---
name: biological-mechanism-pathways
description: Build source-traceable, editable biological mechanism and pathway figures from case materials (PDF, text, CSV/TSV, JSON, DOCX, XLSX, SVG). Draws correct entity types, activation/inhibition/binding/modification glyphs, compartment and membrane placement, data-driven legends, and provenance for every entity and arrow. Delivers a layered editable SVG plus checked 300-DPI PNG and vector PDF, and performs source-preserving SVG edits. Use for receptor-to-nucleus signalling, metabolic pathways, cell-cell interaction, disease-mechanism schematics, pathway data charts, and "redraw/edit Figure N" workorders.
---

# Biological Mechanism & Pathway Figures

A deterministic pipeline plus a scientific curation loop:

```
materials → source spans (page/block/quote) → plan.json (semantics: entities,
relations, compartments, chart, edits) → figure_spec.json (geometry)
→ figure.svg (layered, real text, data-* provenance) → PNG + PDF
→ verification_report.json → result.json
```

The **plan is the editable source of truth**. Geometry is computed from it, so
changing one label or one arrow and rebuilding regenerates every export without
redrawing. Never hand-draw the SVG.

## Non-negotiables

1. **Every entity and every arrow cites a source** (document + page/block +
   exact quote) or is explicitly marked `inferred`/`unknown` with a reason.
   Never invent genes, proteins, values, units, time points or directions.
2. **Glyph semantics are meaning, not style**: activation/promotion → arrowhead
   (→); inhibition/repression → flat T-bar (⊣); binding/association → plain line
   (no arrowhead); phosphorylation/ubiquitination → arrow with a P/Ub badge;
   transport/translocation → dashed arrow. Never draw inhibition as a plain arrow.
3. **Direction is checked, not assumed**: "A activates B" and "B is activated by
   A" both mean A → B. Passive voice is reversed; "downstream of" swaps endpoints.
4. **Compartments are explicit**: extracellular space, plasma membrane,
   cytoplasm, nucleus (plus organelles). A membrane receptor straddles the
   plasma-membrane band; a ligand is extracellular; a transcription factor acts
   in the nucleus. Containment is a group/band, never an arrow.
5. **The legend is generated from what is drawn**: one entry per entity role and
   per relation kind actually used, with the same colour and glyph. A legend
   entry that is not used, or a used kind with no entry, is a defect.
6. **Editability is correctness**: the primary artifact is an SVG with real
   `<text>` elements and stable ids. PNG is only a preview. Never convert text
   to paths; never flatten a supplied SVG when the task is to edit it.
7. **Exports are inspected**: PNG ≥ 300 DPI with DPI metadata; PDF vector with
   embedded fonts and extractable text; SVG text selectable. Report the checks.

## Runtime quickstart (run this first)

`SKILL_DIR` is the directory containing this file (installed at
`/skills/weekly-skill`). Inputs are `/input/case.json` and `/input/task.md`;
materials and `artifacts/figure-workorder.json` live under `/input`.

```bash
export SKILL_DIR=/skills/weekly-skill
python3 "$SKILL_DIR/scripts/run_case.py" \
  --input /input --work /app/work --out /app/output
```

If `/app` is not writable use `--work "$PWD/work" --out "$PWD/output"` and say so
in the result. The command is idempotent: inventory → extract → plan → render
(or edit) → export → validate → `result.json`.

Then check:

```bash
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json'))
print(r['case_id'], r['status'], r['editable_source'], r['export_artifact'])
print(r['verification'])
for e in r['exceptions'][:20]:
    print(e.get('severity'), e.get('code'), e.get('message'), e.get('detail'))
PY
```

`status: partial` is honest and acceptable when something is uncertain; a
`fail` check that you can fix should be fixed. Source quotes must match inside
the cited block, or the cited document/page; a quote borrowed from another block
is a major failure. Critical failures and unresolved required artifacts produce
`partial` and a nonzero runner exit. Never change a check to `pass` without
changing the figure.

## Workflow and curation

### 1. Read the actual inputs

```bash
python3 - <<'PY'
import json
print(json.dumps(json.load(open('/input/case.json')), ensure_ascii=False, indent=1)[:8000])
PY
find /input -maxdepth 3 -type f -printf '%P\n' | sort
cat /input/task.md
```

Do **not** infer content from filenames or labels. Workorders can be nested
(any JSON under `/input` with `entities`/`relations`/`chart`/`edits` is used).

### 2. Auto plan, then curate the science

`run_case.py` writes `/app/work/plan.json` and
`/app/work/materials_digest.md` (human-readable source spans). When the case
supplies a structured workorder, its entities/relations/compartments are used.
When it supplies only prose/PDF, the builder mines relations conservatively and
marks the plan `AUTO_MINED`.

**Curation is the scientific step.** Open `plan.json` and fix, in this order:

- `entities[]`: `label` exactly as the source writes it (keep gene/protein
  casing and Greek letters); `type` ∈ gene, protein, complex, metabolite,
  cell_type, drug, process, note; `compartment` ∈ extracellular, plasma
  membrane, cytoplasm, nucleus, mitochondrion, endoplasmic reticulum, golgi,
  endosome, lysosome; `source.quote` must be an exact sentence from the source.
- `relations[]`: `from`, `to` are entity ids; `kind` ∈ activation, inhibition,
  binding, phosphorylation, ubiquitination, acetylation, methylation, cleavage,
  transport, secretion, transcription, translation, conversion, catalysis,
  regulation; correct passive-voice reversals; split "A and B activate C" into
  two edges; drop edges the source does not state.
- `compartments[]`: generated from entity compartments; do not hand-edit unless
  an entity is in the wrong band.
- `chart`: `table`, `x`, `series[]` names/values/errors, `x_label`, `y_label`,
  `y_unit`, `show_n`, `significance`. Values must be copied from the source
  table cell for cell; never aggregate replicates or invent a unit.
- `edits[]` (edit cases): operations on the supplied SVG (see below).
- Set `"curation": {"state": "curated"}` when done.

Then re-run the same command (it reuses a curated plan and skips re-extraction
of declared content), or rebuild explicitly:

```bash
python3 "$SKILL_DIR/scripts/run_case.py" --input /input --work /app/work --out /app/output
```

### 3. Plan schema (minimum)

```json
{
  "case_id": "…", "title": "…", "mode": "generate|edit",
  "entities": [{"id":"E1","label":"TGF-β","type":"protein",
                "compartment":"extracellular",
                "source":{"doc":"paper.pdf","page":3,"block":"p3-b12",
                          "quote":"TGF-β binds TGFBR2 …"}}],
  "relations": [{"id":"R1","from":"E1","to":"E2","kind":"binding",
                 "label":"binds","source":{"doc":"paper.pdf","page":3,
                 "block":"p3-b12","quote":"TGF-β binds TGFBR2 …"}}],
  "compartments": [{"id":"cmp-extracellular","label":"Extracellular space",
                    "compartment":"extracellular","members":["E1"]}],
  "chart": {"table":"data.csv","type":"bar_grouped","x":"group",
            "categories":["A","B"],"series":[{"name":"Ctrl","values":[10.2,20.1],
            "errors":[1.1,2.0],"error_kind":"sd"}],
            "x_label":"Group","y_label":"Activity","y_unit":"a.u.",
            "show_n":true,"n":["6","6"],"significance":[{"group1":"A","group2":"B","label":"*"}]},
  "edits": [{"op":"replace_text","old":"SMAD3","new":"SMAD2"}],
  "svg_source": "/input/materials/original.svg"
}
```

The renderer also accepts `figure_spec.json` directly
(`scripts/build_figure.py --spec … --out …`).

### 4. Edit cases (source-preserving)

When the case supplies an SVG and asks to modify it, the pipeline patches it by
element id instead of regenerating:

```bash
# automatic: plan.mode == "edit" and plan.edits is non-empty
python3 "$SKILL_DIR/scripts/run_case.py" --input /input --work /app/work --out /app/output
```

Supported operations: `set_text`, `replace_text`, `set_attr`, `set_style`,
`move`, `remove`, `add`. Every untouched element, id and layer is preserved;
`edit_report.json` records before/after operations and skipped requests. If an
operation cannot be matched, the report says so and the result is `partial`
rather than silently unchanged.

## Validation and fix loop

`/app/output/verification_report.json` has pass/warn/fail checks. Typical fixes:

| Check | Fix |
|---|---|
| `SRC-NO-INVENTED` | a label is not in the materials: use the source spelling or remove it |
| `SRC-ANCHOR` / `SRC-QUOTE` | add the exact source quote/block to the entity or edge |
| `REL-DIRECTION` | passive-voice reversal: check the sentence and swap `from`/`to` |
| `GLYPH-INHIB` | inhibition must use `kind: "inhibition"` (T-bar), not an arrow |
| `CMP-RECEPTOR` / `CMP-MISSING` | fix the entity `compartment` |
| `LEG-BIJECTION` | the legend is generated from used roles/kinds; remove the stray kind |
| `LAY-NODE-OVERLAP` / `LAY-CANVAS` | fewer entities per compartment, shorter labels, or larger canvas |
| `CHART-DATA` / `DATA-VALUES` | chart series names/values must match the source table |
| `EXP-PNG` / `EXP-PDF` | see `export_report.json`: backend, DPI, font, text extraction |

Do not delete a failing check; delete the defect.

## Output contract

`/app/output/result.json` always contains the platform's original
`output_contract` fields, plus evidence:

```json
{
  "case_id": "…",
  "status": "success|partial|failed",
  "editable_source": "figure.svg",
  "export_artifact": "figure.pdf",
  "content_map": {"entities": [], "relations": [], "legend": [], "data": [],
                  "compartments": []},
  "compliance_checks": [{"id": "SRC-ANCHOR", "status": "pass", "detail": "…"}],
  "exceptions": [{"code": "REL-DIRECTION", "severity": "warn", "message": "…"}],
  "artifacts": [{"role": "editable_source", "path": "figure.svg"}],
  "evidence": [], "uncertainty": [], "changes": [],
  "output_contract": "…the original case contract, verbatim…"
}
```

Artifacts written to `/app/output`: `figure.svg` (editable), `figure.pdf`,
`figure.png` (300 DPI), `figure_spec.json`, `plan.json`, `entity_relations.json`,
`source_map.json`, `content_map.json`, `verification_report.json`,
`export_report.json`, `result.json`, `result.md`; edit cases add
`edit_report.json` and `change_log.json`. List and map contracts are both
supported. If the contract names a file (e.g. `Figure3.svg`), that name is also
produced verbatim. Format matching uses the exact declared format/suffix: prose
such as `artifact contains tif` is not a TIFF request and cannot be satisfied by
copying an SVG/PDF. Unresolved required fields are listed and force `partial`.

## Failure handling

| Situation | Action |
|---|---|
| Missing material / unreadable PDF | mark `partial`/`failed`, list the path and error in `exceptions`; never substitute invented content |
| No text layer | OCR is attempted; if unavailable the page is marked `ocr_unavailable` and the limitation is reported |
| Workorder has no direction for an edge | keep the entity pair, mark the edge `inferred`/`unknown` with a reason; do not guess an arrowhead |
| Same pair appears with activation and inhibition | keep both only if the source gives distinct conditions; otherwise record the conflict and drop one |
| Gene vs protein ambiguity | keep the source symbol; state the chosen type and `type_assumed` in `uncertainty` |
| Font missing (CJK/Unicode) | fall back to DejaVu/Noto/WenQuanYi; report missing glyphs |
| SVG→PNG/PDF backend missing | try cairosvg → rsvg-convert → inkscape → chromium → PyMuPDF → pdftoppm; if none, keep SVG and report the missing export |
| Figure too dense | split into compartments/panels, shorten labels, increase canvas; report the layout warning |
| Time budget | an honest partial SVG + result.json is written early; improve incrementally |

## Minimal example (synthetic, not an evaluation case)

```bash
python3 "$SKILL_DIR/scripts/run_case.py" \
  --input "$SKILL_DIR/examples/mechanism_case" \
  --work /tmp/ex-work --out /tmp/ex-out
```

`examples/mechanism_case/` contains a synthetic source text, case.json and
task.md; `examples/chart_case/` a CSV table; `examples/edit_case/` a small SVG.
`examples/example_outputs/` shows the generated SVG/JSON/MD (labelled example,
not a formal answer). Expected result: `status: success`, 5 entities, 4
relations, editable SVG with `<text>` labels and `data-source-*` attributes,
300-DPI PNG, text-extractable PDF.

## Files

- `scripts/run_case.py` — one-command orchestrator (inventory → extract → plan → render/edit → export → validate → result).
- `scripts/plan_builder.py` — workorder/case normalisation, source-span mining, chart ingestion, plan→spec.
- `scripts/build_figure.py` — native-SVG renderer: compartments, glyph semantics, auto legend, native charts.
- `scripts/export_figure.py` — SVG→PNG/PDF with fallback chain and inspection.
- `scripts/validate_figure.py` — provenance, direction, glyph, compartment, legend, data and export checks.
- `scripts/finalize_result.py` — contract fields, content map, evidence, uncertainty, change records.
- `scripts/edit_svg.py` — id-based source-preserving SVG patching.
- `scripts/extract_sources.py` — PDF/text/CSV/DOCX/XLSX extraction with page/block/quote evidence.
- `scripts/inventory_case.py` — case/material/output-contract discovery.
- `scripts/common.py` — shared helpers (stdlib only).
- `assets/`, `reference/`, `examples/`, `README.md`, `SUBMISSION.md`.

## Local verification

`python3 scripts/selftest.py` runs the original three synthetic cases.
`python3 scripts/adversarial_selftest.py` additionally checks borderless-table
provenance, wrong-block quote rejection, list/map binding, exact custom artifact
names, the TIFF-substring trap and nonzero major-failure handling.

## Rules for the harness agent

- Prefer running the scripts to re-implementing them; they encode the checks.
- Curation beats decoration: a correct 8-entity pathway with anchored arrows
  scores above a dense figure with invented nodes.
- Put every ambiguity into `result.json.uncertainty` with the exact source
  location, and every unresolved problem into `exceptions`.
- Do not claim a platform score or comparison you did not run. Local self-tests
  are labelled as self-tests; the platform runs the official cases.
- Keep the run inside the case budget (64 model requests, 900 s, 16384 tokens
  per response).
- Never put credentials, tokens or personal absolute paths in submitted text.
