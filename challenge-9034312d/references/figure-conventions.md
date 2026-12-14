# Figure conventions (ports, numbering, legend, colour)

## Layout
- Layered left→right: `level` = column, `row` = band. Auto-layout uses longest-path
  layering on forward edges; backedges (cycles, reflux) are detected and routed
  through a channel below the diagram.
- Columns are sized by their widest box, rows by their tallest; boxes are centred in
  their column and vertically centred in their row band.
- Gap defaults: 17 mm between columns, 8.5 mm between rows. Text is measured with the
  actual fonts before boxes are placed, so labels never overflow their box.
- Canvas: supply the target physical width (e.g. 180 mm for a double-column journal
  figure, 90 mm for single column). Height may be omitted. Content is never clipped.

## Ports and arrows
- Ports sit at fractions 1/(n+1)..n/(n+1) along a side, sorted by the other endpoint's
  cross coordinate, to reduce crossings.
- Every arrow ends on a box border with a filled head (3 mm long, `markerUnits=userSpaceOnUse`
  so the size is independent of stroke width); `direction: "both"` adds a start head.
- An arrow may never point into empty space: both endpoints must be entities.
- Back edges (target left of source) are routed below all boxes in their own channel,
  so a return/recycle path is visibly distinct from the forward train.
- Self-loops rise above the box with a cubic curve and an arrow at the re-entry point.

## Numbering
- `steps[].order` is 1..N and must follow the source text order; the check rejects
  gaps/duplicates.
- A numbered badge on a box comes from `step_no`, drawn as a left strip (so it never
  collides with the label). Every badge must resolve to a step number.
- Parallel branches share the same order prefix with distinct ids (e.g. S3a/S3b) and a
  `branch` field; terminal steps set `terminal: true`.

## Legend
- The legend is derived from the flow styles actually used, in first-use order, unless
  `legend` is supplied. Each entry: coloured line sample + dash pattern + label.
- One flow → one colour+dash across the whole figure. Do not reuse a colour for two
  different flows in the same figure; if you do, `check` warns.
- Legend labels are bilingual when the figure is bilingual (`label` + `label_en`).

## Colour
- Default flow palette is colour-blind safe and print-safe: material `#1f6fb2`,
  gas `#0f9bb0` dashed, energy/heat `#c62828` dashed, signal/data `#2e7d32` dotted,
  waste `#616161`, electrical `#6a3d9a`.
- Entity fills stay light (`#e8f1fa` family) with a darker outline of the same hue;
  the figure must remain readable when printed in greyscale (dash patterns carry the
  same distinction as colour).
- Chart series use the Okabe–Ito palette; identical series must keep identical colours
  across panels.

## Text
- Sizes (pt): title 10, subtitle 7.4, entity label 7, details 6.1, edge labels 5.8,
  legend 6.2, source note 5.5.
- Chinese and Latin are drawn as separate text runs with their own font-family so no
  glyph falls back to a missing face. Units are set in Latin (`25 °C`, `20 mL/min`)
  and never translated.
