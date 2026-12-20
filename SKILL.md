---
name: paper-to-academic-ppt
description: >
  把科研论文或研究材料（PDF/文本）转成可讲、可核验、可编辑的学术汇报 PPT。适用于「论文转学术 PPT」、文献汇报、组会 PPT、答辩 PPT、paper to slides：提取论证主线，设计页级主张与图表引用，按模板或起始 deck 生成可编辑演示与讲稿备注，并保留逐页证据定位和渲染核验。不用于普通论文摘要、纯科研绘图或无材料依据的自动写稿。
---

# 论文转学术 PPT（作者型 Skill）

本 Skill 是**作者型流程**：agent 读材料、做判断、写科学内容；`scripts/` 负责确定性生成、渲染与机检。
核心承诺：**每页一个主张，每条结论回到论文定位符，交付可编辑源文件 + 可核验的 PDF/PNG 预览。**

## 0. 先读案例契约并落盘部分结果

评测环境输入在 `/input/`，Skill 在 `/skills/weekly-skill`，工作目录 `/app/work`，最终产物 `/app/output`。

```bash
SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}
mkdir -p /app/work /app/output
ls -la /input/ /app/work
python3 - <<'PY'
import json, pathlib
p = pathlib.Path('/input/case.json')
print(p.read_text(encoding='utf-8')[:5000] if p.is_file() else 'NO /input/case.json')
PY
python3 "$SKILL_DIR/scripts/run_case.py" init \
  --case /input/case.json --outdir /app/output --workdir /app/work
```

- `case_id` 逐字复制；读不到就报 `input_error`，不自行编号。
- `output_contract`、状态枚举、材料路径、模板/起始 deck、听众、语言、**精确页数或页数上限**、时长均以案例为准。
- 材料路径以实际文件为准；契约与本 Skill 冲突时遵循契约，并记录差异。
- `run_case.py init` 先写诚实的 `partial`，后续原子更新并在 `/app/work/result.prev.json` 留上一版。任何中断都应保留真实部分结果，而非空壳成功。

## 1. 学术 PPT 是论证重组，不是论文缩略版

1. 主线与论文贡献一致：问题→缺口→方法→关键结果→结论→局限，不按章节顺序搬运。
2. 每页只表达一个主张，标题写成完整结论句；正文只保留支撑该主张的最少素材。
3. 数值、单位、条件、方法名与论文一致；每页内容可回溯到图/表/页块/章节。
4. 区分作者结果、他人结果、示意图与实验数据；不把示意图当实验证据。

## 2. 建索引，再提取论证主线

```bash
python3 "$SKILL_DIR/scripts/pdf_text.py" extract <论文文件> \
  -o /app/work/blocks.json --text /app/work/paper.txt
```

- `blocks.json` 提供 `p<页>b<块>` 定位符；大材料按需取块，不整篇塞入上下文。
- 写 `/app/work/outline.json`：`question`、`gap`、`method`、`results`、`conclusion`、`limitations`。
- 结果项保留原文数值、单位、实验条件和定位符；主结论上页，支撑细节进备注或备用页。
- 论文未报告的信息写 `not_reported`；冲突写 `conflict` 并保留两处原文，不补默认值。

## 3. 页级设计与模板检查

按听众、时长和案例页数设计 `/app/work/deck.json`，schema 见 `templates/deck_spec.schema.json`。

- 精确页数写 `meta.slide_count`；只有上限才写 `meta.max_pages`。固定时长时为每页写 `seconds`，总和须接近目标。
- `title` 为结论句；`bullets` ≤5 条、每条 ≤2 行；结果页含数值、条件、单位和图/表引用。
- `source` 写 `locator` + 逐字 `quote` + 论文页码；一页有多个独立关键论断时用 `claims` 分别定位。
- `notes` 写讲稿；`image`/`images` 与 `table` 只放本页必需证据。
- 先用 `deck.py inspect` 读取实际母版、layout、占位符与原页，不猜模板结构：

```bash
python3 "$SKILL_DIR/scripts/deck.py" inspect <模板或起始deck.pptx> \
  > /app/work/template_inspect.json
```

**纯模板**只提供 master/layout/theme，可放 `meta.template` 或命令行 `--template`；生成器移除模板示例页，按页型选择 layout，并继承其占位符样式。
**起始 deck**需要编辑/适配，放 `meta.starting_deck` 或用 `--start-deck`；逐页明确操作：

- `keep`：保留 `target` 原页，不重写；
- `edit`：只更新给出的字段，保留原 layout/master；
- `replace`：清空原页正文内容后重建，保留 layout/master 与页脚占位符；
- `insert`：新增页并用 `after` 指定位置；
- `delete`：删除 `target` 页。

`target` 是起始 deck 的 1 基页码。最终页数必须再次核对，不能把新页盲目追加到原 deck 后面。

## 4. 图表提取与证据保留

- 只提取本页实际需要的图/表，不重画论文数值；保留编号、图注、坐标轴、单位、色标和统计量。
- 可用 `pdf_text.py images` 查看嵌入图片；需要矢量图或整页裁切时，仅对相关页用 `pdftoppm`/`pdfimages`/PDF 裁剪工具。不要为每篇论文强制整册渲染，避免耗尽时间。
- 多图用 `images` 数组，生成器做网格和等比 contain；表格用 `headers`/`rows` 生成原生可编辑表格，大表先提炼或拆页。
- 图片缺失、无法辨认或只是图片型表格时如实标记；不手造行列，不用相近图替代。

## 5. 版面与字体

- 模板模式不覆盖模板标题颜色、字号和母版装饰；无模板时才使用 `meta.font`/`PPT_FONT` 或生成器默认样式。
- 长标题先压缩论断，不依赖自动缩字硬塞；一页文字过多时删 bullet 或拆页。
- 正文、图片、表格和来源标签必须留在页面边界内；图片不能只限制高度而横向溢出。
- 导出后记录实际 PDF 字体；字体替换影响版面时降级并在 `exceptions` 说明。

## 6. 讲稿备注

每个内容页写口语讲稿，补充页面没有的过渡、强调、适用条件、局限和可能追问，不复读 bullets。按 `seconds` 控制长度，所有页时长之和与案例目标一致。
`deck.py` 会把 `source.locator`、页码、原文和 `uncertainty` 追加到 PPT 讲稿备注；这不替代 agent 写 `notes`。备注默认开启，`--no-notes` 仅在契约明确允许时使用。

## 7. 生成、重开检查与真实渲染

纯模板/新建：

```bash
python3 "$SKILL_DIR/scripts/deck.py" build /app/work/deck.json \
  -o /app/output/deck.pptx --template <模板pptx> \
  --check --report /app/work/build.json
```

起始 deck 改用 `--start-deck <起始pptx>`；无模板时省略两个参数。备注无需额外 `--notes`。

```bash
python3 "$SKILL_DIR/scripts/render.py" office /app/output/deck.pptx \
  -o /app/output/preview --png --pdf > /app/work/render.json
```

- 主路径使用 `python-pptx`；模板/起始 deck 必须走主路径。无 `python-pptx` 且无模板时才可完整使用 OOXML 回退；提供模板却未应用时必须 `partial`。
- `build --check` 检查 PPTX 包结构、slideLayout 关系、形状 ID、页数、标题、图片、原生表格、备注与页面边界；失败返回非零。
- Office 渲染只接受本次 `soffice` 产生的同名 PDF，并核对 PPTX/PDF/PNG 页数与输入哈希；不挑选目录中的旧 PDF。
- `soffice` 不可用时可运行 `render.py preview` 生成 **deck spec 诊断 PDF/PNG**，但它不证明 PPTX 的 Office 版面已验收，`status` 必须为 `partial`。
- 逐页 PNG 仍须人工/视觉抽检，尤其检查文字溢出、遮挡、图注与模板页脚。

## 8. 生成证据映射与唯一主结果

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
```

默认主字段：`case_id`、`status`、`editable_source`、`export_artifact`、`content_map`、`compliance_checks`、`exceptions`，并保留 `uncertainties`、`change_log`、`limitations`、`metadata`；案例有额外字段时按契约补齐。
`content_map` 与引语清单直接来自同一 deck spec，避免 PPT 与映射漂移。`run_case.py` 汇总实测页数、字体、哈希、证据命中和异常；若存在 `/app/outputs`，镜像 `result.json`。

## 9. 最终机检，不吞错

```bash
python3 "$SKILL_DIR/scripts/contract.py" check /app/output/result.json \
  --case /input/case.json --normalize
ls -la /app/output /app/output/preview
```

- 不使用 `|| true` 隐藏失败。每条 problem 要么修复，要么写入 `exceptions` 并降级。
- 错误定位符即使在其他页找到原文，也返回 `locator_mismatch`，不能算证据通过。
- `ok` 要求可编辑 PPTX、真实 PDF/PNG、非空证据映射、Office 页数核验通过且无关键异常；否则 `partial`。
- 声称存在的文件必须真实、非空且路径相对 `result.json` 可解析。

## 10. 时间与请求预算

硬约束：64 次模型请求、900 秒、单次回答 ≤16384 tokens。

- 读契约、初始化与建索引 ≤5%。
- 主线和 deck spec ≤55%；提图只针对入选页面。
- 第一版完整 `result.json` ≤70%（约 10 分钟），允许诚实 `partial`。
- 剩余时间修证据、页数、模板与渲染问题；每次更新由 `run_case.py` 原子写回并备份。
- 只有当一次调用能把未知/失败字段变成有证据的值时才继续，否则记录限制并交付。

## 11. 异常与降级

| 情况 | 处置 |
|-|-|
| 扫描件/无文字层 | 记 `no_text_layer`，报告可读页；可用 OCR，但不凭记忆补正文 |
| 加密/权限受限 | 记 `encrypted`，可试 `qpdf --decrypt`，失败报 `unable` |
| 图片型表格 | 标 `image_table`，不手造数据 |
| 乱码/私有编码 | 标 `garbled_font`，给页码和原始片段，不猜字 |
| 缺 `python-pptx` | 无模板时用 OOXML 回退；有模板/起始 deck 时保留部分产物并 `partial` |
| 缺 `soffice` | 可给 spec 诊断 PDF/PNG，但 `office_verified=false` 且 `partial` |
| 模板示例页/固定页数冲突 | 清示例页或按 `op/target` 编辑后重算页数，不盲目追加 |
| 材料与标签不符 | 以实际文件内容为准，记录差异 |

## 12. 可选增益记录

只有同案例存在可比的无 Skill 基线时才运行 `gain_report.py`；否则只报本 Skill 绝对指标并在 `limitations` 说明对照条件不满足。不得编造基线或正式案例分数。

## 13. 最小示例（合成，不是正式案例结果）

```bash
python3 "$SKILL_DIR/scripts/run_case.py" init --case /input/case.json
python3 "$SKILL_DIR/scripts/deck.py" build /app/work/deck.json \
  -o /app/output/deck.pptx --check --report /app/work/build.json
python3 "$SKILL_DIR/scripts/render.py" office /app/output/deck.pptx \
  -o /app/output/preview --png --pdf > /app/work/render.json
```

示例 deck 至少包含一个标题页和一个带 `notes`、`source.locator`、`source.quote` 的内容页；固定页数写 `meta.slide_count`。

## 14. 交付前自查

- [ ] 每页一个结论，主线与论文贡献一致，数值/单位/图表编号准确
- [ ] 精确页数或上限满足契约；固定时长的逐页 `seconds` 合计合理
- [ ] 模板示例页已移除；起始 deck 的保留/编辑/插入/删除与 `op/target` 一致
- [ ] 内容页有非复读讲稿、证据定位与逐字引语；`content_map` 覆盖关键论断
- [ ] PPTX 可重开，图片/表格/文本可编辑且形状不越界
- [ ] PDF/PNG 来自当前 PPTX，三者页数一致；诊断预览未被冒充为 Office 验收
- [ ] `result.json` 字段完整，`case_id` 正确，状态与异常一致，所有引用文件存在
- [ ] 无凭证、预备答案、缓存或二进制资源写入 Skill 提交包
