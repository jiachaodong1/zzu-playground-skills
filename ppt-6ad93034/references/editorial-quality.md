# Editorial quality rubric (claim / figure conclusion / speaker notes)

These are the rules the deterministic gates enforce. They are deliberately
mechanically checkable so the same verdict is produced on every run.

## 1. One claim per page — `claim_per_slide`

A content-slide title must be a **falsifiable sentence**, not a topic label.

| Verdict | Example | Why |
|---|---|---|
| pass | `Adaptive sampling raised AUROC from 0.71 to 0.82` | number + finding |
| pass | `Gains concentrate in wet weeks and vanish in dry weeks` | claim verb |
| pass | `自适应采样把 AUROC 从 0.71 提高到 0.82` | Chinese claim marker + number |
| fail | `Results` / `结果` | generic section label |
| fail | `Figure 3` / `表 2` | bare numbering |
| fail | `Methods: how we sampled` | ends with a colon label |
| fail | `Does adaptive sampling work?` | a question is not a claim |
| warn | `Wet-week gains and dry-week limits` | no detectable finding signal |

Rules:
- Hard fail: empty; generic label (`Introduction`, `Methods`, `Results`,
  `Discussion`, `Conclusion`, `Summary`, `Overview`, `References`, `Q&A`,
  Chinese equivalents); bare `Figure N` / `Table N`; question ending `?`/`？`;
  trailing `:`/`：`; fewer than 3 words / 6 CJK characters.
- Warn: no verb/number signal; title exactly equals a source section heading;
  longer than 180 characters.
- Do not round numbers. Every number on the slide is checked against the indexed
  source (`grounding`).

For figure/table slides the title is the claim the figure supports; the figure
number must match any citation in the title/takeaway.

## 2. Figure/table ↔ in-page conclusion — `figure_conclusion`

Each `figure` / `table` slide must place a visible conclusion line on the slide
(the builder writes `Bottom line: <takeaway>`). The conclusion:

- is at least 30 characters;
- is **not** the caption and not a truncated copy of the caption;
- shares at least two content tokens with the figure/table caption or its source
  page;
- if it cites `Figure 3` / `Table 2`, cites the number of the inserted object;
- is present both in the plan and in the rendered deck.

A missing figure path is an error: the Skill never substitutes an invented chart.
A caption absent from the source is a warning; use only the paper's own number/ref.

Good takeaway (caption = `AUROC by sampling strategy across 12 weeks.`):

> `The advantage is sustained across the season, not driven by one wet week.`

Bad takeaways: the caption repeated verbatim; `This figure shows the results.`;
a number that does not occur in the source.

## 3. Speaker notes are a talk track — `notes_distinct`

The `[Speaker notes]` block is what the speaker says beyond the slide: framing,
why the comparison matters, a caveat, the transition, context from another page.

- Fail: empty notes on a content slide; notes that copy the slide body
  (containment of body tokens ≥ 0.85 **and** Jaccard ≥ 0.60).
- Warn: fewer than 40 characters or fewer than 6 content tokens; fewer than 3
  content tokens beyond the slide body.
- `[Takeaway]` and `[Evidence]` blocks are metadata and are excluded from the
  copy check. Keep the talk track in `[Speaker notes]`.

Good:

> `Open with the fixed-schedule baseline, then show that the adaptive curve stays
> above it in 10 of 12 weeks. Name the two wet weeks where the curves converge;
> that is the honest limit of the claim.`

Bad: the bullets pasted into the notes; a one-line `See slide.`.

## 4. Overflow and readability — `text_fit`, `readability`, `per_slide`

- Every text box is measured with real font metrics against its saved geometry.
  More than 0.15 in estimated overflow is an error; 0.03–0.15 in is a warning.
- Effective sizes: body ≥ `meta.min_body_pt` (default 14 pt), title ≥
  `meta.min_title_pt` (22 pt), captions/footers ≥ 9 pt. The size ladder stops at
  the floor; excess text goes to continuation slides (`" (cont.)"`), which count
  against `slide_budget`.
- `audit.json → slide_quality.per_slide` lists, for every slide: claim, notes,
  figure link, text-fit detail, readability minimum sizes, render text presence
  and the preview path. This is the review table to read before delivery.

## 5. Report, do not silently repair

If a slide still fails a gate, leave the finding in `audit.json` and in
`result.json.uncertainties`; the status stays `partial`. A curated deck is one
where the author has read `per_slide_checks` and fixed every failure — not where
the warning was suppressed.
