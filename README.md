# paper-to-academic-ppt

把科研论文转成可讲、可核验、可编辑的学术汇报 PPT。Skill 将确定性准备/检查与科学作者工作分开：Agent 只编写页级科学内容，流水线负责约束解析、证据审计、模板/起始 deck 构建、真实渲染和结果契约。

## 两阶段调用

```bash
SKILL_DIR=/skills/weekly-skill

python3 "$SKILL_DIR/scripts/pipeline.py" prepare \
  --case /input/case.json --input-dir /input \
  --workdir /app/work --outdir /app/output

# 逐字有据的自动草稿：每页都有原文标题/要点、可核验引语与角色讲稿
python3 "$SKILL_DIR/scripts/pipeline.py" draft --workdir /app/work

# Agent 以作者身份审阅并改写 /app/work/deck.json，删除 meta.draft

python3 "$SKILL_DIR/scripts/pipeline.py" finish \
  --case /input/case.json --workdir /app/work --outdir /app/output \
  --diagnostic
```

材料角色有歧义时，在 `prepare` 中显式传入 `--paper`；`--template` 与 `--start-deck` 二选一。完整作者规则和异常处理见 [SKILL.md](SKILL.md)，接口示例见 [examples/README.md](examples/README.md)。

## 输出

- `/app/output/deck.pptx`：可编辑演示，含讲稿备注、原生表格、等比图片和模板/起始 deck 结果。
- `/app/output/preview/`：当前 PPTX 的真实 PDF 与逐页 PNG；Office 不可用且指定 `--diagnostic` 时，另给不冒充 Office 验收的 spec 诊断件。
- `/app/output/result.json`：案例原始输出字段、状态、文件路径、页级证据映射、合规检查、异常、不确定性与版本记录。
- `/app/work/`：输入盘点、文本块、证据候选、资产清单、构建/审计/渲染/契约报告和页级修复计划。

## 关键机制

- **约束脚手架与有据草稿**：精确页数、上限、时长、听众和语言进入 `manifest.json`；按论证角色生成页序与逐页秒数。`draft` 用逐字原文填满每一页并自动挂接精确裁剪的论文图，保证存在能通过全部审计的底线，Agent 在其上改写。精确页数优先于上限，区间约束按上界/下界处理。
- **抽取引擎回退**：首选 PDF 引擎返回空文本时自动尝试 pdftotext/pdfplumber/pypdf，避免因单个引擎失败而误报无文字层。
- **页级科学审计**：检查占位符、空内容、非复读备注、来源和逐字引语；区分文本支持、视觉转录 `source.transcription` 与安全 AST 派生计算 `derivation.expression`，不执行 `eval`。
- **选择性资产提取**：只处理图注/表注所在页，限制页数；PyMuPDF 尝试保守裁剪，pdftoppm 提供整页候选。未确认资产保持 `needs_review=true`，不能直接进入成品。
- **内容感知布局**：`layout.py` 根据图片纵横比、数量、表格行数和文字密度选择上下/左右/网格布局；模板标题样式和母版装饰不被硬编码覆盖。
- **模板与起始 deck 分离**：模板示例页会移除并继承 layout；起始 deck 按 `keep/edit/replace/insert/delete` 与 `target/after` 操作，最终页数重新核验。
- **证据与成品同源**：`content_map` 从当前 `deck.json` 生成，同时记录论断、实际图片资产和原生表格，避免 PPT 与映射漂移。
- **状态由报告决定**：先落盘 `partial`，只有可编辑 PPTX、证据契约和真实 PDF/PNG 全部通过才为 `ok`；陈旧预览不能冒充当前渲染。

## 目录

```text
SKILL.md                         # Agent 主工作流程与判断规则
SUBMISSION.md                    # 挑战作品说明
examples/README.md               # 合成最小示例
templates/deck_spec.schema.json  # 页级作者接口
templates/result_schema.json     # 默认结果字段
scripts/pipeline.py              # prepare/finish 主编排
scripts/audit.py                 # 科学内容、引语与数值审计
scripts/assets.py                # 页数受限的图表候选提取
scripts/layout.py                # 内容感知版面规划
scripts/deck.py                  # inspect/build/check/evidence
scripts/render.py                # soffice/PowerPoint→PDF→PNG
scripts/run_case.py              # 原子结果初始化与汇总
scripts/pdf_text.py              # PDF 文本块与定位符
scripts/evidence.py              # 引语定位符复核
scripts/quality.py               # 兼容性质量检查
scripts/contract.py              # 案例输出契约检查
scripts/ooxml.py                 # 无模板时的 OOXML 回退
scripts/gain_report.py           # 有可比基线时的可选增益报告
```

## 依赖

核心准备和检查使用 Python 3.10+ 标准库，按环境选择已有后端：

- `python-pptx`：真实模板与起始 deck 主路径；无模板且缺失时可走 OOXML 回退。
- PyMuPDF/pdfplumber/pypdf 或 `pdftotext`：PDF 文本抽取。
- PyMuPDF 或 `pdftoppm`：图表候选渲染；Pillow 用于图片校验/尺寸。
- `soffice/libreoffice`，或 Windows 本机 PowerPoint COM：真实 PPTX→PDF；`pdftoppm`/`mutool`：PDF→PNG。
- Matplotlib：仅用于明确标注的 spec 诊断预览。

适用边界：不用于普通摘要、无依据写稿或纯科研绘图。扫描件、加密文件、图片型表格、字体替换和渲染器缺失按实际能力降级，不编造科学内容、软件状态、基线或正式案例结果。
