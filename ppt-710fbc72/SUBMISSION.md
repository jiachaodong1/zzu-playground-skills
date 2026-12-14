# 学术 PPT 模板与格式适配 — Submission

**Skill:** `academic-deck-claimtrace`（入口 `SKILL.md`，包根目录）

## 好任务 (the real problem)

把一篇论文或一份既有讲稿迁进指定 `.pptx` 模板，真正难的不是“做出一份像 PPT
的文件”，而是四件可验证的事：

1. **模板是否被真实继承**——不是换配色，而是每一页都用模板自己的 layout、
   同一份 master 与 theme、同一组占位符几何；别人打开 XML 能核对。
2. **页内内容是否与论文对得上**——标题主张、数字、图号、题注、证据定位逐页可查，
   不整段粘贴、不改写事实。
3. **版面是否真的放得下**——文本框溢出、字号被压到不可读、图片被拉伸变形、
   图表编号与正文错位，都是常见失败；需要逐页检查，而不是只修封面和前三页。
4. **导出件是否与 pptx 一致**——LibreOffice 导出 PDF 后字体是否被替换、图片是否
   丢失、文字是否越界，必须读回 PDF 逐页核对。

这个 Skill 把上述四点做成确定性流水线与可复核证据，而不是靠“看起来像”。

## 好作品 (what was built and how to use it)

纯文本 Agent Skill：`SKILL.md` + 15 个 Python 模块 + JSON schema + 参考文献 +
合成自测与示例。evaluator 把目录装到 `/skills/weekly-skill` 后，每案例一条命令：

```bash
python3 /skills/weekly-skill/scripts/run_all.py --input /input \
    --output /app/output --work /app/work --case-id CASE_ID
```

流程（确定性，不调用 LLM）：

1. `discover_inputs.py` — 打开真实文件，按页数/版式/文本量区分模板与起始稿，读取
   `case.json`/`task.md` 的听众、时长、页数预算与 `output_contract`。
2. `template_introspect.py` — 母版、版式、占位符几何、主题字体/配色/对比度。
3. `source_index.py` — 逐页/block/bbox 文本、章节、图/表题注；PDF 图区按实际
   image/vector bbox 裁 300 dpi 图片，并记录方法与置信度。
4. `plan.json`（agent 可撰写；缺省时 `auto_plan.py` 生成逐句可溯源的 `auto_draft`，
   标题按发现信号与去重选择，证据页按引文实际出现页回填）。图/表页必须有
   `takeaway`，构建时渲染为页内 `Bottom line:`。
5. `build_deck.py` — 只用模板 `slide_masters[*].slide_layouts` 建页；标题/正文进真实
   占位符；按能力签名选版式并校验标题可容纳；字体度量拟合，正文 ≥14 pt、标题 ≥22 pt，
   放不下拆续页；标题在字号下限仍放不下时按从句边界缩短并记录
   （`title_shortened_for_fit`），绝不渲染出框；图片按标题安全区 contain、crop=0，
   构建后二次碰撞检测，残余重叠按自由竖带等比缩小并记录。
6. `render_export.py` — LibreOffice/Impress 导出 PDF + PNG 预览，并**独立读回 PDF**：
   页数/几何、逐页文本存在性、**逐 shape 文本 bbox 与 PPTX 形状矩形比较**
   （>6 pt warn / >14 pt error）、**PDF 内图片长宽比与原始像素比较**、字体清单与替换。
   无 Impress 时用明确标注的 `pymupdf-fallback` 生成近似 PDF/PNG，状态 `degraded`，
   绝不冒充成功。
7. `audit_deck.py` — 18 个 gate，重点：
   - `master_layout_chain`：重新打开保存后的 PPTX，逐页核对
     `slide → layout → master → theme` 的 partname 与 SHA-256 是否与模板一致；
     占位符按 `idx`/类型映射并保持继承几何（图片占位符的拟合尺寸除外，另由
     `figure_integrity` 校验长宽比）。输出 `inheritance.json`。
   - `font_substitution`：主题 major/minor latin/ea/cs + 所有显式 run 字体清单，
     `fc-match` 是否安装、PDF 实际字体、每个替换的来源角色与替代字体；
     出现替换字符/丢字则 fail。输出 `font_report.json`。
   - `overflow_render`：逐 shape 的 PDF bbox 与保存的 PPTX 矩形比较，输出
     `overflow_report.json`。
   - `batch_consistency`：整册页脚一致、页码 1..N 连续、同一 layout 家族内标题几何
     与字号一致、正文几何一致、离页边 ≥0.12 in、封面→结论页序。
   - `figure_integrity`：PPTX 与 PDF 两处等比（≤1 % / ≤2 %）、crop=0、有效 DPI、
     题注文本/编号/顺序。
   - 其余：`package`、`theme_preserved`、`layout_inheritance`、`text_fit`、
     `readability`、`no_overlap`、`content_coverage`、`grounding`、
     `export_render`、`slide_budget`、`claim_per_slide`、`figure_conclusion`、
     `notes_distinct`。
8. `make_evidence.py` / `run_all.py` — 逐页 evidence map、`deviations`（每页偏差）、
   `result.json`（case_id、status、18 gates、逐页质量、继承链、字体报告、bbox 越界、
   来源哈希、不确定性、变更记录、output_contract 字段），并复制/落地契约文件名。

**输入**：`/input/case.json` + `task.md` + 模板 + 论文/材料（或起始稿）。
**输出**：`deck.pptx`（可编辑）、`deck.pdf`、`previews/slide-XX.png`、`notes.md`、
`evidence_map.json/.md`、`audit.json/.md`、`inheritance.json`、`font_report.json`、
`overflow_report.json`、`result.json`、`plan.json`、`source_index.json` 等。

**适用条件**：有 `.pptx/.potx` 模板（无模板则合成默认模板并如实标 partial）；
论文为可提取文本的 PDF/MD/TEX/DOCX/CSV（扫描 PDF 走 OCR 路径）；本机有
LibreOffice Impress 才能做真实导出核验。

## 好效果 (evidence, not claims)

### 与 68 分版本的差异（本次强化的四点）

| 维度 | 68 分版本 | 本版本 |
|---|---|---|
| 母版/版式继承 | 检查 slide 的 layout part 是否在模板集合、placeholder idx 是否可映射 | 增加 OPC 级链：layout/master/theme **partname + SHA-256 全部与模板逐页比对**；占位符几何继承检查；额外/缺失 layout part 检测；`inheritance.json` 可逐页复核 |
| 逐页溢出 | 仅字体度量估算（保存前） | 保留估算（含缩进/内边距，字号下限），并在导出后**逐 shape 读回 PDF bbox** 与保存的形状矩形比较；越界页与 pt 数写入 `overflow_report.json` |
| 字体替换 | 只对主题 major/minor 做 fc-match 警告 | 主题 latin/ea/cs + 全部显式 run 字体清单；PDF 实际字体列表；每个替换的请求字体/角色/替代字体；替换字符计为 fail；`font_report.json` |
| 图表不变形 | 只查 PPTX 内图片长宽比与 crop | 增加 **PDF 渲染后的图片长宽比 vs 原始像素**（>2 % fail）；图区选择避开标题/题注/Bottom line，构建后二次碰撞缩小并记录 |
| 批量一致性 | 页脚/页码存在性 + 标题几何 | 页脚文本一致、页码 1..N 连续、同一 layout 标题几何/字号、正文几何、页边距、封面→结论页序，逐页表写入 result |

### 本地合成验证（不是平台成绩）

- 随包 `tests/run_selftest.py`：**37/37 checks pass**。合成模板（python-pptx 内置
  母版）+ 3 页合成论文（含 1 图 + 1 表），无手写 plan 的 `auto_plan` 路径：8 页
  deck、PDF 8 页、18 gates 无 fail；继承链逐页 pass；字体报告与溢出报告非空；
  再执行单页编辑 → v002 diff → 回滚，全部通过。
- 4 个本地压力案例（均使用真实 LibreOffice Impress 导出，非 fallback）：
  16:9 中文版式模板 + 3 页论文（图 1/图 2）；既有 10 页 deck 迁移到该模板；
  4:3 小模板 + Markdown 论文；中文论文。结果：全部 0 fail gate，PDF 页数与
  deck 一致（10/10、10/10、7/7、7/7）；剩余 warning 仅为模板声明字体本机缺失与
  起始稿无源文时的 grounding 提示，均如实记录，未升级为 success。
- `python3 tests/run_selftest.py --static` 的包约束检查：文本文件数、单文件/总字节、
  无符号链接/二进制、Python 编译、YAML frontmatter 全通过。

### 诚实边界

- 组织方 3 个固定案例对参赛者不可见；本提交**不含正式案例答案**，未声称作何平台分数。
- 字体度量是近似，不完整复刻 PowerPoint 换行引擎；以导出 PDF 的 bbox 读回为最终守卫。
- 模板字体缺失时保留主题字体并记录 PDF 替换，不静默改字体；无 LibreOffice 时保留
  PPTX、结果 partial。
- 本 Skill 认证来源定位一致与格式/继承/导出完整性，不认证科学结论本身。

## GitHub

https://github.com/jiachaodong1/academic-deck-claimtrace

仓库根目录即本 Skill 的全部文本文件（`SKILL.md`、`scripts/`、`references/`、
`tests/`、`examples/`、`README.md`、`SUBMISSION.md`、`GITHUB_URL.txt`）。
