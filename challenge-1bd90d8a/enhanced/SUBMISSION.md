# 提交说明 - 科研数据图表生成与编辑 Skill（source_value_chart）

## 好任务

把真实源数据表变成可进论文/汇报的科研数据图：每个柱高、点位置、色块和误差线都能回到源数据的字段与行号，图例、单位、样本量、显著性标注与数据一致，并交付可继续编辑的源文件。

本题不负责统计方法本身是否成立；它考察的是 **数据到图元的映射、标注一致性、源数据关联、可编辑性与导出规范**。

## 好作品

**Skill**：`source-value-data-charts`（workorder `source_value_chart`）。

1. **材料解析** - `extract_sources.py` 抽取 PDF/文本/CSV/JSON/DOCX/XLSX/PPTX/图片，保留页码/block/bbox/原文，处理多栏阅读顺序、页眉页脚、表格、题注、公式编号与 OCR 兜底。
2. **数据入图** - `ingest_data.py` 识别宽表/长表/数值 x 轴/矩阵，解析表头单位、`12.3 ± 0.4` 与独立 `SD/SEM/SE/CI` 误差列、`n`/样本量列，并为每个数值保留 `cell_sources`（doc/page/table/row/col/header/raw/value/error）后生成 chart spec——数值、误差、颜色、图例由同一张表一次生成，图例不可能与数据脱节。
3. **可编辑图稿** - `build_figure.py` 优先 matplotlib（真实 `<text>`、嵌入字体、300 DPI），缺失时自动回退零依赖原生 SVG 渲染器（柱/分组柱/堆叠柱/折线/散点/箱线/热图/误差线/显著性括号/n 条带）。SVG 中每个图元带 `data-value`、`data-error`、`data-category`、`data-source-*` 属性，矢量文件本身即可审计；每个 `<text>` 有稳定 id，中文走 Noto/WenQuanYi/Droid 字体回退。
4. **校验** - `validate_figure.py` 检查：图元数值 vs 源单元格（1e-6）、SVG data-value vs spec、柱高/点位置 vs 数值（线性拟合 R²≥0.995）、误差线含义（SD/SEM/CI）、柱状图零基线、轴单位、样本量、显著性标注引用、色盲安全调色板、SVG 文本/无位图、PNG DPI、PDF 字体嵌入与文本可提取、result 契约字段。
5. **源数据关联** - `finalize_result.py` 输出 `figure_map.json`（图元 id -> 源单元格，含反向索引 `source_to_elements`）与 `data_map.csv`（每个绘制值一行，可直接在 Excel/pandas 复核），实现图元 ↔ 源数据双向映射。
6. **样式复用** - `styles/*.json`（Nature-like/Cell-like/16:9）+ `apply_style.py`：只替换 canvas/style/exports，不改 data/chart/provenance，样式调整不会改变数据映射。
7. **保源编辑** - 编辑型案例保留原 SVG、按元素 id 打 patch（文本/属性/样式/移动/删除/新增），`edit_report.json` 记录前后 id 集合；图表编辑则改 spec 后重渲染，类别顺序与数据映射不变。

**适用条件**：bar / grouped / stacked bar、line、scatter、box/violin、heatmap、dose-response、多面板组合图；输入为 case 描述 + 材料（CSV/TSV/XLSX/PDF/JSON/文本）；输出为 `figure.svg/png/pdf`、`figure_spec.json`、`figure_map.json`、`data_map.csv`、`provenance.json`、`checks.json`、`topic_lint.json`、`result.json`。

## 好效果（本地自测，非平台正式成绩）

- `tests/run_selftest.py`：14/14 通过。
- 端到端合成案例（CSV 分组柱状图 + SD 误差线 + n=6 + 显著性）：37 项检查全 pass，0 warn/fail；8/8 数值带源单元格；SVG 含 8 个 data-value 图元与稳定 text id。
- 堆叠柱、热图、箱线图（重复值）、CJK 标题、原生 SVG 渲染器与 matplotlib 渲染器均本地实测可出图。
- 保源编辑：对渲染图按 id 改轴标题与柱色，108 个 id 全部保留，PNG/PDF 重新导出成功。

以上均为本机合成自测，平台固定案例由评测方运行；本提交不含正式案例答案。

## 文件清单（纯文本）

`SKILL.md`、`README.md`、`SUBMISSION.md`、`VALIDATION.md`、`schema/*.json`、`scripts/*.py`、`styles/*.json`、`styles/README.md`、`topic/config.json`、`examples/*`、`tests/*`。全部为 UTF-8 文本文件，符合 ≤50 文件 / 每文件 500 KB / 总计 2 MB 的限制。

**GitHub 公开链接**：本次未提供（未在未获明确授权的情况下创建公开仓库；不放置无效链接）。
