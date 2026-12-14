# Final checklist

## Science
- [ ] Every panel has a role and at least one sourced element.
- [ ] Every entity label occurs in the source text (or is explicitly `inferred`).
- [ ] Every relation has the right direction and glyph; inhibition uses a T-bar.
- [ ] Every displayed number/unit matches the element's own local quote or table cell exactly; unrelated occurrences elsewhere do not count.
- [ ] Every quote matches inside its declared document/page/block; wrong or missing locators fail validation.
- [ ] Chart values match their cells; x-axis categories match the declared source column in order; axis labels carry units; `n` and error bars explained.
- [ ] Headline is one sentence and supported by the conclusion/result.

## Figure
- [ ] 3–5 panels in problem→method→result→conclusion order.
- [ ] Legend covers all colours, relation kinds and series; no unused entries.
- [ ] Body text ≥ 7 pt at 300 DPI; total label text ≤ ~1000 characters.
- [ ] No overlapping text; no element outside the canvas.
- [ ] Colour-blind-safe palette; category also labelled/shaped, not colour-only.

## Files
- [ ] `figure.svg` has real `<text>`, named layers, unique ids, no `<image>`.
- [ ] `figure.png` is canvas-size at 300 DPI; `figure.pdf` is vector with embedded fonts and extractable text.
- [ ] `figure_spec.json`, `provenance.json`, `content_map.json`, `checks.json`, `render_report.json` present.
- [ ] Edit mode: `edit_report.json` present, 100% of untouched ids preserved, no raster introduced.
- [ ] `result.json` has `case_id`, `editable_source`, `export_artifact`, `content_map`, `compliance_checks`, `exceptions`, every `output_contract` field, artifacts with hashes, evidence, uncertainty, changes, honest status.
- [ ] Any warning is disclosed in `uncertainty`; no green-washing.
