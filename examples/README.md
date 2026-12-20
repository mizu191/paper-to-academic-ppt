# 最小调用示例

> 以下全部为**示意输入/输出**，用于说明接口与完整使用流程，不含任何正式案例结果，也不冒充正式结果。

## 输入

- `/input/case.json`：案例契约（含 `case_id`、`output_contract`、材料路径、模板、听众/时长/页数上限、语言）。
- 论文 PDF：从 `case.json` 指明的材料路径读取实际文件。

## 调用方式（评测环境）

```bash
SKILL_DIR=/skills/weekly-skill
mkdir -p /app/work /app/output

# 1) 读契约（case_id 逐字复制；字段/枚举/约束以契约为准）
python3 "$SKILL_DIR/scripts/case.py" read /input/case.json

# 2) 建索引：论文 → 文本块（带 p<页>b<块> 定位符）
python3 "$SKILL_DIR/scripts/pdf_text.py" extract /input/paper.pdf \
  -o /app/work/blocks.json --text /app/work/paper.txt

# 2b) 提图/提表（内嵌位图 + 整页渲染 + 图注定位）
python3 "$SKILL_DIR/scripts/pdf_text.py" figures /input/paper.pdf -o /app/work/figures

# 3) 生成 deck spec（agent 依据主线填写）
cat > /app/work/deck.json <<'JSON'
{"meta":{"title":"示例汇报","language":"zh"},
 "slides":[
   {"id":"s1","kind":"title","title":"示例标题"},
   {"id":"s2","kind":"content","title":"示例结论句（合成数据）。",
    "bullets":["要点一（示意）","要点二（示意）"],
    "notes":"过渡与强调（示意）",
    "source":{"locator":"example#s2","quote":"示例引语（合成）"}}]}
JSON

# 4) 生成可编辑 pptx + 讲稿备注
python3 "$SKILL_DIR/scripts/deck.py" build /app/work/deck.json \
  -o /app/output/deck.pptx --notes --check

# 5) 渲染预览（真实 PDF/PNG）
python3 "$SKILL_DIR/scripts/render.py" office /app/output/deck.pptx \
  -o /app/output/preview --png --pdf

# 6) 组装并校验 result.json
python3 "$SKILL_DIR/scripts/contract.py" stub --out /app/output/result.json
python3 "$SKILL_DIR/scripts/contract.py" check /app/output/result.json --normalize
```

## 示意输出

- `deck.pptx`：可编辑演示文件（每页可逐页编辑，含讲稿备注）。
- `preview/deck.pdf` + `preview/*.png`：真实渲染预览。
- `result.json`：`case_id` + `status` + `editable_source` + `export_artifact` + `content_map` + `compliance_checks` + `exceptions`（字段以案例契约为准）。

以上均为示例。
