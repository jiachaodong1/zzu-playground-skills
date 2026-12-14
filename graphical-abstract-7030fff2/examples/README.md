# Examples (SYNTHETIC — not official case answers)

Both demos are invented for smoke-testing the pipeline. They are **not** answers
to any official case, and their outputs are marked `"auto_draft": true`.

- `demo_paper/` — a text-only synthetic paper (`paper.md`) + a dose-response CSV.
  Exercises PDF/text extraction, mechanism entities, relation candidates, a data
  chart and the full contract merge.
- `demo_data/` — a long-format tumor-volume CSV + a task description with no
  paper. Exercises the tidy-data pivot (treatment × day), task-text narrative
  fallback and the chart path.

Run either with:

```bash
python3 scripts/ga_run.py --input examples/demo_paper \
  --work /tmp/demo-paper-work --out /tmp/demo-paper-out
```

`expected/` contains the text-only deliverables produced from these inputs:
`figure.svg`, `figure_spec.json`, `result.json`, `checks.json`,
`provenance.json`. PNG/PDF are runtime exports and are intentionally not
committed (the submission package is text-only).
