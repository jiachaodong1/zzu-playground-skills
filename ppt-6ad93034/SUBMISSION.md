# 学术 PPT 生成与编辑 — Submission

**Skill:** `academic-deck-claimtrace`（`SKILL.md` 位于包根目录）

## 好任务 (the real problem)

科研人员反复要把同一份论文“翻译”成组会、答辩、评审用的幻灯片。难点不是把
段落粘进文本框，而是取舍与重排：哪一页只讲一个主张、图 3 和图 4 谁先出现、
一页放几个要点、图上结论是否与正文数字一致、备注是否只是把正文再念一遍。
常见失败非常具体：整段摘要塞满页面；数字抄错或按印象取整；图表位置放占位图或
凭空生成的曲线；模板母版/字体/页脚被覆盖；改一页时改坏后面所有页；导出 PDF 后
文字溢出、图被裁、字体被换；多轮迭代后说不清哪一版是交付版。

这个 Skill 针对的正是这条“论文 → 可讲、可查、可改”的链路：每页一个可证伪
主张，每个图表绑定页内结论与原文出处，备注不复制正文，逐页量化溢出，并且每次
重建都有版本、逐页 diff 和回滚。

## 好作品 (what was built and how to use it)

一个纯文本 Agent Skill（SKILL.md + 12 个 Python 模块 + JSON schema + 示例 +
自测），由 agent 在 `/skills/weekly-skill` 下调用：

```bash
python3 scripts/run_all.py --input /input --output /app/output --work /app/work \
    --case-id CASE_ID
```

流程是确定性的：

1. `discover_inputs.py`：打开真实文件，按页数/版式/文本量区分模板与起始稿，
   并从 `case.json`/`task.md` 抽取听众、时长、页数预算和 `output_contract`。
2. `template_introspect.py`：记录母版、版式、占位符几何、主题字体/配色/对比度。
3. `source_index.py`：逐页文本（block/bbox/阅读顺序）、章节、图表题注、PDF 图区
   300 dpi 裁剪；扫描页提示 OCR。
4. `plan.json`（agent 撰写；缺省时 `auto_plan.py` 生成逐句可溯源的 `auto_draft`）：
   页级主张、证据定位、图表、讲稿。**figure/table 页必须有 `takeaway`**。
5. `build_deck.py`：只用模板自身 master/layout；标题/正文进真实占位符；把
   `Bottom line` 结论渲染在页内（图页/表页独占底部带，图片按剩余区域等比 contain）；
   字体度量拟合，正文 ≥14 pt、标题 ≥22 pt，超限拆续页而不压字号；题注逐字保留。
6. `render_export.py`：LibreOffice/Impress 导出 PDF + PNG 预览，逐页核对页数、
   几何、文本存在性、图片/有效 DPI、字体替换；无 Impress 时用明确标注的
   `pymupdf-fallback` 生成近似 PDF/PNG，状态 `degraded`，绝不冒充成功。
7. `audit_deck.py`（15 gates）+ `quality.py`：
   - `claim_per_slide`：正文页标题必须是带发现信号的陈述句；`Results`、`Figure 3`、
     问句、冒号标签、过短标题直接 fail；
   - `figure_conclusion`：图/表页的页内结论必须存在、不是题注复读、与题注/原文至少
     共享 2 个内容词，且图号一致；
   - `notes_distinct`：`[Speaker notes]` 不得复制正文（containment ≥0.85 且
     Jaccard ≥0.60 判 fail），并要求新增内容；
   - `text_fit` / `readability`：逐页计算溢出与有效字号；
   - `slide_budget`：续页计入固定页数；
   - `per_slide`：每页一行，汇总 claim / notes / figure / overflow / render / preview。
8. `edit_plan.py`：按页号或 id 局部改标题/结论/备注/要点，记录 before/after 与原因，
   其余页不动；重跑后 `version_deck.py` 生成 `vNNN` 快照、逐页 diff，可回滚。
9. `result.json`：case_id、status、15 个 gate、逐页检查、证据映射、来源哈希、
   约束、template_synthesized、versions、uncertainties、changes、limitations；
   并按 `output_contract` 复制/落地所需文件名。

输入：`/input/case.json` + `task.md` + 模板 + 论文/材料（或起始稿）。
输出：`deck.pptx`（可编辑）、`deck.pdf`、`previews/slide-XX.png`、`notes.md`、
`result.json`、`evidence_map.json/.md`、`audit.json/.md`、`build_log.json`、
`slide_manifest.json`、`plan.json`、`source_index.json`、`template_profile.json`、
`versions/`。

## 好效果 (evidence, honestly bounded)

`python3 tests/run_selftest.py` 在本机真实运行（合成材料，明确标注非正式案例）：

- 合成模板 + 合成 3 页论文（含 1 图 + 1 表 + 图注/表注）→ 8 页 deck；
- **27/27 checks pass**：包约束（35 个文本文件、391 KB、无二进制）、frontmatter、
  语法、端到端 exit 0、8 页 PPTX、15 个 gate 无 fail、四类新增 gate（claim /
  figure_conclusion / notes_distinct / text_fit）均 pass、逐页检查 8 行、
  `notes.md`、`evidence_map.md`、`versions/v001`；
- 迭代验证：`edit_plan.py` 改第 2 页备注 → 重跑生成 `v002`，`diff_from_prev.json`
  显示 1 页 notes 变化、7 页未变；`--rollback v001` 恢复成功；
- 渲染：本机通过 LibreOffice Impress（bubblewrap 叠加）实际导出，PDF 8 页与
  PPTX 一致，`export_render` pass；另测 `PPTX_SOFFICE=/bin/false` 时走 fallback，
  产出 8 页近似 PDF/PNG 且状态如实为 `degraded`/`partial`；
- 异常：无模板时合成干净默认主题并标 `template_synthesized`、结果 partial；
  缺图/缺字体会记录并降级，不伪造图表或数字。

**诚实边界**：组织方固定的 3 个案例在本环境不可见，本提交不含正式案例答案，
不声称任何官方分数或与基础 Agent 的白板对比；上述数字仅为合成自测。
Skill 保证来源定位、格式/继承和导出一致性，不认证科学结论本身。

## Repository

Public repository link: see `GITHUB_URL.txt` at the package root.
