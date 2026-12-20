# 最小调用示例

> 以下输入与数值均为合成示意，不是正式案例结果。

## 输入

- `/input/case.json`：实际 `case_id`、输出契约、材料路径、听众、语言、精确页数/上限与时长。
- `/input/paper.pdf`：有文字层的合成示例论文。
- 可选 `/input/template.pptx` 或 `/input/starting-deck.pptx`。

## 1. 初始化并建索引

```bash
SKILL_DIR=/skills/weekly-skill
mkdir -p /app/work /app/output
python3 "$SKILL_DIR/scripts/run_case.py" init \
  --case /input/case.json --outdir /app/output --workdir /app/work
python3 "$SKILL_DIR/scripts/pdf_text.py" extract /input/paper.pdf \
  -o /app/work/blocks.json --text /app/work/paper.txt
```

## 2. 合成 deck spec

```json
{
  "meta": {"title": "示例汇报", "language": "zh", "slide_count": 2, "duration_min": 2},
  "slides": [
    {"id": "s1", "kind": "title", "title": "合成示例：方法 B 提高测试指标。",
     "subtitle": "仅用于接口演示", "seconds": 30},
    {"id": "s2", "kind": "result", "title": "方法 B 在合成数据中提高 12.5%。",
     "bullets": ["合成条件 C 下，指标由 80.0% 变为 90.0%（Fig.1）。"],
     "notes": "先交代这是合成数据，再说明相对变化；不把该数值外推到真实任务。",
     "seconds": 90,
     "source": {"locator": "p1b1", "page": 1,
                "quote": "Under condition C, method B improves the metric by 12.5%."}}
  ]
}
```

实际任务必须由 agent 根据论文填写，不能复用上述数值。

## 3. 构建与渲染

```bash
# 纯模板：先 inspect，再 build；模板示例页会移除
python3 "$SKILL_DIR/scripts/deck.py" inspect /input/template.pptx \
  > /app/work/template_inspect.json
python3 "$SKILL_DIR/scripts/deck.py" build /app/work/deck.json \
  -o /app/output/deck.pptx --template /input/template.pptx \
  --check --report /app/work/build.json

# 起始 deck 应改用 --start-deck，并在每页设置 keep/edit/replace/insert/delete 与 target
python3 "$SKILL_DIR/scripts/render.py" office /app/output/deck.pptx \
  -o /app/output/preview --png --pdf > /app/work/render.json
```

任一命令返回非零时先读报告，不继续假装成功。无 Office 时可生成 `render.py preview` 的诊断 PDF/PNG，但最终只能是 `partial`。

## 4. 证据、质量与结果汇总

```bash
python3 "$SKILL_DIR/scripts/deck.py" evidence /app/work/deck.json \
  --map-out /app/work/content_map.json --quotes-out /app/work/quotes.json
python3 "$SKILL_DIR/scripts/quality.py" check /app/work/deck.json /app/work/paper.txt \
  --blocks /app/work/blocks.json --json --out /app/work/quality.json
python3 "$SKILL_DIR/scripts/evidence.py" verify /app/work/blocks.json /app/work/quotes.json \
  --out /app/work/evidence.json
python3 "$SKILL_DIR/scripts/run_case.py" finalize \
  --case /input/case.json --deck /app/work/deck.json --pptx /app/output/deck.pptx \
  --build-report /app/work/build.json --render-report /app/work/render.json \
  --quality-report /app/work/quality.json --evidence-report /app/work/evidence.json \
  --outdir /app/output --workdir /app/work
python3 "$SKILL_DIR/scripts/contract.py" check /app/output/result.json \
  --case /input/case.json --normalize
```

产物包括可编辑 `deck.pptx`、当前 PPTX 的 PDF/逐页 PNG、`result.json` 及工作目录中的构建/渲染/证据/质量报告。页数不一致、证据未命中或 Office 未验收时，状态如实降级。
