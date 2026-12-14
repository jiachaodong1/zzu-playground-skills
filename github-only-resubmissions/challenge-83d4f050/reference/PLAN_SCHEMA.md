# plan.json schema (biopath.plan/1.0)

The plan is the editable semantic source. `scripts/build_figure.py` converts it
to `figure_spec.json` geometry; editing the plan and re-running regenerates all
exports.

```json
{
  "case_id": "string",
  "title": "string",
  "mode": "generate | edit",
  "origin": "declared:case.json.figure | mined | edit | chart-only",
  "curation": {"state": "auto | curated"},
  "entities": [
    {"id": "E1", "label": "SMAD3", "type": "protein",
     "compartment": "cytoplasm", "aliases": ["Smad3"],
     "source": {"doc": "paper.pdf", "page": 3, "block": "p3-b12",
                "quote": "SMAD3 is phosphorylated by TGFBR2",
                "span": "p3-b12-s2", "status": "verified"}}
  ],
  "relations": [
    {"id": "R1", "from": "E2", "to": "E1", "kind": "phosphorylation",
     "label": "phosphorylated", "confidence": "reported",
     "source": {"doc": "paper.pdf", "page": 3, "block": "p3-b12",
                "quote": "SMAD3 is phosphorylated by TGFBR2"}}
  ],
  "compartments": [
    {"id": "cmp-cytoplasm", "label": "Cytoplasm",
     "compartment": "cytoplasm", "members": ["E1"], "order": 1}
  ],
  "groups": [
    {"id": "G1", "label": "SMAD3-SMAD4 complex", "kind": "complex",
     "members": ["E1", "E3"]}
  ],
  "chart": {
    "table": "data.csv", "type": "bar_grouped | bar_stacked | line | scatter",
    "x": "group", "categories": ["A", "B"],
    "series": [{"name": "Ctrl", "values": [10.2, 20.1],
                "errors": [1.1, 2.0], "error_kind": "sd"}],
    "x_label": "Group", "y_label": "Activity", "y_unit": "a.u.",
    "show_n": true, "n": ["6", "6"],
    "significance": [{"group1": "A", "group2": "B", "label": "*"}],
    "source": {"doc": "data.csv", "page": 1, "table": "csv"}
  },
  "edits": [{"op": "replace_text", "old": "SMAD3", "new": "SMAD2"}],
  "svg_source": "/input/materials/original.svg",
  "warnings": [], "spans": []
}
```

## Entity vocabulary

`gene`, `protein`, `complex`, `metabolite`, `cell_type`, `drug`, `process`,
`note`. A protein whose label/context matches `receptor|RTK|GPCR|transmembrane`
is drawn as a membrane receptor and placed on the plasma-membrane band.

## Relation vocabulary and glyph

| kind | glyph | sign |
|---|---|---|
| activation, regulation, transcription, translation, conversion, catalysis, flow | arrowhead → | +/0 |
| inhibition | flat T-bar ⊣ | − |
| binding, association | plain line | 0 |
| phosphorylation | arrow + **P** badge | + |
| ubiquitination | arrow + **Ub** badge | − |
| acetylation / methylation | arrow + **Ac**/**Me** badge | 0 |
| transport, secretion | dashed arrow ⇢ | + |

## Rules enforced by the validator

- unique ids; every relation endpoint exists;
- every label appears in the source text (no invented molecules);
- every element carries a source quote/block or an explicit `inferred` status;
- inhibition edges use the T-bar kind, binding edges have no arrowhead;
- each entity is in exactly one compartment; receptors are on the membrane;
- the legend contains exactly the roles/kinds used, with matching colours;
- chart series length equals the category count and every plotted value exists
  as `data-value` in the SVG (cell-level match).
