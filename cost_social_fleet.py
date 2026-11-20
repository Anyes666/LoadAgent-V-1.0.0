"""Versioned P1 social-fleet cost projections and event-based settlement."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TZ = timezone(timedelta(hours=8))
INPUT_SCHEMA = 'social-fleet-cost-input-v1'
EVENTS = ('REQUESTED', 'ACCEPTED', 'ARRIVED', 'LOADING_STARTED', 'LOADING_COMPLETED',
          'SECURING_COMPLETED', 'DEPARTED', 'REJECTED', 'CANCELLED', 'RESCUE_CONFIRMED')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(value):
    return sha256(canonical(value)).hexdigest()


def bundle():
    result = {}
    for name, filename in [('contract', 'social_fleet_cost_contract_v1.json'),
                           ('catalog', 'social_fleet_vehicle_catalog_v1.json')]:
        raw = (ROOT / 'reference' / filename).read_bytes()
        result[name] = json.loads(raw)
        result[name + '_hash'] = digest(result[name])
    result['objective_config_hash'] = digest(result['contract']['objective'])
    return result


def stamp(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f'时间须为带时区的ISO字符串，收到 {value!r}') from None
    if result.tzinfo is None:
        raise ValueError(f'时间缺少时区 {value}')
    return result.astimezone(TZ)


def seconds(delta):
    return Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / 1000000


def number(value, field):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f'{field}须为有限非负数') from None
    if isinstance(value, bool) or not result.is_finite() or result < 0:
        raise ValueError(f'{field}须为有限非负数')
    return result


def cents(value):
    return int(value.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def duration_cost(duration, rate):
    return cents(number(duration, '作业秒数') * number(rate, '小时费率') / 3600)


def waiting_cost(arrival, loading, contract=None):
    contract = contract or bundle()['contract']
    elapsed = seconds(stamp(loading) - stamp(arrival))
    if elapsed < 0:
        raise ValueError('开始装车时间早于实际到场时间')
    billed = max(Decimal(0), elapsed - contract['vehicle_wait']['free_seconds'])
    return {'seconds': float(elapsed), 'billable_seconds': float(billed),
            'amount_cents': duration_cost(billed, contract['vehicle_wait']['rate_cents_per_hour'])}


def identifier(row, field='id'):
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{field}须为非空文本ID')
    return value


def unique(rows, label):
    if not isinstance(rows, list):
        raise ValueError(f'{label}须为数组')
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f'{label}每项须为对象')
        key = identifier(row)
        if key in result:
            raise ValueError(f'{label}存在重复ID {key}')
        result[key] = row
    return result


def merge_intervals(intervals):
    merged = []
    for start, end in sorted(intervals):
        if end < start:
            raise ValueError('作业区间结束早于开始')
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def interval_seconds(intervals):
    return sum((seconds(end - start) for start, end in merge_intervals(intervals)), Decimal(0))


def order_deadlines(orders):
    result = {}
    unit_ids = set()
    for oid, order in unique(orders, '订单').items():
        units = unique(order.get('units'), f'订单{oid}装载单元')
        if not units:
            raise ValueError(f'订单{oid}缺少装载单元')
        for uid, unit in units.items():
            if uid in unit_ids:
                raise ValueError(f'装载单元ID跨订单重复 {uid}')
            unit_ids.add(uid)
            if stamp(unit['ready_at']) < stamp(unit['arrived_at']):
                raise ValueError(f'单元{uid}就绪早于到场')
        first = min(stamp(u['arrived_at']) for u in units.values())
        template_deadlines = [stamp(order['template_deadline'])]
        template_deadlines.extend(stamp(u['template_deadline']) for u in units.values() if u.get('template_deadline'))
        template = min(template_deadlines)
        limit = min(first + timedelta(hours=48), template)
        if limit <= first:
            raise ValueError(f'订单{oid}截止须晚于首单元到场')
        result[oid] = {'first_arrival': first.isoformat(), 'template_deadline': template.isoformat(),
                       'deadline': limit.isoformat(), 'ready_at': max(stamp(u['ready_at']) for u in units.values()).isoformat()}
    return result


def resource_map(rows):
    resources = deepcopy(unique(rows, '资源'))
    for rid, resource in resources.items():
        if resource.get('kind') not in ('FORKLIFT', 'LABOR'):
            raise ValueError(f'资源{rid}的kind须为FORKLIFT或LABOR')
        resource['busy'] = merge_intervals([(stamp(i['start']), stamp(i['end'])) for i in resource.get('busy', [])])
        resource['windows'] = merge_intervals([(stamp(i['start']), stamp(i['end'])) for i in resource.get('windows', [])])
        if not resource['windows']:
            raise ValueError(f'资源{rid}缺少可用日历')
    return resources


def slot(resource, earliest, duration):
    """Find the next contiguous slot in a single identified resource calendar."""
    for window_start, window_end in resource['windows']:
        start = max(earliest, window_start)
        for busy_start, busy_end in resource['busy']:
            end = start + duration
            if (busy_start < end and start < busy_end) or (duration == timedelta(0) and busy_start <= start < busy_end):
                start = busy_end
        if start + duration <= window_end:
            return start
    raise ValueError(f"资源{resource['id']}日历没有可用区间")


def projection(task, arrival, orders, resources):
    ready = max(stamp(orders[oid]['ready_at']) for oid in task['order_ids'])
    start = max(arrival, ready, stamp(task['dock_ready_at']))
    work = task['work_plan']
    for operation in work:
        resource = resources[operation['resource_id']]
        start = max(start, slot(resource, start, timedelta(0)))
    timeline = []
    loading = None
    cursor = start
    for operation in work:
        resource = resources[operation['resource_id']]
        duration = timedelta(seconds=float(number(operation['duration_seconds'], '预测工时')))
        begin = slot(resource, cursor, duration)
        cursor = begin + duration
        resource['busy'] = merge_intervals(resource['busy'] + [(begin, cursor)])
        if operation['category'] == 'LOADING' and loading is None:
            loading = begin
        timeline.append({**operation, 'start': begin.isoformat(), 'end': cursor.isoformat()})
    deadline = min(stamp(orders[oid]['deadline']) for oid in task['order_ids'])
    if loading is None:
        raise ValueError(f"运输任务{task['id']}缺少LOADING预测工序")
    return {'arrival': arrival.isoformat(), 'loading_started': loading.isoformat(),
            'departed_at': cursor.isoformat(), 'deadline': deadline.isoformat(),
            'feasible': cursor <= deadline, 'reason': None if cursor <= deadline else 'TASK_DEADLINE', 'timeline': timeline}


def actual_operations(rows, tasks, resources, categories, observed):
    seen = {}
    intervals = defaultdict(list)
    for operation in rows:
        key = identifier(operation)
        if key in seen:
            if canonical(seen[key]) != canonical(operation):
                raise ValueError(f'作业事件{key}重复上报内容冲突')
            continue
        seen[key] = operation
        tid, rid = operation['task_id'], operation['resource_id']
        if tid not in tasks or rid not in resources:
            raise ValueError(f'作业事件{key}引用未知运输任务或资源')
        kind = resources[rid]['kind']
        category = operation.get('labor_cost_category') if kind == 'LABOR' else 'FORKLIFT'
        if kind == 'LABOR' and category not in categories:
            raise ValueError(f'作业事件{key}的labor_cost_category无效')
        start, end = stamp(operation['start']), stamp(operation['end'])
        if end < start or end > observed:
            raise ValueError(f'作业事件{key}的实际区间无效或晚于观测时间')
        intervals[rid].append((start, end, tid, category))
    totals = defaultdict(lambda: defaultdict(Decimal))
    evidence = []
    for rid, records in intervals.items():
        ordered = sorted(records)
        active = []
        groups = defaultdict(list)
        for start, end, tid, category in ordered:
            active = [r for r in active if r[1] > start]
            if any(r[0] < end and (r[2], r[3]) != (tid, category) for r in active):
                raise ValueError(f'资源{rid}存在跨任务或费用类别的重叠归属冲突')
            active.append((start, end, tid, category))
            groups[tid, category].append((start, end))
        for (tid, category), spans in groups.items():
            duration = interval_seconds(spans)
            component = 'forklift' if category == 'FORKLIFT' else 'packing_labor' if category == 'PRE_PACKING' else 'labor'
            totals[tid][component] += duration
            evidence.append({'task_id': tid, 'resource_id': rid, 'category': category, 'seconds': float(duration),
                             'intervals': [{'start': a.isoformat(), 'end': b.isoformat()} for a, b in merge_intervals(spans)]})
    return totals, evidence


def event_map(task, observed):
    seen, by_kind = {}, {}
    for event in task.get('events', []):
        eid = identifier(event)
        if eid in seen:
            if canonical(seen[eid]) != canonical(event):
                raise ValueError(f'事件{eid}重复上报内容冲突')
            continue
        seen[eid] = event
        kind = event.get('kind')
        if kind not in EVENTS or kind in by_kind:
            raise ValueError(f'运输任务{task["id"]}事件种类无效或重复 {kind}')
        if stamp(event['at']) > observed:
            raise ValueError(f'实际事件{eid}晚于观测时间')
        by_kind[kind] = event
    previous = None
    for kind in EVENTS[:7]:
        if kind in by_kind:
            current = stamp(by_kind[kind]['at'])
            if previous is not None and current < previous:
                raise ValueError(f'运输任务{task["id"]}事件顺序冲突')
            previous = current
    if 'DEPARTED' in by_kind and ('ACCEPTED' not in by_kind or 'LOADING_STARTED' not in by_kind or 'ARRIVED' not in by_kind):
        raise ValueError('发车结算缺少接单、到场或开装反馈')
    if ('CANCELLED' in by_kind or 'REJECTED' in by_kind) and 'DEPARTED' in by_kind:
        raise ValueError('取消或拒单与发车事件冲突')
    if 'REJECTED' in by_kind and 'ACCEPTED' in by_kind:
        raise ValueError('同一运输任务拒单与接单事件冲突')
    for kind in ('CANCELLED', 'REJECTED', 'RESCUE_CONFIRMED'):
        if kind in by_kind and not isinstance(by_kind[kind].get('responsible', True), bool):
            raise ValueError('费用责任responsible须为布尔值')
    for kind in ('CANCELLED', 'REJECTED'):
        if kind in by_kind:
            terminal = stamp(by_kind[kind]['at'])
            if any(stamp(e['at']) > terminal for k, e in by_kind.items() if k in EVENTS[:7]):
                raise ValueError('取消或拒单时间早于已有执行事件')
    return by_kind


def item(component, amount=None, status='KNOWN', **extra):
    return {'component_id': component, 'amount_cents': amount, 'status': status, **extra}


def summary(items):
    pending = [i['component_id'] for i in items if i['status'] not in ('KNOWN', 'NOT_APPLICABLE')]
    subtotal = sum(i['amount_cents'] for i in items if i['status'] in ('KNOWN', 'NOT_APPLICABLE'))
    return {'known_subtotal_cents': subtotal, 'total_cents': None if pending else subtotal,
            'status': 'UNKNOWN' if pending else 'KNOWN', 'incomplete_components': pending}


def calculate(payload):
    if not isinstance(payload, dict) or payload.get('schema') != INPUT_SCHEMA:
        raise ValueError(f'输入schema须为{INPUT_SCHEMA}')
    frozen = bundle()
    contract, catalog = frozen['contract'], frozen['catalog']
    if payload.get('strategy_id') != contract['strategy_id'] or payload.get('strategy_config_id') != contract['strategy_config_id']:
        raise ValueError('请选择COST_V2及独立配置SOCIAL_FLEET_V1')
    observed = stamp(payload['observed_at'])
    orders = order_deadlines(payload['orders'])
    if any(stamp(u['arrived_at']) > observed or stamp(u['ready_at']) > observed for o in payload['orders'] for u in o['units']):
        raise ValueError('实际到场时间晚于观测时间')
    resources = resource_map(payload['resources'])
    tasks = unique(payload['tasks'], '运输任务')
    vehicles = {v['id']: v for v in catalog['vehicles']}
    assigned = set()
    for tid, task in tasks.items():
        identifier(task, 'vehicle_id')
        if task.get('vehicle_type') not in vehicles:
            raise ValueError(f'任务{tid}引用未知车型')
        ids = task.get('order_ids')
        if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)) or any(oid not in orders for oid in ids):
            raise ValueError(f'任务{tid}订单引用无效')
        if assigned.intersection(ids):
            raise ValueError('同一整票订单被分配给多个运输任务')
        assigned.update(ids)
        if stamp(task['eta_min']) > stamp(task['eta_max']):
            raise ValueError(f'任务{tid}的ETA上下限颠倒')
        coverage = task.get('operation_coverage', [])
        if not isinstance(coverage, list) or any(c not in ('forklift', 'labor', 'packing_labor') for c in coverage):
            raise ValueError('operation_coverage须声明已完整采集的作业费用类别')
        for operation in unique(task.get('work_plan'), f'任务{tid}预测工序').values():
            if operation.get('resource_id') not in resources or operation.get('category') not in contract['labor_categories'] or operation['category'] == 'PRE_PACKING':
                raise ValueError(f'任务{tid}预测工序资源或类别无效')
            duration = number(operation['duration_seconds'], '预测工时')
            if duration == 0 or duration > 172800:
                raise ValueError('预测工时须大于0且不超过48小时')
    hours, interval_evidence = actual_operations(payload.get('operations', []), tasks, resources, contract['labor_categories'], observed)
    midpoint_resources, conservative_resources = deepcopy(resources), deepcopy(resources)
    results = []
    issues = []
    for tid, task in tasks.items():
        quote = int(vehicles[task['vehicle_type']]['freight']) * 100
        eta_min, eta_max = stamp(task['eta_min']), stamp(task['eta_max'])
        projections = {}
        for name, arrival, calendar in [('midpoint', eta_min + (eta_max - eta_min) / 2, midpoint_resources),
                                         ('conservative', eta_max, conservative_resources)]:
            try:
                candidate_calendar = deepcopy(calendar)
                projections[name] = projection(task, arrival, orders, candidate_calendar)
                if projections[name]['feasible']:
                    calendar.clear()
                    calendar.update(candidate_calendar)
            except ValueError as error:
                projections[name] = {'feasible': False, 'reason': 'RESOURCE_CALENDAR', 'detail': str(error)}
        midpoint = projections['midpoint']
        estimate_items = [item('transport', quote)]
        if 'loading_started' in midpoint:
            wait = waiting_cost(midpoint['arrival'], midpoint['loading_started'], contract)
            estimate_items.append(item('vehicle_wait', wait['amount_cents'], seconds=wait['seconds']))
        else:
            estimate_items.append(item('vehicle_wait', status='UNKNOWN', reason='资源日历无可行投影'))
        estimated = {'items': estimate_items, **summary(estimate_items), 'arrival_scenario': 'ETA_MIDPOINT',
                     'label': contract['objective']['label'], 'projections': projections,
                     'objective_cents': summary(estimate_items)['total_cents'],
                     'feasible': midpoint['feasible'] and projections['conservative']['feasible']}
        events = event_map(task, observed)
        accepted, departed = 'ACCEPTED' in events, 'DEPARTED' in events
        committed = {'quote_cents': quote if accepted else None, 'status': 'COMMITTED' if accepted else 'NOT_COMMITTED',
                     'accepted_at': events.get('ACCEPTED', {}).get('at'), 'cancelled': 'CANCELLED' in events,
                     'responsibilities': [{'kind': kind, 'responsible': event.get('responsible', True), 'event_id': event['id']}
                                          for kind, event in events.items() if kind in ('CANCELLED', 'RESCUE_CONFIRMED')]}
        actual = [item('transport', quote if departed else 0 if 'REJECTED' in events or 'CANCELLED' in events else None,
                       'KNOWN' if departed else 'NOT_APPLICABLE' if 'REJECTED' in events or 'CANCELLED' in events else 'PENDING')]
        if 'ARRIVED' in events:
            end = events.get('LOADING_STARTED', {}).get('at', observed.isoformat())
            wait = waiting_cost(events['ARRIVED']['at'], end, contract)
            actual.append(item('vehicle_wait', wait['amount_cents'], 'KNOWN' if 'LOADING_STARTED' in events else 'PROVISIONAL',
                               seconds=wait['seconds'], billable_seconds=wait['billable_seconds']))
        else:
            actual.append(item('vehicle_wait', 0, 'NOT_APPLICABLE' if 'REJECTED' in events or 'CANCELLED' in events else 'PENDING'))
        for component, rate in [('forklift', contract['forklift_rate_cents_per_hour']),
                                ('labor', contract['labor_rate_cents_per_hour']), ('packing_labor', contract['labor_rate_cents_per_hour'])]:
            duration = hours[tid].get(component, Decimal(0))
            covered = component in task.get('operation_coverage', [])
            recorded = component in hours[tid]
            state = 'KNOWN' if covered else 'PROVISIONAL' if recorded else 'UNKNOWN'
            actual.append(item(component, duration_cost(duration, rate) if covered or recorded else None, state,
                               seconds=float(duration), reason=None if covered else '实际工时采集范围待补齐'))
        packaging = task.get('packaging_costs', {})
        for component in ('carrier', 'material'):
            amount = packaging.get(component + '_cents')
            if amount is not None:
                parsed = number(amount, component)
                if parsed != parsed.to_integral_value():
                    raise ValueError('包装费用须为整数分')
                amount = int(parsed)
            actual.append(item(component, amount, 'KNOWN' if amount is not None else 'UNKNOWN', reason=None if amount is not None else '包装费用待补'))
        for component, kind in [('cancellation', 'CANCELLED'), ('rescue', 'RESCUE_CONFIRMED')]:
            incurred = kind in events and events[kind].get('responsible', True)
            actual.append(item(component, None if incurred else 0, 'UNKNOWN' if incurred else 'NOT_APPLICABLE',
                               reason='已发生责任，费用待确认' if incurred else None))
        if departed:
            for oid in task['order_ids']:
                if stamp(events['LOADING_STARTED']['at']) < stamp(orders[oid]['ready_at']):
                    issues.append({'code': 'ORDER_NOT_READY', 'task_id': tid, 'order_id': oid})
                if stamp(events['DEPARTED']['at']) > stamp(orders[oid]['deadline']):
                    issues.append({'code': 'ORDER_DEADLINE', 'task_id': tid, 'order_id': oid, 'deadline': orders[oid]['deadline']})
        metrics = {}
        for label, begin, end in [('response_seconds', 'REQUESTED', 'ACCEPTED'), ('travel_seconds', 'ACCEPTED', 'ARRIVED'),
                                  ('vehicle_wait_seconds', 'ARRIVED', 'LOADING_STARTED'), ('loading_seconds', 'LOADING_STARTED', 'LOADING_COMPLETED'),
                                  ('operation_seconds', 'LOADING_STARTED', 'DEPARTED')]:
            metrics[label] = float(seconds(stamp(events[end]['at']) - stamp(events[begin]['at']))) if begin in events and end in events else None
        goods = []
        for order in payload['orders']:
            if order['id'] not in task['order_ids']:
                continue
            for unit in order['units']:
                goods.append({'order_id': order['id'], 'unit_id': unit['id'],
                              'arrival_to_ready_seconds': float(seconds(stamp(unit['ready_at']) - stamp(unit['arrived_at']))),
                              'ready_to_loading_seconds': float(seconds(stamp(events['LOADING_STARTED']['at']) - stamp(unit['ready_at']))) if 'LOADING_STARTED' in events else None,
                              'arrival_to_departure_seconds': float(seconds(stamp(events['DEPARTED']['at']) - stamp(unit['arrived_at']))) if departed else None})
        results.append({'task_id': tid, 'vehicle_id': task['vehicle_id'], 'vehicle_type': task['vehicle_type'],
                        'order_ids': task['order_ids'], 'deadline': min(orders[oid]['deadline'] for oid in task['order_ids']),
                        'estimated': estimated, 'committed': committed, 'actual': {'items': actual, **summary(actual)},
                        'metrics': metrics, 'goods_metrics': goods})
    identity = {'strategy_id': contract['strategy_id'], 'strategy_config_id': contract['strategy_config_id'],
                'cost_contract_id': contract['id'], 'cost_contract_version': contract['version'], 'cost_contract_hash': frozen['contract_hash'],
                'vehicle_catalog_version': catalog['version'], 'vehicle_catalog_hash': frozen['catalog_hash'],
                'objective_config_hash': frozen['objective_config_hash'], 'input_snapshot_hash': digest(payload),
                'calculator_code_hash': sha256(Path(__file__).read_bytes()).hexdigest()}
    all_items = [{**i, 'component_id': t['task_id'] + '/' + i['component_id']} for t in results for i in t['actual']['items']]
    pending_orders = sorted(oid for oid in orders if not any(oid in t['order_ids'] and t['actual']['items'][0]['status'] == 'KNOWN' for t in results))
    result = {'schema': 'social-fleet-cost-result-v1', 'mode': 'SIMULATED', 'identity': identity,
            'snapshot': {'input': deepcopy(payload), 'contract': contract, 'vehicle_catalog': catalog},
            'orders': orders, 'tasks': results, 'resource_intervals': interval_evidence,
            'actual_summary': summary(all_items),
            'postcheck': {'passed': False if issues else None if pending_orders else True,
                          'status': 'FAILED' if issues else 'PENDING' if pending_orders else 'PASSED',
                          'issues': issues, 'pending_orders': pending_orders},
            'backlog': {'order_count': len(pending_orders), 'unit_count': sum(len(o['units']) for o in payload['orders'] if o['id'] in pending_orders),
                        'staging_occupancy_seconds': None, 'staging_status': '未提供暂存进出记录'},
            'unassigned_orders': sorted(set(orders) - assigned)}
    result['result_hash'] = digest(result)
    return result


def sample():
    return json.loads((ROOT / 'reference/social_fleet_cost_sample_v1.json').read_text('utf-8'))


def read_snapshot(result):
    """Verify and replay recorded P1 amounts using their frozen input and rules."""
    if not isinstance(result, dict) or result.get('schema') != 'social-fleet-cost-result-v1':
        raise ValueError('费用快照版本无效')
    content = {key: value for key, value in result.items() if key != 'result_hash'}
    if digest(content) != result.get('result_hash'):
        raise ValueError('费用快照内容哈希不匹配')
    frozen, identity = result['snapshot'], result['identity']
    checks = {'cost_contract_hash': digest(frozen['contract']),
              'vehicle_catalog_hash': digest(frozen['vehicle_catalog']),
              'objective_config_hash': digest(frozen['contract']['objective']),
              'input_snapshot_hash': digest(frozen['input'])}
    if any(identity.get(key) != value for key, value in checks.items()):
        raise ValueError('费用快照输入或契约身份不匹配')
    return deepcopy(result)
