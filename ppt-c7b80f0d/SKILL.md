---
name: paper-to-academic-deck
description: Convert a research paper or report into an editable academic slide deck with one claim per slide, page-level evidence for every figure and number, speaker notes, template-aware PPTX/PDF exports, and a validated evidence map. Use when a case supplies a paper (PDF/text) plus a talk audience/time/slide budget and asks for an academic presentation, seminar, thesis-defense or conference deck.
---

# Paper to Academic Deck

**Topic:** 论文转学术 PPT (ppt-c7b80f0d). Turn a paper into a **page-level argument**, not a
paragraph-to-slide compressor: one claim per slide, every number/figure traced to the paper,
notes that explain rather than repeat, and an editable deck that opens and exports cleanly in
the supplied template.

## Non-negotiables

1. **One slide, one claim.** The title is the claim (a sentence the audience can disagree with),
   not a section label ("Methods", "Results"). Bullets are evidence, not pasted abstract text.
2. **Every scientific number has a source.** Page/quote and unit live in the slide `source` and
   the evidence map. Never invent, round silently, or move a value from one condition to another.
3. **Figures keep their identity.** Keep figure/table numbers, panel labels, axes, units, scale
   bars and caption meaning. Never present a schematic as measured data, or another paper's
   result as this paper's result.
4. **The PPTX is the editable artifact.** Text stays text, figures stay replaceable, titles sit
   in template title placeholders, and slide ids stay stable across edits.
5. **Notes are not a copy of the slide.** They carry transitions, the "why", caveats, and the
   evidence to pull up when challenged.
6. **Exports are checked, not assumed.** The PPTX opens in a real library, PDF page count equals
   slide count, previews exist, and text is extractable from the PDF.

## Inputs

- `/input/case.json` (or `--case`): case id, title, task description, material pointers,
  template/starting-deck path, audience, duration, and `output_contract`.
- `task.md`: full task statement.
- Materials: PDFs, text/MD, CSV/TSV, JSON, images; an optional `.pptx` template or starting deck.

Start by reading the real files — never infer content from a filename or a domain label:

```bash
python3 - <<'PY'
import json
print(json.dumps(json.load(open('/input/case.json')), ensure_ascii=False, indent=1)[:8000])
PY
ls -la /input /app
```

If the case nests an `output_contract`, copy **all** of its fields into `result.json`
(`finalize_deck.py` merges it automatically, including unknown extra fields).

## One-command path (recommended)

```bash
python3 /skills/weekly-skill/scripts/run_case.py \
  --input /input --work /app/work --out /app/output --stage prepare
#  -> inventory.json, sources.json, figures/figures_index.json, deck_outline.json
#  -> READ them, extract the paper's question/method/results/limitations,
#     then author /app/work/deck_spec.json (schema below)
python3 /skills/weekly-skill/scripts/run_case.py \
  --input /input --work /app/work --out /app/output --stage all --dpi 150
```

`--stage prepare|build|validate|finalize` runs one stage. `all` stops with exit 3 and a clear
`NEXT:` message if `deck_spec.json` does not exist yet.

## Workflow

### 0 — inventory and extract sources

```bash
python3 /skills/weekly-skill/scripts/inventory_case.py --case /input/case.json --out /app/work/inventory.json
python3 /skills/weekly-skill/scripts/extract_sources.py --case /input/case.json --out /app/work/sources.json
```

`inventory.json` resolves materials, template/starting deck, audience, duration, slide limit and
the output contract. `sources.json` gives page/block/bbox text in reading order, sections,
tables (with cells), captions, formulas, references and an evidence index. PDF text is joined
across line breaks and de-hyphenated. If PyMuPDF is unavailable the extractor falls back to
`pdftotext` and says so. Scanned pages are OCR'd when tesseract exists; otherwise the case is
marked uncertain — do not guess the text.

### 1 — extract reusable figures

```bash
python3 /skills/weekly-skill/scripts/extract_figures.py --case /input/case.json \
  --sources /app/work/sources.json --out /app/work/figures
```

Raster images are the **original embedded images** (full resolution) with page/bbox and the
nearest figure/table caption. Vector figures and detected tables are rendered as page-region PNG
crops (marked `page_region`/`table_crop`; inspect for stray body text before use). Each entry in
`figures_index.json` carries `doc`, `page`, `caption`, `label` — cite these in the slide
`figures[].source`. If no figures can be extracted, say so and build a text-only deck.

### 2 — budget the talk

```bash
python3 /skills/weekly-skill/scripts/time_budget.py --duration 12 --audience "thesis committee"
```

Derive slide count and section seconds from the audience/time limit, not from paper length.
Defaults: ~1.3–1.6 min per content slide, 10–20% for opening/closing, 10–15% reserve for Q&A.

### 3 — outline, then author `deck_spec.json`

```bash
python3 /skills/weekly-skill/scripts/outline_paper.py \
  --sources /app/work/sources.json --out /app/work/deck_outline.json \
  --duration 12 --audience "thesis committee"
```

The outline is a starting point only. Rebuild it into a story:
**Question/gap → approach → key result(s) → mechanism/interpretation → limitations → conclusion**.
Distinguish main claims from supporting detail; cut background the audience already has.

`deck_spec.json` (see `schema/deck_spec.schema.json`):

```json
{
  "deck_id": "case-slug", "title": "...", "audience": "...", "duration_min": 12,
  "target_slides": 10,
  "template": {"path": "../input/template.pptx", "mode": "layout"},
  "style": {"font_family": "DejaVu Sans", "title_size": 28, "body_size": 18,
            "small_size": 12, "primary": "#1F3864", "accent": "#2E75B6"},
  "slides": [
    {"id": "s1", "layout": "title", "title": "...", "subtitle": "...", "notes": "...", "timing_s": 30},
    {"id": "s4", "layout": "bullets_figure", "title": "Claim sentence",
     "claim": "one-line claim", "bullets": ["evidence 1", "evidence 2"],
     "notes": "what to say beyond the slide; caveats; Q&A cue",
     "timing_s": 120,
     "source": {"doc": "paper.pdf", "page": 4, "quote": "exact sentence from the paper"},
     "figures": [{"path": "figures/paper-p4-img1.png",
                  "caption": "Figure 2. ...",
                  "source": {"doc": "paper.pdf", "page": 4, "caption": "Figure 2. ..."}}]}
  ],
  "qna": ["anticipated question -> evidence pointer"]
}
```

Layouts: `title | section | bullets | bullets_figure | figure | two_column | quote | closing`.
Rules for the spec:

- `source.quote` must be a **verbatim passage** of the cited document. The complete normalized
  quote must occur on the cited page; matching only a sentence fragment or prefix is not enough.
  This is the page-level gold standard.
- Every number in a title/claim/bullet must appear on the cited document/page when that source
  scope resolves (otherwise the validator uses the materials-wide fallback and warns when absent).
  Put units in the text; do not normalize "80%" to "0.8" unless the paper does.
- `figures[].path` must be a real file (relative to the spec or absolute); `figures[].source`
  should carry the document, page and original caption. Never relabel a figure.
- `timing_s` should sum to the talk length (±20%); the validator checks.
- `notes` should be 2–6 sentences: transition, emphasis, caveat, and what evidence to show if
  asked. Never paste the bullets.

### 4 — build the editable deck and exports

```bash
python3 /skills/weekly-skill/scripts/build_deck.py --spec /app/work/deck_spec.json --out /app/output --dpi 150
```

- **With a template**: `python-pptx` opens the supplied `.pptx`, keeps its master/theme/slide
  size, removes the template's demo slides, and places each slide on the best-matching layout
  (Title Slide / Title and Content / Two Content / Picture with Caption). Titles go into real
  title placeholders; subtitles into subtitle placeholders; the rest is fitted geometry.
  `template.mode = "starter"` reuses the starting deck's slides in order instead (clears old
  content, keeps the design), adding/removing slides if the counts differ.
- **Without a template**: a clean 16:9 deck is written with `python-pptx` (valid OOXML).
- **Fallback writer**: if `python-pptx` is unavailable, the stdlib OOXML writer
  (`minimal_pptx.py`) still inherits theme colours/fonts/size from the template.
- **Exports**: `deck.pdf` is produced by LibreOffice (Impress) when available; otherwise by a
  PyMuPDF vector renderer that keeps text extractable; last resort is a Pillow raster PDF.
  `previews/slide-NN.png` are rasterised from the real export. `render_report.json` records
  writer, renderer, template usage and warnings. Figures are aspect-preserving (never stretched).
- Also written: `evidence_map.json`, `deck_spec.json`, `render_report.json`.

### 5 — validate (hard gate)

```bash
python3 /skills/weekly-skill/scripts/validate_deck.py \
  --spec /app/work/deck_spec.json --out /app/output \
  --sources /app/work/sources.json --case /input/case.json
```

Checks include: unique slide ids, valid layouts, titles, timing sum/slide count, a source pointer
per content slide (a claim alone is not evidence), notes, body-text volume, PPTX structure/slide
count/notes, PDF page count and extractable text, preview count, template size/inheritance/
placeholder use, **quote resolution** (each complete `source.quote` found in the cited doc/page),
**numeric integrity** (numbers found on the cited page/document where available), and **figure
provenance** (files exist; captions resolve to the source).

- `fail` = must fix (e.g. quote not found, missing figure, PDF page mismatch).
- `warn` = disclose in `result.json.uncertainty` (e.g. no template, numeric token not found).
- Exit code is 1 when any check fails.

### 6 — finalize

```bash
python3 /skills/weekly-skill/scripts/finalize_deck.py \
  --case /input/case.json --work /app/work --out /app/output --status auto
```

Produces `result.json` with `case_id`, status (`success|partial|unable|failed`), summary,
artifact hashes, slide-level evidence (including figures), uncertainty, change log and all
`output_contract` fields. A missing/extra contract field never silently disappears; failed checks
and major evidence/export warnings downgrade the status to `partial` with a reason, even if
`--status success` was requested.

### 7 — source-preserving edits (edit/adapt cases)

```bash
python3 /skills/weekly-skill/scripts/edit_deck.py --spec /app/work/deck_spec.json \
  --patch /app/work/patch.json --out /app/work/deck_spec.edited.json
```

Patch by slide id (set title/claim/notes/timing, add/remove/reorder slides, replace figures),
then rebuild. Never hand-edit the binary PPTX; slide ids must survive the edit.

## Output contract (per case)

Rewrite `result.json` contract fields from the case, keep the original values, and include:

```json
{
  "case_id": "...",
  "status": "success|partial|unable|failed",
  "summary": "what was built and from what",
  "artifacts": [
    {"role": "editable_presentation", "path": "deck.pptx", "format": "pptx"},
    {"role": "render_pdf", "path": "deck.pdf", "format": "pdf"},
    {"role": "preview", "path": "previews/slide-01.png", "format": "png"},
    {"role": "deck_spec", "path": "deck_spec.json"},
    {"role": "evidence_map", "path": "evidence_map.json"},
    {"role": "checks", "path": "checks.json"},
    {"role": "figures_index", "path": "figures_index.json"}
  ],
  "evidence": [{"slide_id": "s4", "claim": "...", "doc": "...", "page": 3, "quote": "..."}],
  "uncertainty": [{"slide_id": "s4", "status": "unknown", "reason": "..."}],
  "changes": [{"action": "generated|edited", "detail": "..."}],
  "output_contract": {}
}
```

## Failure handling

| Situation | Action |
|---|---|
| PDF is encrypted / cannot be parsed | Try the poppler fallback; if still unreadable, stop and return `unable` with the exact error. Do not invent content. |
| Scanned pages / no OCR | Report `uncertainty` with page numbers; only use text you can read. |
| No figure can be extracted | Build a text-only deck; state "figures unavailable" in `uncertainty`. |
| Formula is an image | Reference it as a figure with its page; do not retype the equation from memory. |
| Template unreadable/placeholder-poor | Fall back to the default theme; record which template attributes failed. |
| Too few placeholders | Use fitted text boxes inside the layout's safe area; keep theme colours/fonts. |
| Long title/bullets | Reduce words or move detail to notes; body >= 14 pt, small >= 10 pt. |
| LibreOffice Impress missing | PyMuPDF vector PDF + PNG previews; record the renderer in `render_report.json`. |
| Missing fonts | Use DejaVu Sans / Droid Sans Fallback; never embed unreviewed font binaries. |
| Page/slide limit exceeded | Cut supporting detail first, never results evidence; keep one claim per slide. |
| Edit case | Patch the spec by slide id and rebuild; keep a change log. |

## Files

- `scripts/run_case.py` — one-command orchestrator (`prepare/build/validate/finalize/all`).
- `scripts/inventory_case.py` — case, materials, template, contract, audience/time.
- `scripts/extract_sources.py` — PDF/text/CSV/JSON extraction with page/block locators.
- `scripts/extract_figures.py` — raster/vector figure and table-crop extraction + captions.
- `scripts/time_budget.py`, `scripts/outline_paper.py` — talk budget and claim outline draft.
- `scripts/build_deck.py`, `scripts/template_deck.py`, `scripts/minimal_pptx.py` — deck writers.
- `scripts/validate_deck.py` — slide/evidence/number/figure/export checks.
- `scripts/edit_deck.py` — source-preserving spec edits.
- `scripts/finalize_deck.py` — `result.json`, provenance, contract merge.
- `schema/deck_spec.schema.json`, `examples/`, `README.md`, `SUBMISSION.md`.

## Rules for the harness agent

- Read the actual paper/materials before writing any slide; the paper is the only source of truth.
- Prefer the scripts; they encode the checks the rubric looks for.
- Do not claim a benchmark or comparison you did not run; the platform runs the fixed cases.
- Never expose tokens/credentials in `result.json`, notes, or any artifact path.
- If a step fails, save the honest partial deliverables and record the limitation — a partial
  result with real evidence beats an invented success.
