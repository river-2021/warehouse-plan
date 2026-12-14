#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拣货位平面图 Excel 生成器（步骤3 AGV pod 布局通用）。

输入：step3_layout.json（布局 JSON，契约见 templates/output-specs.md）+ 合并参数（params_loader）。
输出：两个 sheet ——
  1. 拣货位平面图：格网图；货架 1 格 = 1 个 pod（黑框 + 分号分隔货位号）；工作站 = 1 个普通
     单元格（黑框 + P，不合并）；通道灰底。
  2. 货架设置：字段「储位」「货架」，每个（储位，货架）一条记录。

不写死 pod 数/列数/行数/工位数：格网由 layout.grids 派生，pod/通道/工位按坐标就近落格，
混合 3/4 列集群自动支持。参数见 warehouse-params.json 的 layout_excel 段（可项目覆盖）。

用法（生成脚本内）：
    sys.path.insert(0, str(SKILL_TEMPLATES_DIR))
    from layout_excel import generate_layout_excel
    generate_layout_excel(layout, P, BASE / '步骤3_拣货位平面图.xlsx')

CLI：
    python layout_excel.py <项目目录> --layout step3_layout.json --params params.json \
        --out 步骤3_拣货位平面图.xlsx
"""
import argparse
import bisect
import json
import math
import pathlib
import sys

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

TOL = 1e-6


# ══════════════ 选项 ══════════════

def _defaults():
    return {
        'enabled': True,
        'slots_per_pod': None,                       # None → agv.class_rules.D.per_rack
        'prefix': 'R',
        'rack_digits': 3,
        'slot_digits': 2,
        'numbering': 'south_to_north_west_to_east',  # 或 north_to_south_west_to_east
        'include': {'north': True, 'inbound': False, 'exception': False},
        'sheets': {'layout': '拣货位平面图', 'settings': '货架设置'},
        'headers': {'slot': '储位', 'rack': '货架'},
        'style': {
            'shelf_fill': 'F0FDFA', 'station_fill': 'FFEDD5', 'aisle_fill': 'F3F4F6',
            'border': '000000', 'font_size': 6, 'station_font_size': 16,
            'col_width': 18, 'row_height': 80, 'band_row_height': 18,
        },
    }


def _merge_dicts(base, over):
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge_dicts(base[k], v)
        else:
            base[k] = v
    return base


def resolve_options(params, overrides=None):
    """layout_excel 参数 = 技能默认 ← params.layout_excel ← overrides（逐键深合并）。"""
    opt = _merge_dicts(_defaults(), (params or {}).get('layout_excel') or {})
    opt = _merge_dicts(opt, overrides or {})
    if not opt.get('slots_per_pod'):
        rules = ((params or {}).get('agv') or {}).get('class_rules') or {}
        per = (rules.get('D') or {}).get('per_rack') or 16
        opt['slots_per_pod'] = int(per)
    opt['slots_per_pod'] = int(opt['slots_per_pod'])
    for k in ('rack_digits', 'slot_digits'):
        opt[k] = int(opt[k])
    return opt


# ══════════════ 坐标 → 格网 ══════════════

def _nearest_idx(v, centers):
    """最近格心索引；并列（恰在格边界）取较小索引。"""
    i = bisect.bisect_left(centers, v)
    best, bd = None, 9e9
    for j in (i - 1, i):
        if 0 <= j < len(centers):
            d = abs(centers[j] - v)
            if d < bd - TOL:
                best, bd = j, d
    if best is None:
        raise ValueError(f'格心匹配失败：{v}')
    return best


def _pod_cells(layout):
    """把 racks[kind=pod] 拆成 pod 单元格：[(x0,y0,w,h,cx,cy)]。"""
    cells = []
    for r in layout.get('racks', []):
        if r.get('kind') != 'pod':
            continue
        x, y, w, h = r['box'][:4]
        n = max(1, int(r.get('bays', 1) or 1))
        if w >= h:
            for k in range(n):
                bx, bw = x + k * w / n, w / n
                cells.append((bx, y, bw, h, bx + bw / 2, y + h / 2))
        else:
            for k in range(n):
                by, bh = y + k * h / n, h / n
                cells.append((x, by, w, bh, x + w / 2, by + bh / 2))
    return cells


# ══════════════ 生成 ══════════════

def generate_layout_excel(layout, params, out_path, overrides=None):
    """生成拣货位平面图 Excel；返回摘要 dict（含自检）。"""
    opt = resolve_options(params, overrides)
    S = opt['slots_per_pod']
    prefix, rd, sd = opt['prefix'], opt['rack_digits'], opt['slot_digits']
    st = opt['style']
    agv = (params or {}).get('agv') or {}
    CY = agv.get('cell_pitch', {}).get('y', 1153.462) / 1000
    north_d = ((agv.get('station') or {}).get('north') or {}).get('d', 7530.0) / 1000

    # ── 格网：x/y 格心（南入库排 → 高速路带），北侧工位带追加在顶部 ──
    grids = layout.get('grids') or []
    if not grids:
        raise ValueError('layout.grids 为空，无法建立 Excel 格网')
    xs = sorted({round(g[0], 6) for g in grids})
    ys = sorted({round(g[1], 6) for g in grids})
    ncols, nrows_grid = len(xs), len(ys)
    band_rows = max(1, math.ceil(north_d / CY)) if north_d > 0 else 1

    # ── pod / 通道 / 工位落格 ──
    pods = []
    for x0, y0, w, h, cx, cy in _pod_cells(layout):
        pods.append({'col': _nearest_idx(cx, xs), 'row': _nearest_idx(cy, ys)})
    if not pods:
        raise ValueError('布局中无 pod（racks[kind=pod]），本生成器仅适用于步骤3 AGV 布局')

    aisle_cells = set()
    for a in layout.get('aisles', []):
        ax, ay, aw, ah = a['box'][:4]
        for ci in range(ncols):
            if not (ax - TOL <= xs[ci] <= ax + aw + TOL):
                continue
            for ri in range(nrows_grid):
                if ay - TOL <= ys[ri] <= ay + ah + TOL:
                    aisle_cells.add((ri, ci))
    pod_cells = {(p['row'], p['col']) for p in pods}
    aisle_cells -= pod_cells

    pod_rows_idx = {p['row'] for p in pods}
    r_min, r_max = min(pod_rows_idx), max(pod_rows_idx)
    highway_rows = set(range(r_max + 1, nrows_grid))          # pod 以北（高速路带）
    south_gap_rows = set(range(1, r_min))                     # 南间隙（不含最南入库排）

    # ── 货架编号：默认南→北、西→东 ──
    order = opt.get('numbering', 'south_to_north_west_to_east')
    if order == 'south_to_north_west_to_east':
        keyf = lambda p: (ys[p['row']], xs[p['col']])
    elif order == 'north_to_south_west_to_east':
        keyf = lambda p: (-ys[p['row']], xs[p['col']])
    else:
        raise ValueError(f'未知编号顺序：{order}')
    numbered = sorted(pods, key=keyf)
    rack_of = {(p['row'], p['col']): i for i, p in enumerate(numbered, 1)}

    def loc_codes(num):
        return ';'.join(f'{prefix}{num:0{rd}d}-{k:0{sd}d}' for k in range(1, S + 1))

    # ── 工位（默认仅北侧模块，各 1 个普通单元格，不合并）──
    band_row = band_rows // 2                                 # 工位带中心行
    grid_top = ys[-1] + CY / 2                                # 格网北界（= 北侧工位带南界）
    station_cells = []
    for s in layout.get('stations', []):
        if s.get('kind') == 'north' and opt['include'].get('north', True):
            cx = s['box'][0] + s['box'][2] / 2
            station_cells.append((band_row, _nearest_idx(cx, xs)))
        elif s.get('kind') == 'inbound' and opt['include'].get('inbound', False):
            cx, cy = s['box'][0] + s['box'][2] / 2, s['box'][1] + s['box'][3] / 2
            station_cells.append((nrows_grid - 1 - _nearest_idx(cy, ys), _nearest_idx(cx, xs)))
    if opt['include'].get('exception', False):
        for ex in layout.get('exceptions', []):
            cx, cy = ex['box'][0] + ex['box'][2] / 2, ex['box'][1] + ex['box'][3] / 2
            if cy >= grid_top - TOL:                          # 北侧工位带内
                station_cells.append((min(band_rows - 1, max(0, int((cy - grid_top) / CY))),
                                      _nearest_idx(cx, xs)))
            else:
                station_cells.append((nrows_grid - 1 - _nearest_idx(cy, ys), _nearest_idx(cx, xs)))

    # ── 写工作簿 ──
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = opt['sheets']['layout']

    thin = Side(style='thin', color=st['border'])
    med = Side(style='medium', color=st['border'])
    shelf_border = Border(left=thin, right=thin, top=thin, bottom=thin)
    station_border = Border(left=med, right=med, top=med, bottom=med)
    shelf_fill = PatternFill('solid', fgColor=st['shelf_fill'])
    station_fill = PatternFill('solid', fgColor=st['station_fill'])
    aisle_fill = PatternFill('solid', fgColor=st['aisle_fill'])
    aisle_border = Border(left=Side(style='thin', color='D1D5DB'),
                          right=Side(style='thin', color='D1D5DB'),
                          top=Side(style='thin', color='D1D5DB'),
                          bottom=Side(style='thin', color='D1D5DB'))

    R0 = 4                                                    # 标题/说明后空 1 行
    total_rows = band_rows + nrows_grid
    last_col = get_column_letter(ncols)

    ws.merge_cells(f'A1:{last_col}1')
    c = ws['A1']
    c.value = f'拣货位平面图（AGV 货到人 · {len(pods)} 货架 · {S} 位/货架）'
    c.font = Font(bold=True, size=15, color='1C1917')
    c.alignment = Alignment(horizontal='left', vertical='center')
    ws.row_dimensions[1].height = 26
    ws.merge_cells(f'A2:{last_col}2')
    c = ws['A2']
    order_txt = {'south_to_north_west_to_east': '自南向北、自西向东',
                 'north_to_south_west_to_east': '自北向南、自西向东'}[order]
    c.value = (f'说明：黑框单元格 = 货架（内容为货位号“{prefix}001-{1:0{sd}d}”式，'
               f'{S} 个用分号分隔）；P = 拣选工位模块；灰色 = 通道；'
               f'货架号{order_txt}顺序编码。')
    c.font = Font(size=9, color='57534E')
    c.alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
    ws.row_dimensions[2].height = 30

    for ci in range(1, ncols + 1):
        ws.column_dimensions[get_column_letter(ci)].width = st['col_width']

    def ex_row(grid_row_idx):
        """格网行（自北向南）→ Excel 行；北侧工位带行在其上方。"""
        return R0 + band_rows + (nrows_grid - 1 - grid_row_idx)

    pod_excel_rows = {R0 + band_rows + (nrows_grid - 1 - ri) for ri in pod_rows_idx}
    for r in range(R0, R0 + total_rows):
        ws.row_dimensions[r].height = st['row_height'] if r in pod_excel_rows else st['band_row_height']

    # 货架 / 通道
    for ri in range(nrows_grid):
        er = ex_row(ri)
        for ci in range(ncols):
            cell = ws.cell(row=er, column=ci + 1)
            if (ri, ci) in pod_cells:
                num = rack_of[(ri, ci)]
                cell.value = loc_codes(num)
                cell.fill = shelf_fill
                cell.border = shelf_border
                cell.font = Font(size=st['font_size'], color='134E4A')
                cell.alignment = Alignment(horizontal='left', vertical='top', wrap_text=True)
            elif (ri, ci) in aisle_cells or ri in highway_rows or ri in south_gap_rows:
                cell.fill = aisle_fill
                cell.border = aisle_border
    for r, ci in station_cells:
        cell = ws.cell(row=R0 + r, column=ci + 1)
        cell.fill = station_fill
        cell.border = station_border
        cell.value = 'P'
        cell.font = Font(bold=True, size=st['station_font_size'], color='7C2D12')
        cell.alignment = Alignment(horizontal='center', vertical='center')
    ws.sheet_view.zoomScale = 60

    # ── 货架设置：每个（储位，货架）一条记录 ──
    ws2 = wb.create_sheet(opt['sheets']['settings'])
    ws2.append([opt['headers']['slot'], opt['headers']['rack']])
    for c_ in ws2[1]:
        c_.font = Font(bold=True, color='FFFFFF')
        c_.fill = PatternFill('solid', fgColor='0D9488')
        c_.alignment = Alignment(horizontal='center', vertical='center')
    for num in range(1, len(pods) + 1):
        rack = f'{prefix}{num:0{rd}d}'
        for k in range(1, S + 1):
            ws2.append([f'{rack}-{k:0{sd}d}', rack])
    ws2.column_dimensions['A'].width = 14
    ws2.column_dimensions['B'].width = 10
    n_rows = len(pods) * S
    for row in range(2, n_rows + 2):
        ws2.cell(row=row, column=1).alignment = Alignment(horizontal='center', vertical='center')
        ws2.cell(row=row, column=2).alignment = Alignment(horizontal='center', vertical='center')
    ws2.freeze_panes = 'A2'
    ws2.auto_filter.ref = f'A1:B{n_rows + 1}'

    out = pathlib.Path(out_path)
    wb.save(out)

    # ── 自检 ──
    report = {
        'path': str(out), 'pods': len(pods), 'slots_per_pod': S,
        'settings_rows': n_rows, 'station_cells': len(station_cells),
        'grid': {'cols': ncols, 'rows': band_rows + nrows_grid, 'band_rows': band_rows},
        'rack_range': [f'{prefix}{1:0{rd}d}', f'{prefix}{len(pods):0{rd}d}'],
    }
    codes = [f'{prefix}{n:0{rd}d}-{k:0{sd}d}' for n in range(1, len(pods) + 1) for k in range(1, S + 1)]
    assert len(codes) == len(set(codes)), '储位编码重复'
    assert len(pod_cells) == len(pods) == sum(max(1, int(r.get('bays', 1) or 1))
                                               for r in layout.get('racks', []) if r.get('kind') == 'pod')
    north_cnt = sum(1 for s in layout.get('stations', []) if s.get('kind') == 'north')
    if opt['include'].get('north', True):
        assert len(station_cells) == north_cnt, f'工位单元格 {len(station_cells)} ≠ 北侧工位 {north_cnt}'
    return report


# ══════════════ CLI ══════════════

def _main():
    here = pathlib.Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    from params_loader import load_params

    ap = argparse.ArgumentParser(description='生成拣货位平面图 Excel（步骤3 AGV 布局）')
    ap.add_argument('base', help='项目目录')
    ap.add_argument('--layout', default='step3_layout.json')
    ap.add_argument('--params', default='params.json')
    ap.add_argument('--out', default='步骤3_拣货位平面图.xlsx')
    ap.add_argument('--slots', type=int, default=None, help='覆盖每 pod 货位数')
    a = ap.parse_args()
    base = pathlib.Path(a.base)
    layout = json.loads((base / a.layout).read_text(encoding='utf-8'))
    P = load_params(base / a.params if (base / a.params).exists() else None)
    overrides = {'slots_per_pod': a.slots} if a.slots else None
    rep = generate_layout_excel(layout, P, base / a.out, overrides=overrides)
    print(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    _main()
