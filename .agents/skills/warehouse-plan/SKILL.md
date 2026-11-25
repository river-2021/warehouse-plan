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

1. **数据口径必须确认**：数据分析来源、统计区间、整箱/拆零划分方法等，先给出推荐方案和备选项，经用户确认后执行，禁止自行选择。
2. **每个确认点**：给出推荐值 + 理由 + 备选项 → 提问等待用户拍板 → 再继续。推荐值优先取 `references/workflow.md` 中的默认参数表。
3. **未确认不出图**：Excel、DXF 等最终输出物必须在布局平面图（HTML）经用户确认之后才能生成。
4. **缺数据即报错**：输入数据缺少必需字段时，明确列出缺失清单并请用户补充，禁止猜测或虚构数据。

## 文件索引

| 文件 | 内容 |
|---|---|
| references/workflow.md | 完整 SOP：输入数据契约、步骤0-3、默认参数表 |
| references/pallet-rack-rules.md | 托盘货架规格计算公式 + 布局规则（步骤2用） |
| references/gtp-agv-rules.md | 货到人 AGV 货架布局规则（步骤3用） |
| templates/warehouse-params.json | **唯一参数源**：全部尺寸/分类规则/图层色/配色（项目覆盖写项目 params.json） |
| templates/params_loader.py | 参数加载器：技能默认 ← 深度合并项目覆盖 + 派生值计算 |
| templates/station-module-north.json | 北侧拣选工位标准图块资产（按甲方图纸实测提取） |
| templates/exception-person.json | 异常处理工位白色人形标准图块（按甲方图纸实测提取） |
| templates/report-html-template.html | 数据分析/规划汇总报告模板（暖色报告风 + ECharts） |
| templates/floorplan-html-template.html | 布局平面图模板（布局 JSON + 浏览器端动态绘制） |
| templates/output-specs.md | HTML 报告规范 + Excel 各 sheet 结构 + DXF 导出规范 |
