# 论文转学术 PPT — paper-to-academic-deck

**Task:** 论文转学术 PPT (ppt-c7b80f0d). Convert a research paper or report into an
editable academic slide deck: one claim per slide, every figure and number mapped back
to the paper, speaker notes, and validated PPTX/PDF exports in the supplied template.

This is a self-contained Agent Skill for the DeepSeek Harness. `SKILL.md` is the
playbook; the scripts extract the paper, extract reusable figures, budget the talk,
build an editable deck, verify evidence and exports, and assemble `result.json`.

## Pipeline

```
case + materials (PDF/text/CSV/images) + optional template.pptx / starting deck
  → inventory_case.py     ids, materials, template, audience/time, output_contract
  → extract_sources.py    page/block/bbox text, sections, tables, captions, formulas, OCR
  → extract_figures.py    original raster figures + vector/table page crops + captions
  → time_budget.py        slide count + section seconds for the audience
  → outline_paper.py      question → method → result → conclusion claim outline
  → deck_spec.json        agent-authored: claims, bullets, notes, timing, sources, figures
  → build_deck.py         editable PPTX (template placeholders) + PDF + PNG previews
  → validate_deck.py      quotes, numbers, figures, timing, notes, PPTX/PDF, contract
  → finalize_deck.py      result.json (artifacts, evidence, uncertainty, contract fields)
```

One command:

```bash
python3 scripts/run_case.py --input /input --work /app/work --out /app/output --stage prepare
# author /app/work/deck_spec.json
python3 scripts/run_case.py --input /input --work /app/work --out /app/output --stage all --dpi 150
```

## What is inherited from the template

- Slide size, master, theme colours, major/minor fonts.
- Slide layouts: Title Slide, Title and Content, Two Content, Picture with Caption.
- Titles go into real title placeholders; subtitles into subtitle placeholders.
- `template.mode = "starter"` reuses the supplied starting deck's slides in order and
  keeps its design; `layout` (default) places new slides on the template's layouts.

## Evidence rules

- Every content slide has `source.quote` — verbatim from the paper — and `doc`/`page`; the complete
  normalized quote must match on that cited page (fragment/prefix matches are rejected).
- Every number on a slide must appear on its cited document/page where resolvable; the validator
  reports exceptions and only uses a corpus-wide fallback when no source scope resolves.
- Reused figures keep their original caption, figure/table label, page and panel meaning.
- Speaker notes carry transitions, caveats and Q&A evidence; they never repeat the bullets.

## Dependencies

- Python 3.9+ stdlib.
- Recommended: `python-pptx` (template/layout writer), PyMuPDF (PDF text/figure extraction,
  vector PDF fallback), Pillow (previews), LibreOffice Impress (PPTX → PDF), poppler
  (`pdftoppm`, `pdftotext`, `pdfinfo`), tesseract (OCR).
- Degrades gracefully: `pdftotext` fallback, stdlib OOXML writer, PyMuPDF PDF fallback,
  Pillow raster PDF; every fallback is recorded in `render_report.json`/`checks.json`.

## Self-test

`python3 tests/run_selftest.py` builds a synthetic six-slide deck, validates it, and runs
the time-budget and source-preserving-edit helpers. `examples/` contains a synthetic case
and spec (clearly marked "example", not an official case result).

## Limitations

- Scientific interpretation (which claim is the paper's main contribution, entity identity)
  remains the author's/reviewer's responsibility; the tooling enforces traceability.
- Scanned PDFs need OCR or visual inspection; unavailable OCR is reported.
- Page-region crops of vector figures may include surrounding body text; inspect before use.
- Without LibreOffice Impress the PDF is rendered by PyMuPDF (vector text, approximate
  layout) instead of the true PPTX renderer; this is recorded as a warning.
