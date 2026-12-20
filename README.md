# paper-to-academic-ppt

把科研论文转成**可讲、可核验、可编辑**的学术汇报 PPT 的 Agent Skill。每页一个主张，每条结论回到论文定位符；支持纯模板与起始 deck 编辑，交付可编辑 PPTX、PDF/PNG 预览和页级证据映射。

## 目录

```text
SKILL.md                       # 主工作流程与判断规则
SUBMISSION.md                  # 作品说明
README.md                      # 本文件
GITHUB_URL.txt                 # 公开仓库地址
scripts/
  run_case.py                  # 先写 partial，再原子汇总 result.json
  pdf_text.py                  # PDF → 文本块与图片清单
  deck.py                      # inspect/build/check/evidence；模板与起始 deck
  ooxml.py                     # 无 python-pptx、无模板时的 OOXML 回退
  render.py                    # Office→PDF→PNG；明确标注的 spec 诊断预览
  evidence.py                  # 引语与定位符逐字核验
  quality.py                   # 页数、证据、备注、图表引用与时长检查
  contract.py                  # 案例契约与产物路径校验
  gain_report.py               # 可选的基线增益量化
templates/                     # deck/result schema 与论证提纲
examples/README.md             # 合成最小示例
```

## 依赖与降级

- 所有检查器使用 Python 3.10+ 标准库。
- `deck.py` 主路径需要 `python-pptx`；处理模板或起始 deck 时必须可用。无模板且缺少该依赖时使用 `ooxml.py` 回退。
- 图片尺寸在主路径使用 Pillow（`python-pptx` 的依赖），OOXML 回退可直接读取 PNG/JPEG 尺寸。
- Office 导出需要 `soffice`/`libreoffice`，PNG 转换需要 `pdftoppm` 或 `mutool`。`render.py preview` 的 PDF/PNG 诊断预览另需 Matplotlib；它不是 PPTX 的 Office 验收。
- PDF 深度抽取可按环境选用 PyMuPDF/pdfplumber/pypdf；不要为使用 Skill 强行联网安装依赖。

## 最小流程

```bash
SKILL_DIR=/skills/weekly-skill
python3 "$SKILL_DIR/scripts/run_case.py" init --case /input/case.json
python3 "$SKILL_DIR/scripts/pdf_text.py" extract /input/paper.pdf \
  -o /app/work/blocks.json --text /app/work/paper.txt
# agent 根据论文与契约编写 /app/work/deck.json
python3 "$SKILL_DIR/scripts/deck.py" build /app/work/deck.json \
  -o /app/output/deck.pptx --template /input/template.pptx \
  --check --report /app/work/build.json
python3 "$SKILL_DIR/scripts/render.py" office /app/output/deck.pptx \
  -o /app/output/preview --png --pdf > /app/work/render.json
```

起始 deck 用 `--start-deck` 替代 `--template`，并在 deck spec 中逐页给出 `op` 和 `target`。完整证据、质量与结果汇总命令见 [SKILL.md](SKILL.md) 和 [examples/README.md](examples/README.md)。

## 可验证行为

- 模板示例页不会混入成品；模板占位符位置与样式继承，起始 deck 不会被盲目追加新页。
- `slide_count` 校验精确页数，`max_pages` 只校验上限；逐页 `seconds` 可核对固定时长。
- 多图等比 contain，表格生成原生可编辑对象；缺图、表格列数不符、空备注和伪造定位符返回非零。
- Office 渲染只接受本次输出，并核对 PPTX/PDF/PNG 页数、哈希和 PDF 字体；陈旧 PDF 不会被选中。
- `result.json` 先落盘 `partial`，最终状态由真实报告决定；无 Office 验收不能标 `ok`。

## 适用边界

适用于论文/研究材料转学术演示，不用于普通摘要、无依据写稿或纯科研绘图。扫描件、加密文件、图片型表格、字体替换和渲染器缺失均须按实际能力降级，不编造科学内容、基线或正式案例结果。
