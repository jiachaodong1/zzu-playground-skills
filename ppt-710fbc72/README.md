# academic-deck-claimtrace

A text-only Agent Skill that turns a paper/report plus a real `.pptx` template
(or an existing starting deck) into an editable academic presentation that
**inherits the template's master, layouts and theme for real** — and proves it.

It is built around six machine-checked promises:

1. **One falsifiable claim per slide** — the title is a sentence with a finding,
   not `Results` / `Figure 3` (`claim_per_slide`).
2. **Every figure/table has an on-slide conclusion** bound to its own caption and
   source, not a pasted image (`figure_conclusion`).
3. **Speaker notes do not repeat the slide body** (`notes_distinct`).
4. **Overflow is measured per slide** — before saving with font metrics, after
   export by comparing every PDF text bbox with its saved shape rectangle
   (`text_fit`, `overflow_render`).
5. **Inheritance is proven at the OPC level** — every slide's layout, master and
   theme part is byte-identical to the template, and every slide placeholder maps
   to a layout placeholder by `idx` and type (`master_layout_chain`,
   `layout_inheritance`).
6. **Fonts are never silently swapped** — the PPTX keeps the theme fonts, while
   the PDF font list is read back and every substitution is recorded
   (`font_substitution`).

It also produces a page-level evidence map, an editable PPTX, a verified PDF and
PNG previews, per-slide quality rows, batch-consistency records, version
snapshots with field-level diffs, and rollback.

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
`diff_from_prev.json` (which slides changed, in which field); rollback restores
the previous deck/plan/audit/result.

## Gates (audit)

`package`, `theme_preserved`, `layout_inheritance`, `master_layout_chain`,
`text_fit`, `readability`, `no_overlap`, `content_coverage`, `figure_integrity`,
`batch_consistency`, `grounding`, `font_substitution`, `overflow_render`,
`export_render`, `slide_budget`, `claim_per_slide`, `figure_conclusion`,
`notes_distinct`.

- **master_layout_chain**: re-opens the saved PPTX and verifies, part by part,
  that each slide's layout, its master and its theme are the same XML parts (same
  partname and SHA-256) as the template; placeholders must map by `idx`/type and
  keep their inherited geometry. Evidence: `inheritance.json`.
- **font_substitution**: inventory of theme + explicit fonts with `fc-match`
  availability, the PDF font list, and every substitution (`font_report.json`);
  replacement glyphs / lost text fail.
- **overflow_render**: every expected text box is located in the rendered PDF and
  its bbox compared with the saved shape rectangle (>6 pt outside = warn,
  >14 pt = error). Evidence: `overflow_report.json`.
- **batch_consistency**: footer text equality, page-number sequence 1..N, title
  geometry/type size and body geometry per layout family, 0.12 in edge margins,
  title-first/conclusion-last order.
- **figure_integrity**: aspect ratio preserved in the PPTX (≤1 %) and in the
  rendered PDF (≤2 %), crop = 0, effective DPI, caption text/count/sequence.
- **claim_per_slide**: content titles must assert a finding; section labels, bare
  figure numbers, questions and colon-labels fail.
- **figure_conclusion**: figure/table slides need a visible `Bottom line:` that is
  not the caption repeated and shares content with the caption/source.
- **notes_distinct**: the `[Speaker notes]` talk track must not copy the body
  (containment ≥ 0.85 with Jaccard ≥ 0.60 fails) and must add content.
- **text_fit / readability**: metric overflow per slide; body ≥ 14 pt, title ≥
  22 pt, auxiliary ≥ 9 pt, continuation slides instead of shrinking; a title that
  cannot fit at the floor is shortened at a clause boundary and logged.
- **slide_budget**: continuations count against the case's fixed slide count.
- **export_render**: PDF pages/text/images/fonts verified against the PPTX; if
  LibreOffice is absent a clearly labelled `pymupdf-fallback` PDF/PNG is produced
  and the result stays `degraded`/`partial`.

`result.json.status` is `success` only when all gates pass with no unresolved
warnings; otherwise `partial` (artifacts kept, reasons listed) or `failed`.
`deviations` lists every per-slide error/warning.

## Inputs / outputs

Inputs: `/input/case.json`, `/input/task.md`, the `.pptx/.potx` template, and the
paper/materials (`.pdf`, `.md`, `.txt`, `.tex`, `.docx`, `.csv`) or a starting
deck. Outputs: `deck.pptx`, `deck.pdf`, `previews/slide-XX.png`, `notes.md`,
`result.json`, `evidence_map.json/.md`, `audit.json/.md`, `build_log.json`,
`slide_manifest.json`, `plan.json`, `source_index.json`, `template_profile.json`,
`inheritance.json`, `font_report.json`, `overflow_report.json`, `inputs.json`,
`versions/`.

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
all gates (including `master_layout_chain`, `font_substitution`,
`overflow_render`), the inheritance/font/overflow evidence files and the evidence
map. The fixture is synthetic and is not a formal case result.

See `SKILL.md` for the full workflow, plan schema, fallbacks, error handling and
limits; `references/` covers editorial quality, content planning, layout/theme
matching, typography/fit, figures/tables, verification and the output contract.
`examples/` is the text record of one synthetic self-test run, clearly labelled
as an example.
