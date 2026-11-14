#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""warehouse-plan 参数加载器（唯一参数源的读取入口）

用法（生成脚本内）：
    sys.path.insert(0, str(SKILL_TEMPLATES_DIR))
    from params_loader import load_params
    P = load_params('params.json')      # 项目覆盖文件；不存在时仅用技能默认值

规则：
- 技能默认值：templates/warehouse-params.json（与本文件同目录）
- 项目覆盖：逐键深度合并（项目文件只需写与默认不同的项）
- 派生值在 derive() 中统一计算，禁止在业务脚本里重复推导
"""
import copy
import json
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
    agv = P['agv']
    agv['pod_inset'] = {
        'x': (agv['pod_frame']['W'] - agv['pod']['W']) / 2,
        'y': (agv['pod_frame']['D'] - agv['pod']['D']) / 2,
    }
    agv['channel_width'] = agv['cell_pitch']['x']                    # 通道 = 1 个横向格距
    return P


def load_params(project_file=None):
    P = copy.deepcopy(json.load(open(SKILL_PARAMS, encoding='utf-8')))
    if project_file and pathlib.Path(project_file).exists():
        _merge(P, json.load(open(project_file, encoding='utf-8')))
    return _derive(P)


if __name__ == '__main__':
    import sys
    print(json.dumps(load_params(sys.argv[1] if len(sys.argv) > 1 else None),
                     ensure_ascii=False, indent=1))
