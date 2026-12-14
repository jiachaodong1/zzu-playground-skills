# Export specification and verification

## Artifacts
| format | spec |
|---|---|
| SVG | SVG 1.1, width/height in mm, `viewBox` in mm, Inkscape layers (`inkscape:groupmode="layer"`), live `<text>` (no glyph outlines), embedded `<desc>` provenance per entity/connection, no `<image>` |
| PNG | exactly `round(width_mm/25.4*dpi) x round(height_mm/25.4*dpi)` pixels at the requested DPI (default 300), white background, DPI stored in the PNG header, sRGB |
| PDF | one page, page size = canvas in points (`mm/25.4*72`), vector, all fonts embedded and subset, Unicode text extractable |
| IR | frozen `<stem>_ir.json` exactly as rendered |
| provenance | `<stem>_provenance.csv`: element_id, element_type, label, source_file, source_locator, source_quote, confidence, status |
| result | `result.json`: case_id, status, per-figure validation + export checks + uncertainty + change record |

## Export chain and fallbacks
1. CairoSVG (SVG→PNG at `dpi/96` scale, SVG→PDF at 72 pt/inch).
2. PyMuPDF opens the SVG directly (PNG), or converts SVG→PDF.
3. Inkscape CLI (`--export-dpi`).
4. LibreOffice Draw (`--convert-to pdf`) and `pdftoppm -r`.
The backend actually used is recorded in `result.json → export_checks.<stem>.backends`.

## Independent verification (not self-reported)
- **SVG**: XML parse; layer count and names; text object count; image count must be 0;
  declared fonts; `data-entity`/`data-conn` counts; metadata present.
- **PNG**: dimensions vs mm/DPI (±2 px), DPI header, ink ratio (0.2%–92%), unique
  colour count, ink bounding box in mm, and the presence of every legend colour
  (pixel count above a threshold). A blank render fails.
- **PDF**: `pdfinfo` page count and size (±0.6 mm), `pdffonts` every font embedded,
  **a CJK-capable font must be embedded whenever the figure contains CJK text**
  (otherwise Chinese would be missing even though text extraction succeeds),
  `pdftotext` must recover ≥60% of the visible labels (normalised for whitespace).
- **Cross-format**: the three checks must all pass; the cross-check lists which one
  failed. `status` becomes `partial` if any check fails, with the reason kept.

## What is *not* verified automatically
Aesthetic balance, semantic correctness of a quoted source, and whether the source
itself is right. Those stay with the human/LLM reviewer: the skill's job is to make
them cheap to check (quotes, provenance CSV, deterministic rebuild).

## Reproducibility
The SVG contains no timestamps and no random ids; identical IR + identical fonts
produce byte-identical SVG. `result.json` records the SHA-256 prefix of every artifact.
