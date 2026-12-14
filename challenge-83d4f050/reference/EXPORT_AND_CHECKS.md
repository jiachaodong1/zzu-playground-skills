# Export and checks

## SVG (editable source)

- `<text>` elements, never outlines; one `<g id="node-…">`, `edge-…`,
  `compartment-…` per element.
- `data-element-id`, `data-role`/`data-relation`, `data-source-span`,
  `data-source-doc`, `data-source-block` on each element; the source quote in a
  `<title>` child.
- No `<image>` and no embedded raster.

## PNG

- Rendered at 300 DPI by default (canvas pixels = mm × DPI).
- `pHYs` chunk written so the DPI survives conversion.
- Inspected: dimensions, mode, DPI metadata.

## PDF

- Vector export; fonts embedded; text extractable with PyMuPDF/pdftotext.
- A PDF whose text cannot be extracted is reported (`EXP-PDF` warn), not treated
  as pass.

## Backend order

PNG: cairosvg → rsvg-convert → inkscape → chromium → PyMuPDF-via-PDF → pdftoppm.
PDF: cairosvg → rsvg-convert → inkscape → PyMuPDF.

Every attempted backend and its error is recorded in `export_report.json`;
missing tools are reported as warnings, never simulated.

## Checks

| id | pass means |
|---|---|
| STRUCT-DUP / STRUCT-EDGE / STRUCT-LABEL / STRUCT-KIND | ids unique; endpoints exist; labels non-empty; kinds in vocabulary |
| SRC-ANCHOR / SRC-QUOTE / SRC-NO-INVENTED | source present; quotes found; labels occur in materials |
| REL-DIRECTION | arrow direction agrees with the sentence (passive reversed) |
| GLYPH-ATTR / GLYPH-INHIB / GLYPH-BIND | glyph semantics encoded and correct |
| CMP-MISSING / CMP-RECEPTOR / CMP-ASSUMED | compartment present, receptor on membrane, assumptions disclosed |
| LEG-BIJECTION | legend entries == used roles/kinds |
| LAY-NODE-OVERLAP / LAY-CANVAS | no overlapping nodes; inside canvas |
| CHART-DATA / DATA-VALUES / CHART-UNIT | series lengths match; marks carry `data-value`; units declared |
| EXP-SVG / EXP-PNG / EXP-PDF | editable SVG, ≥300 DPI PNG, text-extractable vector PDF |
