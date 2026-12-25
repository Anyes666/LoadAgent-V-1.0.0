"""独立的四方向构造订单。仅使用仿真规则和人工分布，不读取历史订单。"""
import math
import random
from decimal import Decimal

LANES = ('兰州', '哈尔滨', '沈阳于洪', '长春')
# LINYI-MARKET-20261119-v1 的 6.8 米单程仿真运价，单位分。
QUOTE = dict(zip(LANES, (795000, 855000, 570000, 705000)))
PACKS = ('parcel', 'standard-pallet', 'cage-pallet', 'wrapped-pallet')
RULE = 'EXPLICIT_HANDLING_UNITS_V3'
ORDER_KEYS = set('id route pieces kg m3 revenue open ready hus hu_rule'.split())
HU_KEYS = set(('id packaging_kind pieces kg l w h dimension_source category shape '
               'fragile can_stack max_top_load_kg unload_seq').split())
DAY = 86400


def _design(index):
    # 前四组专门探测 6.8 米车无等待费时的贡献边界与盈亏平衡点。
    if index < 4:
        return dict(profile=('at_gate', 'below_gate', 'above_gate', 'below_cost')[index],
                    tickets=(70, 76, 88, 100)[index], days=1, mix=index % 3,
                    arrival=(1, 0, 2, 1)[index], lane_skew=0, price=(2, 0, 2, 1)[index],
                    stops=(2, 3, 4, 2)[index], multi=index % 3, pressure=index % 3,
                    probe_cents=QUOTE['兰州'] + (300000, 299999, 300001, -1)[index])
    repeat, cell = divmod(index - 4, 27)
    # 三水平正交表。各列在模 3 下两两线性独立，每对水平组合恰好出现三次。
    a, b, c = cell % 3, cell // 3 % 3, cell // 9
    return dict(profile=f'oa27_{cell:02d}', repeat=repeat, tickets=(120, 360, 720)[a],
                days=1 + (a + b) % 3, mix=(a + c) % 3, arrival=(a + b + c) % 3,
                lane_skew=(a - b) % 3, price=(a - c) % 3, stops=2 + (a + b - c) % 3,
                multi=(a - b + c) % 3, pressure=(a - b - c) % 3)


def _unit(rng, uid, stop, mix, pressure, probe):
    # 长宽高按整数厘米构造，毛重为千克。三种配比分别偏重、均衡、偏泡。
    kind = rng.choices(('dense', 'mixed', 'bulky', 'carton'),
                       ((60, 15, 10, 15), (25, 30, 25, 20), (10, 15, 60, 15))[mix])[0]
    if probe:
        length, width, height, kg, pack = 100, 80, 110, 850, PACKS[1]
    elif kind == 'carton':
        length, width, height = rng.choice(((60, 40, 40), (50, 40, 35), (80, 60, 55)))
        kg, pack = rng.randint(5, 35), PACKS[0]
    else:
        length, width = rng.choice(((100, 80), (120, 100), (120, 80), (110, 90)))
        if kind == 'dense':
            height, kg = rng.randrange(70, 121, 5), rng.randint(650, 1100)
        elif kind == 'mixed':
            height, kg = rng.randrange(100, 156, 5), rng.randint(200, 550)
        else:
            height, kg = rng.randrange(160, 226, 5), rng.randint(60, 180)
        pack = rng.choice(PACKS[1:])
    stack = not probe and rng.random() < (.85, .55, .20)[pressure]
    return dict(id=uid, packaging_kind=pack, pieces=1 if pack == 'parcel' else rng.randint(3, 36),
                kg=kg, l=length/100, w=width/100, h=height/100, dimension_source='构造示例',
                category='general', shape='box', fragile=not stack and not probe and rng.random() < .45,
                can_stack=stack, max_top_load_kg=rng.choice((kg, kg//2)) if stack else 0,
                unload_seq=stop)


def _ready(rng, day, lane, arrival):
    if arrival == 0:  # 全天散到
        minute = rng.randrange(120, 1440)
    elif arrival == 1:  # 两次四线同步高峰，部分订单同秒到达
        minute = rng.choice((480, 1080)) + rng.randrange(7)*5
    else:  # 分方向错峰
        minute = 240 + lane*300 + rng.randrange(240)
    return day*DAY + minute*60


def generate(index: int, *, study=False):
    """生成与 competition.input.orders 一致的有序列表及可独立保存的设计参数。"""
    if type(index) is not int or index < 0:
        raise ValueError('样本 index 须为非负整数')
    p = _design(index)
    if study:
        continuous = index >= 108004 and (index-4)%2 == 1
        p['horizon'] = 'continuous' if continuous else 'short'
        if continuous:
            p['days'] = 21
            p['tickets'] = 21*(40,64,88)[(index-4)%3]
    seed = 202612240000 + index
    rng = random.Random(seed)
    n = p['tickets']
    if index < 4:
        lanes = [0]*10 + [1 + j % 3 for j in range(n - 10)]
    else:
        shares = ((1, 1, 1, 1), (4, 2, 1, 1), (7, 1, 1, 1))[p['lane_skew']]
        first = (p['repeat'] + (index - 4)//3) % 4
        lanes = [(first + i) % 4 for i, weight in enumerate(shares)
                 for _ in range(n*weight//sum(shares))]
        rng.shuffle(lanes)
    rows = []
    for j, lane in enumerate(lanes):
        route = LANES[lane]
        probe = index < 4 and lane == 0
        ready = 3600 if probe else _ready(rng, j % p['days'], lane, p['arrival'])
        opened = ready - rng.randint(0, min(ready//60, 120))*60
        stop = 1 if probe else rng.randint(1, p['stops'])
        count = 1
        if not probe and rng.random() < (.12, .32, .60)[p['multi']]:
            count = rng.choice((2, 2, 3, 4))
        oid = f'SYN-{index:06d}-{j+1:04d}'
        hus = [_unit(rng, f'{oid}-{k+1}', stop, p['mix'], p['pressure'], probe)
               for k in range(count)]
        kg = math.fsum(h['kg'] for h in hus)
        m3 = math.fsum(h['l']*h['w']*h['h'] for h in hus)
        if probe:
            cents, remainder = divmod(p['probe_cents'], 10)
            cents += int(j < remainder)
        else:
            # 人工计费假设，以计费重与体积占比中较大者分摊参考报价并浮动。
            fraction = max(kg/10000, m3/49.98)
            cents = round((QUOTE[route] + 300000)*fraction*(.60, 1.10, 1.95)[p['price']]
                          * rng.randint(80, 120)/100)
        rows.append(dict(id=oid, route=route, pieces=sum(h['pieces'] for h in hus),
                         kg=kg, m3=m3, revenue=cents/100, open=opened, ready=ready,
                         hus=hus, hu_rule=RULE))
    rows.sort(key=lambda r: (r['ready'], r['id']))
    validate(rows)
    return rows, dict(index=index, seed=seed, source='synthetic', **p)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 1e100 and math.isfinite(value)


def _unique(value, seen, path):
    _require(type(value) is str and value and value == value.strip() and not value.startswith('=')
             and value not in seen, path + ' 标识无效或重复')
    seen.add(value)


def validate(rows) -> None:
    """核对构造数据的 v3 契约与整票汇总。车次几何可行性由引擎另行证明。"""
    _require(type(rows) is list and rows, '订单列表为空或类型错误')
    orders, units, lanes = set(), set(), set()
    previous = (-1, '')
    for i, row in enumerate(rows):
        pos = f'订单[{i}]'
        _require(type(row) is dict and set(row) == ORDER_KEYS and row['hu_rule'] == RULE,
                 pos + ' 字段或 hu_rule 不符')
        _unique(row['id'], orders, pos)
        _require(row['route'] in LANES, pos + ' 专线无效')
        lanes.add(row['route'])
        _require(type(row['open']) is int and type(row['ready']) is int
                 and 0 <= row['open'] <= row['ready'] < 21*DAY, pos + ' 时间越界')
        key = row['ready'], row['id']
        _require(previous < key, pos + ' 未按入库时间和订单号排序')
        previous = key
        revenue = row['revenue']
        _require(_number(revenue) and Decimal(str(revenue)).as_tuple().exponent >= -2,
                 pos + ' 收入须为非负数且精确到分')
        hus = row['hus']
        _require(type(hus) is list and 1 <= len(hus) <= 80, pos + ' 装载单元数不符')
        for j, h in enumerate(hus):
            here = f'{pos}.hus[{j}]'
            _require(type(h) is dict and set(h) == HU_KEYS, here + ' 字段不符')
            _unique(h['id'], units, here)
            _require(h['packaging_kind'] in PACKS and h['category'] == 'general'
                     and h['shape'] == 'box' and h['dimension_source'] == '构造示例',
                     here + ' 包装、品类、外形或来源不符')
            _require(type(h['pieces']) is int and h['pieces'] > 0 and type(h['unload_seq']) is int
                     and h['unload_seq'] > 0 and h['unload_seq'] == hus[0]['unload_seq'],
                     here + ' 件数或同票卸货顺序无效')
            for k, cap in (('l', 17.5), ('w', 2.45), ('h', 3), ('kg', 40000)):
                _require(_number(h[k]) and 0 < h[k] <= cap, here + ' ' + k + ' 非法')
            limit = h['max_top_load_kg']
            _require(type(h['fragile']) is bool and type(h['can_stack']) is bool and _number(limit)
                     and h['can_stack'] == (limit > 0) and not (h['fragile'] and h['can_stack']),
                     here + ' 易碎、禁压与顶部承重冲突')
        _require(type(row['pieces']) is int and row['pieces'] == sum(h['pieces'] for h in hus),
                 pos + ' 件数汇总不符')
        for key, total, cap in (('kg', math.fsum(h['kg'] for h in hus), 40000),
                                ('m3', math.fsum(h['l']*h['w']*h['h'] for h in hus), 128.625)):
            _require(_number(row[key]) and 0 < row[key] <= cap and row[key] == total,
                     pos + ' ' + key + ' 汇总或容量不符')
    _require(lanes == set(LANES) and len(units) <= 20000, '须覆盖四方向且不超过 20000 个单元')
