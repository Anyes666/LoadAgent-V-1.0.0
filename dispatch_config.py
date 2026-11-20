"""Versioned input adapters; no scheduling or packing algorithms live here."""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib, json, math, subprocess, sys
from pathlib import Path
from adapter import source_root, capabilities, preflight as s1_preflight
from warehouse import DEFAULTS, validate_params, sha
from dispatch_safety import cost_vehicle_issues
from dispatch_inputs import vehicle_capacity_issues
from cost_input import SCENARIO, SEARCH_LIMITS, configuration_issues, event_budget_issues

POLICIES = {
    'S1': ['src/loadagent/application/dispatch/dispatch_engine.py', 'src/loadagent/application/realtime/calendar_runtime.py',
        'src/loadagent/application/realtime/calendar_plan.py','src/loadagent/application/realtime/calendar_operations.py',
        'src/loadagent/application/simulation/precompute_driver.py','src/loadagent/application/dispatch/interactive.py','src/loadagent/application/dispatch/contracts.py',
        'src/loadagent/domain/benefit/dispatch_rules.py'],
    'COST_NATIVE': ['src/loadagent/application/dispatch/cost_arrangements.py', 'src/loadagent/application/dispatch/inventory_cost_runtime.py', 'src/loadagent/application/simulation/inventory_cost_loop.py',
        'src/loadagent/domain/inventory.py','src/loadagent/domain/inventory_cost_state.py','src/loadagent/domain/inventory_cost_loop.py',
        'src/loadagent/domain/cost_decision.py','src/loadagent/domain/task_responsibility.py',
        'src/loadagent/domain/business_contract.py','src/loadagent/application/realtime/calendar_resources.py',
        'src/loadagent/application/realtime/calendar_business.py'],
}
V2_ROOT = Path(__file__).resolve().parent/'v2-native'
COST_STRATEGIES = ('COST_NATIVE','COST_V2')
POLICIES['COST_V2'] = [*POLICIES['COST_NATIVE'], 'src/loadagent/application/dispatch/cost_v2/optimizer.py', 'src/loadagent/application/dispatch/cost_v2/compat_input.py']
GEOMETRY = 'src/loadagent/domain/packing/block_space_packing.py'

def identity(strategy):
    if strategy not in POLICIES: raise ValueError('请选择S1、COST_NATIVE 或 COST_V2')
    root = V2_ROOT if strategy=='COST_V2' else source_root()
    files = POLICIES[strategy] + [GEOMETRY, 'src/loadagent/application/inventory.py']
    if strategy=='COST_V2':files += ['src/loadagent/infrastructure/persistence/inventory.py',
        'src/loadagent/application/planner.py', 'src/loadagent/domain/packing/layout_refinement.py',
        'src/loadagent/domain/packing/loading_sequence.py', 'src/loadagent/domain/rules/rule_engine.py','src/loadagent/domain/packing/loading_units.py','src/loadagent/domain/packing/cargo_classifier.py','src/loadagent/domain/inventory.py','src/loadagent/domain/cost_decision.py']
    hashes = {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in files}
    adapters = ['dispatch_config.py', 'dispatch_safety.py', 'dispatch_service.py', 'dispatch_inputs.py']
    adapters += ['adapter.py', 'adapter_worker.py'] if strategy == 'S1' else ['cost_input.py', 'cost_runner.py', 'dispatch_worker.py', 'adapter_worker.py']
    if strategy=='COST_V2':adapters += ['cost_v2_adapter.py','cost_equipment.py','dispatch_trace.py','cost_v2_coordinator.py','cost_v2_event_intake.py','cost_v2_site.py','cost_v2_rolling_staging.py','dispatch_loading_units.py']
    # Keep the published hash keys stable for saved task identities.
    relocated = {
        'cost_v2_adapter.py': 'adapter.py',
        'cost_v2_coordinator.py': 'coordinator.py',
        'cost_v2_event_intake.py': 'event_intake.py',
        'cost_v2_site.py': 'site.py',
        'cost_v2_rolling_staging.py': 'rolling_staging.py',
    }
    root = Path(__file__).resolve().parent
    adapter_hashes = {
        p: hashlib.sha256(
            (root / 'workbench/cost_v2' / relocated[p] if p in relocated else root / p).read_bytes()
        ).hexdigest()
        for p in adapters
    }
    fingerprint = sha({'native': hashes, 'adapters': adapter_hashes})
    return {'strategy_id': strategy, 'strategy_version': strategy + '-native-' + fingerprint[:16],
            'source_hashes': hashes, 'adapter_hashes': adapter_hashes}

def strategies():
    result = []
    for sid, name in [('S1', '规则启发式调度'), ('COST_NATIVE', '成本优化调度'), ('COST_V2', '独立成本优化调度')]:
        try:
            item = identity(sid)
            if sid == 'S1' and 'S1' not in capabilities().get('strategies', []): raise ValueError('原生S1入口不可用')
            result.append({**item, 'name': name, 'available': True})
        except Exception as e: result.append({'strategy_id': sid, 'name': name, 'available': False, 'reason': str(e)})
    return result

def default_config():
    return {'schema': 'showcase-dispatch-config-v1', 'warehouse': dict(DEFAULTS),
            'options': {'strategy': 'S1', 'reference_economics_confirmed': False,
                        'load_seconds': 3, 'departure_seconds': 10, 'horizon_seconds': 3600},
            'auto_accept': False}

def preset(plan, strategy='COST_NATIVE', *, _packaged=False):
    if plan.get('source_kind') != 'SYNTHETIC_DEMO' and not (_packaged and strategy=='COST_V2' and plan.get('contract')=='loading-unit-plan-v2'): raise ValueError('受控预设仅供已登记的合成计划使用')
    if not plan.get('cargo') or not plan.get('vehicles'): raise ValueError('先选择完整双计划')
    start = min(x['arrival'] for x in plan['cargo'] + plan['vehicles'])
    end = (max(datetime.fromisoformat(x['arrival']) for x in plan['cargo'] + plan['vehicles']) + timedelta(hours=4)).isoformat()
    contract_root=(V2_ROOT if strategy=='COST_V2' else source_root())/'data/contracts'
    profile=json.loads((contract_root/'cost-decision-v1/hmc-profile.json').read_text('utf8'))
    policy=json.loads((contract_root/'research-pooling-v1/moderate-v1.json').read_text('utf8'))
    lanes = sorted({c['lane'] for c in plan['cargo']})
    policy.update(permission_version=policy['permission_version']+'-SHOWCASE-v1', valid_from=start, visible_at=start, valid_to=end)
    policy['scope'].update(scenario_ids=[SCENARIO], lane_ids=lanes)
    policy['permission_source']['ref'] = 'SHOWCASE_SYNTHETIC_PRESET; inherited native grouping limits'
    policy.pop('content_hash', None)
    orders = {}
    for c in plan['cargo']:
        orders.setdefault(c['order'], {'owner': 'DEMO-OWNER', 'customer_id': 'DEMO-CUSTOMER', 'destination_id': 'A1',
            'province_id': c.get('province'), 'ready_at': c['arrival'], 'deadline': end, 'unload_seq': 1,
            'quality_released': True, 'packaging_verified': True, 'fulfillment_evidence': 'SHOWCASE_SYNTHETIC_PRESET'})
        orders[c['order']]['ready_at'] = max(orders[c['order']]['ready_at'], c['arrival'])
    windows = [{'start': start, 'end': end}]
    cost = {'evidence_kind': 'SCENARIO_DESIGN', 'evidence_ref': 'SHOWCASE_SYNTHETIC_PRESET', 'mode': 'SIMULATION',
            'published_plan_confirmed': True, 'readiness_rule': '模拟直发，到场即就绪', 'start_at': start, 'horizon_end': end,
            'profile': profile, 'pooling_policy': policy, 'orders': orders,
            'vehicles': {v['id']: {'quote_cents': profile['trip_defaults_cents']['REGIONAL'],
                'quote_ref': 'SHOWCASE_SYNTHETIC_REGIONAL_900', 'payee': 'DEMO-CARRIER',
                'charge_start_kind': 'VEHICLE_ARRIVED', 'window_start': start, 'window_end': end} for v in plan['vehicles']},
            'operations': {'load_seconds_per_hu': 3, 'departure_seconds': 10,
                'resource_windows': {lane: deepcopy(windows) for lane in lanes},
                'resource_profile': {'schema': 'loadagent-resource-profile-v1', 'evidence_kind': 'ILLUSTRATIVE_ASSUMPTION',
                    'evidence_ref': 'SHOWCASE_SYNTHETIC_PRESET', 'pools': [
                        {'id': 'CREW', 'kind': 'LABOR', 'capacity': 2, 'windows': deepcopy(windows)},
                        {'id': 'HANDLER', 'kind': 'EQUIPMENT', 'capacity': 1, 'windows': deepcopy(windows)}],
                    'requirements': {lane: [{'pool_id': 'CREW', 'units': 2, 'release_at': 'LOADING_COMPLETED'},
                        {'pool_id': 'HANDLER', 'units': 1, 'release_at': 'VEHICLE_DEPARTED'}] for lane in lanes}}}}
    config = default_config(); config['options']['strategy'] = strategy; config['cost'] = cost
    config['warehouse']['storage_mode'] = 'direct'
    if strategy=='COST_V2':
        from cost_equipment import DEFAULT_EQUIPMENT
        config['cost']['operations']['equipment_schedule']=dict(DEFAULT_EQUIPMENT)
    return config

def probe_cost_contract(plan, cost, *, root=None):
    worker = Path(__file__).with_name('adapter_worker.py')
    try:
        request = json.dumps({'plan':plan,'cost':cost},ensure_ascii=False,allow_nan=False)
        result = subprocess.run([sys.executable,'-B',str(worker),str(root or source_root()),'validate-cost'],
                                input=request,capture_output=True,text=True,encoding='utf8',timeout=30)
        if result.returncode:
            raise ValueError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else '原生校验进程失败')
        return json.loads(result.stdout)['issues']
    except (KeyError, TypeError, ValueError, OSError, subprocess.TimeoutExpired) as e:
        return [{'code':'COST_NATIVE_VALIDATION','message':'COST原生输入校验不可用：'+str(e)}]


def compatibility(plan):
    """Preview admission with existing contracts, without persisting a draft."""
    from workbench.cost_v2.site import available_profiles, build_site_config
    results = []
    for strategy in ('S1', 'COST_NATIVE', 'COST_V2'):
        config = default_config()
        config['options']['strategy'] = strategy
        config_source = '待填写运行配置'
        confirmation_required = strategy == 'S1' and plan.get('source_kind') == 'SYNTHETIC_DEMO'
        try:
            if strategy == 'S1':
                config['options']['reference_economics_confirmed'] = True
                config_source = '参考计费输入检查'
            elif strategy=='COST_V2' and plan.get('contract')=='loading-unit-plan-v2':
                config=build_site_config(plan,'LOADING-UNITS-V2-SIM')
                config_source='打包单元仿真规格与费用（运行时须确认）'
                confirmation_required=True
            elif plan.get('source_kind') == 'SYNTHETIC_DEMO':
                config = preset(plan, strategy)
                config_source = '合成演示预设'
                if strategy == 'COST_V2':
                    profile = next((p for p in available_profiles() if p.get('dataset_sha256') == plan['sha256']), None)
                    if profile:
                        config = build_site_config(plan, profile['id'])
                        config_source = profile['label']
            checked = preflight(plan, strategy, config)
        except (ValueError, KeyError, TypeError) as error:
            checked = {'available':False, 'issues':[{'code':'CONFIGURATION_UNAVAILABLE', 'message':str(error)}]}
        results.append({
            'strategy_id':strategy, 'available':checked['available'], 'issues':checked['issues'],
            'config_source':config_source, 'reference_economics_confirmation_required':confirmation_required,
        })
    return {'schema':'showcase-strategy-compatibility-v1', 'dataset_sha256':plan['sha256'], 'strategies':results}


def preflight(plan, strategy, config, *, native_cost_check=probe_cost_contract):
    issues = []
    native_checked=False
    def issue(code, message): issues.append({'code': code, 'message': message})
    try: ident = identity(strategy)
    except Exception as e: ident = {}; issue('POLICY_UNAVAILABLE', str(e))
    if not plan.get('can_run'): issue('INVALID_PLAN', '需双计划完整且无导入错误')
    try: validate_params(config.get('warehouse', {}))
    except Exception as e: issue('WAREHOUSE_PARAMETERS', str(e))
    options = config.get('options')
    if not isinstance(options, dict):
        options = {}
        issue('INVALID_OPTIONS', '运行选项须为对象')
    if options.get('strategy') != strategy: issue('STRATEGY_MISMATCH', '配置策略与运行草稿不一致')
    if plan.get('contract')=='loading-unit-plan-v2' and strategy!='COST_V2':
        issue('LOADING_UNIT_STRATEGY','打包单元v2含正立、承压及人工工序，请使用 COST_V2；旧版数据继续按原契约运行')
        return {'available':False,'issues':issues,'identity':ident,'native_contract_checked':False}
    from dispatch_loading_units import contract_issues
    issues.extend(contract_issues(plan))
    if strategy == 'S1':
        if plan.get('source_kind') != 'SYNTHETIC_DEMO': issue('S1_ECONOMICS_EVIDENCE', '企业计划需补充费用证据，当前S1入口保留原有合成计划准入')
        if options.get('reference_economics_confirmed') is not True: issue('ECONOMICS_CONFIRMATION', '请确认合成计划使用原系统参考计费')
        for k in ['load_seconds', 'departure_seconds', 'horizon_seconds']:
            v = options.get(k)
            if type(v) not in (int, float) or not math.isfinite(v) or not 1 <= v <= 172800: issue('S1_PARAMETERS', k+'须为1–172800秒')
        checked = s1_preflight(plan, None if issues else options)
        capacity_issues = checked['capacity_issues']
        issues.extend(capacity_issues)
        capacity_messages = {i['message'] for i in capacity_issues}
        for message in checked['issues']:
            if message not in capacity_messages:issue('S1_INPUT', message)
    elif strategy in COST_STRATEGIES:
        cargo, vehicles = plan['cargo'], plan['vehicles']
        orders = len({c['order'] for c in cargo})
        rolling=strategy=='COST_V2'
        if not rolling and not 1 <= orders <= SEARCH_LIMITS['orders']: issue('ORDER_SEARCH_LIMIT', 'COST完整运行最多6个订单，不拆分服务集合')
        if not vehicles or (not rolling and len(vehicles)>SEARCH_LIMITS['vehicles']) or len({v['id'] for v in vehicles}) != len(vehicles):
            issue('VEHICLE_SEARCH_LIMIT', 'COST完整运行最多6辆唯一车辆')
        issues.extend(cost_vehicle_issues(plan,multi_lane=rolling))
        issues.extend(vehicle_capacity_issues(plan,independent_volume_limit=rolling))
        cost = config.get('cost')
        if all(type(c.get('quantity')) is int and c['quantity']>0 for c in cargo):
            trip_units=None
            if rolling:
                lane_counts=defaultdict(Counter)
                for row in cargo:
                    lane_counts[row['lane']][row['order']]+=row['quantity']
                profile=cost.get('profile') if isinstance(cost,dict) else None
                limits=profile.get('limits') if isinstance(profile,dict) else None
                window=limits.get('orders') if isinstance(limits,dict) else None
                if type(window) is not int or not 1<=window<=SEARCH_LIMITS['orders']:
                    window=SEARCH_LIMITS['orders']
                trip_units=max((sum(n for _,n in counts.most_common(window)) for counts in lane_counts.values()),default=0)
            issues.extend(event_budget_issues(sum(c['quantity'] for c in cargo), orders, len(vehicles),trip_units=trip_units,paged=rolling))
        if not cost:
            issue('COST_CONFIGURATION_REQUIRED', '请填写费用、就绪、期限、拼单和作业资源配置')
        elif not isinstance(cost, dict):
            issue('COST_CONTRACT', 'COST配置须为对象')
        else:
            if not rolling and any(field in cost for field in ('site_profile','handling_by_cargo','manual_hold_orders')):
                issue('SITE_PROFILE_INVALID','站点派生配置仅供 COST_V2 使用')
            issues.extend(configuration_issues(plan,cost,rolling=rolling))
            if strategy=='COST_V2':
                from cost_equipment import validate_equipment,layout_issues
                if cost.get('site_profile'):
                    from workbench.cost_v2.site import build_site_config
                    try:
                        expected=build_site_config(plan,cost['site_profile']['id'])
                        if cost!=expected['cost'] or config.get('warehouse')!=expected['warehouse']:
                            raise ValueError('冻结站点配置或来源已改变，请重新应用站点配置')
                    except (KeyError,ValueError,TypeError) as e:
                        issue('SITE_PROFILE_INVALID',str(e) or '站点配置不可用')
                elif 'handling_by_cargo' in cost or 'manual_hold_orders' in cost:
                    issue('SITE_PROFILE_INVALID','系统推导的货物属性须绑定站点配置')
                try: validate_equipment((cost.get('operations') or {}).get('equipment_schedule'),config.get('warehouse',{}))
                except (ValueError, KeyError, TypeError, AttributeError) as e: issue('EQUIPMENT_PARAMETERS',str(e))
            if not issues:
                native_checked=True
                if strategy=='COST_V2' and native_cost_check is probe_cost_contract:
                    issues.extend(probe_cost_contract(plan,cost,root=V2_ROOT))
                else: issues.extend(native_cost_check(plan,cost))
                if rolling and not cost.get('site_profile'):issues.extend(layout_issues(plan))
    else: issue('STRATEGY_INVALID', '仅支持 S1、COST_NATIVE 和 COST_V2')
    return {'available': not issues, 'issues': issues, 'identity': ident,'native_contract_checked':native_checked,
            'orders': len({c['order'] for c in plan['cargo']}), 'cargo_records': len(plan['cargo']),
            'physical_units': sum(c.get('quantity') or 0 for c in plan['cargo']), 'vehicles': len(plan['vehicles'])}
