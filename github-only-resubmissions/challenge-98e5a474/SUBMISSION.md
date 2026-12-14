# 提交说明 — 科研示意图生成与编辑（challenge-98e5a474）

## 好任务

科研示意图的失败很少是「画得丑」，而是**科学上错、数据对不上、改不动**：
抑制关系画成激活箭头、上下游颠倒、图里出现来源材料没有的基因名/浓度/时间点、
图例类别与数据表不一致、导出只有位图或字体没嵌入。审稿人挑的正是这些点，而
现有 Agent 往往把「机制图」当「配图」生成。

本题要求把「材料 → 图稿 → 可编辑源文件 → 合规导出件」这条链路做成一个可被
Agent 调用、可复核的 Skill，且平台会用固定案例比较「基础 Agent」与「加载
Skill 的 Agent」的真实结果。这既贴近真实科研绘图工作，也能客观检验能力边界。

## 好作品

**Skill 名称**：`editable-research-schematics`

**一条命令起步**（详见 `SKILL.md`）：

```bash
python3 /skills/weekly-skill/scripts/quickstart.py \
  --case /input/case.json --task /input/task.md \
  --out /app/output --work /app/work
```

`quickstart.py` 依次完成：

1. **`inventory_case.py`** — 解析 case id、输出契约、材料路径；并扫描 case 目录，
   不依赖 case.json 的字段命名。
2. **`extract_sources.py`** — 多栏阅读顺序、页眉页脚分离、章节、表格、题注、
   公式编号、参考文献、图片元数据/OCR；每个文本块保留**页码/block id/bbox/原文**；
   PDF 题注额外渲染审阅裁剪图（`work/figures/`）。
3. **`ingest_data.py`** — CSV/TSV/XLSX/PDF 表格归一化为 categories/series，
   从表头解析单位（如 `Body weight (g)`），图例、颜色与数据在同一次生成中产出一致。
4. **`extract_relations.py`** — 从句子中提出候选实体与**有方向、有类型**的关系
   （激活/抑制/磷酸化/结合/表达/运输/包含/关联），每条带原句、页、block；
   对 `X inhibitor Y suppressed Z`、`loss/knockdown of X` 等易错句式做方向修正
   并标注 review；同对实体出现激活/抑制冲突时标 conflict，seed 不画冲突边。
5. **`seed_spec.py`** — 按「显式 spec → case 内结构化 nodes/edges → 数据图表 →
   候选关系 → 仅实体」的优先级生成**草稿** `figure_spec.json`，并写
   `seed_report.json` 列出必须人工复核的点；不把机器猜测当答案。
6. **`build_figure.py`** — 输出分层可编辑 SVG（真实 `<text>`、稳定元素/文本 id、
   无位图嵌入）、300 DPI PNG、矢量 PDF（嵌入字体）。matplotlib 为主；缺失时用
   零依赖原生 SVG 渲染器（示意图与图表都支持：坐标轴、刻度、柱/线/散点、图例），
   PNG/PDF 走 cairosvg → rsvg-convert → inkscape 兜底。
7. **`validate_figure.py`** — 证据存在性与原文逐字匹配、边语义、图例与类别/
   系列一一对应、图例颜色与绘图颜色字面相等、系列长度、轴单位、SVG 文本/
   元素 id/图层、PNG DPI、PDF 字体嵌入与文本抽取、节点重叠与文字溢出、
   `result.json` 契约字段，写入 `checks.json`。
8. **`finalize_result.py`** — 合并原 `output_contract` 全部字段（并按契约文件名
   复制别名），产出 `result.json`（artifacts/evidence/element_sources/
   uncertainty/changes）与 `provenance.json`。

**保源编辑**：`edit_svg.py` 按元素 id 修改文本/属性/样式/位置，支持 `replace_text`、
删除/新增，并记录前后 id 集合（`preserved_ids`）；`export_svg.py` 把编辑后的 SVG
直接导出 PNG/PDF，不重画。quickstart 检测 edit 模式：保留 `original_source.svg`，
应用 `case.edit_patch` / `case.patch` / `patch.json`；若没有 patch，保留原件并
如实报 `partial`，不伪造替换图。

**适用条件与输入输出**：输入为 case 描述 + PDF/文本/JSON/CSV/DOCX/XLSX/PPTX/
图片材料；输出为 `figure.svg`、`figure.png`、`figure.pdf`、`figure_spec.json`、
`provenance.json`、`checks.json`、`result.json`。缺材料、加密 PDF、无文字层、
缺字体、缺转换器、patch id 不存在都有明确降级路径和状态，不静默编造。

## 好效果（本地自测，非平台正式成绩）

`tests/run_selftest.py` 在合成数据上做端到端自测：**14/14 通过**。此外用六个
合成场景通了 quickstart（关系示意图、结构化关系、CSV 图表、case 内嵌图表、
保源编辑、空/缺材料降级），前五者生成 SVG/PNG/PDF 并通过 `validate_figure.py`，
空材料场景如实报 `partial`（**均为自测，不代表平台固定案例得分**）：

| 自测项 | 结果 |
|---|---|
| 合成双栏 PDF：页眉/页脚/页码 | 正确分离到 `furniture`，不混入正文 |
| 双栏阅读顺序 | 标题 → 作者 → 摘要 → 左栏 → 右栏，无串栏 |
| 表格识别与 CSV 入图 | 检出表格；CSV 时间序列解析出 4 series、单位 `Time (h)`，图例与 series 一致 |
| 示意图渲染 | 生成 SVG/PNG/PDF；SVG 保留真实 `<text>` 与元素/文本 id；PNG 300 DPI；PDF 嵌入 TrueType 且 `pdftotext` 可抽取 |
| 图表渲染（无 matplotlib） | 原生 SVG 图表：坐标轴/刻度/线图/图例齐全，28 项检查全 pass |
| 关系抽取 | 正确产出 `PTEN ⊣ AKT`、`BRAF → MEK1/2`、`gefitinib ⊣ ERK1/2`、`U0126 ⊣ ERK1/2`；`EGFR inhibitor…` 句式不再误判为 EGFR 抑制；示意图场景 22 项检查全 pass |
| 保源编辑 | 改 1 个标签 + 移动 1 个节点，9 个原 id 全部保留，PNG/PDF 正常导出 |
| 结构化 case | case 内 `entities/relations` 直接成图，quotes 写入 evidence，21 项检查全 pass |
| 空/缺材料 case | 不伪造实体：`figure:elements` 判 fail，`result.json` 如实报 `partial` |

**与基础方案的对比设计**：基础 Agent 直接出图时没有「元素→来源」映射，也没有
导出检查；本 Skill 把这两件事变成强制的中间结构和自动检查，因此同样的案例下，
错误能在提交前被发现（`checks.json` 的 fail/warn 与 `result.json.uncertainty`
都保留）。正式对照由平台用固定案例运行，参赛者不提供隐藏测试。

## 文件清单（全部为 UTF-8 文本）

```
SKILL.md                      # 给 harness 的执行说明
README.md                     # 人读的使用与方法说明
SUBMISSION.md                 # 本文件
schema/figure_spec.schema.json
schema/result.schema.json
scripts/common.py
scripts/inventory_case.py
scripts/extract_sources.py
scripts/extract_relations.py
scripts/ingest_data.py
scripts/seed_spec.py
scripts/quickstart.py
scripts/build_figure.py
scripts/svg_chart.py
scripts/validate_figure.py
scripts/edit_svg.py
scripts/export_svg.py
scripts/finalize_result.py
scripts/spec_lint.py
scripts/run_case.py
examples/example_case.json
examples/example_spec.json
examples/example_sources.md
examples/README.md
tests/make_test_pdf.py        # 仅自测用
tests/run_selftest.py         # 仅自测用
```

**GitHub 公开链接**：本次未提供（本机没有可用的公开仓库凭据/链接；不填写
无效链接）。本包内所有代码与说明即完整作品。

## 运行环境

- 必需：Python 3.9+（核心脚本仅标准库）。
- 可选：PyMuPDF（PDF 解析/表格/题注裁剪/OCR 渲染）、matplotlib（首选渲染）、
  cairosvg（SVG→PNG/PDF）、python-docx/openpyxl/python-pptx（Office 材料）、
  PIL、tesseract（OCR）、rsvg-convert/inkscape/chromium（转换兜底）。
- 所有依赖在运行时探测；`render_report.json` 记录实际使用的渲染器、字体、
  DPI 与文件哈希，`source_preserved`/`edit_report.json` 记录编辑前后 id 集合。
