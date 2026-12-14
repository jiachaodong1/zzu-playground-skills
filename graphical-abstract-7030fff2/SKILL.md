---
name: editable-graphical-abstract
description: "Build or edit a single-page, source-traceable graphical abstract (problem, method, key result, conclusion) from real research materials such as PDF, CSV/TSV/XLSX, text, JSON or SVG. Produces a layered editable SVG plus checked 300-DPI PNG and vector PDF, per-element provenance, legend/data mapping, and result.json covering every output_contract field. Use for graphical abstracts, mechanism summaries, workflow figures, data-encoded summary charts, and source-preserving figure edits."
---

# Editable Graphical Abstracts

Deterministic, stdlib-only pipeline turning real research materials into one
editable page that states **problem → method → key result → conclusion**, with a
checkable source behind every entity, relation and number.

## Quick start (run this first)

```bash
python3 /skills/weekly-skill/scripts/ga_run.py --input /input \
  --work /app/work --out /app/output --stage all
```

`--stage all` = inventory → discover `/input/artifacts/*.json` → extract → plan →
auto spec → layered SVG + PNG + PDF → validate → `result.json`. An existing
`/app/work/figure_spec.json` is authoritative and never overwritten (use
`--replan` to discard a bad draft). The run is idempotent and takes seconds.
The root `run.py` and `scripts/cli.py` accept the same arguments if a harness
prefers those entrypoint names.

## Inputs (read the actual files, never the labels)

- `/input/case.json` — case_id, task, materials, output_contract, optional mode/figure.
- `/input/task.md` — the workorder.
- `/input/artifacts/*.json` — figure-workorder (figure type, chart spec, entities, relations, edits) when present.
- `/input/materials/*` — the real PDF/CSV/TSV/XLSX/TXT/JSON/SVG. Never infer content from filenames or the challenge title.

## Workflow

1. Run the quick start.
2. Read `/app/work/plan.json` and `/app/work/figure_spec.json`; the auto draft is sourced but conservative.
3. If the case names specific entities, arrows, chart series or edits, curate `figure_spec.json` (schema in `schema/figure_spec.schema.json`) with verbatim quotes.
4. Re-run the quick start (it renders the existing spec); `--replan` only discards a bad draft.
5. Read `/app/output/checks.json` and `result.json`; fix `fail`, disclose `warn` in uncertainty/exceptions.

## Case routing

| Case shows | Path |
|---|---|
| Paper/PDF figure | mechanism chain + sourced problem/method/result/conclusion panels |
| CSV/TSV/XLSX data | chart from real cells; honour workorder x/series/units/n/error bars/significance |
| Existing SVG or mode=edit | source-preserving edit; list ids, patch by id, verify 100% id retention, export |
| Missing material/value | record the gap, continue with the rest, finish partial; never invent |

## Validation (all must hold)

1. Every entity, relation and number carries doc/page/block/quote, a table cell reference, or an explicit derived/inferred/unknown status with a reason. Quotes must match inside their declared block (not merely somewhere in the document), and every displayed number/unit must match that element's own quote or cell.
2. `figure.svg` keeps real `<text>`, stable ids, named layers, no raster images.
3. Legend categories/series are one-to-one with the drawing; chart values match their cells and x-axis categories match the declared source column in order; units, conditions, n and scale are present.
4. `figure.png` is 300 DPI at canvas size; `figure.pdf` is vector with extractable text.
5. `result.json` carries case_id, task_id, figure_id, status, editable_source, export_artifact, content_map, compliance_checks, chart/category/cell evidence, exceptions and every original contract field. Any failed validation makes the final status `partial`.

## Failure modes

| Symptom | Action |
|---|---|
| Missing material or key value | keep going; status partial; list the gap in exceptions |
| PDF without text layer | OCR fallback; if unavailable record ocr_unavailable |
| Text overflow or overlap | shorten labels or enlarge panel; never leave overlapping text |
| No SVG-to-PNG/PDF converter | try cairosvg, rsvg-convert, inkscape, soffice, PyMuPDF; else SVG + partial |
| Skill not loaded | keep YAML frontmatter valid; quote any description containing a colon or hash |
| Over budget (900 s / 64 calls) | rely on the one command; do not hand-render |

## Outputs

figure.svg (editable source), figure.png (300-DPI preview), figure.pdf (vector),
figure_spec.json, plan.json, provenance.json, content_map.json, checks.json,
render_report.json, result.json, plus contract-named copies. Method, limits and
maintenance: `README.md`, `references/`.

## 中文速览

运行上面一条命令即可从真实材料生成单页图形摘要（问题→方法→结果→结论）：
分层可编辑 SVG、300-DPI PNG、矢量 PDF、逐元素来源与 result.json。
关键实体、关系、数值必须能回到原文引句或表格单元格；缺材料或缺数值如实标
partial 并写入 exceptions，绝不编造。
