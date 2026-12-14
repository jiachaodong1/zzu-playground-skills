# Export specifications

| Artifact | Requirement | Check |
|---|---|---|
| `figure.svg` | Layered SVG 1.1; real `<text>` + per-script `<tspan>`; named layers (`layer-background/header/panels/relations/entities/charts/labels/legend/footer`); stable ids and `data-source`; no `<image>`; no outlined text | `svg:text_elements`, `svg:no_raster`, `svg:layers`, `svg:ids`, `svg:metadata` |
| `figure.png` | Canvas pixels (2100×1400 default), 300 DPI pHYs, white background | `png:size`, `png:dpi` |
| `figure.pdf` | Vector, page size = canvas mm at 300 DPI, embedded fonts, extractable text | `pdf:exists`, `pdf:fonts`, `pdf:text`, `pdf:page_size` |
| `figure_spec.json` | The spec that produced the figure (editable source of truth) | present + hash in metadata |
| `provenance.json` | Element → evidence map, source documents, checks, changes | `evidence:*` |
| `checks.json` | Machine-readable check log, `overall` + counts | present |
| `render_report.json` | Renderer backends, fonts, dimensions, attempts | present |
| `content_map.json` | Element/series → source mapping (and edit operations) | `evidence:*`, `data:chart_source` |
| `result.json` | `case_id` + standard fields + every `output_contract` field + evidence/uncertainty/exceptions/changes | `result:contract` |

Canvas: 2100×1400 px at 300 DPI = 177.8×118.5 mm (7×4.67 in). PNG is rendered at
exactly the canvas pixel size; PDF page size equals the same physical size.

Converter chain: CairoSVG → rsvg-convert → Inkscape → LibreOffice → PyMuPDF
(SVG native render) → pdftoppm (PDF→PNG). Every attempt is recorded. If no converter exists, SVG is still
delivered and the status becomes `partial` with the error.

Fonts: Latin DejaVu Sans / Liberation Sans; CJK Noto Sans CJK SC / Droid Sans
Fallback / WenQuanYi. Each `<text>` is split into script runs so a missing glyph
in one font cannot turn numbers or Chinese into tofu. Substitutions are recorded.

Determinism: the SVG has no timestamps; its version is the SHA-256 prefix of the
canonical spec. Rebuilding the same spec must produce byte-identical SVG
(`determinism:svg`).
