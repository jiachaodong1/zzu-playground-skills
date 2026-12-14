# labfig — experimental setup & technical-route figures as code

`labfig` turns source materials into **editable, traceable scientific figures**:
layered SVG with live text, a 300-dpi PNG and a vector PDF with embedded fonts, plus
an IR JSON, a provenance CSV and machine-checked export verification.

## Quick start

```bash
# 0) check the environment (fonts, cairosvg, PDF tools)
python3 scripts/labfig.py selftest

# 1) read the real inputs
python3 scripts/labfig.py index --input /input --out work/source_index.json

# 2) draft / write the IR (schema in references/ir-schema.md)
python3 scripts/labfig.py scaffold --input /input --case /input/case.json --out work/ir.draft.json
#    ... correct it by hand against the quoted sources ...

# 3) validate, build, verify
python3 scripts/labfig.py check --ir work/ir.json --json work/check.json
python3 scripts/labfig.py build --ir work/ir.json --out /app/output --case-id CASE-01

# 4) run the bundled synthetic example (clearly marked as an example)
python3 scripts/labfig.py demo --out work/demo_out
```

## Layout
```
SKILL.md                  agent-facing instructions and contract
scripts/labfig.py         CLI: index, pdf-pages, pdf-figure, scaffold, check, build, verify, demo, selftest
scripts/svgkit.py         SVG writer, measured text runs, fonts, shapes, markers
scripts/layout.py         entity sizing, layered layout, orthogonal routing, route cards, legend
scripts/chartkit.py       CSV/TSV/XLSX -> bar/line/scatter panels with error bars
scripts/checks.py         IR validation, geometry checks, SVG/PNG/PDF verification, provenance CSV
scripts/render.py         export chain with fallbacks
scripts/extract.py        material indexing, PDF page text, PDF figure -> layered SVG, IR scaffold
references/               IR schema, figure conventions, export spec, failure playbook
examples/demo/            synthetic example (materials + 3 IRs), not an official case result
```

## Requirements
Python ≥ 3.9; Pillow (text measurement, PNG); CairoSVG (primary export); PyMuPDF
(PDF text/figures, fallback export); system `pdfinfo`/`pdffonts`/`pdftotext`
(PDF verification); a CJK font such as Noto Sans CJK or Droid Sans Fallback.
Everything degrades with an explicit warning if an optional piece is missing.

## Design principles
1. **Evidence first** — every element carries a file + locator + quote + confidence.
2. **Structured IR before drawing** — layout is a pure function of the IR, so the same
   IR rebuilds byte-identical artwork.
3. **Editable by default** — layers, live text, named groups, `<desc>` provenance in
   the SVG itself; nothing is flattened.
4. **Verify, don't assume** — independent checks read the exported files back
   (pixels, page size, embedded fonts, extracted text).
5. **Honest status** — missing information is recorded, never invented.

## Licence / provenance
Original code written for this submission (MIT-style use permitted). Fonts are system
fonts; the demo data are synthetic and labelled as such.
