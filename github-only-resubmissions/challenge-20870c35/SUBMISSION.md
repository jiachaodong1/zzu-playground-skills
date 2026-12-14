# 提交说明：Academic Talk Planner（学术汇报内容组织 Skill）

本作品是一个可被 Agent 调用的纯文本 Skill：**`academic-talk-planner`**。
它把论文/研究材料按**指定听众、汇报目标、时长与页数**组织成可讲的页级结构，
再生成**可编辑、模板忠实**的演示文件，并保留每页的证据定位、证据强度、
取舍记录与问答备用页。

## 一、作品解决的核心问题

学术汇报不是把论文压缩一遍。同一个研究：

- 组会要讲清方法、进度与风险；
- 答辩要讲清创新点与边界；
- 评审要讲清结论与证据强度。

现有 Agent 的典型问题是：逐段搬运摘要/Results、页数与时间脱节、图表与页内结论
不对应、讲稿缺失或复读页面、被追问时没有准备。本 Skill 把"取舍"变成可复核的
显式产物：

1. **报告目标可检查**：`talk_contract.json` 给出 goal、audience、duration、
   slides_target、talk_type 与 5 条 checkable goals。
2. **听众模型**：`audience_model.json` 给出先验知识、关注点、可能质疑、
   背景铺垫比例与术语策略。
3. **叙事顺序**：`narrative_plan.json` 给出章节页数与逐页秒数；先问题与空白，
   再方法、结果、边界、结论，方法细节先于结果证据被裁。
4. **每页一个主张**：`claim_ledger.json` 中每条主张都有来源（doc/page/quote）、
   类型与证据强度（strong / moderate / weak / stated_limit / not_stated）。
5. **取舍可复核**：`selection_audit.json` 记录未上页的候选项及理由
   （时间预算、听众不需要、证据较弱、移入备用页等）。
6. **问答准备**：`qa_bank.json` 预测机制、数据、对照、局限、创新性等问题；
   每个回答有证据定位或明确写"材料未说明"；配套独立 `backup/deck.pptx` 备用页。
7. **可编辑与可导出**：`deck.pptx` 保留模板母版/版式/主题/尺寸；输出
   `deck.pdf` 与逐页 PNG；起始稿模式在原稿上编辑并给出 `deck_diff.json`。
8. **可核验**：`evidence_map.json`、`checks.json`、`render_qa.json`、
   `consistency_report.json`、`versions/`、`manifest.json`、`result.json`。

## 二、如何执行（评测侧）

评测器把本目录安装到 `/skills/weekly-skill`，对每个固定案例运行：

```bash
python3 /skills/weekly-skill/scripts/run_case.py \
  --input /input --work /app/work --out /app/output --stage all \
  --reason "audience-first plan from the supplied case"
```

`--stage all` 依次完成：清单 → 源文本/图抽取 → 模板/起始稿审计 → 抽取式提纲 →
**talk plan（契约/听众/叙事/主张账本/取舍审计/问答库/备用页）** →
stage + backup spec → 构建 → 导出 QA → 证据与计划校验 → 版本快照 →
`result.json`。时间预算紧张时这一条命令即可产出可用、可追溯的演示文稿；
有额外模型轮次时，按 `SKILL.md` 的 review 流程修改 `deck_spec.json` 后重跑。

## 三、交付物结构

- `SKILL.md`：Agent 视角的用途、输入输出、快速开始、证据规则、异常处理、自检清单。
- `README.md`：人读的依赖、安装、调用、输出、方法、边界。
- `scripts/`：`plan_talk.py`（内容组织核心）、`run_case.py`（编排器）、
  源抽取、图抽取、提纲、spec、构建、渲染 QA、校验、模板审计、编辑、版本、finalize。
- `schema/deck_spec.schema.json`：页级 spec 的 JSON Schema。
- `examples/`：**合成示例**（`SYNTHETIC EXAMPLE ONLY`），仅示意接口与输出形状，
  不是正式案例结果、不是评分。
- `tests/run_selftest.py`：合成材料端到端自测（模板/起始稿/短预算）。

## 四、本地验证（合成材料，非官方成绩）

- `python3 tests/run_selftest.py`：通过。合成论文 + 模板 + 起始稿 →
  7 页 stage、7 张预览、0 fail、`status=success`。
- 合成案例矩阵（仅本地）：
  - 10 页答辩模式：10/10 页、7 个备用页、12 个问答、consistency pass、success；
  - 8 页组会 + starting deck：8/8 页、9 个备用页、diff 8 页修改、success；
  - 6 页评审短预算：6/6 页、8 个备用页、success；
  - 9 页中文组会：9/9 页、9 个备用页、consistency pass、success。
- 上述均为**合成自测**，用于验证流程与契约；没有官方固定案例结果，
  不声称任何 benchmark 分数或相对基础 Agent 的量化提升。

## 五、限制与不适用

- 科学判断（主结论选择、实体身份、因果方向）仍由作者/审阅者负责；
  Skill 保证可追溯、一致、可导出，不替代论文精读。
- 扫描 PDF 需 OCR/人工核对；无可用 OCR 时记入 `uncertainty`。
- 材料不足以在不编造内容的前提下填满约定页数时，返回 `partial` 并记录缺口，
  不用占位句或虚构结果凑页。
- 缺字体按渲染器替换并披露；缺 LibreOffice Impress 时使用 PyMuPDF 矢量 PDF
  （文字可抽取、版式近似），渲染器名称写入 `render_report.json`。
- 不负责文献综述、科研绘图生产、学术写作润色，也不运行新实验。

## 六、依赖

Python 3.9+，核心仅标准库。可选：`python-pptx`（模板忠实写入）、
`PyMuPDF`（PDF 抽取与矢量渲染）、`Pillow`、`cairosvg`、LibreOffice/Impress、
`tesseract`、`pdftotext`/`pdftoppm`。缺失时自动降级并在结果中记录。
