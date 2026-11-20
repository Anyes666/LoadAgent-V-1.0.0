"""COST input contract for the showcase inventory-loop adapter."""
from copy import deepcopy
from datetime import datetime, timedelta
import math

from dispatch_inputs import DIMENSION_SOURCES, cargo_size, explicit_flag, positive_number

SCENARIO = 'SHOWCASE-COST'
INITIAL_EVENT_LIMIT = 512
FEEDBACK_EVENT_LIMIT = 256
ARRIVAL_EVENTS_PER_UNIT = 4  # receive, pick, pack, outbound arrival
TRIP_FEEDBACK_OVERHEAD = 4   # handling started, loading completed, departed, released
SEARCH_LIMITS = {'orders':6,'vehicles':6,'candidates':512,'states':30000,'seconds':60}
CHARGE_START = {'VEHICLE_ARRIVED','VEHICLE_COMMITTED','BILLING_STARTED'}
EVIDENCE_KINDS = {'SCENARIO_DESIGN','CONTRACT_CONFIRMED'}


def issue(code, message):
    return {'code':code,'message':message}


def initial_event_count(units, orders, vehicles):
    return ARRIVAL_EVENTS_PER_UNIT*units + orders + vehicles


def event_budget_issues(units, orders, vehicles, *, trip_units=None, paged=False):
    issues = []
    initial = initial_event_count(units, orders, vehicles)
    if not paged and initial > INITIAL_EVENT_LIMIT:
        issues.append(issue('LOOP_EVENT_LIMIT', f'转换后初始事件 {initial} 条，原生上限 {INITIAL_EVENT_LIMIT}'))
    feedback = (units if trip_units is None else trip_units) + TRIP_FEEDBACK_OVERHEAD
    if feedback > FEEDBACK_EVENT_LIMIT:
        issues.append(issue('EXECUTION_SCHEDULE_LIMIT', f'单车次执行反馈最坏上界 {feedback} 条，原生上限 {FEEDBACK_EVENT_LIMIT}'))
    return issues


def configured_cargo(row,cost):
    flags=cost.get('handling_by_cargo',{}).get(row['id'])
    return {**row,'raw':{**row['raw'],**flags}} if flags is not None else row


def cost_geometry(row):
    dims, weight = cargo_size(row)
    if row.get('loading_unit'):
        u=row['loading_unit'];p=u['profile']
        return {'length_cm':dims[0]*100,'width_cm':dims[1]*100,'height_cm':dims[2]*100,'weight_kg':weight,
            'fragile':False,'can_stack':p['max_layers']>1,'can_rotate':True,'source':'SCENARIO','category':'general','shape':'box',
            'loading_unit_version':'loading-unit-plan-v2','unit_id':u['unit_id'],'packaging_profile':p['id'],'packaging_kind':p['kind'],
            'profile_version':p['version'],'profile_hash':u['profile_hash'],'upright_only':True,'max_top_kg':p['max_top_kg'],
            'max_layers':p['max_layers'],'support_mode':p['support'],'contents_fragile':u['contents_fragile'],'max_gross_kg':p['max_gross_kg']}
    length, width, height = (positive_number(d*100, '单件厘米尺寸') for d in dims)
    flags = {native:explicit_flag(row['raw'].get(field), field) for field,native in
             [('易碎','fragile'),('允许堆叠','can_stack'),('允许旋转','can_rotate')]}
    raw_bearing = row['raw'].get('承压状态')
    if flags['can_stack'] and not explicit_flag(raw_bearing, '承压状态'):
        raise ValueError('COST原生货物接口无法表达允许堆叠但禁止承压，请明确可执行的装载约束')
    source = DIMENSION_SOURCES.get(row['dimension_source'])
    if source is None:
        raise ValueError('单件尺寸来源待确认')
    return {'length_cm':length,'width_cm':width,'height_cm':height,'weight_kg':weight,
            **flags,'source':source,'category':'general','shape':'box'}


def beijing(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(hours=8):
        raise ValueError('时间须包含北京时间偏移 +08:00')
    return stamp


def text(value, field):
    if not isinstance(value, str) or not value.strip() or value.strip().upper() == 'UNKNOWN':
        raise ValueError(f'{field}须明确填写')
    return value


def identifier(value, field):
    text(value, field)
    if len(value)>160 or value != value.strip():
        raise ValueError(f'{field}不得超过160字符或带首尾空格')


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def profile_issues(profile, evidence, order_count, vehicle_count):
    issues = []
    if (profile.get('schema')!='loadagent-cost-profile-v1' or profile.get('status')!='ACTIVE'
        or profile.get('currency')!='CNY' or profile.get('evidence')!=evidence):
        issues.append(issue('COST_CONTRACT', '费用契约的版本状态、币种或依据与运行配置不一致'))
    for field in ('basis_ref','version','obligation_scope_evidence'):
        try:
            text(profile.get(field), '费用配置 '+field)
        except ValueError as e:
            issues.append(issue('INCOMPLETE_COST', str(e)))
    if profile.get('obligation_scope')!='NEW_ACCEPTED_TRIPS':
        issues.append(issue('COST_CONTRACT','需明确新增车次责任范围'))
    rate = profile.get('wait_rate_cents_per_hour')
    if rate is None:
        issues.append(issue('INCOMPLETE_COST','车辆等待费率缺失'))
    elif not integer(rate):
        issues.append(issue('WAIT_RATE_INVALID','车辆等待费率须为非负整数分'))
    if not integer(profile.get('free_wait_seconds')):
        issues.append(issue('COST_UNIT_INVALID','免费等待秒数须为非负整数'))
    for field in ('cancel_before_start_cents','external_rescue_cents'):
        if field not in profile or (profile[field] is not None and not integer(profile[field])):
            issues.append(issue('COST_UNIT_INVALID',f'{field} 须明确为非负整数分或 null（未知）'))
    components = profile.get('quote_includes')
    reserved = {'quote','wait','rescue','trip_quote','vehicle_wait','external_rescue'}
    if (not isinstance(components,list) or not all(isinstance(c,str) and c.strip() and c not in reserved for c in components)
        or len(components)!=len(set(components))):
        issues.append(issue('COST_CONTRACT','quote_includes 须为唯一且不冲突的费用组成列表'))
    if not isinstance(profile.get('internal_supply'),dict):
        issues.append(issue('COST_CONTRACT','internal_supply 须为内部供给依据对象'))
    review = profile.get('general_review_seconds')
    if not integer(review,1) or review>3600:
        issues.append(issue('REVIEW_INTERVAL_INVALID','复核间隔须为 1–3600 整数秒'))
    horizons = profile.get('wait_horizons_minutes')
    if not isinstance(horizons,list) or not horizons or not all(integer(m) and m<=60 for m in horizons):
        issues.append(issue('WAIT_HORIZON_INVALID','等待候选须提供 0–60 的整数分钟列表'))
    limits = profile.get('limits')
    if not isinstance(limits,dict) or any(not integer(limits.get(k),1) or limits[k]>cap for k,cap in SEARCH_LIMITS.items()):
        issues.append(issue('SEARCH_LIMIT_INVALID','COST搜索预算缺失、格式无效或超限'))
    else:
        if order_count>limits['orders']:
            issues.append(issue('ORDER_SEARCH_LIMIT','完整服务集合超过本Run冻结的订单搜索预算'))
        if vehicle_count>limits['vehicles']:
            issues.append(issue('VEHICLE_SEARCH_LIMIT','车辆完整集合超过本Run冻结的车辆搜索预算'))
    return issues


def order_input(row, contract, start, end):
    for field in ('owner','customer_id','destination_id','province_id'):
        identifier(contract.get(field), field)
    identifier(row['order'], '订单号')
    identifier(row['id'], '货物ID')
    identifier(row['id']+'-U'+str(row['quantity']), '物理件编号')
    identifier('ST-'+row['id']+'-U'+str(row['quantity']), '库存编号')
    if not integer(contract.get('unload_seq'),1):
        raise ValueError('卸货顺序须为正整数')
    if contract.get('quality_released') is not True or contract.get('packaging_verified') is not True:
        raise ValueError('缺少质量放行或包装确认')
    text(contract.get('fulfillment_evidence'), '履约依据')
    if not start <= beijing(row['arrival']) <= beijing(contract['ready_at']) < beijing(contract['deadline']) <= end:
        raise ValueError('到场、就绪、截止时间顺序无效或超出运行时窗')
    cost_geometry(row)


def vehicle_terms(row, contract, start, end):
    identifier(row['id'], '车辆ID')
    if not integer(contract.get('quote_cents')):
        raise ValueError('逐车报价须为非负整数分')
    text(contract.get('quote_ref'), '报价依据')
    text(contract.get('payee'), '收款方')
    kind = contract.get('charge_start_kind')
    if kind not in CHARGE_START:
        raise ValueError('车辆计费起点类型无效')
    if kind=='BILLING_STARTED' and beijing(contract['charge_start_at'])>end:
        raise ValueError('明确计费起点晚于运行结束')
    if not start <= beijing(row['arrival']) <= end or not start <= beijing(contract['window_start']) < beijing(contract['window_end']) <= end:
        raise ValueError('车辆到场或服务窗口无效')


def configuration_issues(plan, cost, *, rolling=False):
    issues = []
    evidence = cost.get('evidence_kind')
    if (cost.get('mode')!='SIMULATION' or not isinstance(evidence,str) or evidence not in EVIDENCE_KINDS
        or (evidence=='SCENARIO_DESIGN' and plan.get('source_kind')!='SYNTHETIC_DEMO' and not (plan.get('contract')=='loading-unit-plan-v2' and cost.get('loading_unit_assumptions_confirmed') is True))):
        issues.append(issue('COST_CONTRACT','需明确仿真配置依据，未登记为合成的数据须提供已确认契约'))
    try:
        text(cost.get('evidence_ref'), '配置依据')
    except ValueError as e:
        issues.append(issue('COST_CONTRACT',str(e)))
    if cost.get('published_plan_confirmed') is not True:
        issues.append(issue('COST_CONTRACT','请确认到场计划作为已发布预测'))
    if cost.get('requires_vehicle_return'):
        issues.append(issue('TURNAROUND_UNSUPPORTED','本入口只支持单次车辆服务'))
    profile = cost.get('profile')
    if isinstance(profile,dict):
        counts=(0,0) if rolling else (len({c['order'] for c in plan['cargo']}),len(plan['vehicles']))
        issues.extend(profile_issues(profile,evidence,*counts))
    else:
        issues.append(issue('COST_CONTRACT','缺少费用配置对象'))
    if not cost.get('pooling_policy'):
        issues.append(issue('POOL_PERMISSION_UNKNOWN','缺少明确拼单权限'))
    ops = cost.get('operations')
    if not isinstance(ops,dict) or not ops.get('resource_windows') or not ops.get('resource_profile'):
        issues.append(issue('RESOURCE_UNKNOWN','缺少资源日历或能力配置'))
    if isinstance(ops,dict) and (not integer(ops.get('load_seconds_per_hu'),1) or not integer(ops.get('departure_seconds'))):
        issues.append(issue('COST_CONTRACT','作业处理秒数无效'))
    try:
        start, end = beijing(cost['start_at']), beijing(cost['horizon_end'])
        if start>=end:
            raise ValueError('运行结束须晚于开始')
        if isinstance(ops,dict) and integer(ops.get('load_seconds_per_hu'),1) and integer(ops.get('departure_seconds')):
            timedelta(seconds=sum(c.get('quantity') or 0 for c in plan['cargo'])*ops['load_seconds_per_hu']+ops['departure_seconds'])
    except (KeyError,TypeError,ValueError,OverflowError) as e:
        return issues+[issue('COST_CONTRACT',f'运行时间窗或作业时长无效：{e}')]
    for rows, key, field, check in (
        (plan['cargo'],'orders','order',order_input), (plan['vehicles'],'vehicles','id',vehicle_terms)
    ):
        for row in rows:
            try:
                check(configured_cargo(row,cost) if key=='orders' else row,cost[key][row[field]],start,end)
            except (AttributeError,KeyError,TypeError,ValueError,OverflowError) as e:
                issues.append(issue('COST_CONTRACT',f"{key} {row[field]}（Excel第 {row['row']} 行）：{e}"))
    return issues


def pooling_policy(raw):
    from src.loadagent.domain.business_contract import pooling_policy_hash
    policy = deepcopy(raw)
    if 'content_hash' not in policy:
        policy['content_hash'] = pooling_policy_hash(policy)
    return policy


def native_contract_issues(plan, cost):
    """Use the loaded native source's pure resource and pooling validators."""
    from src.loadagent.application.realtime.calendar_resources import (
        normalize_resource_profile, normalize_resource_windows, resource_requirements,
    )
    from src.loadagent.domain.business_contract import validate_pooling_policy

    lanes = sorted({c['lane'] for c in plan['cargo']})
    ops = cost['operations']
    issues = []
    try:
        policy = pooling_policy(cost['pooling_policy'])
        errors = validate_pooling_policy(policy,evaluation_context={
            'mode':'SIMULATION','scenario_id':SCENARIO,'evaluated_at':cost['start_at'],
            'expected_permission_version':policy.get('permission_version'),
            'expected_content_hash':policy.get('content_hash'),
        })
        if errors:
            raise ValueError('、'.join(errors))
        for field in ('valid_from','valid_to','visible_at'):
            beijing(policy[field])
        uncovered=set(lanes)-set(policy['scope']['lane_ids'])
        if uncovered:
            raise ValueError('拼单政策未覆盖服务专线 '+', '.join(sorted(uncovered)))
    except (AttributeError,KeyError,TypeError,ValueError) as e:
        issues.append(issue('POOL_POLICY_INVALID',f'拼单政策无效：{e}'))
    try:
        windows = normalize_resource_windows(ops['resource_windows'])
        resources = normalize_resource_profile(ops['resource_profile'])
        declared_windows = list(ops['resource_windows'].values())
        declared_windows.extend(pool['windows'] for pool in ops['resource_profile']['pools'])
        for entries in declared_windows:
            for window in entries:
                beijing(window['start'])
                beijing(window['end'])
        pools = {pool['id']:pool for pool in resources['pools']}
        start, end = beijing(cost['start_at']), beijing(cost['horizon_end'])
        def covers(entries):
            return any(beijing(w['start']) < end and beijing(w['end']) > start for w in entries)
        for lane in lanes:
            required=resource_requirements({'resource_profile':resources},lane)
            if not covers(windows.get(lane,[])) or any(not covers(pools[row['pool_id']]['windows']) for row in required):
                raise ValueError('专线 '+lane+' 及所需资源池须有覆盖运行时段的日历')
        if cost['evidence_kind']=='CONTRACT_CONFIRMED' and resources['evidence_kind']!='CONTRACT_CONFIRMED':
            raise ValueError('已确认的运行契约须提供已确认资源依据')
    except (AttributeError,KeyError,TypeError,ValueError,OverflowError) as e:
        issues.append(issue('RESOURCE_INVALID',f'资源配置无效：{e}'))
    return issues
