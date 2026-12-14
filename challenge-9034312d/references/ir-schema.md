# IR schema v1.0 (labfig)

The IR (intermediate representation) is the single source of truth: layout, drawing,
provenance and checks all read it. It is JSON, UTF-8, deterministic.

## Top level
| field | type | required | meaning |
|---|---|---|---|
| `ir_version` | string | yes | `"1.0"` |
| `case_id` | string | yes | identifier from the case; copied into `result.json` |
| `figure` | object | yes | canvas, title, kind |
| `entities` | array | for graph figures | boxes (components, steps as boxes, units) |
| `connections` | array | for graph figures | directed/undirected links between entities |
| `steps` | array | optional | numbered procedure, 1..N in text order |
| `stages` | array | for technical routes | phases with goal/methods/inputs/outputs/milestone |
| `legend` | array | optional | explicit legend (auto-derived if omitted) |
| `zones` | array | optional | background group regions (dashed panels) |
| `annotations` | array | optional | free text / callouts with `arrow_to` |
| `chart` / `charts` | object/array | for charts | data-driven panels |
| `uncertainties` | array | optional | `{id, issue, resolution, status}` |

## figure
`kind`: `graph` (apparatus / process / flow), `technical_route`, `chart`.
`canvas`: `{width_mm, height_mm, dpi, margin_mm}`. Content that does not fit expands
the canvas (logged as `CANVAS_EXPANDED`, never clipped).
`number`, `title`, `subtitle`, `language`, `source_note`, `background`, `slug`.

## entity
- `id` (unique), `label` (required), `sub`, `details[]`, `params{}`
- `kind`: vessel|tank|reservoir|reactor|pump|valve|sensor|instrument|column|heater|cooler|
  mixer|collector|waste|process|decision|terminal|stage|deliverable|note|default
  (each maps to a shape + colour pair; override with `style:{fill,stroke}`)
- `step_no` (badge; must match a `steps[].order`), `level` (column), `row`
- `size: {w_mm, h_mm}` to pin the box; otherwise auto-sized from the measured text
- `highlight` (colour) to outline an edited/added element
- `source: {file, locator, quote, confidence}` with
  `confidence ∈ {high, medium, low, inferred, unverified}`

## connection
- `from`, `to` (entity ids; `from == to` draws a loop), `id` (unique)
- `flow`: material|liquid|solution|gas|coolant|energy|heat|signal|data|electrical|waste|info
  → colour + dash from the fixed table; unknown values fall back to `default` with a warning
- `label`, `from_port`/`to_port` ∈ {left,right,top,bottom} (auto by relative position)
- `direction`: `forward` | `both`
- `style: {dash, width}` overrides; `color` overrides
- `source` as above. A connection without a source is a warning, not silently accepted.

## step
`{id, order (1..N), text, entity_ref[], after[], branch, terminal, source}`.
Orders must be contiguous 1..N (checked); `entity_ref` links the numbered procedure to
the boxes so the figure and the text can be compared line by line.

## stage (technical route)
`{id, order, title, goal, methods[], inputs[], outputs[], deliverables[], milestone,
depends_on[], color, source}`. Non-consecutive dependencies are drawn as dashed arcs.

## chart
`type ∈ {bar, grouped_bar, stacked_bar, line, scatter}`;
`data_file` (csv/tsv/xlsx, relative to the IR) or `data_inline`;
`data_format: wide|long` (+ `category_col`, `series_col`, `value_col`, `error_col`);
`x_title`, `y_title` (include units), `y_from_zero`, `y_ticks`, `show_values`,
`show_legend`, `panels[]` for multi-panel figures, `source`.

## Provenance rules
1. Quote the smallest span that proves the element (a clause, a table row).
2. One element may cite several sources; keep the primary and note the others.
3. `inferred` is allowed only with a `note` explaining the inference, and the element
   is then listed under `uncertainties`.
4. Never duplicate an id; never point a connection at a non-existent entity
   (`check` fails).
