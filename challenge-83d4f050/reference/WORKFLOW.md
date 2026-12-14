# Workflow

## 0. Inputs

`/input/case.json` (ids, materials, output contract), `/input/task.md`,
materials under `/input/**`, and usually `/input/artifacts/figure-workorder.json`.
Read the files; do not trust names or labels.

## 1. One command

```bash
python3 /skills/weekly-skill/scripts/run_case.py --input /input --work /app/work --out /app/output
```

Stages and files:

| Stage | Work file | Output |
|---|---|---|
| inventory | `work/inventory.json` | — |
| extract | `work/sources.json`, `work/materials_digest.md` | — |
| plan | `work/plan.json`, `work/figure_spec.json` | `output/plan.json`, `output/figure_spec.json` |
| build/edit | `work/render_build.json` / `output/edit_report.json` | `output/figure.svg` |
| export | `output/export_report.json` | `figure.png`, `figure.pdf` |
| ledgers | — | `entity_relations.json`, `source_map.json`, `content_map.json` |
| validate | `output/verification_report.json` | — |
| finalize | — | `result.json`, `result.md` |

## 2. Curate (the scientific step)

Open `/app/work/plan.json`. For every entity: correct `label`, `type`,
`compartment` and `source.quote` (an exact sentence from the material). For
every relation: check `kind`, `from`, `to`; reverse passive constructions; split
coordinated subjects/objects; delete anything the source does not state.

Set `"curation": {"state": "curated"}` and re-run the command; a curated plan is
reused and only geometry/exports are regenerated. Geometry changes are made in
`figure_spec.json` (or by adding `x/y/w/h` to plan entities), never by editing
the SVG by hand.

## 3. Fix by check

Read `verification_report.json`; fix `fail` items first, disclose unavoidable
`warn` items in `result.json.uncertainty`. Re-run. Do not delete checks.

## 4. Edit mode

If the case supplies an SVG and asks to modify it, put operations in
`plan.edits` (or let the text parser fill them) and set `mode: "edit"`.
`edit_svg.py` patches by id; untouched ids/layers are preserved and
`edit_report.json` records applied and skipped operations. If nothing applies,
the result is `partial` and the report says why.

## 5. Budget

The pipeline itself runs in seconds. Model requests should be spent on curation
(reading the digest and correcting the plan), not on regenerating the figure.
