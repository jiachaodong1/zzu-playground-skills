---
name: academic-talk-planner
description: Organise a paper or report into an audience- and time-bound academic talk before building slides. Extracts one claim per page with verbatim source locators and evidence-strength labels, plans the narrative arc and seconds per slide from the fixed audience/duration/slide budget, prepares a sourced Q&A bank with backup pages, and emits an editable template-faithful PPTX plus PDF/PNG previews, page-level evidence map, selection audit and result.json. Use when a case supplies research materials plus a talk type/audience/time/slide count (group meeting, thesis defense, review panel, grant review, conference) and asks for a presentation or an adaptation of an existing deck.
---

# Academic Talk Planner

A talk is a **selection**, not a compression. This skill turns research materials
into a page-level argument for a stated audience, time and slide budget: one
claim per page, every claim tied to a verbatim source locator, evidence strength
marked, cuts recorded, and predicted questions answered from citable pages.

## Non-negotiables

1. **The constraints come first.** Audience, goal, duration, slide count,
   template and output contract are read from `case.json` and `task.md` before
   any slide is planned. If a value is missing, it is inferred with a recorded
   rationale or reported as uncertainty — never silently ignored.
2. **One slide, one claim.** The claim is the title; bullets are evidence or
   context, not pasted abstract text. Every content slide points to
   `doc + page + verbatim quote`.
3. **Evidence strength is a label, not a feeling.** Result claims are labelled
   `strong` (number + uncertainty/statistics), `moderate` (number or clear
   effect), `weak` (hedged), or `stated_limit` / `not_stated`; the label travels
   into the deck spec, the evidence map and the result.
4. **The cut list is part of the deliverable.** `selection_audit.json` records
   what was not put on stage and why (time budget, audience need, weaker
   evidence, detail moved to backup). This is how another person can review the
   organisation.
5. **Q&A is prepared, not improvised.** `qa_bank.json` predicts questions about
   mechanism, data, controls, limitations and novelty; each answer is sourced or
   explicitly marked "not stated in the supplied material"; backup pages are
   built separately and referenced from the bank.
6. **The template is the design authority.** Masters, layouts, theme fonts,
   colours, slide size and footer policy are preserved; text stays text and
   pictures stay replaceable. In `starter` mode the supplied starting deck is
   edited in place and diffed.
7. **Exports are inspected.** PDF page count equals slide count, text is
   extractable, previews exist, and the renderer plus any font substitution are
   recorded.
8. **Never invent science.** Missing figures, OCR-only pages, absent
   limitations and unverified numbers become `uncertainty`, not fabricated
   content.

## Inputs and outputs

Inputs (read the actual files; never infer content from a filename):

- `/input/case.json` — case id, materials, optional template or starting deck,
  audience/talk type, duration, slide budget and `output_contract`.
- `/input/task.md` — task statement; audited for audience, time, slide count,
  language and deliverable rules.
- Materials: PDF, text/Markdown, CSV/TSV, JSON, images; optional `.pptx`
  template or starting deck.
- Work root `/app/work`, output root `/app/output`.

Primary outputs under `/app/output`:

| File | What it is |
|---|---|
| `deck.pptx` | editable stage deck (exactly the contracted slide count when the material supports it) |
| `deck.pdf`, `previews/slide-NN.png` | rendered export and one preview per stage slide |
| `backup/deck.pptx`, `backup/deck.pdf`, `backup/previews/` | Q&A backup pages, separate so the stage deck keeps its count |
| `deck_spec.json` | the page plan: title, claim, bullets, strength, sources, figures, notes, timing |
| `evidence_map.json` | per-slide quotes, numbers, figure/caption provenance |
| `talk_contract.json` | parsed goal, audience, duration, slide budget, language, checkable goals |
| `audience_model.json` | prior knowledge, concerns, likely challenges, terminology policy |
| `narrative_plan.json` | ordered arc, seconds per slide, background ratio |
| `claim_ledger.json` | every candidate claim with source, type, strength, status (stage/backup/cut) |
| `selection_audit.json` | cut list with reasons and per-kind coverage counts |
| `qa_bank.json` | predicted questions, answer points, evidence, cited slide, backup page |
| `speaker_notes.md` | human-readable talk track: per-slide seconds, claim, notes, evidence quote, figures and the prepared Q&A |
| `consistency_report.json` | deterministic source/evidence/notes/timing gate |
| `checks.json`, `render_qa.json`, `render_report.json`, `audit_final.json`, `deck_diff.json` | validation, export QA, template audit and starting-deck diff |
| `result.json`, `manifest.json`, `provenance.json` | final structured result with hashes, status, uncertainty and change records |
| `versions/vNNN/` | immutable snapshots with per-slide diffs and rollback |

## Quick start (one command)

Set the skill directory once (the evaluator installs it at `/skills/weekly-skill`):

```bash
SKILL_DIR=/skills/weekly-skill
[ -f "$SKILL_DIR/SKILL.md" ] || SKILL_DIR="$(cd "$(dirname "$0")" && pwd)"
```

Run the whole content-organisation chain on the supplied case:

```bash
python3 "$SKILL_DIR/scripts/run_case.py" \
  --input /input --work /app/work --out /app/output --stage all \
  --reason "audience-first plan from the supplied case"
```

`--stage all` runs: inventory → source/figure extraction → template/starting
deck audit → outline → **talk plan** (contract, audience, narrative, claims,
Q&A, selection audit) → draft spec (stage + backup) → build → export QA →
evidence/plan validation → version snapshot → `result.json`. It is the safe
single command under a tight budget; if no spec has been authored it uses the
evidence-first auto plan so a traceable deck still exists.

Review pass (recommended when one or two model turns remain):

```bash
# read the plan and improve the story, never the science
cat /app/work/talk_contract.json /app/work/narrative_plan.json
cat /app/work/claim_ledger.json
# edit /app/work/deck_spec.json (schema/deck_spec.schema.json), then:
python3 "$SKILL_DIR/scripts/run_case.py" \
  --input /input --work /app/work --out /app/output --stage all \
  --reason "tightened the claim titles and result evidence"
```

## The planning chain (what each stage decides)

### 1. Talk contract (`talk_contract.json`)

Parsed from `case.json` and `task.md`: talk type (`group`, `defense`,
`review`, `grant`, `conference`, `general`), audience, goal, duration, slide
budget, language, template/starting deck, evidence rules. Five **checkable
goals** are emitted (main claim understood, time/slide fit, every number
traceable, audience concerns anticipated, selection reviewable). Missing
values are reported, not guessed silently.

### 2. Audience model (`audience_model.json`)

Prior knowledge (expert / mixed / novice), the concerns this audience will
test (e.g. novelty and controls for a defense; evidence strength and
reproducibility for a review panel), likely challenges, terminology policy and
the target background share. This drives how much context is allowed before the
results.

### 3. Narrative plan (`narrative_plan.json`)

Allocates the exact slide budget across sections (title, question, background,
aims, method, results, limitations, conclusion, Q&A) using talk-type weights,
then allocates the seconds so the per-slide values **sum exactly to the
contracted duration** (each slide ≥15 s; the run records every value). The rule
is **question → gap → approach → result(s) → boundary → take-home → Q&A**, with
one claim per page; method detail is cut before result evidence.

Budget semantics are explicit: `slides_target` is the spoken stage deck only;
backup pages live in `backup/` and are never counted against it. If the
materials cannot support the target without inventing content, the plan records
a `shortfall` in `uncertainty` and the result is `partial` — never padded with
filler.

### 4. Claim ledger (`claim_ledger.json`) and selection audit

Candidate sentences are extracted from the actual materials with
`doc/page/block`, classified (gap, background, novelty, method, result,
limitation, conclusion, next step), scored and labelled by evidence strength.
Only one primary result claim enters a result page; supporting detail stays in
notes or backup. Every candidate not used is listed in `selection_audit.json`
with a reason, so the take-away can be reviewed: what was on stage, what was
held back for Q&A, and what was cut because of time or audience need.

### 5. Q&A bank (`qa_bank.json`) and backup pages

Questions are predicted from the claims and the talk type (data/uncertainty,
mechanism, controls, methods, limitations, novelty, reproducibility, next
steps). Every answer carries a `doc/page/quote` evidence locator that resolves
against the supplied materials, or an explicit "not stated in the material"
answer with a confidence label. Every entry cites at least one real stage slide
and a backup page; answers are grouped into backup pages built as a separate
`backup/deck.pptx`, so the stage deck keeps the contracted count.

### 6. Deck spec, build and export

`deck_spec.json` is the editable source of truth: slide id, role, layout,
claim, bullets, strength, source(s), figures, notes, timing. Build with the
supplied master/layout (`template.mode: "layout"`) or by editing the supplied
starting deck (`"starter"`); a real template's theme wins over the default
style. `render_qa.py` checks pages, text coverage, geometry, picture aspect and
fonts; the renderer (LibreOffice/Impress, PyMuPDF fallback) is recorded.

## Result contract

`result.json` always contains `case_id`, `status`, artifacts with SHA-256,
page evidence, render/template records, uncertainty and the content-organisation
files. The case `output_contract` is honoured in both forms:

- **object** — each requested key is echoed at top level; string values that
  name a deliverable are copied to that filename under `/app/output`
  (`contract_outputs` records every copy).
- **list** — each requested field name is mapped to a real deliverable
  (`editable_source`/`pptx` → `deck.pptx`; `export_artifact`/`pdf` →
  `deck.pdf`; `content_map`/`evidence` → `evidence_map.json`;
  `compliance_checks` → the checks summary; `exceptions` → uncertainty; and so
  on) and `contract_field_status` / `contract_unmapped_fields` show exactly
  what was produced.

## Evidence rules enforced by validation

- Every content slide has a verbatim `source.quote` that resolves **on the
  cited page**; a quote found on another page fails the page-locator check.
- Every numeric token on a content slide occurs in the materials; numbers on
  framing pages (title/section/closing) are exempt.
- Figure files exist, captions resolve to the cited page, and text citations
  such as "Figure 3"/"表 2" match real captions and inserted pictures.
- **One claim per slide**: every content slide title is a claim-like sentence
  grounded in its source quote (direct, numeric-table or ≥50% content-word
  overlap); bare section labels and duplicate claims fail. A conclusion may
  restate one earlier claim on purpose.
- **Notes do not repeat the body**: `notes:distinct` / `plan:notes_distinct`
  fail when the notes copy the title/slide text (containment ≥0.85 with
  Jaccard ≥0.55, or a verbatim title). Notes must add a transition,
  interpretation, evidence pointer or Q&A cue.
- **Exact budget**: the stage slide count equals the contracted target and the
  per-slide seconds sum to the duration (±1 s; every slide ≥15 s).
- **Sourced Q&A**: every predicted question has answer points, resolvable
  `doc/page/quote` evidence or an explicit not-stated answer, a real stage
  slide citation and a real backup page.
- Template size/theme/layout integrity (including byte-identical
  master/layout parts) and the starting-deck diff are checked on the real
  PPTX.

`checks.json` has no `fail` for a `success` status; every `warn` is copied to
`result.json.uncertainty`.

## `deck_spec.json` essentials

```json
{
  "title": "...", "audience": "thesis committee", "goal": "...",
  "talk_type": "defense", "duration_min": 12, "target_slides": 10,
  "language": "en",
  "template": {"path": "/input/template.pptx", "mode": "layout"},
  "slides": [
    {"id": "s-title", "role": "title", "layout": "title",
     "title": "...", "subtitle": "audience · 12 min",
     "notes": "opening and signpost", "timing_s": 30},
    {"id": "s-result", "role": "result", "layout": "bullets_figure",
     "title": "Claim sentence", "claim": "numeric takeaway",
     "strength": "strong",
     "bullets": ["supporting evidence"],
     "notes": "transition; what to say; Evidence: paper.pdf p.4; Q&A cue",
     "timing_s": 110,
     "source": {"doc": "paper.pdf", "page": 4, "quote": "verbatim sentence"},
     "sources": [{"doc": "paper.pdf", "page": 4, "quote": "..."}],
     "figures": [{"path": "figures/paper-p4-img1.png", "label": "Figure 2",
                  "caption": "Figure 2. ...",
                  "source": {"doc": "paper.pdf", "page": 4,
                             "caption": "Figure 2. ..."}}]}
  ]
}
```

Layouts: `title | section | bullets | bullets_figure | figure | two_column |
quote | closing`. `source.quote` must be a verbatim fragment. `base_slide`
(1-based) pins a spec slide to a starting-deck slide in `starter` mode.

## Editing and iteration

```bash
python3 "$SKILL_DIR/scripts/edit_deck.py" --spec deck_spec.json \
  --patch patch.json --out deck_edited.json
python3 "$SKILL_DIR/scripts/version_deck.py" --out /app/output \
  --reason "cut methods from two pages to one"
python3 "$SKILL_DIR/scripts/version_deck.py" --out /app/output --list
python3 "$SKILL_DIR/scripts/version_deck.py" --out /app/output --rollback v001
```

Patch by slide id, rebuild, snapshot; never hand-edit the binary PPTX. Use
`run_case.py --stage all` after editing so the plan, evidence map and checks
stay in sync.

## Failure handling (honest, never invented)

| Situation | Action |
|---|---|
| Encrypted/unreadable PDF | `pdftotext` fallback; if still unreadable, stop with `unable` and the exact error. |
| Scanned pages, no OCR | Use only readable text; put the pages in `uncertainty`. |
| No figure extracted | Text-only deck; say so; never draw a replacement chart. |
| No limitation statement | Emit a `not_stated` boundary page sourced to the stated open question, or omit and record it. |
| Template unreadable | Fall back to a clean theme, record which template attributes failed. |
| Layout has no body placeholder | Fitted text boxes inside the safe area, keeping theme fonts/colours. |
| Long title/bullets | Cut words or move detail to notes; never shrink below 10 pt. |
| LibreOffice/Impress missing | PyMuPDF vector PDF + PNG previews; name the renderer in `render_report.json`. |
| Missing fonts | Keep the template font, record substitution in `render_qa.json` and `uncertainty`. |
| Slide/material shortfall | Cut supporting detail, never result evidence; if the source cannot fill the contracted count, return `partial` with the shortfall recorded. |
| Number not found | Correct the value/locator or remove the claim; never invent a source. |
| Edit case | Patch the spec by slide id, rebuild, snapshot, keep the diff. |

## Self-check before declaring success

- [ ] `talk_contract.json` names the audience, goal, duration, slide target and talk type.
- [ ] `audience_model.json` states prior knowledge and concerns; background share matches the plan.
- [ ] `claim_ledger.json` has every stage claim with a source and strength; `selection_audit.json` explains the cuts.
- [ ] `qa_bank.json` has >= 5 questions, sourced or explicit not-stated answers, and backup refs that resolve.
- [ ] Stage deck slide count == contracted target; timing sums to the duration.
- [ ] Every content slide has a quote that resolves on its cited page and a note that adds information.
- [ ] Figures are real extracted/provided assets with original captions; no invented curves.
- [ ] Template masters/layouts/theme are preserved; the starting-deck diff is recorded when applicable.
- [ ] PDF pages == stage slides; previews exist; backup deck builds and renders.
- [ ] `checks.json` has no fail; every warn is in `result.json.uncertainty`.

## Files

- `scripts/run_case.py` — orchestrator (`prepare|draft|build|qa|validate|version|finalize|all`).
- `scripts/plan_talk.py` — **talk contract, audience model, narrative, claim ledger, selection audit, Q&A bank, backup pages**.
- `scripts/inventory_case.py` — case, materials, template/starting deck, contract.
- `scripts/extract_sources.py` — PDF/text/CSV/JSON extraction with page/block/bbox, sections, tables, captions.
- `scripts/extract_figures.py` — original rasters + vector/table page crops with locators.
- `scripts/outline_paper.py` — extractive sentence-level outline (fallback path).
- `scripts/draft_spec.py` — deck spec from `talk_plan.json` (stage + backup), or the extractive draft.
- `scripts/build_deck.py`, `scripts/template_deck.py`, `scripts/minimal_pptx.py` — deck writers.
- `scripts/render_qa.py` — PDF/PNG export and geometry QA.
- `scripts/validate_deck.py` — evidence, numbers, figures, plan, Q&A, template, contract gate.
- `scripts/audit_deck.py`, `scripts/edit_deck.py`, `scripts/version_deck.py` — template audit, edits, snapshots.
- `scripts/finalize_deck.py` — `result.json`, provenance, manifest.
- `schema/`, `examples/`, `tests/` — spec schema, synthetic example, self-test.

## Boundaries

This skill organises content and produces a presentation; it does not perform
literature review, invent findings, run experiments, or design new scientific
figures. Scientific interpretation (which claim matters, entity identity,
causal direction) remains the author's/reviewer's responsibility. Scanned PDFs
need OCR or visual inspection; vector-figure page crops may include body text;
a missing Impress installation yields an approximate vector PDF, clearly
recorded. Never claim a benchmark score or a comparison that was not run.
