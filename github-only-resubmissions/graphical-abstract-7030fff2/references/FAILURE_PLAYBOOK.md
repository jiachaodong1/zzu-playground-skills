# Failure playbook

| Symptom | Cause | Action |
|---|---|---|
| `no case.json` | input layout differs | `ga_run.py` synthesises one from `task.md` + files and records it; check `work/case.generated.json` |
| `documents: 0` in sources | all materials unreadable/unsupported | read the task, use text fallback; status `partial`; do not invent |
| `ocr_unavailable` | scanned PDF, no OCR | keep page images for visual review; never invent text |
| `evidence:quotes` fail | quote altered/paraphrased | copy the exact sentence from `sources.json` (normalisation tolerates whitespace/hyphenation only) |
| `evidence:numbers` fail | rounded/converted value | use the exact source value and unit, or omit the number and cite the statement |
| `evidence:entities` fail | entity label not in source | use the source spelling, or mark the element `inferred` with a reason |
| `data:chart_values` fail | value edited by hand | regenerate the chart from the table; never type values manually |
| `legend:coverage` fail | manual legend incomplete | use `"legend": {"mode": "auto"}` or add the missing colour/relation/series |
| `ga:roles` fail | fewer than 3 GA roles | add the missing panel; the four-element story is required |
| `svg:overflow` fail | a label exceeds the canvas | shorten the label or reduce the font to `min_px`; the builder auto-wraps first |
| `svg:overlap` warn | crowded relation labels | move entities, shorten labels, or use `layout: "stack"` |
| PNG missing | no SVG→PNG backend | install/allow cairosvg/rsvg/Inkscape/LibreOffice; otherwise status `partial` |
| PDF fonts not embedded | converter outlines text | try another backend; keep the SVG editable source; disclose in checks |
| CJK tofu | wrong font for a run | ensure `cjk_font_family` resolves via `fc-match`; per-script tspans are automatic |
| contract field missing | unknown field name | add an explicit mapping in `result.json`; unresolved fields downgrade status to `partial` |
| edit id not found | patch id/label does not match the SVG | run `ga_edit.py --list`; patch by exact id or exact old text; `edit_report.json` lists skipped ops |
| no edit operation inferred | workorder text is ambiguous | the source SVG is preserved unchanged and status is `partial`; author `patch.json` explicitly |
| declared chart has no source cells | workorder chart names absent from the table | the declared spec falls back to the real table columns and the mismatch is recorded |
| time budget exceeded | too much curation | ship the automatic sourced draft (`--stage prepare` then `--stage all`), report limits honestly |
