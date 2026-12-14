# Style presets

These JSON files merge into a figure spec's `canvas`/`style`/`exports` blocks.
They are generic, publication-shaped presets, not official journal templates;
check the target journal's current author guidelines before submission.

- `journal-nature.json` - narrow single-column shape, 600 DPI export.
- `journal-cell.json`  - wide double-column shape, 300 DPI export.
- `slide-16x9.json`    - 16:9 presentation canvas.
- `palettes.json`      - colour-blind-safe series palettes (Okabe-Ito, Paul Tol).

Usage (merge into the spec before rendering):

```bash
python3 scripts/apply_style.py --spec /app/work/figure_spec.json \
  --style styles/journal-nature.json --out /app/work/figure_spec.styled.json
```

Or copy the `canvas`, `style` and `exports` blocks into `figure_spec.json` and
keep `chart`/`data` unchanged - the data-to-element mapping is unaffected by
styling, which is the point of a style preset.
