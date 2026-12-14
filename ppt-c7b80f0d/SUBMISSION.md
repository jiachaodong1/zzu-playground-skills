# 提交说明 — 论文转学术 PPT（ppt-c7b80f0d）

## 好任务

论文是连续的叙述，学术 PPT 是页级的离散表达。现有 Agent 把论文转成 PPT 时最典型的失败
不是"生成不出幻灯片"，而是：整段粘贴、主线丢失；图表编号与正文引用错位；数字/单位在搬运
中被改写；示意图被当成实验数据；长句溢出；模板主题被覆盖；备注缺失或只是重复页面文字；
导出 PDF/换机打开后字体版式崩坏。

本题要求把「材料 → 页级主张 → 可编辑演示 → 可核验导出」做成一个可运行、可复核的
Agent Skill，并用平台的 3 个固定案例比较基础 Agent 与加载 Skill 的 Agent。它值得做，
因为这条链路决定了科研汇报能否真正进入单位/会议的既有模板与审阅流程。

## 好作品

**Skill**：`paper-to-academic-deck`（入口 `SKILL.md`，一键 `scripts/run_case.py`）。

1. `inventory_case.py` 解析 case：case_id、材料、模板/起始 deck、听众、时长、页数上限、
   `output_contract`（兼容嵌套/别名字段）。
2. `extract_sources.py` 抽取论文：页码、block、bbox、阅读顺序、章节、表格单元格、图注、
   公式、参考文献；PDF 换行拼接与断词修复；PyMuPDF 不可用时回退 `pdftotext`；扫描页 OCR。
3. `extract_figures.py` 提取可复用图表：PDF 内嵌原图（全分辨率）+ 页码/bbox/图注，
   矢量图与表格渲染为页区域裁剪；输出 `figures_index.json`，供页级引用。
4. `time_budget.py` / `outline_paper.py` 按听众与时长给出页数与各段秒数，并从材料生成
   「问题→方法→结果→结论」页级主张草稿。
5. `deck_spec.json`（schema）由 Agent 编写：每页有 claim、notes、timing_s、source
   与 figures；标题是主张而不是章节名。
6. `build_deck.py` + `template_deck.py` 生成**可编辑 PPTX**：优先用 `python-pptx` 打开
   给定模板，继承母版/版式/主题色/字体/页面尺寸，标题进真实占位符，按版式匹配
   Title / Content / Two Content / Picture with Caption；`starter` 模式复用起始 deck；
   无模板时生成 16:9 干净 deck；`python-pptx` 缺失时回退 stdlib OOXML writer。
7. 导出：优先 LibreOffice Impress → PDF，PDF 逐页 PNG 预览；无 Impress 时 PyMuPDF
   矢量 PDF（文字仍可抽取），最后回退 Pillow。所有回退写入 `render_report.json`。
   图片按纵横比适配，不拉伸。
8. `validate_deck.py` 是硬闸门：页数/时长、每页证据与备注、文本量、PPTX 结构/页数/
   notes、PDF 页数与文字、预览、模板尺寸/继承/占位符、**quote 回查**（逐条在原文页码
   命中）、**数字回查**（页面数字必须出现在材料中）、**图表溯源**（文件存在且图注可回查）、
   `output_contract`（页数上限、notes、格式、evidence_map、previews）。
9. `finalize_deck.py` 产出 `result.json`：case_id、status、artifacts(sha256)、页级
   evidence（含图）、uncertainty、changes，并完整合并 `output_contract`。
10. `edit_deck.py` 按 slide id 打补丁重建，保留其余页面与 id，形成可追溯修订。

## 好效果（本机合成案例自测，非平台正式成绩）

- `tests/run_selftest.py`：6 页合成 deck，PPTX 可被 python-pptx 打开、PDF 6 页、预览 6 张、
  speaker notes 存在、校验 0 fail；时间预算与按 slide id 编辑均通过。
- 额外合成案例（`testdata/e2e`，本机回归，不随包提交）：1 篇带内嵌图/表格/图注的 PDF +
  1 个模板 PPTX + CSV + case.json。流水线结果为
  `renderer=python-pptx-template+pymupdf-pdf`，8 页全部落在模板版式
  （Title Slide / Title and Content / Two Content / Picture with Caption），
  校验 22 项全 pass（含 7 条 quote、figure caption、数字回查），
  `result.json` 合并 6 个 contract 字段（其中 `slides: 10` 触发页数提示）。
- 对照基线：未加载 Skill 的通用 Agent 没有页级 quote/数字/图表溯源校验，也没有
  模板占位符写入与导出回退链；本 Skill 把这些变成可运行、可复跑的检查。
- 平台固定案例由评测方运行；本包不包含、也不冒充任何正式案例结果。

**GitHub 公开链接**：见 `GITHUB_URL.txt`（第一行为本 Skill 仓库，第二行为包内入口）。
