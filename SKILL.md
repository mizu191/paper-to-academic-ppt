---
name: paper-to-academic-ppt
description: >
  把一篇科研论文或研究材料（PDF/文本）转成可讲、可核验、可编辑的学术汇报 PPT。适用于「论文转学术 PPT」类任务：
  从论文提取论证主线（问题—方法—结果—局限），设计页级主张与图表引用，按给定模板生成可编辑演示文件与讲稿备注，
  并为每页保留论文定位符与真实渲染预览。触发词：论文转PPT、文献汇报、组会PPT、答辩PPT、paper to slides。
---

# 论文转学术 PPT（作者型 Skill）

本 Skill 是**作者型流程**：由 agent 读材料、做判断、写结果；`scripts/` 只负责机检与渲染。
核心承诺：**每一页一个主张，每一条结论都回到论文的定位符，交付可编辑源文件 + 真实渲染预览。**

## 0. 第一步永远是读案例契约（禁止跳过）

评测环境里输入在 `/input/`，Skill 安装在 `/skills/weekly-skill`。先确认环境与契约：

```bash
SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}
[ -d "$SKILL_DIR" ] || SKILL_DIR=$(dirname "$(find / -name SKILL.md -not -path '*/node_modules/*' 2>/dev/null | grep -iE 'weekly|skill' | head -1)")
ls -la /input/ 2>/dev/null; ls -la /app/work 2>/dev/null
python3 "$SKILL_DIR/scripts/case.py" read /input/case.json
python3 "$SKILL_DIR/scripts/case.py" list /input/case.json
```

要点：

- `case_id` 必须**逐字**复制进结果，绝不自行编号；读不到就报 `input_error`，不要猜。
- 案例契约（case.json 里的 output_contract / 输出字段 / 状态枚举 / 材料路径 / 模板 / 听众 / 时长 / 页数上限 / 语言）**优先于**本 Skill 的措辞。字段名与枚举值以契约为准。
- 材料路径以实际 `ls` 结果为准；题面提到的文件名可能不存在，读实际文件而非凭标签假设内容。
- 若契约与本 Skill 冲突，以契约为准，并在 `exceptions`/`limitations` 说明差异。

## 1. 总则：学术 PPT 不是论文缩略版

论文是连续叙述，PPT 是页级离散表达。转换是**结构重写**，不是分段粘贴。三条硬标准：

1. **主线与论文贡献一致**：按论证链排序（问题→缺口→方法→关键结果→结论→局限），不按论文章节顺序搬运。
2. **每页证据可回溯**：每页结论挂到论文的图/表/章节/页码定位符，数值、单位、方法名逐字一致。
3. **成品可打开、可放映、可编辑**：源文件可逐页编辑，另有真实渲染的 PDF/PNG 预览可复核。

**每页只允许一个主张**：标题是那个主张的完整结论句（不是名词，如「方法二」）；正文只放支撑它的最少素材。

## 2. 主线提取（先建索引，再取块）

```bash
python3 "$SKILL_DIR/scripts/pdf_text.py" extract <论文文件> -o /app/work/blocks.json --text /app/work/paper.txt
```

- 先产出 `blocks.json`（每页若干块，定位符形如 `p<页>b<块>`）与纯文本，再按需取块；**大材料不要整篇塞进上下文**。
- 抽论证链并写 `/app/work/outline.json`：
  - `question`：要解决的问题（原句/定位符）
  - `gap`：现有方法的缺口或研究动机
  - `method`：核心做法（对象、模型、算法、实验设计）
  - `results`：关键结果，**数值+单位+条件逐字复制**，每条挂图/表/节定位符
  - `conclusion`：作者自己的结论
  - `limitations`：局限、假设、适用范围
- 区分**主结论**与**支撑性细节**：只让主结论上页，细节进备注或备用页。

## 3. 页级设计（写 deck spec）

按听众、时长、页数上限（契约给出）规划页序。经验法则：页数 ≈ 分钟数×1~1.5；超上限就删页，不缩字号硬塞。

每页写进 `/app/work/deck.json`（schema 见 `templates/deck_spec.schema.json`）：

- `title`：结论句（完整主谓宾，能独立读出本页主张）。
- `bullets`：≤5 条、每条 ≤2 行；结果页必须带**数值 + 条件 + 图/表引用**。
- `image`/`table`：从论文提取的真实图/表（见 §4）。
- `notes`：讲稿备注（见 §6）。
- `source`：本页主张的证据定位符与引用原文。

页型建议：封面（题目/来源/汇报人/日期）→ 背景与问题 → 缺口/动机 → 方法（1–2 页）→ 结果（每项关键结果一页）→ 讨论/局限 → 结论 → 备用页。

## 4. 图表引用与证据保留（防张冠李戴）

- 图/表**直接从论文 PDF 提取**，**不重画数值**：
  - `pdf_text.py figures <pdf> -o /app/work/figures` 提取内嵌位图、整页渲染 PNG（供裁取矢量图）、并定位图/表注（`figures.json` 里的 `captions`，含页码与 bbox）。
  - 优先取原图；原图为矢量或无独立位图时，用整页渲染按图注 bbox 裁切。
  - 保留原编号、图注、坐标轴、单位、色标、统计量；`content_map` 里写清 `Fig.X / Table.Y / p<页>b<块>`。
- 示意图（schematic）与实验数据（data）分开标注；**示意图不得当实验数据展示**，他人结果不得当本文结果。
- 每条结果页 `source` 写清：图/表编号 + 页码/定位符 + 被引用原句；正文里引用 `Fig. X` 前先确认 X 真的存在。
- 数值与单位在搬运中**逐字**核对：单位缺失就不补，样本量没写就不写，缺失记 `not_reported`。

## 5. 模板约束与版面适配

- 若契约提供模板（.pptx/.potx），**基于模板填充占位符**，保留母版、标题/页脚、配色与字号层级；不覆盖模板样式。
- 长标题换行/缩写，多图并列用等宽网格，大表拆成关键行或放大关键列。
- 避免文本溢出：16:9 正文区正文一般 ≤120 汉字/页，超过就删 bullet 或拆页；不得依赖自动缩放把字号压到看不清。
- 字体：优先用模板声明的字体；无模板时用 `deck meta.font` 或环境变量 `PPT_FONT` 指定，脚本会自动用 `fc-list` 探测可用中文字体（Noto Sans CJK SC 等），避免 Linux/换机渲染时中文回退崩版；导出后若字体仍被替换，在 `compliance_checks` 记录实际所用字体。

## 6. 讲稿备注（与页面分离，不重复页面文字）

每页 `notes` 写 60–90 秒口语稿（约 180–260 字），内容要**补充页面没有的东西**：过渡句、强调点、被追问时的补充证据与条件/限制。备注里保留证据定位符，便于临场核对。

## 7. 生成可编辑源文件 + 真实预览

```bash
python3 "$SKILL_DIR/scripts/deck.py" build /app/work/deck.json -o /app/output/deck.pptx \
  --template <模板pptx(可选)> --notes --check
python3 "$SKILL_DIR/scripts/render.py" office /app/output/deck.pptx -o /app/output/preview --png --pdf
```

- `deck.py build` 优先用 python-pptx（有模板时必需；缺则 `pip3 install python-pptx`）；无网络且无 python-pptx 时走 `ooxml.py` 无依赖回退；两者都不可用时如实写入 `exceptions`，不得假装成功。
- 渲染：`soffice --headless --convert-to pdf` 后 `pdftoppm -r 150 -png`；soffice 缺失时用 `render.py preview` 从 deck spec 直接出 SVG 兜底，并在 `exceptions` 说明。
- **生成后重开验证**：`deck.py check <pptx>` 确认可打开、可编辑、页数/备注/图片齐全；渲染出的每页 PNG 抽检是否有溢出/遮挡/缺图。

## 8. 组装 result.json（唯一主结果）

契约字段以 case.json 为准；以下为默认 artifact 契约（`contract.py stub` 会生成空模板）：

| 字段 | 要求 |
|-|-|
| `case_id` | 原样复制案例 id |
| `status` | 契约枚举；默认 `ok`/`partial`/`unable`/`input_error` |
| `editable_source` | 可编辑源文件路径 + 格式 + 说明 |
| `export_artifact` | 导出件路径、尺寸、dpi、渲染引擎 |
| `content_map` | 每页关键元素 → 论文定位符（`p<页>b<块>` / `Fig.X` / `Table.Y` / 章节） |
| `compliance_checks` | 每条规则的**实测值**与判定（页数、每页字数、图表编号对应、字体、可打开性），不要写「符合要求」，写数字 |
| `exceptions` | 做不到的、材料缺失、渲染失败，逐条 |
| `uncertainties` | 无法确认/冲突处及两处原文 |
| `change_log` | 增量修改记录 |

写入 `/app/output/result.json`；若存在 `/app/outputs`，同时镜像一份 `/app/outputs/result.json`。

**诚实状态**：未报告写 `not_reported`、无法判断写 `unable`、材料冲突写 `conflict` 并给两处原文；缺失不是 0、不是默认值、不是常识补齐。定位符只能来自真的读过的文件。**result.json 必须是合并后的唯一主结果**，不交阶段性草稿、不交空壳。

## 9. 机检与自检（先跑命令，再改内容）

```bash
python3 "$SKILL_DIR/scripts/contract.py" check /app/output/result.json --normalize
python3 "$SKILL_DIR/scripts/evidence.py" verify /app/work/blocks.json /app/work/quotes.json 2>/dev/null || true
python3 "$SKILL_DIR/scripts/quality.py" check /app/work/deck.json /app/work/paper.txt 2>/dev/null || true
ls -la /app/output 2>/dev/null
```

- `contract.py check` 的 problems 必须清空，notes 逐条回应；`--normalize` 会规范化枚举/缺失字段。
- 每条报错要么修掉，要么写进 `uncertainties`/`exceptions` 并说明原因。
- 声称存在的文件，`ls` 必须真的看得到；预览是磁盘上真实文件，不是「应该有」。

## 10. 时间与请求预算（先保交付，再谈完美）

硬约束：**64 次模型请求、900 秒、单次回答 ≤16384 tokens**。分配：

- 读契约 + 建索引 ≤5%：落盘 `blocks.json`。
- 抽取/设计 ≤55%：`outline.json` + `deck.json`。
- **第一版完整 result.json ≤70%（约 10 分钟）**：契约字段齐全，允许部分字段为 `partial`。
- 剩余时间校对补漏：覆盖写 result.json，保留 `change_log`/`uncertainties` 增量。

规则：每次覆盖 result.json 前备份到 `/app/work/result.prev.json`；值不值得再花一次请求的判据是——这次调用能否让某个字段从 `not_reported`/`partial` 变成有据可查的值；不能就停手写 limitations。单次回答保持简短（≤300 字），能一次 `python3 脚本` 解决就不要拆多轮。

## 11. 异常与降级

| 情况 | 处置 |
|-|-|
| 扫描件/无文字层 | 记 `no_text_layer`，报告可读/不可读页，可用 OCR 工具补，但不得用模型记忆补正文 |
| 加密/权限受限 | 记 `encrypted`，试 `qpdf --decrypt` 后再解析，失败报 `unable` |
| 图片型表格 | `pdf_text.py` 取不到就标 `image_table`，不手造行列 |
| 乱码/私有编码 | 标 `garbled_font`，给页码与原始片段，不猜字 |
| 页眉页脚混入 | 工具标 `furniture` 并排除，抽查 3 页确认 |
| 缺 python-pptx/soffice | 用 `ooxml.py` / `render.py preview` 兜底，并在 `exceptions` 写明路径 |
| 材料与标签不符 | 以文件内容为准，`limitations` 写差异 |

## 12. 增益记录（可测量，不自夸）

评分要求「增益可验证」。当同一案例能拿到**无本 Skill 的基线产出**时，用 `gain_report.py` 量化对比：

```bash
python3 "$SKILL_DIR/scripts/gain_report.py" report --result /app/work/baseline/result.json --blocks /app/work/blocks.json --material /app/work/paper.txt -o /app/work/gain_base.json
python3 "$SKILL_DIR/scripts/gain_report.py" report --result /app/output/result.json   --blocks /app/work/blocks.json --material /app/work/paper.txt -o /app/work/gain_skill.json
python3 "$SKILL_DIR/scripts/gain_report.py" compare /app/work/gain_base.json /app/work/gain_skill.json -o /app/output/gain.json
```

跑不出基线（案例只允许一种条件）时，只报本 Skill 的绝对指标，并在 `limitations` 说明对照条件不满足——**不要编造基线数字**。

## 13. 最小示例（示意，非正式案例结果）

```bash
python3 "$SKILL_DIR/scripts/contract.py" stub --out /app/output/result.json
cat > /app/work/deck.json <<'JSON'
{"meta":{"title":"示例汇报","language":"zh"},
 "slides":[{"id":"s1","kind":"title","title":"示例标题"},
           {"id":"s2","kind":"content","title":"示例结论句（合成数据）",
            "bullets":["要点一（示意）"],"notes":"过渡与强调（示意）",
            "source":{"locator":"example#s2"}}]}
JSON
python3 "$SKILL_DIR/scripts/deck.py" build /app/work/deck.json -o /app/output/deck.pptx
python3 "$SKILL_DIR/scripts/render.py" office /app/output/deck.pptx -o /app/output/preview --png
```

以上内容均为示例，不含任何正式案例结果。

## 14. 交付前自查清单

- [ ] 每页一个结论且与论文贡献一致（非按章节搬运）
- [ ] 数值/单位/方法名逐字来自论文，图表编号对应原论文
- [ ] 每页备注含证据定位且不重复页面文字
- [ ] 可编辑 pptx + 真实渲染 PDF/PNG 都在磁盘上
- [ ] result.json 契约字段齐全、`contract.py check` problems 为空
- [ ] 字数未超版面、字体未崩坏、页数未超上限
- [ ] `case_id` 逐字正确；无凭证/密钥写入任何提交文件
