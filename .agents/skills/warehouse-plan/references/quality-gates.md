# 步骤校验门（quality-gates）

> 目标：每完成一步即可自动判断「生成结果是否存在问题、是否正确」，而不是交付后才发现（图表空白、占位符残留、几何重叠、数字不一致等）。
> 实现：`templates/validators.py`（`run_gates()`）。生成脚本在**每步产物写完后**调用；**errors 阻塞**（不得进入下一步 / 不得交付），warnings 记录并在报告提示。

## 一、铁律

1. **每步必跑**：步骤 1/2/3 的每次生成（HTML/Excel/DXF）结束后必须调用校验门；未通过不得继续。
2. **阻断优先**：`blockers` 非空 → 打印明细、写 `stepN_validation.json`、退出码非零；修复后重跑该步。
3. **可复核**：校验结果落盘 `stepN_validation.json`（checks 明细 + blockers + warnings），供用户复核。
4. **不靠肉眼**：禁止以“看起来没问题”代替校验；HTML 必须做**运行时沙箱检查**（静态 grep 查不出 TDZ/未定义引用）。
5. **校验即回归**：修改模板/参数/生成逻辑后，重跑对应步骤的全部校验门。

## 二、校验清单（按步骤）

| 步骤 | 校验项（errors 级别） |
|---|---|
| 1 数据分析 | 输入字段齐全、日期解析、整箱/拆零划分复算（与源表口径一致率）、合计=分项和、占比≈100%、无 NaN/负值、SKU/订单明细与汇总一致、Excel sheet 齐全非空 |
| 2 整箱规划 | 货位需求复算（⌈箱数÷每层位⌉）、货架组数=⌈需求÷(每层位×层数)⌉、容量≥需求、候选表推荐与数字一致、布局 JSON 契约、**元素重叠(AABB，容差 2mm)**、越界、尺寸标注=实际长度、HTML 运行时零错误、DXF recover 0/0、Excel 结构 |
| 3 拆零规划 | pod 复算（A/B/C/D 公式）、分组合计=总数、容量≥需求、工位=⌈高峰÷单站⌉、吞吐缺口结论与数字一致、网格对齐（含充电位中心=格点）、异常格 (1,1) 蓝框、**跨产物一致性**（HTML↔Excel：pod 数/工位数/入库站/充电位/库区尺寸）、**拣货位平面图 Excel**（sheet 结构、货架格数=pod 数、每格货位数、编码格式与唯一性、`P` 数=北侧工位、工作站无合并、货架设置行数=pod 数×每 pod 货位） |
| 通用（HTML） | 无残留占位符（`__XXX__`）、内联 JS `node --check`、**node 沙箱烟测零运行时错误**、图表初始化次数=预期、图表容器与调用一致、**自包含**（无 http(s) 外链）、ECharts 本地内嵌 |
| 通用（DXF） | `ezdxf.recover` 0 errors / 0 fixes、图层白名单、实体数、`$EXTMIN/$EXTMAX` 与实际几何一致 |
| 通用（Excel） | 必需 sheet 齐全、非空、无 NaN/None 文本 |

## 三、使用方式

```python
import sys
sys.path.insert(0, str(SKILL_TEMPLATES_DIR))
from validators import run_gates

# 步骤 3 示例
run_gates(3, BASE,
          html=[('拆零布局平面图', '步骤3_拆零布局平面图.html', 0),
                ('拆零规划报告', '步骤3_拆零拣选规划报告.html', 1)],   # 第三项=预期图表初始化次数
          dxf=['步骤3_拆零拣选布局.dxf'],
          xlsx=('步骤3_拆零拣选规划.xlsx', ['SKU周转箱数', '货架分类规则', '货架需求汇总', '布局方案对比', '布局参数']),
          layout='step3_layout.json', params='params.json', consistency='step3',
          layout_xlsx=('步骤3_拣货位平面图.xlsx', 'step3_layout.json', 'params.json'))  # 拣货位平面图 Excel
```

- 步骤 1：`html=[(...,3)] + xlsx=...`（无布局/DXF）
- 步骤 2：floorplan 生成后 `html=[(...,0)] + layout=...`；outputs 生成后 `html=[(...,1)] + dxf + xlsx + layout`
- 独立运行：`python validators.py 3 <BASE> --html ... --dxf ... --xlsx ... --layout ... --params ...`

## 四、校验报告格式

`stepN_validation.json`：

```json
{
  "step": 3, "ok": true,
  "blockers": [], "warnings": [],
  "checks": [{"name": "拆零布局平面图", "errors": 0, "warnings": 0,
              "info": ["沙箱执行通过，图表初始化 0 次"]}]
}
```

## 五、已知问题与修复指引（实测沉淀）

| 症状 | 根因 | 修复 |
|---|---|---|
| 页面图表全部空白 | 生成器把图表调用注入到 `const PALETTE/SEM/BASE/makeChart` 声明**之前**（TDZ：`Cannot access 'SEM' before initialization`），脚本中断 | 使用模板唯一注入点 `/* __CHARTS__ */`（位于全部常量与函数之后）；`__DATA__` 只替换数据 |
| 图表依赖网络、偶发加载失败 | 引用 jsdelivr CDN | 生成时把 `templates/vendor/echarts.min.js` 内嵌到 `__ECHARTS_LIB__` 占位处（页面自包含） |
| 充电位方框绘制即报错 | `el('rect', attrs, 样式对象, g)` 参数错位（父节点传成样式对象） | `el('rect', Object.assign(attrs, 样式), g)` |
| 占位符残留 | 生成器漏替换 | 校验门检查 `__[A-Z][A-Z0-9_]*__`（已剔除内嵌库内容，避免 ECharts 内部常量误报） |
| 元素重叠误报 1mm | 坐标 `round(3)` 导致贴边毫米级交叠 | 重叠判定容差 2mm（`_overlap`） |
| “无网格点”阻塞托盘库区 | 托盘区无网格点 | 校验仅在有 `grids` 时执行网格对齐 |
| 货架剖面图右侧立柱与托盘重叠 | 剖面图把垂直间隙参数 `gap` 误用为水平间隙（2×1200+3×100=2700 > 内径 2481.3） | 水平间隙按内径均分 `hg=(L−ppl×palletW)/(ppl+1)`（本例 27.1mm）；`gap` 仅用于垂直层高；校验门断言 `ppl×palletW ≤ L` |

## 六、与其他文件的关系

- `templates/validators.py`：实现（唯一入口 `run_gates`；含 `check_layout_excel`）
- `templates/layout_excel.py`：拣货位平面图 Excel 生成器（`generate_layout_excel`；其结构由本文件步骤3 清单校验）
- `references/workflow.md`：各步骤末尾的「校验门」条目
- `templates/output-specs.md`：HTML/DXF/Excel 的生成规范（自包含、注入点）
- `SKILL.md`：执行铁律（每步校验）与文件索引
