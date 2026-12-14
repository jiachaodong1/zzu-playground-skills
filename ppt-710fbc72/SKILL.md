---
name: academic-deck-claimtrace
description: Build or edit an editable academic PowerPoint from a paper/report and a real .pptx template or starting deck. Enforces one falsifiable claim per slide, binds every figure/table to an on-slide conclusion and its source caption, writes speaker notes that do not repeat the body, checks per-slide overflow and readability, and delivers PPTX + rendered PDF/PNG previews, a page-level evidence map, version diffs and rollback. Use for seminar, group-meeting, thesis-defense, grant-review or conference decks, and for "fix overflow / tighten this slide / change the audience" edits.
---

# Claim-trace academic deck builder

Turn **research materials + a real PowerPoint template (or starting deck)** into a
deck a researcher can open, edit, present and defend line by line.

The Skill is built around six non-negotiables, each backed by a
deterministic gate that runs on the actual saved PPTX (the first four are
editorial, the last two are template/export integrity):

1. **One claim per page** — the title is a falsifiable sentence, not `Results` or
   `Figure 3`. (`claim_per_slide`)
2. **Figure/table ↔ in-page conclusion** — a figure slide must carry a visible
   "Bottom line" bound to that figure's caption/source, and must not merely repeat
   the caption. (`figure_conclusion`)
3. **Notes are not a second copy of the body** — the `[Speaker notes]` talk track
   adds explanation/context; body-copy notes fail. (`notes_distinct`)
4. **Per-slide overflow is measured, not guessed** — every slide gets its own
   text-fit / readability / render row; text is never shrunk below the readable
   floor. (`text_fit`, `readability`, `slide_quality.per_slide`)
5. **Inheritance is proven at the OPC level** — every slide's layout, its master
   and its theme are the *same XML parts* (same partname and SHA-256) as the
   template, and every slide placeholder maps to a layout placeholder by `idx`
   and type. Never a lookalike master, never a re-drawn theme.
   (`master_layout_chain`)
6. **Fonts are never silently swapped** — the PPTX keeps the theme fonts; the
   PDF font list is read back and every substitution is recorded with its
   source role. Replacement glyphs fail the run. (`font_substitution`)

Nothing is called "rendered" until the export has been read back. Nothing is
called "success" while a gate fails or a warning is unresolved.

## When to use

- "Make a 10-slide lab-meeting talk from this paper in this template."
- "This deck overflows / the figure is stretched / the notes just repeat the
  bullets — fix it."
- "Compress slide 4 for a non-specialist audience / rewrite it in Chinese / change
  the takeaway but keep the evidence."
- "Keep a version history of the edits and let me roll back."
- "Check every number and figure caption against the paper before I present."

Do **not** use it to invent results, fabricate a missing figure, or polish the
scientific writing itself. It enforces source traceability, layout integrity and
export checks — not scientific truth.

## Inputs and outputs

| Input | Meaning |
|---|---|
| `/input/case.json` + `/input/task.md` | case_id, materials, template/starting deck, audience, duration, slide budget, `output_contract` (read from either file; labels are not trusted) |
| `.pptx` / `.potx` | target template — **used as the real master/layout source**, never imitated (optional; a clean default theme is synthesized if absent and the result is marked partial) |
| `.pdf` `.md` `.tex` `.docx` `.csv` | paper/report/materials (PDF is indexed page by page; figure captions and image regions are extracted) |
| `.png/.jpg/.svg` | supplied figures |

Outputs (in `--output`, default `/app/output`):

```
deck.pptx                    editable deck, every slide on a template layout
deck.pdf                     export (LibreOffice/Impress when available)
previews/slide-XX.png        page images for inspection
notes.md                     speaker script, one section per slide
evidence_map.json / .md      slide → claim → quote+locator → figure → status
audit.json / .md             every gate + per-slide quality table
build_log.json               layout/fit/pagination decisions and warnings
slide_manifest.json          slide ↔ plan ↔ layout ↔ figure mapping
plan.json                    the content plan actually used
render_report.json           export verification (pages, text, images, fonts)
source_index.json / source_text.md   page-located source index
template_profile.json        masters/layouts/placeholders/theme/fonts
versions/vNNN/               immutable snapshots + diff_from_prev.json
inheritance.json             slide → layout → master → theme OPC chain + placeholder map
font_report.json             declared fonts, install status, PDF font list, substitutions
overflow_report.json         per-shape PDF text-bbox fit + rendered picture aspect
result.json                  status, gates, per-slide checks, evidence, versions
```

## Quickstart (agent workflow)

The evaluator installs the Skill at `/skills/weekly-skill`; all paths below are
relative to `$SKILL_DIR`.

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"

# 0. Inspect the actual files and extract case/task constraints.
python3 "$SKILL_DIR/scripts/discover_inputs.py" --input /input \
    --out /app/work/inputs.json
python3 "$SKILL_DIR/scripts/template_introspect.py" --template TEMPLATE \
    --out /app/work/template_profile.json --md-out /app/work/template_profile.md

# 1. Index the paper: page text, sections, captions, figure crops.
python3 "$SKILL_DIR/scripts/source_index.py" --input /input \
    --out /app/work/source_index.json --text-out /app/work/source_text.md \
    --figures-dir /app/work/figures --case-id CASE_ID

# 2. Read source_text.md / source_index.json and author /app/work/plan.json.
#    If you skip this, run_all.py calls auto_plan.py for an extractive,
#    source-located draft (source_kind=auto_draft) so a deck always exists.

# 3. Build → render → audit → evidence → notes → result → version snapshot.
python3 "$SKILL_DIR/scripts/run_all.py" --input /input --output /app/output \
    --work /app/work --plan /app/work/plan.json --case-id CASE_ID \
    --version-note "initial build"

# 4. Edit one slide, rebuild, and compare versions.
python3 "$SKILL_DIR/scripts/edit_plan.py" --plan /app/output/plan.json \
    --out /app/output/plan.json --slide 4 \
    --set title="Adaptive sampling raised AUROC from 0.71 to 0.82" \
    --set notes="Explain why the fixed schedule misses peaks; name the wet-week caveat." \
    --reason "supervisor feedback"
python3 "$SKILL_DIR/scripts/run_all.py" --input /input --output /app/output \
    --work /app/work --plan /app/output/plan.json --case-id CASE_ID \
    --version-note "slide 4 tightened"

# 5. Inspect or roll back.
python3 "$SKILL_DIR/scripts/version_deck.py" list --out /app/output
python3 "$SKILL_DIR/scripts/version_deck.py" rollback --out /app/output --version v001
```

Optional: `PPTX_SOFFICE=/path/to/soffice` (or a wrapper) if LibreOffice is not on
`PATH`; `--starting-deck OLD.pptx` to migrate an existing deck; `--skip-render`
only when export is impossible (result becomes partial).

## The content plan

`plan.json` is the only semantic artifact you author. Everything else is
deterministic. A figure/table slide **must** carry a `takeaway`; the builder
renders it on the slide as `Bottom line: …`.

```json
{
  "case_id": "case-001",
  "meta": {"language": "en", "audience": "lab meeting", "duration_min": 10,
           "slide_count": 8, "min_body_pt": 14, "min_title_pt": 22,
           "footer": "Lab meeting · 2026-11", "page_numbers": true},
  "slides": [
    {"role": "title", "title": "Paper title", "subtitle": "Authors · venue",
     "notes": "Frame the question in one sentence; signal the result.",
     "evidence": [{"ref": "p.1 abstract", "quote": "…"}]},
    {"role": "bullets", "title": "Adaptive sampling raised AUROC from 0.71 to 0.82",
     "bullets": [{"text": "Fixed schedule: 0.71 (95% CI 0.66–0.76)", "level": 0},
                 {"text": "Adaptive policy: 0.82 (0.78–0.86); p = 0.003", "level": 0}],
     "takeaway": "The gain comes from reallocating a fixed assay budget.",
     "notes": "Walk through the two numbers, then explain why reallocation matters.",
     "evidence": [{"ref": "p.3 §3.1", "quote": "raised AUROC from 0.71 … to 0.82"}]},
    {"role": "figure", "title": "Adaptive sampling stays above the fixed schedule in 10 of 12 weeks",
     "figure": {"path": "/app/work/figures/p3_Figure1.png", "number": "Figure 1",
                "caption": "AUROC by sampling strategy across 12 weeks.",
                "ref": "p.3 Fig. 1"},
     "takeaway": "The advantage is sustained, not driven by one wet week.",
     "notes": "Point at the two curves; note the two weeks where they converge.",
     "evidence": [{"ref": "p.3 Fig. 1", "quote": "AUROC by sampling strategy …"}]}
  ]
}
```

Supported roles: `title`, `section`, `bullets`, `two_col` (`columns`), `figure`
(`figure` or `images`), `table`, `conclusion`, `references`, `blank`.

### Claim rules (hard)

- A content title must read as a sentence with a finding: a number, or a
  verb/number signal in English/Chinese (`raises`, `reduces`, `outperforms`,
  `提高`, `降低`, `优于` …).
- **Fail:** `Introduction`, `Methods`, `Results`, `Discussion`, `Conclusion`,
  `Figure 3`, `Table 2` (and Chinese equivalents), questions ending in `?`/`？`,
  titles ending in `:`/`：`, or fewer than 3 words / 6 CJK characters.
- **Warn:** no detectable claim signal, or the title is exactly a source section
  heading. Fix it before delivery.
- The title's numbers are grounded against the indexed source; do not round or
  paraphrase a number.

### Figure/table conclusion rules (hard)

- The plan has a `takeaway` and the deck shows it as a `Bottom line: …` line.
- The takeaway is **not** the caption and not a truncated caption; it states what
  the reader should conclude and shares at least two content tokens with the
  caption/source page.
- If the title/takeaway cites `Figure 3` / `Table 2`, the number must match the
  inserted figure/table.
- A missing figure path is an error and is surfaced — never replaced by an
  invented or placeholder chart.

### Speaker-note rules (hard/warn)

- The `[Speaker notes]` block is a talk track: what to say, why it matters, the
  caveat, the transition. It must not copy the slide body (containment ≥ 0.85 and
  Jaccard ≥ 0.60 fails) and must add at least 3 content tokens beyond the body.
- Short notes (< 40 chars / 6 content tokens) warn. Empty notes fail on content
  slides.
- `[Takeaway]` and `[Evidence]` blocks are metadata and are excluded from the
  copy check; keep the talk track separate.

## Template, typography and overflow

- Every slide is created from `prs.slide_masters[*].slide_layouts`; the theme XML
  hash must stay unchanged and the slide size must equal the template's. An
  explicit `layout_hint` is honoured only when the title fits; otherwise the
  builder switches layout and records `layout_override_for_title`.
- Missing placeholder → a theme-font text box/picture is added in the content
  area and recorded. Missing picture placeholder → a contained picture is added.
- Base sizes come from the layout/master `lstStyle`; the size ladder steps down
  to `min_body_pt` (default 14 pt) / `min_title_pt` (22 pt) and never below.
  Text that still does not fit is split into continuation slides
  (`" (cont.)"`), which count against the slide budget.
- Figures are **contained** (aspect delta ≤ 1 %, crop = 0), effective DPI is
  recorded, captions are verbatim from the source. The rendered PDF is checked
  again against the image's intrinsic pixels (delta > 2 % fails). A picture is
  never plated under the title, caption or bottom-line band: the builder picks a
  title-safe figure region and a post-pass shrinks residual collisions.
- Tables are native editable tables.
- **Inheritance evidence**: `inheritance.json` records, per slide, the layout
  part and SHA-256, its master part and SHA-256, the theme part and SHA-256,
  whether each is byte-identical to the template, and the placeholder mapping
  (`idx`, type, geometry). The gate fails on any mismatch.
- **Fonts**: `font_report.json` lists every declared/theme font with `fc-match`
  availability (`installed`), the PDF font families, and one record per
  substitution. A missing font is reported as a warning; broken/replacement
  glyphs fail `font_substitution`.
- **Overflow, twice**: the metric estimate runs before saving; after export the
  PDF is read back character by character and every expected text box bbox is
  compared with the saved PPTX rectangle (`overflow_report.json`).
- **Batch consistency**: footer text equality, page-number sequence (1..N),
  title geometry/type size and body geometry per layout family, 0.12 in edge
  margins, and a title-first/conclusion-last page order.
- `slide_quality.per_slide` in `audit.json` / `result.json` carries one row per
  slide: claim, notes, figure link, text-fit (with overflow detail), readability,
  rendered text presence and preview path. `slide_budget` fails if continuation
  slides push the deck over the fixed slide count.

## Verification gates

| Gate | What it proves |
|---|---|
| `package` | deck opens; slide count/size consistent |
| `theme_preserved` | theme hashes unchanged from the template |
| `layout_inheritance` | every slide/placeholder resolves to a template layout |
| `master_layout_chain` | layout/master/theme parts byte-identical to the template; placeholder geometry inherited; no synthetic layouts |
| `text_fit` | no estimated overflow; nothing outside the slide |
| `readability` | effective body ≥ 14 pt, title ≥ 22 pt, aux ≥ 9 pt |
| `no_overlap` | title/body/picture/caption do not collide |
| `content_coverage` | title/body/notes/evidence present where required |
| `figure_integrity` | aspect ratio in the PPTX **and** rendered PDF, crop=0, DPI, caption text/count/sequence |
| `batch_consistency` | footer equality, page-number sequence, title/body geometry and type size per layout family, edge margins, cover→conclusion order |
| `grounding` | every number occurs in the source; quotes and pages resolve |
| `font_substitution` | every declared font inventoried; missing fonts and the PDF substitute recorded; replacement glyphs fail |
| `overflow_render` | every rendered text bbox compared with its saved shape rectangle (>6 pt warn, >14 pt error) |
| `export_render` | PDF pages/text/images/fonts verified against the PPTX |
| `slide_budget` | deck respects the fixed slide count |
| `claim_per_slide` | **one falsifiable claim per content slide** |
| `figure_conclusion` | **visible conclusion bound to every figure/table** |
| `notes_distinct` | **notes do not copy the slide body** |

Status is `success` only when every gate passes with no unresolved warning;
otherwise `partial` (artifacts exist; reasons listed) or `failed`. Never upgrade
`partial` by deleting a warning. The `pymupdf-fallback` renderer (used only when
LibreOffice is absent) marks the export `degraded`, which keeps the result
`partial` and is disclosed in `limitations`.

## Error handling

| Situation | Behaviour |
|---|---|
| No template | Synthesize a clean default Office theme, record `template_synthesized`, result `partial` |
| Template only has blank layout | Use blank + theme text boxes; record `fallback_blank` |
| Placeholder missing / narrow title | Add theme text box or switch layout; record the decision |
| Text still overflows at the floor | Split into continuation slides; if a title cannot fit at the floor it is shortened at a clause boundary (`title_shortened_for_fit`), never rendered past its box; flag unresolvable paragraphs |
| Rendered text leaves its shape | `overflow_render` compares the PDF bbox with the saved shape (>6 pt warning, >14 pt error) and the offending text/shape is listed in `overflow_report.json` |
| Font missing / substituted | Keep the theme font in the PPTX; `font_report.json` records the fc-match candidate and the PDF fonts actually used; never silently swap |
| Figure missing/corrupt | Record the error and continue; never invent a chart |
| Bitmap-only figure | Insert the real raster and record effective DPI; do not fabricate data |
| Figure caption absent | Use only the source's own number/ref if present; warn |
| Missing theme font | Keep the theme font in the PPTX; record the PDF substitution; never silently swap fonts |
| Scanned PDF / no text layer | OCR it and save `.md`/`.txt`; never invent text |
| Slide budget exceeded | `slide_budget` fails; prune or merge slides and rebuild |
| LibreOffice missing/fails | Keep the PPTX; render approximate PDF/PNG with the bundled fallback; status `degraded`/`partial` with the error in `render_report.json` |
| Plan missing | `auto_plan.py` extractive draft (verbatim source sentences) is labelled `auto_draft` and remains partial until curated |

## Result and evidence

`result.json` contains `case_id`, `status`, `summary`, `inputs` (with
`constraints` and `template_synthesized`), `outputs`, `deck`, `checks.gates`
(including `master_layout_chain`, `font_substitution`, `overflow_render` and the
expanded `batch_consistency`), `checks.per_slide`,
`checks.slide_quality_summary`, `checks.inheritance`, `checks.font_inventory`,
`checks.bbox_overflows`, `deviations` (per-slide error/warning records),
`evidence`, `sources` with SHA-256, `uncertainties`, `changes`, `versions`,
`artifacts`, `steps` and `limitations`; every field requested by
`case.json → output_contract` is materialised (and file-valued contract entries
are copied to the requested name).
`notes.md` is the talk script; `evidence_map.md` is the reviewer table;
`versions/vNNN/snapshot.json` holds per-slide fingerprints and
`diff_from_prev.json` the field-level change record.

## Limits

- Text fitting is metric-based, not a full PowerPoint line-break engine; the PDF
  export is the final guard (re-check with the office renderer when available).
- The Skill certifies traceability/layout/export consistency, **not** scientific
  truth or the quality of the chosen claim.
- Vector figures cropped from a PDF may include surrounding text; inspect the
  crop (recorded in `source_index.json`).
- Auto-draft titles are extractive source sentences; curate them for the audience.
- Fonts available on the grading machine differ; substitutions are reported.

## Files

- `scripts/run_all.py` — orchestrator (discover → index → plan → build → render →
  audit → evidence → notes → result → version).
- `scripts/quality.py` — claim / notes / figure-conclusion verdicts.
- `scripts/audit_deck.py` — all structural + editorial gates and per-slide table.
- `scripts/build_deck.py` — template-faithful builder (takeaway rendering,
  pagination, figure/table placement).
- `scripts/auto_plan.py` — extractive draft when no plan is authored.
- `scripts/deck_to_plan.py` — starting-deck → plan migration.
- `scripts/edit_plan.py` — single-slide edit with a change record.
- `scripts/version_deck.py` — snapshots, per-slide diffs, rollback.
- `scripts/render_export.py` / `render_fallback.py` — export + verification, with
  an honest degraded fallback.
- `scripts/source_index.py`, `discover_inputs.py`, `template_introspect.py`,
  `make_evidence.py`, `deckkit.py`.
- `references/editorial-quality.md` — claim/notes/figure-conclusion rubric with
  good/bad examples; `references/*.md` — plan, layout, typography, figures,
  verification, output contract.
- `tests/run_selftest.py` — synthetic end-to-end test (template + paper with a
  figure and table); `examples/` — the same synthetic example, clearly labelled.
