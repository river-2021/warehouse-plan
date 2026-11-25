#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""warehouse-plan 参数加载器（唯一参数源的读取入口）

用法（生成脚本内）：
    sys.path.insert(0, str(SKILL_TEMPLATES_DIR))
    from params_loader import load_params, pallet_schemes, fit_pallet_schemes, validate_scheme
    P = load_params('params.json')      # 项目覆盖文件；不存在时仅用技能默认值

规则：
- 技能默认值：templates/warehouse-params.json（与本文件同目录）
- 项目覆盖：逐键深度合并（项目文件只需写与默认不同的项）
- 派生值在 _derive() 中统一计算，禁止在业务脚本里重复推导

布局方案机制（网格模型）：
- 元素序列（沿排深方向）：[单排]×E + 排对×P，单排仅出现在两端最外侧（外侧贴边界，内侧占 1 条通道）
- 排段沿排长方向分 K 行，行间通道与排对间通道同宽（纵横同宽，无加宽主通道）
- 占地宽 = P×(2×排深+间隙) + E×排深 + (P+E−1)×通道
- 占地深 = Σ行(该行最大跨数×柱距) + (K−1)×通道
- 容量(组) = K × Σ元素(排数×跨数)；均匀时 = K×(2P+E)×跨数
"""
import copy
import json
import math
import pathlib

SKILL_PARAMS = pathlib.Path(__file__).resolve().parent / 'warehouse-params.json'


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def _derive(P):
    pr = P['pallet_rack']
    pr['bay_pitch'] = pr['bay_clear'] + pr['upright_width']          # 柱中心距
    pr['side_inset'] = (pr['depth_outer'] - pr['depth_inner']) / 2   # 排侧双线内缩
    pr['module_y'] = pr['depth_outer'] * 2 + pr['back_to_back_gap'] + pr['aisle_width']
    pr['pair_width'] = pr['depth_outer'] * 2 + pr['back_to_back_gap']  # 排对实体宽
    agv = P['agv']
    agv['pod_inset'] = {
        'x': (agv['pod_frame']['W'] - agv['pod']['W']) / 2,
        'y': (agv['pod_frame']['D'] - agv['pod']['D']) / 2,
    }
    agv['channel_width'] = agv['cell_pitch']['x']                    # 通道 = 1 个横向格距
    nth = agv['station']['north']                                    # 北侧工位模块：标准图块资产
    nth['w'] = nth['module_cols'] * agv['cell_pitch']['x']
    nth['pitch'] = nth['w']
    asset_path = SKILL_PARAMS.parent / nth.get('asset', '')
    if asset_path.exists():
        with open(asset_path, encoding='utf-8') as af:
            nth['d'] = float(json.load(af)['module_h_mm'])
        nth['asset_path'] = str(asset_path)
    else:
        nth['d'] = 7530.0                                            # 资产缺失时的保守回退
    ch = agv['charge']                                               # 充电位：参数化符号（方框+四角角标，居中于格点）
    if ch.get('enabled'):
        slot = ch.setdefault('slot', {})
        slot.setdefault('w', agv['pod']['D'])
        slot.setdefault('d', agv['pod']['D'])
        slot.setdefault('corner', [50, 20])
    ex = agv['station'].get('exception') or {}                       # 异常处理工位单元：白色人形标准图块
    if ex.get('enabled'):
        fn = ex.get('person_asset')
        p = (SKILL_PARAMS.parent / fn) if fn else None
        if p and p.exists():
            with open(p, encoding='utf-8') as af:
                am = json.load(af)
            ex['person_w'] = float(am['module_w_mm'])
            ex['person_h'] = float(am['module_h_mm'])
            ex['person_path'] = str(p)
    return P


def load_params(project_file=None):
    P = copy.deepcopy(json.load(open(SKILL_PARAMS, encoding='utf-8')))
    if project_file and pathlib.Path(project_file).exists():
        _merge(P, json.load(open(project_file, encoding='utf-8')))
    return _derive(P)


# ══════════════ 布局方案自动推导（网格模型） ══════════════

def _need_groups(P):
    """所需货架组数（跨）= ⌈需求货位 ÷ 每组货位⌉"""
    pr = P['pallet_rack']
    per_group = pr['pallets_per_layer'] * pr['layers']
    return math.ceil(P['layout']['need_slots'] / per_group), per_group


def _metrics(P, edge_singles, pairs, bays_per_row):
    """按元素序列与各行跨数计算方案指标（均匀跨数时 bays_per_row=[b]*K）。

    bays_per_row: 每行各元素的跨数列表的列表 → 简化为每行统一跨数 [b0, b1, ...]（允许行间不同 → 端部错落）
    """
    pr = P['pallet_rack']
    K = len(bays_per_row)
    rows_per_band = 2 * pairs + edge_singles          # 每行总排数
    groups = rows_per_band * sum(bays_per_row)        # 总组数（跨）
    slots = groups * pr['pallets_per_layer'] * pr['layers']
    width = (pairs * pr['pair_width'] + edge_singles * pr['depth_outer']
             + (pairs + edge_singles - 1) * pr['aisle_width']) / 1000
    depth = (sum(bays_per_row) * pr['bay_pitch'] + (K - 1) * pr['aisle_width']) / 1000
    aspect = max(width, depth) / max(1e-9, min(width, depth))
    return {
        'edge_singles': edge_singles, 'pairs': pairs, 'rows': K,
        'bays_per_row': list(bays_per_row),
        'groups': groups, 'slots': slots,
        'waste_slots': slots - P['layout']['need_slots'],
        'width_m': round(width, 3), 'depth_m': round(depth, 3),
        'aspect': round(aspect, 2),
        'scheme': {'edge_singles': edge_singles, 'pairs': pairs,
                   'rows': [{'bays': b} for b in bays_per_row]},
    }


def pallet_schemes(P):
    """自动推导候选布局方案，按 余量 → 近方形 → 行数少 排序，返回前 scheme_search.top_n 个。"""
    pr, lay = P['pallet_rack'], P['layout']
    search = lay.get('scheme_search', {})
    top_n = search.get('top_n', 3)
    max_rows = search.get('max_rows', 4)
    edges_allowed = search.get('edge_singles_allowed', True)
    rng = pr['bays_per_run_range']
    b_lo, b_hi = rng['recommended_min'], rng['recommended_max']
    need_g, _ = _need_groups(P)

    cands = []
    e_list = (0, 1, 2) if edges_allowed else (0,)
    for E in e_list:                                  # 单排数（两端）
        for K in range(1, max_rows + 1):              # 行数
            for b in range(b_lo, b_hi + 1):           # 每行跨数
                # 容量 = (2P+E)×K×b ≥ need_g → P ≥ (need_g/(K·b) − E)/2
                Pmin = max(1, math.ceil((need_g / (K * b) - E) / 2))
                for pairs in range(Pmin, Pmin + 3):   # 容量达标后附近几个 pairs
                    m = _metrics(P, E, pairs, [b] * K)
                    if m['groups'] >= need_g:
                        cands.append(m)
    # 变跨数微调（端部错落）：对均匀方案尝试行间 ±1 跨组合降低余量
    refined = []
    for m in cands:
        K = m['rows']
        if K >= 2:
            base = m['bays_per_row'][0]
            for delta in (-1, 0, 1):
                bays2 = [base] * (K - 1) + [base + delta]
                if all(b_lo <= x <= b_hi for x in bays2):
                    m2 = _metrics(P, m['edge_singles'], m['pairs'], bays2)
                    if m2['groups'] >= need_g:
                        refined.append(m2)
    cands += refined
    # 排序：余量 → 近方形 → 行数少 → 元素少
    cands.sort(key=lambda m: (m['waste_slots'], abs(m['aspect'] - 1), m['rows']))
    # 去重（同 scheme 配置只留一个）
    seen, uniq = set(), []
    for m in cands:
        key = json.dumps(m['scheme'], ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key); uniq.append(m)
    return uniq[:top_n]


def fit_pallet_schemes(P, W, D):
    """按建筑尺寸反算可行方案（W/D 单位 mm，扣除 wall_clearance；含长宽对调）。

    返回 (candidates, warnings)：candidates 为 footprint ≤ 场地且容量达标的方案（排序同 pallet_schemes）；
    warnings 为容量不足等告警与调整建议。
    """
    pr, lay = P['pallet_rack'], P['layout']
    clr = lay.get('wall_clearance', 1000)
    rng = pr['bays_per_run_range']
    max_rows = lay.get('scheme_search', {}).get('max_rows', 4)
    need_g, _ = _need_groups(P)
    warnings = []

    best, best_cap = [], 0
    for (w, d, rotated) in ((W - 2 * clr, D - 2 * clr, False), (D - 2 * clr, W - 2 * clr, True)):
        pairs_max = int((w + pr['aisle_width']) // pr['pair_width']) - 1        # 元素数上限近似
        rows_max_each = int((d + pr['aisle_width']) // (rng['recommended_max'] * pr['bay_pitch'] + pr['aisle_width']))
        if pairs_max < 1:
            continue
        for E in (0, 1, 2):
            for pairs in range(1, pairs_max + 1):
                width = pairs * pr['pair_width'] + E * pr['depth_outer'] + (pairs + E - 1) * pr['aisle_width']
                if width > w:
                    break
                rem_depth = d + pr['aisle_width']
                K, depth_used, bays_plan = 0, -pr['aisle_width'], []
                while K < max_rows:
                    b = min(rng['recommended_max'],
                            max(rng['recommended_min'], int((rem_depth - depth_used - pr['aisle_width']) // pr['bay_pitch']) or rng['recommended_min']))
                    seg = b * pr['bay_pitch']
                    if depth_used + pr['aisle_width'] + seg > rem_depth:
                        break
                    depth_used += pr['aisle_width'] + seg
                    bays_plan.append(b); K += 1
                if not bays_plan:
                    continue
                m = _metrics(P, E, pairs, bays_plan)
                m['rotated'] = rotated
                if m['groups'] >= need_g:
                    best.append(m)
                else:
                    best_cap = max(best_cap, m['groups'])
    if not best and best_cap:
        warnings.append(f'场地容量不足：最多约 {best_cap} 组 < 需求 {need_g} 组；'
                        f'建议：减小 wall_clearance/通道、增加层数或行数、压缩需求、或扩大场地')
    best.sort(key=lambda m: (m['waste_slots'], abs(m['aspect'] - 1), m['rows']))
    return best[:P['layout'].get('scheme_search', {}).get('top_n', 3)], warnings


def validate_scheme(P):
    """校验项目定稿的 layout.scheme（存在时）；返回 (errors, warnings)。"""
    errs, warns = [], []
    scheme = P['layout'].get('scheme')
    if not scheme:
        return errs, warns
    rng = P['pallet_rack']['bays_per_run_range']
    pairs, E = scheme.get('pairs', 0), scheme.get('edge_singles', 0)
    if E not in (0, 1, 2):
        errs.append(f'edge_singles={E} 非法：单排仅允许 0/1/2（两端最外侧）')
    for row in scheme.get('rows', []):
        b = row['bays'] if isinstance(row['bays'], int) else max(row['bays'])
        if b < rng['min']:
            errs.append(f'行跨数 {b} < 结构门槛 {rng["min"]}')
        elif not (rng['recommended_min'] <= b <= rng['recommended_max']):
            warns.append(f'行跨数 {b} 超出常规区间 [{rng["recommended_min"]},{rng["recommended_max"]}]，属用户确认的例外')
    m = _metrics(P, E, pairs, [r['bays'] if isinstance(r['bays'], int) else max(r['bays']) for r in scheme.get('rows', [])])
    need_g, _ = _need_groups(P)
    if m['groups'] < need_g:
        errs.append(f'方案容量 {m["groups"]} 组 < 需求 {need_g} 组')
    return errs, warns


# ══════════════ AGV 拆零区方案推导（不对称四段式） ══════════════

def agv_zone_metrics(P, clusters_x, bands, south_rows=1, pods_needed=None):
    """按四段式结构计算 AGV 库区尺寸与容量。

    南→北：南缘入库站排（1 行，网格点上每 2 格）→ 南间隙 → pod 存储场（clusters_x 集群列 × bands 排组）
           → 高速通道带（仅网格点）→ 北侧拣选工位模块 → 可选附属条

    东西两侧（charge.side="both"）：[墙边净空] + [边缘充电列(=单排列列)]
           + 可选 [单排列与排组间 1 格通道]（edge_single）；边缘列底/顶为充电位行（参数化方框+角标，居中于格点）、
           中间为单排列 pod（计入容量，仅 edge_single 启用时）
    南北两端：墙边净空（WALL 不压设备）
    """
    agv = P['agv']
    CX = agv['cell_pitch']['x'] / 1000
    CY = agv['cell_pitch']['y'] / 1000
    C, R = agv['cluster']['cols'], agv['cluster']['rows']
    highway_rows = agv['highway_rows']
    gap_rows = agv['south_gap_rows']
    wclr = agv.get('wall_clearance', 0) / 1000               # 墙边净空（四边统一）
    north_d = agv['station']['north']['d'] / 1000
    hi_d = agv['strip_highbay']['d'] / 1000 if agv['strip_highbay'].get('enabled') else 0
    wk_d = agv['strip_worker']['d'] / 1000 if agv['strip_worker'].get('enabled') else 0
    ch = agv['charge']
    es = agv.get('edge_single', {})
    clr = wclr if ch.get('enabled') else 0                    # 东西侧净空取 agv.wall_clearance
    rows_total = bands * R + (bands - 1)                      # 存储场行数（含排组间通道行）
    ch_rows = ch.get('rows_bottom', 4) + ch.get('rows_top', 4)
    edge_pods = 0
    if ch.get('enabled') and ch.get('side') == 'both':
        charge_w = 2 * (clr + CX)                             # 两侧：净空+边缘列（充电位/单排列）
        if es.get('enabled'):
            charge_w += 2 * es.get('aisle_cells', 1) * CX     # 单排列与排组间通道（两侧）
            edge_pods = 2 * max(0, rows_total - ch_rows)      # 单排列 pod（底/顶充电行之间连续，计入容量）
    elif ch.get('enabled') and ch.get('side') in ('west', 'east'):
        charge_w = clr + CX + ch.get('gap_cells', 0) * CX
    else:
        charge_w = 0

    w = clusters_x * (C * CX) + (clusters_x - 1) * CX + charge_w
    d_south = south_rows * CY + gap_rows * CY
    d = wclr + d_south + (bands * R * CY + (bands - 1) * CY) \
        + highway_rows * CY + north_d + hi_d + wk_d + wclr
    pods = clusters_x * bands * C * R + edge_pods
    aspect = max(w, d) / max(1e-9, min(w, d))
    return {
        'clusters_x': clusters_x, 'bands': bands, 'south_rows': south_rows,
        'cluster': f'{C}×{R}', 'pods': pods,
        'waste': (pods - pods_needed) if pods_needed is not None else 0,
        'width_m': round(w, 3), 'depth_m': round(d, 3), 'aspect': round(aspect, 2),
        'scheme': {'clusters_x': clusters_x, 'bands': bands},
    }


def agv_schemes(P, pods_needed):
    """自动推导 AGV 布局候选（集群列数 × 排组数），按 余量 → 近方形 → 排组少 排序。"""
    agv = P['agv']
    C, R = agv['cluster']['cols'], agv['cluster']['rows']
    search = agv.get('scheme_search', {})
    top_n = search.get('top_n', 3)
    max_bands = search.get('max_bands', 6)
    need_clusters = math.ceil(pods_needed / (C * R))
    out = []
    for bands in range(1, max_bands + 1):
        cx = math.ceil(need_clusters / bands)
        m = agv_zone_metrics(P, cx, bands, pods_needed=pods_needed)
        if m['pods'] >= pods_needed:
            out.append(m)
    out.sort(key=lambda m: (m['waste'], abs(m['aspect'] - 1), m['bands']))
    return out[:top_n]


def validate_agv_scheme(P, pods_needed):
    """校验项目定稿 layout.agv_scheme；返回 (errors, warnings)。"""
    errs, warns = [], []
    scheme = P['layout'].get('agv_scheme')
    cl = P['agv']['cluster']
    c, r = cl['cols'], cl['rows']
    c_lo, c_hi = cl.get('cols_range', [2, 4])
    r_lo, r_hi = cl.get('rows_range', [5, 7])
    if not (c_lo <= c <= c_hi):
        warns.append(f'集群宽 {c} 列超出常规区间 [{c_lo},{c_hi}]')
    if not (r_lo <= r <= r_hi):
        warns.append(f'集群深 {r} 排超出常规区间 [{r_lo},{r_hi}]')
    if scheme:
        m = agv_zone_metrics(P, scheme['clusters_x'], scheme['bands'],
                             south_rows=scheme.get('south_rows', 1), pods_needed=pods_needed)
        if m['pods'] < pods_needed:
            errs.append(f'AGV 方案容量 {m["pods"]} pod < 需求 {pods_needed} pod')
    return errs, warns



if __name__ == '__main__':
    import sys
    P = load_params(sys.argv[1] if len(sys.argv) > 1 else None)
    print(json.dumps(P, ensure_ascii=False, indent=1))


def grid_alignment_errors(layout, P, tol=0.002):
    """校验网格点与 pod 单元/入库站/充电位中心对齐（X、Y 均需命中格网，容差 2mm）。"""
    grids = layout.get('grids') or []
    if not grids:
        return ['无网格点']
    import bisect
    gx = sorted({round(g[0], 6) for g in grids})
    gy = sorted({round(g[1], 6) for g in grids})
    def near(v, arr):
        i = bisect.bisect_left(arr, v)
        best = 9e9
        for j in (i - 1, i):
            if 0 <= j < len(arr):
                best = min(best, abs(arr[j] - v))
        return best
    errs = []
    items = []
    for r in layout.get('racks', []):
        if r.get('kind') != 'pod':
            continue
        x, y, w, h = r['box'][:4]
        n = max(1, int(r.get('bays', 1)))
        # 集群可能为一个 box 含 n 个 pod 单元（沿长轴均分），逐个单元取中心
        if w >= h:
            for k in range(n):
                items.append(([x + k * w / n, y, w / n, h], 'pod'))
        else:
            for k in range(n):
                items.append(([x, y + k * h / n, w, h / n], 'pod'))
    items += [(s['box'], '入库站') for s in layout.get('stations', []) if s.get('kind') == 'inbound']
    items += [(c['box'], '充电位') for c in layout.get('chargers', [])]
    for box, kind in items:
        x = box[0] + box[2] / 2
        y = box[1] + box[3] / 2
        dx, dy = near(round(x, 6), gx), near(round(y, 6), gy)
        if dx > tol or dy > tol:
            errs.append(f'{kind} ({x:.3f},{y:.3f}) 未对齐网格 (dx={dx:.4f}, dy={dy:.4f})')
            if len(errs) > 5:
                break
    return errs
