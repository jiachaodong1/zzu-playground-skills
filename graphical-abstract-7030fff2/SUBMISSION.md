# Submission — editable graphical abstracts (workorder `graphical_abstract`)

**Deliverable.** A text-only, standard-library Agent Skill (SKILL.md + 15 Python
modules + JSON schemas + template + five reference notes + synthetic examples +
self-tests) that turns real case materials into one editable graphical abstract:
problem → method → key result → conclusion, with per-element provenance, a
content map and checked SVG/PNG/PDF exports.

**Why it addresses the failure modes named in the task.**

- *Task boundary / entity confusion*: four explicit panel roles, a closed entity
  and relation vocabulary, clause-scoped relation cues with passive-voice
  reversal, and every panel required to carry sourced content. Validation fails
  unsourced elements and entity labels absent from the source.
- *Unstable output*: the spec is the single source of truth; layout is
  deterministic and two fresh runs on the same input produce byte-identical
  `figure.svg` and `figure_spec.json`; `determinism:svg` rebuilds the same spec
  and compares bytes.
- *Unverifiable process*: every element carries `{doc, page, block, quote}` or a
  table cell; `provenance.json`, `content_map.json` and `data-*` SVG attributes
  make the map bidirectional; `checks.json` records what passed, warned or
  failed; contract fields are mirrored at the result root.
- *Missing evidence*: quotes resolve inside their declared document/page/block;
  displayed numbers/units match the element's own local quote/cell; chart values
  and x-axis categories are compared with the actual cells; chart series carry
  row/column references and per-value evidence.
- *Unrecoverable failures*: text auto-wrap/shrink, font discovery and per-script
  tspans, multi-backend export fallback (CairoSVG → rsvg-convert → Inkscape →
  LibreOffice → PyMuPDF), honest `partial` status with reasons, and a failure
  playbook mapping each symptom to a fix.

**Interface coverage.** `ga_run.py --input /input --work /app/work --out /app/output
--stage all` handles: a missing `case.json` (synthesised from the task tree), a
missing or unresolved material, map/list/JSON-schema output contracts, declared
`artifacts/*.json` workorders, declared chart specs (x/series/units/error
bars/significance/n), declared entity/relation/panel structures, and
source-preserving SVG edits (native patch file, ops list, or explicit
"change X to Y" workorder text). Contract-named files and the standard fields
`case_id`, `task_id`, `figure_id`, `status`, `editable_source`, `export_artifact`,
`content_map`, `compliance_checks`, `chart_evidence`, `exceptions` are always produced.

**Verification (local, synthetic — not official cases).**

- `tests/run_selftest.py` and `scripts/ga_selfcheck.py`: two synthetic examples
  end to end, status `success`, zero failing checks, editable SVG with named
  layers and live text, 2100×1400 PNG at 300 DPI, vector PDF with extractable
  text, and every contract field present.
- Eleven additional synthetic interface cases were run end to end: paper PDF +
  data, PDF-only, directive `figure` block, wide CSV, native patch edit, missing
  material, declared chart workorder, Chinese materials, no `case.json`,
  JSON-schema contract, and declared panels. All returned status `success` with
  zero failing checks (the only warning is the honest "derived/declared elements"
  disclosure).
- `tests/run_adversarial.py`: valid control plus bad displayed number, bad chart
  values/categories, wrong page/block locators, map/list custom filenames and
  structured fields, borderless table extraction, and source-preserving edit
  re-export. Bad evidence must fail validation and finish `partial`.
- `playground submit --dry-run` packaging checks are run before delivery; the
  skill tree is UTF-8 text only, ≤50 files, ≤500 KB each, ≤2 MB total, no
  symlinks, no binaries, no credentials.
- These are synthetic self-tests; no official-case result or benchmark score is
  claimed. Static files under `examples/` are labelled synthetic.

**Files.** `SKILL.md` (entrypoint/invocation/IO/failure handling),
`README.md` (install/use/method/limits/maintenance), `schema/`, `templates/`,
`references/`, `examples/`, `tests/`, `scripts/`.
