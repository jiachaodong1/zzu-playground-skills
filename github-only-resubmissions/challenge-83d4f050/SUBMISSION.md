# Submission statement — biological mechanism & pathway diagrams

## What the Skill does

`biological-mechanism-pathways` converts fixed-case research materials into a
biological mechanism/pathway figure that a reviewer can check line by line:

- extracts source spans (document, page, block, exact quote) from the actual
  PDF/text/table;
- builds a semantic `plan.json` (entities, relations, compartments, chart data,
  edit operations) that is the editable source of truth;
- renders a layered editable SVG (real `<text>`, stable ids, `data-source-*`),
  a 300-DPI PNG and a vector PDF;
- generates the legend from the roles/kinds actually drawn, enforces activation
  arrow vs inhibition T-bar vs binding line vs modification badge, places
  entities in explicit compartments with membrane receptors straddling the
  membrane, and routes feedback edges around the diagram;
- validates provenance, direction, glyph semantics, legend bijection, data
  values and exports, and records honest uncertainty/exceptions;
- performs source-preserving edits of a supplied SVG by element id (no
  flattening, untouched ids preserved).

## Workorder fit

`biological_mechanism_pathway`; sources for figure03 are read from the actual
files at runtime; charts use the actual source table values; outputs are real
editable SVG plus checked PNG/PDF with a source-preserving edit path. No
prepared answers or hidden-case outputs are included.

## Evidence and honesty

- `examples/` is synthetic and explicitly labelled; example outputs are marked
  as examples, not official results.
- Local self-tests exercise one mechanism/text case, one table/chart case and
  one SVG-edit case; see `examples/example_outputs/`.
- Official fixed cases and the platform's comparison/whiteboard are not visible
  to Skill authors; no platform score is claimed.
- Assumptions (e.g. an entity type or compartment not stated by the source) are
  listed in `result.json.uncertainty`; missing materials, OCR failures and
  export-backend failures are listed in `result.json.exceptions`.
