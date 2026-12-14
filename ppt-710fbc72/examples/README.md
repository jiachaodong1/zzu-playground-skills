# Synthetic self-test example (NOT a formal case result)

These files are the text-only record of `tests/run_selftest.py`, which generates a
throw-away 4:3 template (python-pptx's built-in master/layouts), a synthetic
3-page Markdown paper with one figure and one pipe table, and an 8-slide plan,
then runs the whole pipeline (auto plan → build → LibreOffice export → audit →
evidence → version).

They demonstrate the output contract and are clearly **synthetic**; they are not
answers to any organizer case and must not be read as benchmark results.

| File | What it shows |
|---|---|
| `selftest_case.json` | minimal case input |
| `selftest_plan.json` | the auto-generated extractive plan used for the build |
| `selftest_result.json` | full `result.json` (gates, per-slide rows, sources, uncertainties) |
| `selftest_evidence_map.md` | page → claim → source locator → figure table |
| `selftest_audit.md` / `.json` | the gate table and per-slide details |
| `selftest_inheritance.json` | slide → layout → master → theme hash chain |
| `selftest_font_report.json` | declared fonts vs PDF fonts and substitutions |
| `selftest_overflow_report.json` | PDF text bbox vs saved shape rectangles |
| `selftest_notes.md` | speaker script |
| `selftest_source_text.md` | the indexed synthetic source text |

Reproduce with (LibreOffice Impress recommended for the real export check):

```bash
python3 tests/run_selftest.py
```

The run prints a JSON summary; `--keep` keeps the working directory.
