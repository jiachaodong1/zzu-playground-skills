# Example (synthetic — not an official case result)

This directory is a minimal, self-contained invocation example. The paper text is
invented and clearly labelled as synthetic; it does not reproduce any fixed case.

## Run it

```bash
python3 scripts/build_deck.py --spec examples/deck_spec.json --out /tmp/example-out --dpi 120
python3 scripts/validate_deck.py --spec examples/deck_spec.json --out /tmp/example-out
```

Or through the orchestrator (the `prepare` stage needs a case file):

```bash
# example_case.json points at example_sources.md
python3 scripts/run_case.py --case examples/example_case.json --work /tmp/example-work \
  --out /tmp/example-out --stage prepare
cp examples/deck_spec.json /tmp/example-work/deck_spec.json
python3 scripts/run_case.py --case examples/example_case.json --work /tmp/example-work \
  --out /tmp/example-out --stage all
```

## Expected shape of the output

- `deck.pptx` — 6 slides, editable text, 6 speaker notes, 16:9.
- `deck.pdf` — 6 pages, text extractable (LibreOffice or PyMuPDF renderer).
- `previews/slide-01.png … slide-06.png` — rendered from the same export.
- `evidence_map.json` — entries for slide sources and each reused figure's source/caption/path.
- `checks.json` — validation report; `overall` should be `pass` or `warn` with reasons.
- `result.json` — only after `finalize_deck.py`; contains `case_id` and the merged
  `output_contract`.

`example_case.json` has `"template": null`, so the clean default theme is used. To try
template inheritance, point `deck_spec.template.path` at any `.pptx` and set
`"mode": "layout"` (or `"starter"` when the deck already has the right slides).
