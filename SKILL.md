---
name: paper-to-academic-ppt
description: >
  把科研论文或研究材料（PDF/文本）转成可讲、可核验、可编辑的学术汇报 PPT。适用于「论文转学术 PPT」、文献汇报、组会 PPT、答辩 PPT、paper to slides：按听众、时长和页数约束组织论证主线，复用实际模板或编辑起始 deck，保留图表与逐页证据定位，生成非复读讲稿并检查真实渲染。不用于普通论文摘要、纯科研绘图或无材料依据的自动写稿。
---

# 论文转学术 PPT

Agent 负责科学判断与文字作者工作；脚本负责输入解析、确定性检查、PPTX 构建、渲染和结果封装。主流程只有三个命令：

```text
pipeline.py prepare → pipeline.py draft → Agent 审阅并改写 deck.json → pipeline.py finish
```

不要为了“完整”另跑一套旧命令，也不要把 scaffold 占位符直接构建成成品。`draft` 用逐字原文填满每一页，保证存在一份能通过全部审计的底线；Agent 的工作是把它改写成更好的学术汇报，而不是从空白页开始猜。

## 1. 准备输入并尽早落盘

评测环境中 Skill 位于 `/skills/weekly-skill`，输入位于 `/input`，工作目录为 `/app/work`，交付目录为 `/app/output`。

```bash
SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}
python3 "$SKILL_DIR/scripts/pipeline.py" prepare \
  --case /input/case.json --input-dir /input \
  --workdir /app/work --outdir /app/output
```

材料角色不明确时，显式添加 `--paper PATH`，并在 `--template PATH` 与 `--start-deck PATH` 中二选一。不要同时指定模板和起始 deck。

`prepare` 会：

- 读取实际 `case.json`、`task.md` 和输入文件，逐字保留真实 `case_id`；缺失时不自行编号。
- 解析听众、语言、时长、精确页数 `slide_count` 与页数上限 `max_pages`。精确页数优先；上限不冒充精确页数。
- 盘点并哈希实际文件，抽取带 `p<页>b<块>` 定位符的 PDF 文本，生成完整 `blocks.json`、`paper.txt` 和排序后的 `evidence_candidates.json`。
- 检查真实 PPTX 的 master/layout/占位符/原页；`.potx` 在工作目录规范化为 PPTX，不覆盖原模板。
- 只渲染有图注/表注的候选页，生成 `assets/assets.json`；不可靠裁剪保留整页并标 `needs_review=true`。
- 初始化诚实的 `partial` 结果，按约束生成精确页数的 `deck.json` scaffold，写 `manifest.json` 与 `AUTHORING.md`。

成功后先读 `AUTHORING.md`、`manifest.json` 和 `evidence_candidates.json`，再按需要回到 `blocks.json`/`paper.txt` 阅读完整上下文。已有 `deck.json` 默认保留；只有明确要丢弃本次作者工作并重建 scaffold 时才用 `--force`。

紧接着生成有据草稿：

```bash
python3 "$SKILL_DIR/scripts/pipeline.py" draft --workdir /app/work
```

`draft` 按页序角色挑选论文文本块：标题与要点均为逐字原文，`source.quote` 与定位符可逐字核验，讲稿按角色给出无数字的讲解提示，并自动挂接同页且已精确裁剪的论文图（`needs_review=false` 的资产）。它只覆盖仍含占位符的 `deck.json`；已有作者内容时写到 `draft.json` 供参考。草稿带有 `meta.draft`，`finish` 会对未审阅草稿给出非阻塞提醒。

## 2. 以作者身份改写 deck.json

草稿是底线而非成品。按下面的规则逐页改写，然后删除 `meta.draft`：

1. 把逐字标题压缩成一句简洁、可独立判断的主张；保留数值、单位和条件的原文写法，不引入证据中没有的数字。
2. 要点只留支撑该主张的最少内容；过长的原文句子拆成短语，数字仍须能在引语中找到。
3. 讲稿补充过渡、强调、适用条件和可能的追问；讲稿中的数字同样需要文本证据、`source.transcription` 或 `derivation`。
4. 结果页挂接论文图或表格：从 `assets/assets.json` 选择候选，核对图注、定位符、页码、裁剪框与论文一致后再把 `needs_review` 设为 `false`；能查看图片时还应目检裁剪。无法确认的资产不要使用。
5. 证据薄弱或结论有条件时写 `uncertainty`；论文未报告的信息写 `not_reported`。

字段以 `templates/deck_spec.schema.json` 为准。科学内容必须来自当前材料，不能复用示例数值或根据领域常识补齐。

### 2.1 论证结构

- 保留 scaffold 的页序角色和 `seconds`，除非案例要求有充分理由的调整。角色依次覆盖问题、方法、结果、讨论、局限与结论；结果页优先分配时间。
- 每页一个可独立判断的主张，`title` 写结论句，不写“结果分析”一类栏目名。正文只保留支撑该主张的最少素材。
- 按论文贡献组织叙事，不按章节顺序压缩全文。区分本文结果、他人结果、示意图和实验数据。
- 未报告的信息写 `not_reported`；证据冲突写 `conflict` 并保留两处来源，不补默认值。
- `bullets` 通常不超过 5 条，每条不超过 2 行。内容过密时先改写或减少支撑点；精确页数不允许时用其他页承担细节，而不是增加页面。

### 2.2 证据与数值

每个非标题内容页必须有：

- 非空 `source.locator`，优先使用 `blocks.json` 的真实定位符；
- 与定位符一致的逐字 `source.quote` 和论文页码 `source.page`；
- 非复读正文的 `notes`，补充过渡、强调、适用条件、局限或可能追问。

一页有多个独立关键论断时，用 `claims` 分别写 `text/locator/quote/page`。引用错误定位符时，即使文字在别页出现也不能算通过。

页面、讲稿、论断和原生表格中的每个数值都必须可核验：

1. 文本层已有数值：确保它出现在所链接的原文块或引语中，保留单位、条件和有效位数。
2. 数值仅存在于图内：逐字写入 `source.transcription`，明确其为视觉转录，不伪造 PDF 文本引语。
3. 数值由已有数值计算：填写 `derivation.expression`，仅使用 `+ - * /`、括号和已有证据支持的常数。禁止使用 `eval` 或不受支持的函数。

封面型号、年份不冒充实验结果；正文中的公式编号、图表编号和页码引用也不会被当成实验数值。

### 2.3 图表与资产

- `assets/assets.json` 中只是候选。选用时把对象复制到 `image` 或 `images`，保留 `asset_id/locator/caption/crop_box`。
- 核对裁剪框、图注、坐标轴文字、单位和色标与论文一致后，才把 `needs_review` 改为 `false`；运行环境能查看图片时必须目检裁剪。不能确认时替换资产或保留诚实限制，不得为了通过检查直接清除标记。
- 多图使用 `images`；表格数据确有多条文字证据时使用原生 `table.headers/rows`。图片型表格不得凭空转录成数据表。
- 只选本页必要图表，不整册渲染，不重画论文数据。布局由 `layout.py` 按实际图片纵横比、表格行数和文字密度选择：宽图优先上下排，高图优先左右排，多图网格和原生表格均保持页面边界。

### 2.4 模板与起始 deck

- 纯模板只提供 master/layout/theme。生成器移除示例页，继承标题占位符的位置和样式，不覆盖模板标题颜色与字号。
- 起始 deck 必须保留 scaffold 中的 `op/target`：`keep/edit/replace/insert/delete`。`target` 是原 deck 的 1 基页码；插入页用 `after`，最终页数按所有操作后的结果计算。
- 不盲目把新页追加到原 deck 后面，不为满足页数而保留无关示例页。

## 3. 一次性完成审计、构建和交付

作者完成后运行：

```bash
python3 "$SKILL_DIR/scripts/pipeline.py" finish \
  --case /input/case.json --workdir /app/work --outdir /app/output \
  --diagnostic
```

`finish` 的顺序固定：

1. 运行科学内容审计和兼容性质量检查：占位符、空内容、备注、来源、引语定位、数值、派生计算、页数与时长。
2. 从同一份 `deck.json` 生成 `content_map.json` 和 `quotes.json`；映射同时记录关键论断、实际图片资产与原生表格。
3. 构建 `/app/output/deck.pptx`，重开检查 PPTX 包、slideLayout 关系、形状 ID、标题、图片、表格、备注、页数和页面边界。
4. 逐字验证引语；使用当前 PPTX 真实导出 PDF/逐页 PNG，核对输入哈希、三者页数、PDF 字体和渲染器版本。
5. 汇总 `result.json` 的全部案例契约字段，检查路径与状态；存在 `/app/outputs` 时镜像结果。

真实渲染优先使用 `soffice/libreoffice`；Windows 无 soffice 时可使用本机 PowerPoint COM。只有真实 PPTX 渲染成功才设置 `office_verified=true`。`--diagnostic` 仅在真实 Office 失败时生成明确标注的 spec 诊断预览，不能据此声明 Office 验收通过。

### 返回码与修复

- 返回 0：契约、可编辑 PPTX、证据和真实渲染均通过，`status=ok`。
- 返回非零：读取标准输出中的 `repair_plan` 和对应报告，按页修复后重跑 `finish`。不要用 `|| true` 吞错。
- 若科学审计失败，先修 `deck.json`，不要继续渲染占位符。
- 若只剩渲染器缺失/失败且时间不足，保留已生成的可编辑 PPTX 和诊断件，`status=partial`，在 `exceptions/limitations` 写明限制；不要反复重试同一后端。
- 失败重跑不会沿用旧预览冒充当前结果。运行时产物独立保留，即使结果 JSON 尚未完全通过。

## 4. 依赖与降级

核心准备和检查使用 Python 3.10+ 标准库；按实际环境使用已有后端，不为运行 Skill 擅自联网安装。

| 情况 | 处置 |
|-|-|
| 无 `python-pptx`，无模板/起始 deck | 使用 OOXML 回退，仍检查包结构与页数 |
| 无 `python-pptx`，但有模板/起始 deck | 不声称模板已应用；保留部分产物并 `partial` |
| 无 PyMuPDF，但有 `pdftoppm` | 仅候选页整页渲染，资产标 `needs_review=true` |
| 无文字层/加密/乱码 | 分别记录 `no_text_layer/encrypted/garbled_font`；可用已有 OCR/解密工具，失败不猜正文 |
| 无 soffice/PowerPoint | 可生成 spec 诊断 PDF/PNG；`office_verified=false`、`status=partial` |
| 字体替换或形状风险 | 读 PDF 字体与逐页 PNG；影响版面时修复或降级，不隐藏警告 |
| 页数、图号、引语或数值不符 | 返回非零并生成页级修复项，不以说明文字替代修正 |

## 5. 时间与请求预算

硬约束为 64 次模型请求、900 秒、单次回答不超过 16384 tokens。

- 准备、索引与草稿由脚本一次完成，不消耗模型请求；作者工作重点阅读候选证据及必要上下文，不整篇反复装入上下文。
- 先快速通读草稿并完成第一轮改写，约 70% 时间前完成第一次 `finish`，保证可编辑文件和诚实结果落盘。
- 后续只修报告中的具体页和具体字段；重复运行必须解决未知或失败项，否则记录限制并交付。

## 6. 最终自查

- [ ] 草稿已逐页改写并删除 `meta.draft`；主线与论文贡献一致，每页一个结论，听众、语言、页数和时长满足案例。
- [ ] 数值、单位、方法名、图表编号与证据一致；文本、视觉转录和派生计算没有混用。
- [ ] 内容页有非复读讲稿、真实定位符和逐字引语；关键论断与图表资产均进入证据映射。
- [ ] 模板示例页已移除；起始 deck 的 `op/target` 与最终页数一致。
- [ ] PPTX 可重开，图片等比、表格原生可编辑、形状不越界；逐页 PNG 已检查文字溢出与遮挡。
- [ ] PDF/PNG 来自当前 PPTX；诊断预览未冒充 Office 验收。
- [ ] `result.json` 的 `case_id`、状态、异常、不确定性和文件路径真实一致。
- [ ] Skill 包内没有凭证、缓存、预备答案、二进制成品或正式案例输出。
