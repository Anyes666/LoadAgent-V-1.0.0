"""Normalize values shared by dispatch preflight and native input adapters."""
import math

S1_FLAGS = {
    '易碎':'fragile', '紧急':'urgent', '鲜活':'fresh', '允许堆叠':'can_stack',
    '允许旋转':'can_rotate', '承压状态':'load_bearing_adequate',
}
DIMENSION_SOURCES = {'measured':'MEASURED', 'declared':'DECLARED', 'synthetic':'SCENARIO'}


def explicit_flag(value, field):
    if type(value) is bool:
        return value
    if type(value) in (int, float) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        token = value.strip().lower()
        if token in ('是', 'yes'):
            return True
        if token in ('否', 'no'):
            return False
    raise ValueError(f'{field}须明确填写是/否、布尔值或数值0/1')


def positive_number(value, field):
    try:
        number = float(value) if not isinstance(value, bool) else 0
    except (TypeError, ValueError, OverflowError):
        number = 0
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f'{field}须为有限正数')
    return number


def cargo_size(row):
    raw = row['raw']
    dims = tuple(positive_number(raw.get(k), k) for k in ('长度米','宽度米','高度米'))
    weight = positive_number(raw.get('单件重量千克'), '单件重量千克')
    positive_number(math.prod(dims), '单件体积')
    return dims, weight


def materially_exceeds(value, limit):
    return value > limit and not math.isclose(value, limit, rel_tol=1e-9)


def vehicle_capacity(plan, row):
    raw = row['raw']
    dims = tuple(positive_number(raw.get(k), k) for k in ('车厢内长米','车厢内宽米','车厢内高米'))
    weight = positive_number(raw.get('最大载重千克'), '最大载重千克')
    declared = positive_number(raw.get('最大容积立方米'), '最大容积立方米')
    if row.get('weight') != weight or row.get('volume') != declared:
        raise ValueError('Excel车辆容量与导入记录不一致')
    if raw.get('车型') is None or str(raw['车型']).strip() != row.get('type'):
        raise ValueError('Excel车型与导入记录不一致')
    if row.get('sheet') != '车辆到场计划' or type(row.get('row')) is not int or row['row'] < 2:
        raise ValueError('缺少车辆规格的Excel来源行')
    geometry = positive_number(math.prod(dims), '车厢几何容积')
    positive_number(math.prod(d * 100 for d in dims), '车厢厘米换算容积')
    return {
        'inner_m': list(dims), 'max_weight_kg':weight, 'declared_max_volume_m3':declared,
        'geometry_volume_m3':geometry, 'effective_volume_m3':min(declared, geometry),
        'source':{'dataset_sha256':plan['sha256'], 'source_kind':plan['source_kind'],
                  'sheet':row['sheet'], 'row':row['row'], 'vehicle_type':row['type']},
    }


def vehicle_capacity_issues(plan, *, independent_volume_limit=False):
    issues = []
    for row in plan['vehicles']:
        code = 'VEHICLE_SPEC_INVALID'
        try:
            cap = vehicle_capacity(plan, row)
            limit, geometry = cap['effective_volume_m3'], cap['geometry_volume_m3']
            if independent_volume_limit or not materially_exceeds(geometry, limit):
                continue
            code = 'VEHICLE_VOLUME_UNSUPPORTED'
            message = f'业务最大容积 {limit:g} m³ 小于几何容积 {geometry:g} m³，当前原生入口无法执行独立容积上限'
        except (KeyError, TypeError, ValueError) as e:
            message = str(e)
        issues.append({'code':code, 'vehicle_id':row['id'], 'row':row['row'],
                       'message':f"车辆 {row['id']}（车辆到场计划第 {row['row']} 行）{message}"})
    return issues


def check_loaded_capacity(vid, capacity, pieces):
    sizes = tuple(pieces)
    weight = math.fsum(weight for _, weight in sizes)
    volume = math.fsum(math.prod(dims) for dims, _ in sizes)
    if materially_exceeds(weight, capacity['max_weight_kg']):
        raise ValueError(f"车辆 {vid} 装载重量 {weight:g} kg 超过最大载重 {capacity['max_weight_kg']:g} kg")
    if materially_exceeds(volume, capacity['effective_volume_m3']):
        raise ValueError(f"车辆 {vid} 装载容积 {volume:g} m³ 超过有效容积 {capacity['effective_volume_m3']:g} m³")
