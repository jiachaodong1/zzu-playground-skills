# Provenance grammar

Every scientific element (entity, relation, note, chart series) carries a
`source` object. Three forms are valid:

1. **Text span**
   ```json
   {"doc": "paper.pdf", "page": 2, "block": "d1-p2-b3", "quote": "EGF activates EGFR."}
   ```
   `quote` must be verbatim from the extracted block (normalised whitespace and
   hyphenation are tolerated). `block` and `page` come from `sources.json`.

2. **Table cell / row range**
   ```json
   {"doc": "data.csv", "table": "d1-p1-t1", "rows": "2-5", "column": "viability_pct"}
   ```
   Per-value sources may use `{"doc","table","row","column"}`. Chart values are
   compared with the cell value (tolerance 1e-6 relative).

3. **Explicit uncertainty**
   ```json
   {"status": "derived", "reason": "dose range compressed from the method sentence"}
   ```
   `derived` = a faithful condensation of a stated source; `inferred` = a
   reasonable but unstated link; `unknown` = the source is silent. All three are
   listed in `result.json.uncertainty`; they are never silently passed as facts.

4. **Declared workorder / edit request**
   ```json
   {"status": "derived", "reason": "declared in the case/workorder figure block"}
   ```
   Entities, relations or panels declared by `case.json` or
   `/input/artifacts/figure-workorder.json` are used as structure but marked
   derived; an edit request is recorded as `{"status": "edit_request"}` in the
   evidence and in `edit_report.json`.

## Rules
- One element = one primary source. If two sources conflict, keep both quotes in
  `uncertainty` and prefer the primary paper over the abstract/cover.
- Displayed values, units and sample sizes must be complete numeric tokens in the
  element's own local quote or exact table cells. A matching number elsewhere in
  the paper or another document is not evidence. Do not convert units silently.
- Chart categories require `data.x_column` plus the chart's table source and are
  checked in source order. `content_map.json` and `result.chart_evidence` include
  category, series and per-value cell mappings.
- Every element id is stable (`entity-egfr`, `rel-egfr-mapk`, `chart-p3`) and is
  emitted as `<g id="...">` with `data-source="..."` in the SVG, so a reviewer can
  jump from figure to evidence and back.
- `provenance.json` mirrors this map with element type, panel, quote/cell and
  status, plus the source document list and spec hash.
- Human confirmation: the author/reviewer confirms scientific interpretation
  (identity, direction, causality); the tooling checks consistency and
  traceability, not truth.
