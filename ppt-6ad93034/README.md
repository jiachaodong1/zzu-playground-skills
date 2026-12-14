# academic-deck-claimtrace

A text-only Agent Skill that turns a paper/report plus a real `.pptx` template (or
an existing starting deck) into an editable academic presentation that inherits the
template's master, layouts, theme fonts and colours — and that keeps four editorial
promises machine-checkable:

1. **one falsifiable claim per slide** (title is a sentence with a finding, not
   `Results` / `Figure 3`);
2. **every figure/table has an on-slide conclusion bound to its own caption and
   source**, not just a pasted image;
3. **speaker notes do not repeat the slide body** — the notes are a talk track;
4. **overflow is measured per slide**, with a readable-size floor and no silent
   shrinking.

It also produces a page-level evidence map, an editable PPTX, a verified PDF and
PNG previews, per-slide quality rows, version snapshots with field-level diffs and
rollback.

## One-command use

```bash
python3 scripts/run_all.py --input /input --output /app/output --work /app/work \
    --case-id CASE_ID
```

`run_all.py` runs discovery → template profile → source index → plan → build →
LibreOffice/Impress PDF/PNG export → audit → evidence map → notes → `result.json`
→ version snapshot. If no plan is authored for a paper case, `auto_plan.py` writes
a deterministic, source-located extractive draft (verbatim sentences only,
labelled `auto_draft`); the agent should curate it and re-run. If the case supplies
a starting deck, it is converted to a plan automatically (`deck_to_plan.py`).

## Iteration

```bash
python3 scripts/edit_plan.py --plan /app/output/plan.json --out /app/output/plan.json \
    --slide 4 --set title="…" --set notes="…" --reason "supervisor feedback"
python3 scripts/run_all.py --input /input --output /app/output --work /app/work \
    --plan /app/output/plan.json --case-id CASE_ID --version-note "slide 4 tightened"
python3 scripts/version_deck.py list --out /app/output
python3 scripts/version_deck.py rollback --out /app/output --version v001
```

Each rebuild writes `versions/vNNN/snapshot.json` (per-slide fingerprints) and
`diff_from_prev.json` (which slides changed, in which field); rollback restores the
previous deck/plan/audit/result.

## Gates (audit)

`package`, `theme_preserved`, `layout_inheritance`, `text_fit`, `readability`,
`no_overlap`, `content_coverage`, `figure_integrity`, `batch_consistency`,
`grounding`, `export_render`, `slide_budget`, **`claim_per_slide`**,
**`figure_conclusion`**, **`notes_distinct`**.

- **claim_per_slide**: titles of content slides must assert a finding; section
  labels, bare figure numbers, questions and colon-labels fail.
- **figure_conclusion**: figure/table slides need a visible `Bottom line:` that is
  not the caption repeated and shares content with the caption/source.
- **notes_distinct**: the `[Speaker notes]` talk track must not copy the body
  (containment ≥ 0.85 with Jaccard ≥ 0.60 fails) and must add content.
- **text_fit / readability**: metric overflow per slide; body ≥ 14 pt, title ≥
  22 pt, auxiliary ≥ 9 pt, continuation slides instead of shrinking.
- **slide_budget**: continuations count against the case's fixed slide count.
- **export_render**: PDF pages/text/images/fonts verified against the PPTX; if
  LibreOffice is absent a clearly labelled `pymupdf-fallback` PDF/PNG is produced
  and the result stays `degraded`/`partial`.

`result.json.status` is `success` only when all gates pass with no unresolved
warnings; otherwise `partial` (artifacts kept, reasons listed) or `failed`.

## Inputs / outputs

Inputs: `/input/case.json`, `/input/task.md`, the `.pptx/.potx` template, and the
paper/materials (`.pdf`, `.md`, `.txt`, `.tex`, `.docx`, `.csv`) or a starting
deck. Outputs: `deck.pptx`, `deck.pdf`, `previews/slide-XX.png`, `notes.md`,
`result.json`, `evidence_map.json/.md`, `audit.json/.md`, `build_log.json`,
`slide_manifest.json`, `plan.json`, `source_index.json`, `template_profile.json`,
`inputs.json`, `versions/`.

## Dependencies

Python 3.10+ with `python-pptx`, `lxml`, `Pillow`, `PyMuPDF`; `cairosvg` optional
for SVG figure sources. LibreOffice Impress (`soffice`) is required for the real
export check; set `PPTX_SOFFICE` to a wrapper if needed. Without it the PPTX is
still written, a labelled approximate PDF/PNG is produced, and the result is
honestly `partial`.

## Self-test

```bash
python3 tests/run_selftest.py
```

Generates a synthetic template and a synthetic 3-page paper with a figure and a
pipe table, runs the full pipeline (auto plan → build → export → audit → evidence
→ version), then edits one slide, rebuilds to `v002`, checks the diff and rolls
back. It also checks package limits, frontmatter, syntax, per-slide quality rows,
the four editorial gates and the evidence map. The fixture is synthetic and is
not a formal case result.

See `SKILL.md` for the full workflow, plan schema, fallbacks, error handling and
limits; `references/` covers editorial quality, content planning, layout/theme
matching, typography/fit, figures/tables, verification and the output contract.
