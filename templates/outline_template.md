# 论证主线提取模板（outline.json）

此模板是可选的作者辅助文件；`pipeline.py prepare` 已生成带角色和时长的 `deck.json` 时，不必重复填写。所有字段尽量带论文定位符（`p<页>b<块>` / `Fig.X` / `Table.Y` / 章节）。

```json
{
  "question": { "text": "论文要解决的问题", "locator": "p1b2" },
  "gap": { "text": "现有方法的缺口/研究动机", "locator": "p2b1" },
  "method": { "text": "核心做法（对象/模型/算法/实验设计）", "locator": "p3b1" },
  "results": [
    { "text": "关键结果一（数值+单位+条件逐字）", "evidence": "Fig.2", "locator": "p5b2" },
    { "text": "关键结果二", "evidence": "Table.1", "locator": "p6b1" }
  ],
  "conclusion": { "text": "作者结论", "locator": "p9b1" },
  "limitations": { "text": "局限/假设/适用范围", "locator": "p10b2" }
}
```

## 判断口径

- **主结论 vs 支撑细节**：只有支撑论证链的结论上页；细节进备注或备用页。
- **数值逐字**：单位缺失不补、样本量没写不写、缺失记 `not_reported`。
- **区分示意图与数据**：示意图标注 `schematic`，不得当实验数据展示；他人结果不得当本文结果。

## 页序建议

封面 → 背景与问题 → 缺口/动机 → 方法 → 结果（每项关键结果一页）→ 讨论/局限 → 结论。`slide_count` 是精确约束，`max_pages` 只是上限；只有时长而无精确页数时，scaffold 先按约一页/分钟规划，再按证据密度调整，不能为凑页数复制内容。
