# paper-to-academic-ppt

把科研论文转成**可讲、可核验、可编辑**的学术汇报 PPT 的 Agent Skill。核心原则：**每一页一个主张，每一条结论回到论文定位符，交付可编辑源文件 + 真实渲染预览。**

## 目录结构

```text
.
├── SKILL.md                 # Skill 主文档（frontmatter + 完整工作流程）
├── SUBMISSION.md            # 作品说明（好任务/好作品/好效果）
├── README.md                # 本文件
├── GITHUB_URL.txt           # GitHub 公开链接
├── scripts/                 # 纯标准库 Python 脚本（Python 3.10+）
│   ├── case.py              # 案例契约读取（case_id/output_contract/材料/模板/约束 + stub）
│   ├── contract.py          # result.json 契约校验（check / stub）
│   ├── pdf_text.py          # PDF → 文本块(带 p<页>b<块>) + 图片清单 + 图表提取(figures)
│   ├── deck.py              # deck.json → 可编辑 .pptx（python-pptx 优先，ooxml 兜底）
│   ├── ooxml.py             # 无依赖 PPTX 生成器（zipfile + XML，CJK 字体自动探测）
│   ├── render.py            # soffice→PDF→PNG；或 deck.json→SVG 兜底
│   ├── evidence.py          # 引语逐字核验
│   ├── quality.py           # deck 级合规实测（页数/字数/图号对应/标题结论句/溢出估算）
│   └── gain_report.py       # 增益量化（契约缺项/定位符覆盖/引语命中/诚实标注/编造风险）
├── templates/
│   ├── deck_spec.schema.json  # 页级大纲 schema
│   ├── result_schema.json     # result.json 默认契约 schema
│   └── outline_template.md    # 论证主线提取模板
└── examples/README.md         # 最小调用示例（示意，非正式结果）
```

## 依赖

- **必需**：Python 3.10+ 标准库。全部脚本仅标准库即可运行。
- **可选（有则更好，无则自动降级并在输出说明）**：`python-pptx`（模板占位符填充）、`pymupdf`/`pdfplumber`/`pypdf`（更细抽取）、`soffice`（office→PDF）、`pdftoppm`/`mutool`（PDF→PNG）、`rsvg-convert`/`inkscape`/`cairosvg`（SVG 光栅化）、`qpdf`（解密）。
- 安装（环境可联网时）：`pip3 install --break-system-packages python-pptx pymupdf pdfplumber`。

## 使用（运行时）

评测环境输入在 `/input/`，Skill 装在 `/skills/weekly-skill`，工作目录 `/app/work`，最终产物 `/app/output`。完整流程见 `SKILL.md` 与 `examples/README.md`：

```bash
SKILL_DIR=/skills/weekly-skill
python3 "$SKILL_DIR/scripts/case.py" read /input/case.json          # 读契约（case_id/字段/约束）
python3 "$SKILL_DIR/scripts/pdf_text.py" extract /input/paper.pdf -o /app/work/blocks.json --text /app/work/paper.txt
python3 "$SKILL_DIR/scripts/pdf_text.py" figures /input/paper.pdf -o /app/work/figures   # 提图/提表
# （agent 写 /app/work/deck.json）
python3 "$SKILL_DIR/scripts/deck.py" build /app/work/deck.json -o /app/output/deck.pptx --notes --check
python3 "$SKILL_DIR/scripts/render.py" office /app/output/deck.pptx -o /app/output/preview --png --pdf
# （agent 写 /app/output/result.json）
python3 "$SKILL_DIR/scripts/contract.py" check /app/output/result.json --normalize
python3 "$SKILL_DIR/scripts/quality.py" check /app/work/deck.json /app/work/paper.txt
```

## 适用与限制

- **适用**：有文字层（或可 OCR）的科研论文 PDF/文本；有/无模板均可；中英论文均可（输出语言跟随案例要求，默认中文）。
- **限制**：不负责论文精读结论的生成、科研绘图美化与学术写作润色；扫描件/加密/图片型表格/字体缺失需按 SKILL.md 第 11 节降级并如实标注。
- **诚实规则**：未报告写 `not_reported`、无法判断写 `unable`、冲突写 `conflict` 并给两处原文；缺失不补 0、不补默认值、不用模型记忆补正文。

## 维护信息

- 版本约束：脚本全部 Python 3.10+ 标准库，无第三方强依赖；OOXML 输出目标 Office 2007+ 可读，LibreOffice 可渲染。
- 自查方法：`contract.py check`（契约缺项清零）、`evidence.py verify`（引语命中）、`quality.py check`（版面实测）、`ls /app/output`（产物真实存在）。
- 失败处理：见 SKILL.md 第 11 节异常降级表；任何降级路径都会写入 `exceptions`。
