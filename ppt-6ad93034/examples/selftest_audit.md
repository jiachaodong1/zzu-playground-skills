# Deck audit — selftest-synthetic

Status: **partial** · errors 0 · warnings 6

## Gates

- **package**: pass
- **theme_preserved**: pass
- **layout_inheritance**: pass
- **text_fit**: pass
- **no_overlap**: pass
- **content_coverage**: pass
- **figure_integrity**: pass
- **readability**: pass
- **batch_consistency**: pass
- **grounding**: warn
- **export_render**: pass
- **slide_budget**: pass
- **claim_per_slide**: pass
- **notes_distinct**: pass
- **figure_conclusion**: pass

## Findings

- `warn` **theme**: contrast accent1_on_bg=4.03 below 4.5 (body text)
- `warn` **theme**: theme major font 'Calibri' is not installed; renderer will substitute 'DejaVu Sans'
- `warn` **theme**: theme minor font 'Calibri' is not installed; renderer will substitute 'DejaVu Sans'
- `warn` **grounding**: plan slide 1: evidence quote is not verbatim in the source; verify before presenting
- `warn` **grounding**: plan slide 2: evidence quote is not verbatim in the source; verify before presenting
- `warn` **grounding**: plan slide 3: quote found in source but not on cited page 2
