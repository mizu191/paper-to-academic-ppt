# 论文转学术 PPT：论证组织、证据审计与可编辑交付

## 好任务

论文转学术 PPT 的关键工作是把连续论证重组为页级表达，而不是把摘要和正文段落切到幻灯片中。实际失败通常发生在页面之间：主线被章节顺序取代，图表编号与正文错位，数值脱离实验条件，讲稿重复页面文字，模板占位符被覆盖，导出后文字或图表越界。仅检查“是否生成 PPTX”不能发现这些问题。

本作品处理一条完整链路：按听众、时长和页数约束组织研究问题、方法、结果、讨论与局限；把每个页级主张挂到论文文本块、图或表；在真实模板或起始 deck 中生成可编辑文件；用当前 PPTX 的 PDF/PNG 渲染和结果契约复核交付。它不负责无依据的论文精读结论、科研绘图美化或学术写作润色。

## 好作品

主流程只有两个命令：

```bash
python3 /skills/weekly-skill/scripts/pipeline.py prepare \
  --case /input/case.json --input-dir /input \
  --workdir /app/work --outdir /app/output
python3 /skills/weekly-skill/scripts/pipeline.py draft --workdir /app/work
# Agent 以作者身份审阅并改写 /app/work/deck.json
python3 /skills/weekly-skill/scripts/pipeline.py finish \
  --case /input/case.json --workdir /app/work --outdir /app/output --diagnostic
```

`prepare` 完成输入盘点、约束解析（含“10–12 页”这类区间约束）、PDF 定位符索引（首选引擎为空时自动回退其他引擎）、证据候选排序、模板/起始 deck 检查、选择性图表候选提取和精确页数 scaffold，并立即写入诚实 `partial`。`draft` 随后用逐字原文生成一份每一页都能通过证据审计的草稿，并挂接已精确裁剪的论文图；Agent 的科学作者工作集中在把这份底线改写成更好的汇报，而不是从空白页开始。

`finish` 依次完成：

1. 占位符、页级角色、备注、来源、引语、页数与时长审计；
2. 数值证据审计，区分文本支持、图内视觉转录和仅含安全算式的派生计算；
3. 从同一 deck 生成论断、图片资产和原生表格的页级证据映射；
4. 真实模板/起始 deck 构建、PPTX 重开检查和内容感知布局；
5. 当前 PPTX 的 PDF/逐页 PNG 渲染、页数/哈希/字体/版本核验；
6. 案例原始输出契约汇总、路径检查和原子结果写回。

输入为论文或研究材料、案例约束，以及可选 PPTX/POTX 模板或起始 PPTX。输出为可编辑 PPTX、真实渲染件、页级证据映射和包含状态/异常/不确定性/版本记录的 `result.json`。材料不可读、模板未应用或 Office 未验收时明确降级；诊断预览不冒充 Office 验收。

## 好效果

可复核性不依赖文字自述。每次运行均生成机器可读报告：`audit.json` 给出具体页和字段的错误；`evidence.json` 给出引语定位命中；`build.json` 记录引擎、页数、布局、图片、表格和备注；`render.json` 记录当前输入哈希、PPTX/PDF/PNG 页数、字体和渲染器版本；`contract.json` 检查结果字段和实际文件路径。失败产生 `repair_plan.json`，修复后可在原工作目录重跑。

本地合成验证覆盖新建、带示例页的真实模板、起始 deck 编辑/插入、POTX 规范化、精确页数与时长、宽图/高图/多图/原生表格、文本与视觉数值、派生计算、错误定位符、未审查图片、缺图、无 Office、陈旧结果清除和重复运行。最终连续三轮独立验证均通过，每轮包含 8 组测试，并以 `PPT_REQUIRE_OFFICE=1` 强制真实 Office 成功，不能用 partial 替代通过。真实 `python-pptx` 路径及 PyMuPDF/pdftoppm 资产路径均独立执行；本机 Windows PowerPoint 16.0 COM 已成功用于当前 PPTX 的 PDF/PNG 导出与页数核验，复杂图表页和模板页另经视觉抽检。无渲染器的负例通过隔离 PATH 单独验证，不把本机 PowerPoint 可用性推广到官方环境。

与通用 PPT 生成工具相比，边界在于三点：页面内容与论文定位符绑定并由脚本逐字核验，而不是只生成看起来合理的文字；数值只有在文本证据、图内转录或安全算式支持时才允许出现；模板/起始 deck 的编辑结果、最终页序、证据页码和真实渲染由同一份 `deck.json` 推出并重开核对。`draft` 进一步把“模型写得差”的风险与“证据不实”的风险分开：前者由作者改写提升，后者由机器审计兜底。

本作品不在本地构造组织方白板，也不宣称未测得的正式分数或相对增益。只有存在同案例、同模板、同软件版本的可比基线时才运行 `gain_report.py`；否则仅报告上述绝对实测指标。提交包不含正式案例答案、二进制成品、缓存或凭证。
