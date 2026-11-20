"""Safety checks shared by the dispatch entry points and native adapters."""
from collections import Counter
import math
from dispatch_inputs import cargo_size, check_loaded_capacity, vehicle_capacity


def cost_vehicle_issues(plan, *, multi_lane=False):
    if multi_lane:
        order_lanes = {}
        issues = []
        for cargo in plan['cargo']:
            order_lanes.setdefault(cargo['order'], set()).add(cargo['lane'])
        for order, lanes in sorted(order_lanes.items()):
            if len(lanes)!=1 or not all(lanes):
                issues.append({'code':'ORDER_CROSSES_LANES','message':f'订单 {order} 必须属于一条专线'})
        cargo_lanes={c['lane'] for c in plan['cargo']}
        vehicle_lanes={v['lane'] for v in plan['vehicles']}
        for lane in sorted(cargo_lanes-vehicle_lanes):
            issues.append({'code':'NO_LANE_VEHICLE','message':f'专线 {lane} 没有匹配车辆'})
        if '' in vehicle_lanes:
            issues.append({'code':'COST_VEHICLE_LANE','message':'车辆专线不能为空'})
        return issues
    lanes = {c['lane'] for c in plan['cargo']}
    if len(lanes) != 1 or not next(iter(lanes)):
        return [{'code':'INCOMPATIBLE_LANES','message':'当前COST入口只支持单专线完整服务集合'}]
    expected = next(iter(lanes))
    return [
        {'code':'COST_VEHICLE_LANE', 'vehicle_id':v['id'], 'row':v['row'], 'expected_lane':expected,
         'message':f"车辆 {v['id']}（车辆到场计划第 {v['row']} 行）专线为 {v['lane'] or '空白'}，须为 {expected}"}
        for v in plan['vehicles'] if v['lane'] != expected
    ]


def validate_cost_recommendation(advice, vehicle_lanes, expected_lane):
    selected = advice.get('recommendation') or {}
    if not selected.get('id') or selected['id'] != advice.get('economic_winner') or not selected.get('trips'):
        raise ValueError('COST原生建议缺少可校验的候选车次')
    for trip in selected['trips']:
        vid = trip.get('vehicle_id')
        if not trip.get('lane') or vehicle_lanes.get(vid) != trip['lane'] or (expected_lane is not None and trip['lane'] != expected_lane):
            raise ValueError(f'COST原生建议车辆 {vid} 不具备 {expected_lane} 专线资格')
        if any(p.get('vehicle_id') != vid for p in trip.get('placements', [])):
            raise ValueError(f'COST原生建议车辆 {vid} 与装载位置归属不一致')
    return selected


def validate_result(plan, strategy, business):
    """Return actual loaded units and whether every frozen unit departed."""
    if business.get('strategy') != strategy or business.get('actual_strategy') != strategy:
        raise ValueError('实际执行策略与绑定身份不一致')

    vehicles = {v['id']:v for v in plan['vehicles']}
    cargo = {c['id']:c for c in plan['cargo']}
    expected = {}
    order_quantities = Counter()
    for row in cargo.values():
        order_quantities[row['order']] += row['quantity']
        prefix = f"{row['lane']}/{row['order']}"
        if strategy in ('COST_NATIVE','COST_V2'):
            prefix += '-' + row['id']
        for piece in range(1, row['quantity']+1):
            physical_id = f'{prefix}-{piece}'
            if physical_id in expected:
                raise ValueError(f'冻结输入的物理件编号重复：{physical_id}')
            expected[physical_id] = row['id']

    placements = {}
    vehicle_by_order = {}
    for placement in business['placements']:
        pid = placement['physical_id']
        record = placement['record_id']
        if pid in placements or pid not in expected or expected[pid] != record:
            raise ValueError(f'装载位置的物理件重复或不属于冻结输入：{pid}')
        if strategy in ('COST_NATIVE','COST_V2'):
            vid, row = placement['vehicle_id'], cargo[record]
            if vid not in vehicles or row['lane'] != vehicles[vid]['lane']:
                raise ValueError(f"装载位置车辆 {vid} 不具备货物 {record} 的 {row['lane']} 专线资格")
            if vehicle_by_order.setdefault(row['order'], vid) != vid:
                raise ValueError(f"订单 {row['order']} 违反整单同车")
        placements[pid] = placement

    seen_vehicles, loaded = set(), set()
    loaded_by_order = Counter()
    departed_units = 0
    for vehicle in business['vehicles']:
        vid = vehicle['id']
        if vid not in vehicles or vid in seen_vehicles:
            raise ValueError(f'结果车辆重复或不属于冻结输入：{vid}')
        seen_vehicles.add(vid)
        departure = vehicle.get('departure')
        if departure is not None and (type(departure) not in (int, float) or not math.isfinite(departure)):
            raise ValueError(f'车辆离场时间无效：{vid}')
        for load in vehicle['loads']:
            pid, record = load['physical_id'], load['cargo_id']
            placement = placements.get(pid)
            if (pid in loaded or pid not in expected or expected[pid] != record or
                    not placement or load.get('placement_ref') != placement['ref'] or
                    load.get('placement') != placement):
                raise ValueError(f'装车物理件重复或与冻结输入、装载位置不匹配：{pid}')
            row = cargo[record]
            if row['lane'] != vehicles[vid]['lane']:
                raise ValueError(f"车辆 {vid} 不具备货物 {record} 的 {row['lane']} 专线资格")
            if strategy in ('COST_NATIVE','COST_V2') and placement['vehicle_id'] != vid:
                raise ValueError(f'车辆 {vid} 与物理件 {pid} 的装载位置归属不一致')
            if departure is not None and load['end'] > departure:
                raise ValueError(f'车辆 {vid} 在物理件 {pid} 装车前离场')
            if vehicle_by_order.setdefault(row['order'], vid) != vid:
                raise ValueError(f"订单 {row['order']} 违反整单同车")
            loaded.add(pid)
            loaded_by_order[row['order']] += 1
            if departure is not None:
                departed_units += 1
        if vehicle['loads']:
            check_loaded_capacity(vid, vehicle_capacity(plan, vehicles[vid]),
                                  (cargo_size(cargo[load['cargo_id']]) for load in vehicle['loads']))

    if plan.get('contract')=='loading-unit-plan-v2':
        manual=business.get('manual_execution',{});tasks=sorted(manual.get('tasks',[]),key=lambda t:t['start'])
        for a,b in zip(tasks,tasks[1:]):
            if a['end']>b['start']:raise ValueError('共享人工任务重叠')
        unit_reviews={};secured={}
        equipment=business.get('equipment_execution',{}).get('tasks',[])
        for t in tasks:
            if t.get('resource_id')!='ASSISTANT-01' or t.get('mode')!='SIMULATION':raise ValueError('人工反馈身份无效')
            if t['kind']=='MANUAL_UNIT_REVIEW':
                key=(t['vehicle_id'],t['unit_id'])
                if key in unit_reviews or t['end']-t['start']!=10:raise ValueError('单元人工复核重复或时长无效')
                returns=[e for e in equipment if e.get('vehicle_id')==t['vehicle_id'] and e.get('cargo_id')==t['unit_id'] and e['kind']=='LOADER_RETURN']
                if len(returns)!=1 or t['start']<returns[0]['end']:raise ValueError('人工复核早于设备清场')
                unit_reviews[key]=t
            elif t['kind']=='MANUAL_VEHICLE_SECURING':
                if t['vehicle_id'] in secured or t['end']-t['start']!=60:raise ValueError('整车固定反馈无效')
                secured[t['vehicle_id']]=t
        for v in business['vehicles']:
            if v.get('departure') is None:continue
            fix=secured.get(v['id']);reviews=[unit_reviews.get((v['id'],l['cargo_id'])) for l in v['loads']]
            if not fix or not all(reviews) or fix['start']<max(t['end'] for t in reviews) or fix['end']+20>v['departure']:raise ValueError('车辆缺少完整人工复核、固定或离场检查')
        from cost_input import cost_geometry
        expected_geometry={c['id']+'-U1':cost_geometry(c) for c in plan['cargo']}
        actual_geometry={c['cargo_id']:{k:c[k] for k in expected_geometry[c['cargo_id']]} for c in business.get('unit_input_evidence',[])}
        if expected_geometry!=actual_geometry:raise ValueError('原生单元几何输入与冻结输入不一致')
    departed = {v['id'] for v in business['vehicles'] if v.get('departure') is not None}
    for order in loaded_by_order:
        vid = vehicle_by_order[order]
        if vid in departed and loaded_by_order[order] != order_quantities[order]:
            raise ValueError(f'订单 {order} 未装齐即离场')
    return len(loaded), bool(expected) and departed_units == len(expected)
