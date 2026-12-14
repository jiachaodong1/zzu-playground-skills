# Failure playbook

| situation | detection | action |
|---|---|---|
| Component named in a list but no parameters | entity exists, `params` empty | keep the entity, set missing values `null`, add an uncertainty entry with the source quote that only names it |
| Connection direction unclear | text uses "连接/连接至/connected" without a direction | use `direction: "both"` and record the ambiguity; never pick a direction silently |
| Two sources disagree (e.g. 25 °C vs 30 °C) | duplicate entity with different values | keep both citations, choose the primary source, record the conflict under `uncertainties` |
| Step numbering in the text skips a number | `STEP_ORDER_NOT_CONTIGUOUS` | renumber 1..N only if the text truly has no gap; otherwise record the gap in `uncertainties` and keep the source numbers |
| `step_no` badge without a matching step | `BADGE_WITHOUT_STEP` | remove the badge or add the missing step |
| Legend missing a used flow | `LEGEND_MISSING_FLOWS` | add the entry (auto-legend does this) or switch the connection's `flow` |
| Legend entry never used | `LEGEND_UNUSED` | remove the entry; an unused legend key is misleading |
| Boxes overlap | `BOX_OVERLAP` | set explicit `level`/`row`, or reduce `size`, or let auto-layout re-run |
| Arrow crosses a box | `EDGE_THROUGH_BOX` | add explicit ports, or move the entity with `level`/`row`; the router already tries every orthogonal candidate and picks the one with fewest hits |
| Content wider than the canvas | `CANVAS_EXPANDED` | either accept the larger canvas (recorded) or reduce text/columns and rebuild |
| No CJK font installed | `cjk_font_embedded: false` in the PDF check | install Noto Sans CJK (or any CJK TTF), or deliver with `partial` status and the reason; the SVG remains editable and will render on a machine with the font |
| cairosvg missing | `backends.png.backend == null` | install cairosvg or PyMuPDF; the chain tries PyMuPDF/Inkscape/LibreOffice/pdftoppm |
| Chart data file missing | `CHART_FILE_MISSING` | fix the path (relative to the IR or `materials/`), or inline the numbers with `data_inline` and cite the table |
| Raster-only figure to edit | `pdf-figure` finds no text spans | use OCR (`ocr-tool`) to recover labels, then rebuild the IR manually; state the limitation in `uncertainties` |
| PDF text extraction incomplete | `text_match.ratio < 0.6` | usually a font-embedding problem: check `pdffonts`, switch fonts, re-export; the rendered PNG is still valid evidence |

Never: hand-edit `result.json` to raise the status, invent a missing measurement,
copy a value from a "typical" protocol, or claim an export exists when the converter
failed. A `partial` result with an honest reason scores better than a false `success`.
