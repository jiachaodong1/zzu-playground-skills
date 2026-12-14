# 提交说明 — 科研数据图表生成与编辑 Skill（challenge-1bd90d8a）

## 好任务

Turn source tables/data into publication charts whose values, units, error bars, legend and colors are traceable to the source, and keep an editable chart source.

这道题要解决的真实问题是：values not matching the source table; missing or wrong units; legend categories different from data series; undefined error bars; misleading truncated axes; colorblind-unsafe palettes。平台用 3 个固定案例对照「基础 Agent」与「加载 Skill 的 Agent」的真实结果，因此作品必须能实际运行、可复核，而不是一段文字说明。

## 好作品

**Skill**：`source-value-data-charts`（workorder `source_value_chart`）。

1. `extract_sources.py` 抽取材料，保留每个文本块的页码/block/bbox/原文，处理多栏顺序、页眉页脚、表格、题注、公式编号和 OCR 兜底。
2. 依据 `schema/figure_spec.schema.json` 编写 `figure_spec.json`；每个节点和边带来源引用，推断项标 `inferred/unknown` 并写理由。
3. `build_figure.py` 输出分层可编辑 SVG（真实 `<text>`、元素 id）、300 DPI PNG、嵌字体矢量 PDF；matplotlib 为主，缺失时走原生 SVG + cairosvg/rsvg/inkscape/chromium。
4. `validate_figure.py` 检查证据引用、边语义、图例/数据一致性、SVG 文本、PNG DPI、PDF 字体与文本、标签重叠和 result 契约。
5. `topic_lint.py` 按本题词汇表与结构规则做领域检查：series values vs source rows (1e-6 tolerance); axis units; legend/series one-to-one; error-bar meaning; axis ranges; colorblind palette; row/column provenance。
6. `finalize_result.py` 合并原 `output_contract` 字段，产出 `result.json`（artifacts/evidence/uncertainty/changes）。

**适用条件**：bar, grouped/stacked bar, line, scatter, box/violin, heatmap, dose-response。输入为 case 描述 + 材料（PDF/文本/JSON/CSV）；输出为 `figure.svg/png/pdf`、`figure_spec.json`、`provenance.json`、`checks.json`、`topic_lint.json`、`result.json`。

**主题规则**：Every series must declare `name`, `values`, `color`, and a `source` pointing to the table/file and row range it came from. Axis labels must include units; if the source uses a log scale or normalized units, state it in `chart` and `notes`.

## 好效果（本地自测，非平台正式成绩）

`tests/run_selftest.py` 在合成双栏 PDF 上验证：页眉/页脚/页码分离、标题→作者→摘要→左栏→右栏的阅读顺序、表格检出；示意图与图表渲染、17 项验证、结果组装、SVG 保源编辑（id 全部保留）。全部为本机自测，平台固定案例由评测方运行，参赛者不提供隐藏测试。

## 文件清单（纯文本）

`SKILL.md`、`README.md`、`SUBMISSION.md`、`schema/*.json`、`scripts/*.py`、`topic/config.json`、`examples/*`、`tests/*`。全部为文本文件，符合“提交包只收文本类文件”的要求。

**GitHub 公开链接**：本次未提供；包内代码即完整作品，未放置无效链接。
