---
name: warehouse-plan
description: 仓库库区规划：整箱（托盘货架）库区与拆零拣选（AGV 货到人）库区的数据分析、货位测算、货架布局与平面图生成。当用户需要仓库规划、库区规划、货位规划、货架布局、货架选型测算、整箱/拆零拣选区设计、货到人 AGV 布局时使用。English keywords: warehouse layout planning, pallet rack layout, goods-to-person AGV planning, slotting.
---

# 仓库库区规划（warehouse-plan）

面向仓库两个典型库区的规划：

- **整箱库区**：托盘横梁式货架 + 叉车作业（背靠背布置）
- **拆零拣选库区**：货到人 AGV（GTP）货架 + 拣选工作站

## 总流程与路由

流程分 4 步，完整 SOP 见 `references/workflow.md`：

| 用户选择的范围 | 执行步骤 | 需加载的知识文件 |
|---|---|---|
| 整箱 + 拆零 | 0 → 1 → 2 → 3 | pallet-rack-rules.md + gtp-agv-rules.md |
| 仅整箱 | 0 → 1 → 2 | pallet-rack-rules.md |
| 仅拆零 | 0 → 1 → 3 | gtp-agv-rules.md |

- 步骤0：确认规划范围与数据口径
- 步骤1：基本数据分析（订单特征、时间特征）
- 步骤2：整箱库位规划（托盘货架）——布局方案自动推导多候选 → 用户确认 → 出图
- 步骤3：拆零拣选库位规划（AGV 货到人）

按上表**只加载当前步骤需要的文件**，不要一次性全部读取。

## 交互铁律

（详见 `references/interaction-protocol.md`；适用步骤 0~3 全流程与两个库区的全部决策点）

1. **决策卡分档提问**：所有需用户拍板 / 确认口径 / 确认假设的交互按协议 §二 输出——非阻塞项用**轻量确认**（选项式 1~3 行），阻塞项用**完整决策卡**（现状数字 + 量化选项表含基线 + 推荐 + 默认值），禁止裸问，也禁止小问题用重卡。
2. **量化影响**：每个选项给出数字影响（货位 / 占地 / 容量 / 工位 / 产能 / 风险）；无法量化时给保守区间并注明。
3. **选择式交互（不打字原则）**：所有提问以**编号选项**收尾——预设 2~4 个 + **末项固定「自定义」**（附格式示例），用户回复数字或点选即完成；**禁止开放式提问**；运行环境有按钮式提问工具时优先使用。
4. **默认值 + 仍须确认**：每张卡给默认值（=推荐，排选项第 1 位标 ★）；所有决策（含非阻塞项）逐项经用户确认；Excel、DXF 等最终产物须用户明确确认后才生成。
5. **提问节奏（防信息过载）**：**一轮一决策**、即时提问（问到哪步问哪步，禁止提前打包）、先推荐后细节（选项式一行引导，用户要看再展开）；单轮 ≤1 张完整卡。
6. **提问前自检**（协议 §六 7 问）：能不追问判断？影响量化？推荐与默认全？选项互斥穷尽含基线？**本轮只问了一个决策？单轮信息不超上限？编号选项收尾且带自定义？**——任一为"否"先补信息或拆分轮次。
7. **未确认不出图、缺数据即报错**：布局平面图（HTML）经用户确认后才生成 Excel 与 DXF；输入缺必需字段时列出缺失清单，按决策卡给出替代口径及其结果差异，请用户补充或确认，禁止猜测或虚构。
8. **每步校验门（硬性）**：步骤 1/2/3 每次产物生成后调用 `templates/validators.py` 的 `run_gates()`（HTML 沙箱运行时检查/图表数/自包含、DXF recover、Excel 结构、布局几何与跨产物一致性）；`blockers` 非空不得进入下一步或交付，结果写 `stepN_validation.json`（清单见 `references/quality-gates.md`）。

## 文件索引

| 文件 | 内容 |
|---|---|
| references/workflow.md | 完整 SOP：输入数据契约、步骤0-3、默认参数表 |
| references/interaction-protocol.md | 交互与决策请求协议：决策卡两档模板（选项式）、选择式交互、提问节奏与信息量控制、全流程决策清单、自检 7 问、正反例 |
| references/quality-gates.md | 步骤校验门：每步校验清单、run_gates 用法、校验报告格式、已知问题与修复指引 |
| templates/validators.py | 校验门实现（HTML 沙箱/DXF/Excel/布局几何/跨产物一致性） |
| templates/vendor/echarts.min.js | ECharts 5.5.1（本地内嵌，页面自包含） |
| references/pallet-rack-rules.md | 托盘货架规格计算公式 + 布局规则（步骤2用） |
| references/gtp-agv-rules.md | 货到人 AGV 货架布局规则（步骤3用） |
| templates/warehouse-params.json | **唯一参数源**：全部尺寸/分类规则/图层色/配色（项目覆盖写项目 params.json） |
| templates/params_loader.py | 参数加载器：技能默认 ← 深度合并项目覆盖 + 派生值计算 |
| templates/station-module-north.json | 北侧拣选工位标准图块资产（按甲方图纸实测提取） |
| templates/exception-person.json | 异常处理工位白色人形标准图块（按甲方图纸实测提取） |
| templates/report-html-template.html | 数据分析/规划汇总报告模板（暖色报告风 + ECharts） |
| templates/floorplan-html-template.html | 布局平面图模板（布局 JSON + 浏览器端动态绘制） |
| templates/output-specs.md | HTML 报告规范 + Excel 各 sheet 结构 + DXF 导出规范 |
