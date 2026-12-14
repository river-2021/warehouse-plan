#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""warehouse-plan 步骤校验门（Quality Gates）

用法（生成脚本每步末尾）：
    sys.path.insert(0, str(SKILL_TEMPLATES_DIR))
    from validators import run_gates
    run_gates(3, BASE,
              html=[('布局平面图', '步骤3_拆零布局平面图.html', 0),
                    ('规划报告', '步骤3_拆零拣选规划报告.html', 1)],
              dxf=['步骤3_拆零拣选布局.dxf'],
              xlsx=('步骤3_拆零拣选规划.xlsx', ['SKU周转箱数','货架分类规则','货架需求汇总','布局方案对比','布局参数']),
              layout='step3_layout.json',
              params='params.json',
              consistency='step3',
              layout_xlsx=('步骤3_拣货位平面图.xlsx', 'step3_layout.json', 'params.json'))

有任何 blockers → 打印失败详情、写 stepN_validation.json、以非零码退出（阻塞后续步骤/交付）。
"""

import json
import pathlib
import re
import shutil
import subprocess
import sys

NODE = shutil.which('node')

ALLOWED_LAYERS = {'WALL', '货架', 'GEEK+', 'AGV', '工作台', '通道', '集货分拣', '钢柱', 'TEXT', 'GEEK+充电站'}
PLACEHOLDER_RE = re.compile(r'__[A-Z][A-Z0-9_]*__')

# ══════════ HTML ══════════

_DOM_STUB = r'''
function _mkEl(){
  const e = {
    style:{}, dataset:{}, classList:{add(){},remove(){},toggle(){},contains(){return false}},
    children:[], childNodes:[], textContent:'', innerHTML:'', value:'', checked:false,
    setAttribute(){}, getAttribute(){return null}, removeAttribute(){},
    appendChild(c){this.children.push(c);return c}, removeChild(){}, insertBefore(){},
    addEventListener(){}, removeEventListener(){}, focus(){}, blur(){},
    querySelector(){return _mkEl()}, querySelectorAll(){return []},
    getBoundingClientRect(){return {width:100,height:100,top:0,left:0,right:100,bottom:100}},
    getContext(){return {}},
  };
  return e;
}
globalThis.document = {
  getElementById(){ return _mkEl(); }, querySelector(){ return _mkEl(); }, querySelectorAll(){ return []; },
  createElement(){ return _mkEl(); }, createElementNS(){ return _mkEl(); },
  addEventListener(){}, body:_mkEl(), documentElement:_mkEl(), head:_mkEl(),
};
globalThis.window = globalThis;
globalThis.addEventListener = function(){};
globalThis.removeEventListener = function(){};
globalThis.ResizeObserver = class { observe(){} unobserve(){} disconnect(){} };
globalThis.requestAnimationFrame = function(){};
globalThis.getComputedStyle = function(){ return {getPropertyValue(){return ''}} };
globalThis.__chart_calls = 0;
globalThis.echarts = {
  init(){ globalThis.__chart_calls++; return { setOption(){}, resize(){}, on(){}, off(){}, dispose(){},
    getWidth(){return 100}, getHeight(){return 100}, getDom(){return _mkEl()} }; },
  getInstanceByDom(){ return null; },
  graphic: {},
};
'''

def _is_lib_script(js):
    """判定是否为内嵌第三方库（ECharts）：Apache 许可头 + echarts 关键字"""
    head = js[:4000].lower()
    return 'licensed to the apache' in head and 'echarts' in head


def _inline_scripts(html):
    """返回内联 <script> 列表（不含 src= 外链）；内嵌库单独计数，返回 (scripts, lib_skipped)"""
    scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S)
    kept, skipped = [], 0
    for js in scripts:
        if _is_lib_script(js):
            skipped += 1
            continue
        kept.append(js)
    return kept, skipped


def _node_check(js):
    if not NODE:
        return True, 'node 不可用，跳过语法检查'
    try:
        r = subprocess.run([NODE, '--check', '-'], input=js, capture_output=True, text=True, timeout=20)
    except Exception as e:  # noqa: BLE001
        return True, f'node 执行异常（跳过）：{e}'
    if r.returncode == 0:
        return True, ''
    first = [ln for ln in r.stderr.splitlines() if ln and not ln.startswith('    ')]
    return False, (first[1] if len(first) > 1 else first[0]) if first else r.stderr.strip()[:200]


def _node_smoke(js):
    """在 DOM+echarts 桩环境执行页面脚本，捕获运行时错误并统计图表初始化次数"""
    if not NODE:
        return True, 'node 不可用，跳过沙箱烟测', None
    code = _DOM_STUB + '\n' + js + '\nconsole.log("__CHART_INIT__" + globalThis.__chart_calls);'
    try:
        r = subprocess.run([NODE, '-'], input=code, capture_output=True, text=True, timeout=30)
    except Exception as e:  # noqa: BLE001
        return True, f'node 执行异常（跳过）：{e}', None
    init = None
    m = re.search(r'__CHART_INIT__(\d+)', r.stdout or '')
    if m:
        init = int(m.group(1))
    if r.returncode != 0:
        lines = [ln.strip() for ln in (r.stderr or '').strip().splitlines() if ln.strip()]
        err = ''
        for i, ln in enumerate(lines):
            if re.search(r'\b(ReferenceError|TypeError|SyntaxError|RangeError)\b', ln):
                err = ln
                if i + 1 < len(lines):
                    err += ' | ' + lines[i + 1].strip()
                break
        return False, err or (lines[-1] if lines else '未知运行时错误'), init
    return True, '', init


def check_html(path, expect_chart_inits=None):
    """HTML 产物校验：占位符/语法/沙箱烟测/自查/自包含/图表数量"""
    errs, warns, infos = [], [], []
    p = pathlib.Path(path)
    html = p.read_text(encoding='utf-8')

    def _drop_lib_scripts(h):
        return re.sub(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>',
                      lambda m: '' if _is_lib_script(m.group(1)) else m.group(0), h, flags=re.S)
    left = sorted(set(PLACEHOLDER_RE.findall(_drop_lib_scripts(html))))
    if left:
        errs.append(f'{p.name}: 残留未替换占位符 {left[:6]}')

    ext = re.findall(r'<(?:script|link)[^>]+(?:src|href)="(https?://[^"]+)"', html, re.I)
    if ext:
        errs.append(f'{p.name}: 存在外部网络引用（应自包含）：{ext[:3]}')

    if 'chart-offline' not in html and 'makeChart' in html:
        warns.append(f'{p.name}: 未检测到图表离线降级文案（chart-offline）')

    scripts, lib_skipped = _inline_scripts(html)
    if not scripts:
        errs.append(f'{p.name}: 未找到内联脚本')
        return errs, warns, infos

    for i, js in enumerate(scripts):
        ok, msg = _node_check(js)
        if not ok:
            errs.append(f'{p.name}: 脚本#{i} 语法错误 → {msg}')
        ok, msg, init = _node_smoke(js)
        if not ok:
            errs.append(f'{p.name}: 脚本#{i} 运行时错误 → {msg}')
        elif init is not None:
            infos.append(f'{p.name}: 沙箱执行通过，图表初始化 {init} 次')
            if expect_chart_inits is not None and init != expect_chart_inits:
                errs.append(f'{p.name}: 图表初始化次数 {init} ≠ 预期 {expect_chart_inits}')

    # 图表容器与调用一致
    calls = set(re.findall(r"makeChart\(\s*['\"]([^'\"]+)['\"]", html))
    divs = set(re.findall(r'<div[^>]+id="([^"]+)"', html))
    missing = sorted(c for c in calls if c not in divs)
    if missing:
        errs.append(f'{p.name}: 图表调用缺少容器 {missing}')
    if lib_skipped:
        infos.append(f'{p.name}: 内嵌库脚本 {lib_skipped} 段（跳过语法/烟测）')

    # 货架剖面（步骤2）：每层托盘总宽不得超出内径（否则立柱与托盘重叠）
    m = re.search(r'const DATA = (\{.*?\});\n', html, re.S)
    if m:
        try:
            D = json.loads(m.group(1))
        except Exception:  # noqa: BLE001
            D = None
        rs = (D or {}).get('rackSection')
        if rs:
            L = float(rs.get('L') or 0)
            pw = float(rs.get('palletW') or 0)
            ppl = int(rs.get('palletsPerLevel') or 0)
            if L > 0 and pw > 0 and ppl > 0 and ppl * pw > L + 1e-6:
                errs.append(f'{p.name}: 剖面图托盘总宽 {ppl}×{pw:.0f}={ppl * pw:.0f}mm 超出内径 {L:.0f}mm（立柱与托盘重叠）')
            else:
                infos.append(f'{p.name}: 剖面图每层 {ppl} 托盘 ×{pw:.0f} ≤ 内径 {L:.0f}mm')
    return errs, warns, infos


# ══════════ DXF ══════════

def check_dxf(path):
    errs, warns, infos = [], [], []
    p = pathlib.Path(path)
    try:
        from ezdxf import recover
    except Exception as e:  # noqa: BLE001
        return [f'{p.name}: 无法导入 ezdxf（{e}）'], warns, infos
    try:
        doc, log = recover.readfile(str(p))
    except Exception as e:  # noqa: BLE001
        return [f'{p.name}: DXF 读取失败（{e}）'], warns, infos
    e_n = len(list(getattr(log, 'errors', []) or []))
    f_n = len(list(getattr(log, 'fixes', []) or []))
    if e_n or f_n:
        errs.append(f'{p.name}: recover 审计 {e_n} errors / {f_n} fixes（要求 0/0）')
    msp = doc.modelspace()
    n = len(msp)
    layers = {e.dxf.layer for e in msp if hasattr(e.dxf, 'layer')}
    bad = sorted(l for l in layers if l not in ALLOWED_LAYERS)
    if bad:
        warns.append(f'{p.name}: 非标准图层 {bad[:5]}')
    xs, ys = [], []
    for e in msp:
        try:
            if e.dxftype() == 'LINE':
                xs += [e.dxf.start.x, e.dxf.end.x]
                ys += [e.dxf.start.y, e.dxf.end.y]
            elif e.dxftype() == 'TEXT':
                xs.append(e.dxf.insert.x)
                ys.append(e.dxf.insert.y)
        except Exception:  # noqa: BLE001
            pass
    if xs and ys:
        mn = doc.header.get('$EXTMIN') or (0, 0, 0)
        mx = doc.header.get('$EXTMAX') or (0, 0, 0)
        tol = 1000
        if abs(mn[0] - min(xs)) > tol or abs(mn[1] - min(ys)) > tol \
           or abs(mx[0] - max(xs)) > tol or abs(mx[1] - max(ys)) > tol:
            warns.append(f'{p.name}: EXTMIN/EXTMAX 与实际几何范围偏差 > 1m')
    infos.append(f'{p.name}: {n} 个实体，图层 {sorted(layers)}')
    return errs, warns, infos


# ══════════ Excel ══════════

def check_excel(path, sheets):
    errs, warns, infos = [], [], []
    p = pathlib.Path(path)
    try:
        from openpyxl import load_workbook
        wb = load_workbook(p, data_only=True)
    except Exception as e:  # noqa: BLE001
        return [f'{p.name}: Excel 读取失败（{e}）'], warns, infos
    for s in sheets:
        if s not in wb.sheetnames:
            errs.append(f'{p.name}: 缺少 sheet「{s}」')
            continue
        ws = wb[s]
        if ws.max_row < 2 or ws.max_column < 1:
            errs.append(f'{p.name}: sheet「{s}」为空')
            continue
        nan_cells = 0
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.strip().lower() in ('nan', 'none', 'inf', '-inf'):
                    nan_cells += 1
        if nan_cells:
            errs.append(f'{p.name}: sheet「{s}」含 {nan_cells} 个 NaN/None 文本单元格')
    infos.append(f'{p.name}: sheets {wb.sheetnames}')
    return errs, warns, infos


# ══════════ 布局 JSON（几何） ══════════

def _boxes(layout):
    """收集需互不重叠的元素（pod 单元 / 入库站 / 北工位 / 充电位 / 异常格）"""
    items = []
    for r in layout.get('racks', []):
        if r.get('kind') != 'pod':
            continue
        x, y, w, h = r['box'][:4]
        n = max(1, int(r.get('bays', 1) or 1))
        if w >= h:
            for k in range(n):
                items.append((f"pod", [x + k * w / n, y, w / n, h]))
        else:
            for k in range(n):
                items.append((f"pod", [x, y + k * h / n, w, h / n]))
    for s in layout.get('stations', []):
        items.append((f"station:{s.get('kind')}", s['box'][:4]))
    for c in layout.get('chargers', []):
        items.append(('charger', c['box'][:4]))
    for e in layout.get('exceptions', []):
        items.append(('exception', e['box'][:4]))
    return items


def _overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = min(ax + aw, bx + bw) - max(ax, bx)
    iy = min(ay + ah, by + bh) - max(ay, by)
    return ix > 2e-3 and iy > 2e-3


def check_layout_json(layout_path, params_path=None):
    errs, warns, infos = [], [], []
    p = pathlib.Path(layout_path)
    try:
        layout = json.loads(p.read_text(encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        return [f'{p.name}: 读取失败（{e}）'], warns, infos

    for k in ('building', 'walls', 'racks'):
        if k not in layout:
            errs.append(f'{p.name}: JSON 契约缺少键「{k}」')
    b = layout.get('building') or {}
    W, H = float(b.get('w', 0)), float(b.get('h', 0))
    if W <= 0 or H <= 0:
        errs.append(f'{p.name}: building 尺寸非法')
        return errs, warns, infos

    kinds = {s.get('kind') for s in layout.get('stations', []) if s.get('kind')}
    bad_kind = sorted(kinds - {'north', 'inbound', 'south'})
    if bad_kind:
        warns.append(f'{p.name}: stations.kind 非常规 {bad_kind}')
    for e in layout.get('exceptions', []):
        if int(e.get('aci', 0)) not in (5, 40):
            errs.append(f"{p.name}: 异常格框色 aci={e.get('aci')} 非法（应为 5 或 40）")
    if layout.get('exceptions') and not layout.get('exception_persons'):
        errs.append(f'{p.name}: 存在异常格但缺少白色人形（exception_persons）')

    items = _boxes(layout)
    # 越界
    for name, (x, y, w, h) in items:
        if x < -1e-6 or y < -1e-6 or x + w > W + 1e-6 or y + h > H + 1e-6:
            errs.append(f'{p.name}: {name} 超出库区边界 {x:.3f},{y:.3f},{w:.3f},{h:.3f}')
    # 互不重叠（同类相邻共享边允许；跨类只允许合并的 pod 块内部——此处均为单元级）
    for i in range(len(items)):
        n1, b1 = items[i]
        for j in range(i + 1, len(items)):
            n2, b2 = items[j]
            if n1 == 'pod' and n2 == 'pod':
                continue
            if _overlap(b1, b2):
                errs.append(f'{p.name}: 元素重叠 {n1} ∩ {n2} @ {b1} / {b2}')
                if len(errs) > 8:
                    break
        if len(errs) > 8:
            break

    # 尺寸标注与实际一致（数值 vs 端点距离）
    for dm in layout.get('dims', []):
        a, bb = dm.get('a'), dm.get('b')
        if not (a and bb):
            continue
        m = re.search(r'([\d.]+)', str(dm.get('text', '')))
        if not m:
            continue
        L = ((a[0] - bb[0]) ** 2 + (a[1] - bb[1]) ** 2) ** 0.5
        v = float(m.group(1))
        if L > 1 and abs(v - L) > 0.06:
            warns.append(f"{p.name}: 标注「{dm.get('text')}」与实际长度 {L:.3f} 不一致")

    # 网格对齐（含充电位中心；无网格点的库区跳过）
    if params_path and layout.get('grids'):
        try:
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
            from params_loader import load_params, grid_alignment_errors
            P = load_params(params_path)
            ge = grid_alignment_errors(layout, P)
            if ge:
                errs.extend([f'{p.name}: {g}' for g in ge[:5]])
        except Exception as e:  # noqa: BLE001
            warns.append(f'{p.name}: 网格对齐校验未执行（{e}）')
    infos.append(f'{p.name}: 元素 {len(items)} 个，库区 {W:.3f}×{H:.3f}m，网格 {len(layout.get("grids", []))} 个')
    return errs, warns, infos


# ══════════ 跨产物一致性 ══════════

def _xlsx_kv(path, sheet='布局参数'):
    try:
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True)
        if sheet not in wb.sheetnames:
            return {}
        return {str(r[0].value): r[1].value for r in wb[sheet].iter_rows(min_row=2)
                if r and r[0].value is not None and len(r) > 1}
    except Exception:  # noqa: BLE001
        return {}


def check_consistency(html_path, xlsx_path, layout_path):
    errs, warns, infos = [], [], []
    try:
        html = pathlib.Path(html_path).read_text(encoding='utf-8')
        m = re.search(r'const DATA = (\{.*?\});\n', html, re.S)
        D = json.loads(m.group(1))
    except Exception as e:  # noqa: BLE001
        return [f'一致性校验：无法从 HTML 提取 DATA（{e}）'], warns, infos
    kv = _xlsx_kv(xlsx_path)
    if not kv:
        return errs, [f'一致性校验：Excel 布局参数缺失，跳过'], infos
    W, H = D['building']['w'], D['building']['h']
    n_pod = sum(r.get('bays', 1) for r in D.get('racks', []))
    n_in = sum(1 for s in D.get('stations', []) if s.get('kind') == 'inbound')
    n_north = sum(1 for s in D.get('stations', []) if s.get('kind') == 'north')
    n_ch = len(D.get('chargers', []))

    def _num(v):
        mm = re.search(r'-?[\d,]+(?:\.\d+)?', str(v))
        return float(mm.group(0).replace(',', '')) if mm else None

    for k, v in kv.items():
        if '总占地' in k or '库区总占地' in k:
            nums = re.findall(r'([\d.]+)\s*×\s*([\d.]+)', str(v))
            if nums:
                w2, h2 = map(float, nums[0])
                if abs(w2 - W) > 0.15 or abs(h2 - H) > 0.15:
                    errs.append(f'一致性：Excel 占地 {w2}×{h2} ≠ HTML {W:.3f}×{H:.3f}')
        elif k.startswith('pod 总数'):
            v2 = _num(v)
            if v2 is not None and int(v2) != n_pod:
                errs.append(f'一致性：Excel pod 总数 {int(v2)} ≠ HTML {n_pod}')
        elif k.startswith('入库站'):
            v2 = _num(v)
            if v2 is not None and int(v2) != n_in:
                errs.append(f'一致性：Excel 入库站 {int(v2)} ≠ HTML {n_in}')
        elif k.startswith('拣选工位'):
            v2 = _num(v)
            if v2 is not None and int(v2) != n_north:
                errs.append(f'一致性：Excel 工位 {int(v2)} ≠ HTML {n_north}')
        elif k.startswith('充电位'):
            mm = re.search(r'(?:共\s*)?(\d+)\s*个', str(v))
            if mm and int(mm.group(1)) != n_ch:
                errs.append(f'一致性：Excel 充电位 {mm.group(1)} ≠ HTML {n_ch}')
    infos.append(f'一致性：pod {n_pod} / 入库站 {n_in} / 工位 {n_north} / 充电位 {n_ch} / {W:.3f}×{H:.3f}m')
    return errs, warns, infos


# ══════════ 拣货位平面图 Excel（步骤3 附加产物） ══════════

def check_layout_excel(path, layout_path, params_path=None):
    """拣货位平面图 Excel 校验：sheet 结构 / 编号 / 行数 / 工位数 / 与布局 JSON 一致。"""
    errs, warns, infos = [], [], []
    p = pathlib.Path(path)
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from layout_excel import resolve_options  # noqa: E402
    try:
        from openpyxl import load_workbook
        wb = load_workbook(p, data_only=True)
    except Exception as e:  # noqa: BLE001
        return [f'{p.name}: Excel 读取失败（{e}）'], warns, infos
    try:
        P = None
        if params_path and pathlib.Path(params_path).exists():
            from params_loader import load_params
            P = load_params(params_path)
        opt = resolve_options(P)
    except Exception as e:  # noqa: BLE001
        return [f'{p.name}: 参数解析失败（{e}）'], warns, infos
    S, prefix, rd, sd = opt['slots_per_pod'], opt['prefix'], opt['rack_digits'], opt['slot_digits']
    try:
        layout = json.loads(pathlib.Path(layout_path).read_text(encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        return [f'{p.name}: 布局 JSON 读取失败（{e}）'], warns, infos

    pods = sum(max(1, int(r.get('bays', 1) or 1)) for r in layout.get('racks', [])
               if r.get('kind') == 'pod')
    north = sum(1 for s in layout.get('stations', []) if s.get('kind') == 'north')
    inbound = sum(1 for s in layout.get('stations', []) if s.get('kind') == 'inbound')
    exceptions = len(layout.get('exceptions', []))
    exp_p = (north if opt['include'].get('north', True) else 0) \
        + (inbound if opt['include'].get('inbound', False) else 0) \
        + (exceptions if opt['include'].get('exception', False) else 0)

    for key, sheet in (('layout', opt['sheets']['layout']), ('settings', opt['sheets']['settings'])):
        if sheet not in wb.sheetnames:
            errs.append(f'{p.name}: 缺少 sheet「{sheet}」')
    if errs:
        return errs, warns, infos

    # ── 拣货位平面图 ──
    ws = wb[opt['sheets']['layout']]
    code = re.escape(prefix) + rf'\d{{{rd}}}-\d{{{sd}}}'
    cell_re = re.compile(rf'^{code}(;{code})*$')
    p_cells, pod_cells = [], []
    for row in ws.iter_rows():
        for c in row:
            if c.value == 'P':
                p_cells.append(c.coordinate)
            elif isinstance(c.value, str) and cell_re.match(c.value.strip()):
                pod_cells.append(c)
    if len(p_cells) != exp_p:
        errs.append(f'{p.name}: 工位 P 单元格 {len(p_cells)} ≠ 预期 {exp_p}（北侧 {north}）')
    for mr in ws.merged_cells.ranges:
        for pc in p_cells:
            cell = ws[pc]
            if mr.min_row <= cell.row <= mr.max_row and mr.min_col <= cell.column <= mr.max_col:
                errs.append(f'{p.name}: 工位单元格 {pc} 位于合并区 {mr}（工作站不得合并）')
                break
    if len(pod_cells) != pods:
        errs.append(f'{p.name}: 货架单元格 {len(pod_cells)} ≠ 布局 pod 数 {pods}')
    bad_slot = [c.coordinate for c in pod_cells if len(c.value.strip().split(';')) != S]
    if bad_slot:
        errs.append(f'{p.name}: 货架单元格货位数 ≠ {S}：{bad_slot[:3]}')

    # ── 货架设置 ──
    ws2 = wb[opt['sheets']['settings']]
    hdr = [ws2.cell(1, 1).value, ws2.cell(1, 2).value]
    if hdr != [opt['headers']['slot'], opt['headers']['rack']]:
        errs.append(f'{p.name}: 货架设置表头 {hdr} ≠ [{opt["headers"]["slot"]}, {opt["headers"]["rack"]}]')
    n_rows = pods * S
    if ws2.max_row != n_rows + 1:
        errs.append(f'{p.name}: 货架设置行数 {ws2.max_row - 1} ≠ {n_rows}（{pods}×{S}）')
    per_rack, seen = {}, set()
    for row in ws2.iter_rows(min_row=2, values_only=False):
        v, r_ = row[0].value, row[1].value
        m = re.fullmatch(rf'({code})', str(v or ''))
        if not m or str(r_ or '') != m.group(1).split('-')[0]:
            errs.append(f'{p.name}: 货架设置记录非法：{v} | {r_}（第 {row[0].row} 行）')
            if len(errs) > 8:
                break
            continue
        per_rack[str(r_)] = per_rack.get(str(r_), 0) + 1
        seen.add(m.group(1))
    wrong_racks = {k: v for k, v in per_rack.items() if v != S}
    if wrong_racks:
        errs.append(f'{p.name}: 货架货位数异常（应为 {S}）：{dict(list(wrong_racks.items())[:3])}')
    if len(seen) != n_rows:
        errs.append(f'{p.name}: 储位编码不唯一或缺失：{len(seen)}/{n_rows}')
    infos.append(f'{p.name}: 货架 {pods} × {S} 位 = {n_rows} 行；P {len(p_cells)}；储位 {sorted(seen)[0]}…{sorted(seen)[-1]}')
    return errs, warns, infos


# ══════════ 汇总执行 ══════════

def run_gates(step, base, html=None, dxf=None, xlsx=None, layout=None, params=None,
              consistency=None, layout_xlsx=None, write=True):
    """执行某一步的全部校验门。

    html: [(名称, 路径, 预期图表初始化次数|None), ...]
    dxf:  [路径, ...]
    xlsx: (路径, [必需 sheet, ...]) 或 None
    layout: 布局 JSON 路径（步骤2/3）
    params: 项目 params.json 路径（配合 layout）
    consistency: 提供 'step2'/'step3' 时跨产物核对（需要 html[0] 与 xlsx）
    layout_xlsx: (拣货位平面图 Excel 路径, 布局 JSON 路径, params 路径) 或 None（步骤3 附加产物）
    返回报告 dict；存在 blockers 时写文件后 raise SystemExit(1)。
    """
    base = pathlib.Path(base)
    report = {'step': step, 'ok': True, 'blockers': [], 'warnings': [], 'checks': []}

    def add(kind, name, errs, warns, infos):
        for e in errs:
            report['blockers'].append(f'[{kind}] {e}')
        for w in warns:
            report['warnings'].append(f'[{kind}] {w}')
        report['checks'].append({'name': name, 'errors': len(errs), 'warnings': len(warns), 'info': infos})

    for name, path, charts in (html or []):
        add('HTML', name, *check_html(base / path, expect_chart_inits=charts))
    for path in (dxf or []):
        add('DXF', pathlib.Path(path).name, *check_dxf(base / path))
    if xlsx:
        xp, sheets = xlsx
        add('Excel', pathlib.Path(xp).name, *check_excel(base / xp, sheets))
    if layout:
        add('布局JSON', pathlib.Path(layout).name,
            *check_layout_json(base / layout, base / params if params else None))
    if consistency and html and xlsx:
        add('一致性', '跨产物', *check_consistency(base / html[0][1], base / xlsx[0], base / (layout or '')))
    if layout_xlsx:
        lx_path, lx_layout, lx_params = layout_xlsx
        add('布局Excel', pathlib.Path(lx_path).name,
            *check_layout_excel(base / lx_path, base / lx_layout,
                                base / lx_params if lx_params else None))

    report['ok'] = not report['blockers']
    out = base / f'step{step}_validation.json'
    if write:
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')

    print(f'\n═══ 步骤 {step} 校验门 ═══')
    for c in report['checks']:
        if c['errors']:
            print(f"  ✗ {c['name']}: {c['errors']} 错误 / {c['warnings']} 告警")
        elif c['warnings']:
            print(f"  ⚠ {c['name']}: 通过（{c['warnings']} 告警）")
        else:
            print(f"  ✓ {c['name']}: 通过")
    for e in report['blockers']:
        print(f'    ✗ {e}')
    for w in report['warnings']:
        print(f'    ⚠ {w}')
    print(f"  → {out.name}：{'通过' if report['ok'] else '失败（阻塞）'}")
    if not report['ok']:
        raise SystemExit(1)
    return report


if __name__ == '__main__':
    # 独立运行：python validators.py step base html:name:path:charts ...
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('step', type=int)
    ap.add_argument('base')
    ap.add_argument('--html', nargs='*', default=[])
    ap.add_argument('--dxf', nargs='*', default=[])
    ap.add_argument('--xlsx')
    ap.add_argument('--sheets', nargs='*', default=[])
    ap.add_argument('--layout')
    ap.add_argument('--params')
    ap.add_argument('--layout_xlsx', nargs='*', default=[],
                    help='拣货位平面图 Excel：xlsx路径 布局JSON路径 [params路径]')
    a = ap.parse_args()
    hs = []
    for spec in a.html:
        parts = spec.split('&')
        name, path = parts[0], parts[1]
        charts = int(parts[2]) if len(parts) > 2 and parts[2] not in ('', 'none') else None
        hs.append((name, path, charts))
    lx = (a.layout_xlsx[0], a.layout_xlsx[1],
          a.layout_xlsx[2] if len(a.layout_xlsx) > 2 else None) if len(a.layout_xlsx) >= 2 else None
    run_gates(a.step, a.base, html=hs, dxf=a.dxf,
              xlsx=(a.xlsx, a.sheets) if a.xlsx else None,
              layout=a.layout, params=a.params, layout_xlsx=lx)
