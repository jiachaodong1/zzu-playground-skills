# Academic Talk Planner

Organise a paper or report into an **audience- and time-bound academic talk**,
then deliver an editable, template-faithful deck with page-level evidence and
prepared Q&A. The skill is written for a tool-using agent harness (DeepSeek
Harness, Claude Code, Codex or similar) and runs end-to-end with one command.

## What problem it solves

The hard part of an academic talk is not "make slides". It is deciding, for a
specific audience and a specific number of minutes, **which claims go on stage,
in what order, with which evidence, and what happens when someone asks the
obvious question**. This skill makes those decisions explicit and reviewable:

- **Talk contract** — goal, audience, duration, slide budget, language and
  template are parsed from the case and task, with checkable goals.
- **Audience model** — prior knowledge, concerns, likely challenges, background
  share and terminology policy.
- **Narrative plan** — an exact slide allocation and seconds per slide for the
  talk type (group meeting / defense / review / grant / conference).
- **Claim ledger** — one primary claim per result page, verbatim source
  locator, evidence strength (`strong` / `moderate` / `weak` / `stated_limit` /
  `not_stated`).
- **Selection audit** — every candidate not used is listed with a reason, so
  the editorial trade-offs can be reviewed.
- **Q&A bank** — predicted questions with sourced answers (or explicit
  "not stated"), cited stage slides and separate backup pages.
- **Editable deck** — `deck.pptx` + `deck.pdf` + PNG previews, with speaker
  notes, page-level evidence map, template integrity checks and version history.
- **Hard gates, not prose** — one claim per content slide grounded in its quote;
  notes that do not copy the slide body; stage slide count and per-slide
  seconds that sum exactly to the contracted budget; Q&A entries with
  resolvable doc/page/quote locators, a cited stage slide and a backup page.
- **Contract-safe result** — `result.json` maps both object and list forms of
  `case.json.output_contract`, and writes `speaker_notes.md` for the speaker.

## Requirements

Python 3.9+; the core is standard library only. Optional, detected at runtime:

| Package / tool | Used for | If missing |
|---|---|---|
| `python-pptx` | template-faithful PPTX writer | stdlib `minimal_pptx` fallback |
| `PyMuPDF` (`fitz`) | PDF text/figure extraction; vector PDF + previews | `pdftotext` / `pdftoppm` fallbacks; PNG previews via Pillow |
| `Pillow` | preview rasterisation | minimal previews only |
| LibreOffice / Impress | faithful PPTX→PDF export | PyMuPDF vector PDF (text extractable, layout approximate) |
| `tesseract` | OCR for scanned pages | pages reported in `uncertainty` |
| `cairosvg` / `rsvg-convert` | SVG→PNG for figure assets | figure may not render |

Install the optional set with `pip install python-pptx pymupdf pillow cairosvg`
(plus system LibreOffice for best export fidelity). No network access, model
API or credentials are required at run time.

## Install and call

Put this directory at `/skills/weekly-skill` (the evaluator does this
automatically). Then:

```bash
python3 /skills/weekly-skill/scripts/run_case.py \
  --input /input --work /app/work --out /app/output --stage all \
  --reason "audience-first plan"
```

`--stage all` performs: inventory → source and figure extraction → template /
starting-deck audit → outline → talk plan → stage + backup spec → build →
export QA → evidence / plan / Q&A validation → version snapshot → `result.json`.

Useful stages: `prepare`, `draft`, `build`, `qa`, `validate`, `version`,
`finalize`. See `SKILL.md` for the full contract and the review workflow.

## Inputs

`case.json` plus the material files it references (PDF / Markdown / text / CSV
/ JSON / images), optionally a `.pptx` template (`template`) or a starting deck
(`starting_deck`). Typical fields:

```json
{
  "case_id": "talk-001",
  "title": "Study title",
  "materials": ["paper.pdf"],
  "template": {"path": "template.pptx", "mode": "layout"},
  "audience": "thesis committee",
  "duration_min": 12,
  "output_contract": {"slides": 10, "notes": true,
                      "format": "pptx+pdf", "evidence_map": true,
                      "previews": true}
}
```

`task.md` is also read for audience, time, slide count, language and
deliverable constraints. Starting decks use `{"starting_deck": {"path":
"starter.pptx", "mode": "starter"}}`; existing slides are edited in place,
decoration survives and `deck_diff.json` records the changes.

## Outputs

All under `--out` (normally `/app/output`): `deck.pptx`, `deck.pdf`,
`previews/`, `backup/deck.pptx` + `backup/deck.pdf` + `backup/previews/`,
`deck_spec.json`, `backup_spec.json`, `evidence_map.json`,
`talk_contract.json`, `audience_model.json`, `narrative_plan.json`,
`claim_ledger.json`, `selection_audit.json`, `qa_bank.json`,
`consistency_report.json`, `checks.json`, `render_qa.json`,
`render_report.json`, `audit_final.json`, `deck_diff.json` (starter mode),
`versions/`, `provenance.json`, `manifest.json`, `result.json`.

`result.json` keeps every original `output_contract` field (also at top level)
and adds `case_id`, `status`, `artifacts` with SHA-256, `evidence`,
`page_evidence`, `content_organisation` (talk contract, audience model,
narrative, claim ledger, selection audit, Q&A, consistency, stage/backup
counts), `template`, `render`, `versions`, `starting_deck_diff`, `uncertainty`,
`changes` and `checks`.

## Method in one line

`case → contract → audience → sources (doc/page/block/quote) → figures
(doc/page/caption) → claim candidates → narrative slots → one claim per page →
notes + Q&A bank + backup pages → template-faithful PPTX → PDF/PNG → export QA
→ evidence / plan gate → versions → result.json`

The stage deck targets exactly the contracted slide count when the material
supports it. If the material cannot fill the budget without filler, the skill
returns the shortfall in `uncertainty` and `status: partial` instead of
inventing content.

## Limits and honest failure

- Scientific interpretation (which claim is central, entity identity, causal
  direction) remains the author's/reviewer's responsibility. The skill enforces
  traceability, consistency and export checks, not truth.
- Scanned PDFs need OCR or visual inspection; pages without readable text are
  reported.
- Vector figures and tables are extracted as page-region crops and may include
  surrounding body text; the index flags them for inspection.
- Without LibreOffice/Impress the PDF is a PyMuPDF vector render (text
  extractable, layout approximate); the renderer is always named.
- Missing template fonts are substituted by the renderer and disclosed; no
  unreviewed font binaries are embedded.
- The skill does not perform literature review, generate new figures or run new
  experiments, and never claims a benchmark score that was not measured.

## Self-test

```bash
python3 tests/run_selftest.py
```

The test builds a synthetic one-page paper, a 16:9 template and a starting
deck, then exercises layout, starter and short-budget modes: exact slide count,
verbatim quote resolution, Q&A/backup wiring, evidence strength labels, PPTX
structure, PDF pages and previews. It is synthetic and is not an official-case
result.

## Files

- `SKILL.md` — agent-facing contract, stages, evidence rules, failure handling.
- `scripts/plan_talk.py` — content-organisation core (contract, audience,
  narrative, claim ledger, selection audit, Q&A bank, backup pages).
- `scripts/run_case.py` — orchestrator.
- `scripts/extract_sources.py`, `scripts/extract_figures.py`,
  `scripts/outline_paper.py`, `scripts/draft_spec.py`.
- `scripts/build_deck.py`, `scripts/template_deck.py`,
  `scripts/minimal_pptx.py`.
- `scripts/render_qa.py`, `scripts/validate_deck.py`, `scripts/audit_deck.py`.
- `scripts/edit_deck.py`, `scripts/version_deck.py`,
  `scripts/finalize_deck.py`.
- `schema/deck_spec.schema.json`, `examples/`, `tests/run_selftest.py`.
