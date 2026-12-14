# Example (synthetic - NOT an official case)

This is a minimal, clearly-labelled example that shows the interface only.
It is not a platform case result and must not be presented as one.

- `example_case.json` - a case file with a chart instruction and output contract.
- `example_data.csv` - synthetic body-weight data with `± SEM` columns and `n`.

Run the full pipeline on it:

```bash
python3 ../scripts/quickstart.py --case example_case.json \
  --out /tmp/example-out --work /tmp/example-work
```

Expected shape of the result (text description; the actual files are generated
at runtime and are not shipped in this text-only skill package):

- `/tmp/example-out/figure.svg` - editable chart, every bar carries
  `data-value`, `data-error`, `data-category`, `data-source-row/col`;
- `/tmp/example-out/figure.png` - 300-DPI preview;
- `/tmp/example-out/figure.pdf` - vector PDF with embedded fonts;
- `/tmp/example-out/figure_map.json` - 8 bars -> 8 source cells;
- `/tmp/example-out/data_map.csv` - one row per plotted value;
- `/tmp/example-out/result.json` - status `success`, checks 0 fail.

To see the expected spec without rendering, read the generated file
`/tmp/example-work/figure_spec.json`; it is derived from `example_data.csv`, not
typed by hand. This is an example output, not a formal test answer.
