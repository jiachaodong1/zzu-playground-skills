# Examples (synthetic, for interface demonstration only)

These files are **not** fixed evaluation cases and must not be submitted as formal answers.

- `example_case.json` — a tiny case object with a material and requested outputs.
- `example_sources.md` — synthetic source text; the quotes used by the example spec come
  from here.
- `example_spec.json` — a complete schematic spec (3 nodes, 2 activation edges, a membrane
  group, a two-entry legend) with provenance on every element.

Run:

```bash
python3 ../scripts/extract_sources.py --input example_sources.md --out /tmp/exwork/sources.json
python3 ../scripts/build_figure.py --spec example_spec.json --out /tmp/ex --formats svg,png,pdf
python3 ../scripts/validate_figure.py --spec example_spec.json --sources /tmp/exwork/sources.json --out /tmp/ex
python3 ../scripts/finalize_result.py --case example_case.json --work /tmp/ex --out /tmp/ex
```

The example demonstrates the completed interface; the real work is to author a new spec
from each fixed case's materials.
