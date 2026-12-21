# 最小调用示例

> 以下输入、论文句子和数值均为合成接口示例，不是正式案例结果，不能复制到实际任务。

## 输入

- `/input/case.json`：真实 `case_id`、输出契约、材料路径、听众、语言、精确页数/上限与时长。
- `/input/paper.pdf`：有文字层的论文。
- 可选 `/input/template.pptx`、`/input/template.potx` 或 `/input/starting-deck.pptx`。

## 1. 准备

```bash
SKILL_DIR=/skills/weekly-skill
python3 "$SKILL_DIR/scripts/pipeline.py" prepare \
  --case /input/case.json --input-dir /input \
  --workdir /app/work --outdir /app/output
```

有多个材料且角色不能自动判定时：

```bash
# 纯模板：使用 --template /input/template.pptx
# 起始 deck：改用 --start-deck /input/starting-deck.pptx，二者不同时传入
python3 "$SKILL_DIR/scripts/pipeline.py" prepare \
  --case /input/case.json --input-dir /input \
  --paper /input/paper.pdf --template /input/template.pptx \
  --workdir /app/work --outdir /app/output
```

随后阅读 `/app/work/AUTHORING.md`、`manifest.json`、`evidence_candidates.json`，并用 `blocks.json`/`paper.txt` 核对完整上下文。

## 2. 生成有据草稿并以作者身份改写

```bash
python3 "$SKILL_DIR/scripts/pipeline.py" draft --workdir /app/work
```

草稿为每页填入逐字原文、可核验引语和角色讲稿，并标记 `meta.draft`。下面的独立合成结构示例说明改写后的目标形态；实际数值必须来自当前论文：

```json
{
  "meta": {"title": "示例汇报", "language": "zh", "slide_count": 2, "duration_min": 2},
  "slides": [
    {
      "id": "s01", "role": "title", "kind": "title",
      "title": "合成示例：方法 B 提高测试指标。",
      "subtitle": "仅用于接口演示", "bullets": [], "seconds": 30
    },
    {
      "id": "s02", "role": "results", "kind": "result",
      "title": "方法 B 在合成条件 C 下提高 12.5%。",
      "bullets": ["合成条件 C 下，指标由 80.0% 变为 90.0%（Fig.1）。"],
      "notes": "先说明这是合成接口数据，再解释相对变化；不要把该结果外推到真实任务。",
      "seconds": 90,
      "source": {
        "locator": "p1b1", "page": 1,
        "quote": "Under condition C, method B improves the metric from 80.0% to 90.0%, a 12.5% relative improvement."
      }
    }
  ]
}
```

实际 scaffold 还包含听众、时长分配和模板/起始 deck 字段。起始 deck 的 `op/target/after` 必须保留。改写完成后删除 `meta.draft`。若使用 `assets/assets.json` 的候选图片，复制其来源字段，并在实际核对裁剪与图注后才设置 `needs_review=false`。

## 3. 审计、构建、渲染与结果

```bash
python3 "$SKILL_DIR/scripts/pipeline.py" finish \
  --case /input/case.json --workdir /app/work --outdir /app/output \
  --diagnostic
```

返回 0 表示契约、证据、PPTX 和真实 Office 渲染均通过。返回非零时读取 `/app/work/repair_plan.json` 及它指向的报告，修复后重跑；不要用 `|| true` 隐藏错误。

产物包括：

- `/app/output/deck.pptx`；
- `/app/output/preview/deck.pdf` 与逐页 PNG（真实 Office 成功时）；
- Office 失败时的 `/app/output/diagnostic/`（明确不算 Office 验收）；
- `/app/output/result.json`；
- `/app/work/audit.json`、`build.json`、`render.json`、`evidence.json`、`contract.json` 等实测报告。

状态保持与证据一致：Office 未验收、材料不可读、模板未应用或关键检查失败时为 `partial`，并在 `exceptions/limitations` 说明具体限制。
