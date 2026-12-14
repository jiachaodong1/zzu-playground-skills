# Design rules for a one-page graphical abstract

## Reading order
Problem → Method → Key result → Conclusion, left-to-right (linear) or
top-left to bottom-right (2×2). The renderer draws subtle transitions between
adjacent panels; no decorative arrows that imply unsupported causality.

## Panel content
- **Problem**: one question/statement, optional 2–3 mechanism nodes.
- **Method**: model, treatment/dose, duration, readout — short pills, not prose.
- **Result**: the primary readout as a chart from real cells, or 1–2 key values
  with units; include `n`, error-bar meaning and significance in the note.
- **Conclusion**: one sourced sentence + the headline value/mechanism.

Every panel carries at least one source. Anything that cannot be sourced is
marked `derived/inferred/unknown` with a reason and appears in uncertainty.

## Typography (canvas 2100×1400 px at 300 DPI = 177.8×118.5 mm)
- Title 58 px (13.9 pt), headline 30 px (7.2 pt), panel title 36 px (8.6 pt),
  entity label 32 px (7.7 pt), secondary 24 px (5.8 pt), footer 18–19 px.
- One font family for Latin, one CJK fallback; every text run is a real
  `<text>`/`<tspan>`, never outlined. Keep labels ≤ 3 lines.
- Total visible label text ≤ ~1000 characters. If a sentence needs more, it
  belongs in the caption/provenance, not on the figure.

## Colour and accessibility (Okabe–Ito)
| key | hex | use |
|---|---|---|
| orange | `#E69F00` | warning / context |
| sky | `#56B4E9` | secondary |
| green | `#009E73` | result / activation (result) |
| yellow | `#F0E442` | highlight only (low contrast on white) |
| blue | `#0072B2` | method / activation |
| vermillion | `#D55E00` | problem / inhibition |
| purple | `#CC79A7` | conclusion |
| grey | `#666666` | neutral |

- Do not encode a category by colour alone: every entity also has a label; every
  relation has a distinct glyph (arrow, T-bar, open circle, plain line, P badge).
- Use darker text (`#1B2733`) on tinted fills; check contrast ≥ 3:1 for large text.
- The palette survives grayscale printing because shapes and labels differ too.

## Relation semantics
| kind | glyph | meaning |
|---|---|---|
| activation / flow / transport / conversion | filled arrow | promotes, moves, converts |
| inhibition | T-bar | blocks / suppresses / reduces |
| binding | open circle at target | physical interaction |
| association | plain line | co-occurrence / complex, no direction |
| phosphorylation | arrow + P badge | kinase modification |
| containment | no end glyph | inside / part of |

Never use a plain arrow for inhibition, never reverse upstream/downstream, and
never draw a relation the source does not state or clearly imply.

## Legend
Generated from the same objects as the drawing: one entry per `color_key`,
relation kind and chart series actually used. No unused entries. A manual legend
must cover every category; the validator fails otherwise.

## Footer and caption
Footer: source document names, value provenance, scale bar if the material has a
scale, spec hash and "editable source: figure.svg". Interpretation, statistics
and long explanations belong in `result.json` / the caption, not on the figure.
