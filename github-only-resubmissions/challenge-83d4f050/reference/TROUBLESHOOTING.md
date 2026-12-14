# Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `PLAN_FAILED` in `result.exceptions` | extraction or plan builder error | read `work/materials_digest.md`, fix the material or author `plan.json` manually and re-run |
| `NO_CONTENT` | no entities/relations/table found | check that the workorder JSON is under `/input` and contains `entities`/`relations`/`chart`; author `plan.json` |
| `AUTO_MINED` | prose-only source, automatic extraction used | verify every entity/edge against the digest and set `curation.state=curated` |
| `SRC-NO-INVENTED` fail | label not in materials | use the source spelling, or remove the item |
| `REL-DIRECTION` warn | passive voice / reversed sentence | swap `from`/`to` or correct the quote |
| `CMP-RECEPTOR` warn | receptor not on the membrane band | set `compartment: "plasma membrane"` |
| `LEG-BIJECTION` fail | a used kind/role has no legend entry, or a stale one exists | the legend is auto-generated; remove unused kinds from the plan and rebuild |
| `LAY-NODE-OVERLAP` fail | too many nodes in one compartment | split compartments/panels or shorten labels; the layout is automatic |
| `CHART-DATA` fail | series length ≠ categories, or non-numeric values | fix `chart.series[].values` against the table |
| `DATA-VALUES` warn | SVG mark missing its `data-value` | rebuild with the native chart renderer |
| `EXP-PNG` / `EXP-PDF` fail | no converter available or fonts missing | install cairosvg/PyMuPDF or keep the SVG; the report lists every attempted backend |
| edit applied 0 operations | text/old value not found | use an element id or an exact existing text in `plan.edits`; see `edit_report.json.skipped` |
| CJK labels show boxes | no CJK font | install Noto Sans CJK/WenQuanYi; the export report warns |
