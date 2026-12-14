# Examples (synthetic — not official-case results)

These files show the **interface and output shape** of the skill using a short,
synthetic paper (`paper.pdf` + `data.csv`) and a 16:9 template. Every file is
marked `SYNTHETIC EXAMPLE ONLY` where it carries free text. They are not
official test cases, not a benchmark score, and not a substitute for running
the skill on the platform's fixed cases.

| File | Shows |
|---|---|
| `example_case.json` | the case input shape (materials, template, audience, duration, output contract) |
| `example_deck_spec.json` | the editable page plan: title/claim/bullets/strength/sources/notes/timing |
| `example_talk_contract.json` | parsed goal, audience, duration, slide budget, checkable goals |
| `example_audience_model.json` | prior knowledge, concerns, terminology and evidence-depth policy |
| `example_qa_bank.json` | six predicted questions with answer points, evidence and a backup-slide id |
| `example_selection_audit.json` | the cut list with a reason per candidate |
| `example_speaker_notes.md` | the generated talk track with per-slide seconds and evidence quotes |
| `example_consistency_report.json` | the deterministic plan gate (claim, notes, timing, Q&A) |
| `example_slide_plan.svg` | a text-only diagram of the stage pages, their strength and seconds |

How to reproduce an equivalent run: `tests/run_selftest.py` generates its own
synthetic paper, template and starting deck in a temporary directory and runs
the full `prepare -> all` path:

```bash
python3 tests/run_selftest.py
```

The `paper.pdf` / `template.pptx` referenced by `example_case.json` are not
shipped as binaries (the skill package is text-only by contract); the JSON and
SVG files above are recorded from the same synthetic pipeline, not from an
official case.
