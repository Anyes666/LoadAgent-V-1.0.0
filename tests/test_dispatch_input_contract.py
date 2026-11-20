"""P0-B capacity, conversion and native input contract boundaries."""
from copy import deepcopy

import pytest

from adapter import converted
from cost_input import cost_geometry, event_budget_issues
from dispatch_config import default_config, preflight, preset
from dispatch_inputs import S1_FLAGS, vehicle_capacity
from dispatch_safety import validate_result
from test_dispatch_entry import approved_plan


def config(plan, strategy):
    if strategy=='COST_NATIVE':
        return preset(plan)
    result = default_config()
    result['options']['reference_economics_confirmed'] = True
    return result


@pytest.mark.parametrize('strategy', ['S1','COST_NATIVE'])
def test_vehicle_capacity_admission_and_source(strategy):
    plan = approved_plan()
    vehicle = plan['vehicles'][0]
    cfg = config(plan, strategy)
    cap = vehicle_capacity(plan,vehicle)
    assert cap['declared_max_volume_m3'] == cap['geometry_volume_m3'] == cap['effective_volume_m3'] == 18
    assert cap['source'] == {'dataset_sha256':plan['sha256'],'source_kind':'SYNTHETIC_DEMO',
                             'sheet':'车辆到场计划','row':2,'vehicle_type':'6.8米'}
    vehicle['volume'] = vehicle['raw']['最大容积立方米'] = 17.5
    checked = preflight(plan,strategy,cfg)
    volume = next(i for i in checked['issues'] if i['code']=='VEHICLE_VOLUME_UNSUPPORTED')
    assert (volume['vehicle_id'],volume['row']) == ('V0001',2)
    assert '17.5 m³' in volume['message']
    assert vehicle_capacity(plan,vehicle)['geometry_volume_m3'] == 18

    vehicle['volume'] = vehicle['raw']['最大容积立方米'] = 18.01
    assert vehicle_capacity(plan,vehicle)['effective_volume_m3'] == 18
    assert preflight(plan,strategy,cfg)['available']

    vehicle['weight'] *= 2
    assert 'VEHICLE_SPEC_INVALID' in {i['code'] for i in preflight(plan,strategy,cfg)['issues']}


def test_s1_explicit_flags_and_capacity_payload():
    plan = approved_plan()
    raw = plan['cargo'][0]['raw']
    raw.update(dict(zip(S1_FLAGS, ('是', 'NO', 1, 0, False, True))))
    raw['仿真报价元'] = '120.5'
    events = converted(plan,3,10)['events']
    cargo = events[0]['payload']
    assert [cargo[k] for k in S1_FLAGS.values()] == [True,False,True,False,False,True]
    assert all(type(cargo[k]) is bool for k in S1_FLAGS.values())
    assert cargo['freight_currency'] == 120.5 and raw['历史运费元'] is None
    vehicle = events[-1]['payload']
    assert vehicle['vehicle_spec']['max_weight_kg'] == vehicle['capacity_evidence']['max_weight_kg']
    assert vehicle['capacity_evidence']['effective_volume_m3'] == 18
    for value, reason in [(None,'未明确'),('UNKNOWN','未明确'),('maybe','格式无效')]:
        raw['允许旋转'] = value
        checked = preflight(plan,'S1',config(plan,'S1'))
        assert any('允许旋转'+reason in i['message'] for i in checked['issues'])
        with pytest.raises(ValueError,match='允许旋转'):
            converted(plan,3,10)


@pytest.mark.parametrize('strategy', ['S1','COST_NATIVE'])
@pytest.mark.parametrize('field, value, reason', [('单件重量千克',100000,'超过最大载重'),('长度米',25,'超过有效容积')])
def test_result_capacity_uses_frozen_piece_values(strategy, field, value, reason):
    plan = approved_plan()
    cargo = plan['cargo'][0]
    cargo['raw'][field] = value
    # Ignore totals or geometry asserted by an output payload. Check the actual
    # loaded physical unit against the frozen Excel values.
    vid = plan['vehicles'][0]['id']
    prefix = f"{cargo['lane']}/{cargo['order']}"
    if strategy=='COST_NATIVE':
        prefix += '-'+cargo['id']
    pid = prefix+'-1'
    placement = {'physical_id':pid,'record_id':cargo['id'],'vehicle_id':vid,'ref':'P'}
    result = {'strategy':strategy,'actual_strategy':strategy,'placements':[placement],
              'vehicles':[{'id':vid,'loads':[{'physical_id':pid,'cargo_id':cargo['id'],
                                           'placement_ref':'P','placement':placement}]}]}
    with pytest.raises(ValueError,match=reason):
        validate_result(plan,strategy,result)


def test_cost_geometry_source_and_unsupported_bearing():
    row = approved_plan()['cargo'][0]
    for provided, native in [('measured','MEASURED'),('declared','DECLARED'),('synthetic','SCENARIO')]:
        row['dimension_source'] = provided
        assert cost_geometry(row)['source'] == native
    row['raw']['承压状态'] = False
    with pytest.raises(ValueError,match='禁止承压'):
        cost_geometry(row)
    row['raw']['允许堆叠'] = False
    assert cost_geometry(row)['can_stack'] is False
    row['dimension_source'] = 'UNKNOWN'
    with pytest.raises(ValueError,match='尺寸来源'):
        cost_geometry(row)


def test_cost_config_validates_fee_and_time_before_native_call():
    plan = approved_plan()
    baseline = preset(plan)
    mutations = [
        (lambda cfg: cfg['profile'].update(general_review_seconds=0),'REVIEW_INTERVAL_INVALID','复核间隔'),
        (lambda cfg: cfg['profile'].update(wait_horizons_minutes=[61]),'WAIT_HORIZON_INVALID','等待候选'),
        (lambda cfg: cfg['profile'].update(quote_includes=['wait']),'COST_CONTRACT','quote_includes'),
        (lambda cfg: cfg['profile'].pop('external_rescue_cents'),'COST_UNIT_INVALID','external_rescue_cents'),
        (lambda cfg: cfg['vehicles']['V0001'].update(charge_start_kind='BILLING_STARTED'),'COST_CONTRACT','charge_start_at'),
        (lambda cfg: cfg['vehicles']['V0001'].update(window_end='2025-07-01T08:00:00'),'COST_CONTRACT','+08:00'),
        (lambda cfg: next(iter(cfg['orders'].values())).update(unload_seq=0),'COST_CONTRACT','卸货顺序'),
        (lambda cfg: cfg.update(published_plan_confirmed='yes'),'COST_CONTRACT','已发布预测'),
    ]
    def unexpected(*_):
        pytest.fail('无效的静态配置进入了原生校验')
    for mutate, code, message in mutations:
        changed = deepcopy(baseline)
        mutate(changed['cost'])
        issues = preflight(plan,'COST_NATIVE',changed,native_cost_check=unexpected)['issues']
        assert any(i['code']==code and message in i['message'] for i in issues), issues


def test_cost_native_validates_pooling_and_resources():
    plan = approved_plan()
    baseline = preset(plan)
    changed = deepcopy(baseline)
    policy = changed['cost']['pooling_policy']
    policy['content_hash'] = 'wrong'
    changed['cost']['operations']['resource_windows']['沈阳'] *= 2
    issues = preflight(plan,'COST_NATIVE',changed)['issues']
    assert {i['code'] for i in issues} == {'POOL_POLICY_INVALID','RESOURCE_INVALID'}
    assert policy['content_hash'] == 'wrong'
    assert any('POOL_MATRIX_HASH_MISMATCH' in i['message'] for i in issues)
    assert any('resource_windows_overlap_or_reversed' in i['message'] for i in issues)

    changed = deepcopy(baseline)
    changed['cost']['operations']['resource_profile']['requirements']['上海'] = (
        changed['cost']['operations']['resource_profile']['requirements'].pop('沈阳'))
    issues = preflight(plan,'COST_NATIVE',changed)['issues']
    assert any('lane_resource_requirements_missing' in i['message'] for i in issues)
    assert preflight(plan,'COST_NATIVE',baseline)['available']


def test_cost_event_budget_boundaries():
    assert event_budget_issues(127,2,2) == []  # 512 initial events.
    assert {i['code'] for i in event_budget_issues(127,3,2)} == {'LOOP_EVENT_LIMIT'}
    assert {i['code'] for i in event_budget_issues(252,1,1)} == {'LOOP_EVENT_LIMIT'}
    assert {i['code'] for i in event_budget_issues(253,1,1)} == {'LOOP_EVENT_LIMIT','EXECUTION_SCHEDULE_LIMIT'}
