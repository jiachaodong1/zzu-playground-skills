# Synthetic self-test example (NOT a formal case result)

Everything in this directory comes from `tests/run_selftest.py`, which generates a
throw-away template and a synthetic 3-page paper (one figure, one pipe table). All
authors, numbers and findings are fictional; the files exist only to show the
interface and the audit output.

Paths that pointed into the temporary run directory are rewritten as
`$EXAMPLE_ROOT` so no machine-specific path leaks into the package.

| File | What it is |
|---|---|
| `selftest_case.json` | the synthetic `case.json` (8-slide budget) |
| `selftest_plan.json` | the extractive `auto_plan.py` draft used for the run |
| `selftest_audit.json/.md` | all gates + per-slide quality rows |
| `selftest_evidence_map.json/.md` | slide → claim → quote/page → figure → status |
| `selftest_notes.md` | the generated speaker script |
| `selftest_source_index.json` | page text/captions/figure crops |
| `selftest_result.json` | the full `result.json` (`status=partial` because the test machine lacks the template's Calibri font and the auto plan lacks authored provenance; no gate fails) |

The self-test passed **27/27** checks on the authoring machine with a real
LibreOffice Impress export: 8-slide PPTX + 8-page PDF + 8 PNG previews, no failing
gate, an edit → `v002` one-slide diff, and a successful rollback to `v001`.

To reproduce:

```bash
python3 tests/run_selftest.py
```
