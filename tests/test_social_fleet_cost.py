from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
import csv
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest
from openpyxl import load_workbook

from cost_social_fleet import bundle, calculate, duration_cost, order_deadlines, read_snapshot, sample, stamp, waiting_cost
from cost_social_fleet_exports import export, ledger_rows

ROOT = Path(__file__).resolve().parents[1]


def at(time):
    return '2026-11-13T' + time + '+08:00'


def component(result, name):
    return next(i for i in result['tasks'][0]['actual']['items'] if i['component_id'] == name)


@pytest.mark.parametrize('minutes,expected', [(0, 0), (30, 0), (31, 200), (60, 6000), (90, 12000), (120, 18000)])
def test_waiting_boundaries(minutes, expected):
    end = (stamp(at('09:00:00')) + timedelta(minutes=minutes)).isoformat()
    assert waiting_cost(at('09:00:00'), end)['amount_cents'] == expected


def test_decimal_half_cent_and_partial_minute():
    assert waiting_cost(at('09:00:00'), at('09:30:00.150000'))['amount_cents'] == 1
    assert waiting_cost(at('09:00:00'), at('09:30:00.149999'))['amount_cents'] == 0
    assert waiting_cost(at('09:00:00'), at('09:30:15'))['amount_cents'] == 50
    assert duration_cost(Decimal('0.3'), 6000) == 1
    with pytest.raises(ValueError):
        waiting_cost(at('10:00:00'), at('09:00:00'))


@pytest.mark.parametrize('vehicle,quote', [('V1', 200000), ('V2', 218300), ('V3', 239600), ('V4', 265800)])
def test_vehicle_quote_is_once_per_task(vehicle, quote):
    payload = sample()
    payload['tasks'][0]['vehicle_type'] = vehicle
    result = calculate(payload)
    assert len(result['tasks'][0]['order_ids']) == 3
    assert component(result, 'transport')['amount_cents'] == quote
    assert result['tasks'][0]['committed']['quote_cents'] == quote


def test_sample_reconciliation_and_freeze_identity():
    payload = sample()
    original = deepcopy(payload)
    result = calculate(payload)
    assert payload == original
    assert result['actual_summary']['known_subtotal_cents'] == 227800
    assert result['actual_summary']['total_cents'] is None
    assert component(result, 'vehicle_wait')['amount_cents'] == 6000
    assert component(result, 'forklift')['amount_cents'] == 2000
    assert component(result, 'labor')['amount_cents'] == 1500
    assert result['postcheck']['passed']
    assert result['tasks'][0]['metrics']['response_seconds'] == 240
    assert result['tasks'][0]['metrics']['travel_seconds'] == 2460
    assert result['tasks'][0]['metrics']['vehicle_wait_seconds'] == 3600
    assert result['tasks'][0]['estimated']['objective_cents'] == 218300
    assert calculate(payload) == result
    for field in ('strategy_id', 'strategy_config_id', 'cost_contract_id', 'cost_contract_version', 'cost_contract_hash',
                  'vehicle_catalog_version', 'vehicle_catalog_hash', 'objective_config_hash', 'input_snapshot_hash'):
        assert field in result['identity']
    assert result['snapshot']['input'] == payload


def test_eta_midpoint_and_latest_use_independent_calendars():
    payload = sample()
    payload['tasks'][0]['dock_ready_at'] = at('08:00:00')
    for order in payload['orders']:
        order['template_deadline'] = at('09:40:00')
    result = calculate(payload)['tasks'][0]['estimated']
    assert result['projections']['midpoint']['arrival'] == at('09:15:00')
    assert result['projections']['conservative']['arrival'] == at('09:30:00')
    assert result['projections']['midpoint']['feasible']
    assert not result['projections']['conservative']['feasible']
    assert not result['feasible']


def test_resource_calendar_changes_timing_but_not_objective_components():
    payload = sample()
    baseline = calculate(payload)
    payload['resources'][1]['busy'] = [{'start': at('09:00:00'), 'end': at('10:00:00')}]
    result = calculate(payload)
    assert result['tasks'][0]['estimated']['objective_cents'] > baseline['tasks'][0]['estimated']['objective_cents']
    assert {i['component_id'] for i in result['tasks'][0]['estimated']['items']} == {'transport', 'vehicle_wait'}
    payload['operations'].append({'id': 'EXTRA-LABOR', 'task_id': 'TASK-001', 'resource_id': 'PERSON-A',
                                  'labor_cost_category': 'WAREHOUSE_HANDLING', 'start': at('11:00:00'), 'end': at('11:10:00')})
    changed = calculate(payload)
    assert component(changed, 'labor')['amount_cents'] == component(result, 'labor')['amount_cents'] + 1000
    assert changed['tasks'][0]['estimated'] == result['tasks'][0]['estimated']


def test_labor_rate_changes_only_evaluation(monkeypatch):
    original_bundle = bundle()
    baseline = calculate(sample())
    changed_bundle = deepcopy(original_bundle)
    changed_bundle['contract']['labor_rate_cents_per_hour'] = 12000
    monkeypatch.setattr('cost_social_fleet.bundle', lambda: changed_bundle)
    result = calculate(sample())
    assert component(result, 'labor')['amount_cents'] == component(baseline, 'labor')['amount_cents'] * 2
    assert result['tasks'][0]['estimated'] == baseline['tasks'][0]['estimated']


def test_per_order_48_hours_and_task_earliest_deadline():
    payload = sample()
    for order in payload['orders']:
        order['template_deadline'] = '2026-11-20T14:00:00+08:00'
    deadlines = order_deadlines(payload['orders'])
    assert deadlines['O1']['deadline'] == '2026-11-15T08:00:00+08:00'
    assert deadlines['O2']['deadline'] == '2026-11-15T08:20:00+08:00'
    payload['orders'][1]['units'][1]['template_deadline'] = at('11:00:00')
    assert calculate(payload)['tasks'][0]['deadline'] == at('11:00:00')


def test_actual_late_task_retains_incurred_cost_and_failed_order():
    payload = sample()
    payload['orders'][1]['template_deadline'] = at('10:10:00')
    result = calculate(payload)
    assert result['tasks'][0]['deadline'] == at('10:10:00')
    assert not result['postcheck']['passed']
    assert result['postcheck']['issues'][0]['order_id'] == 'O2'
    assert component(result, 'transport')['amount_cents'] == 218300


def test_duplicate_and_overlapping_intervals_by_identity():
    payload = sample()
    result = calculate(payload)
    payload['tasks'][0]['events'].append(deepcopy(payload['tasks'][0]['events'][-1]))
    payload['operations'].append(deepcopy(payload['operations'][0]))
    payload['operations'].append({**payload['operations'][0], 'id': 'OVERLAP', 'start': at('10:05:00')})
    updated = calculate(payload)
    assert updated['actual_summary'] == result['actual_summary']
    assert component(updated, 'forklift')['seconds'] == 900
    payload['operations'].append({**payload['operations'][0], 'start': at('10:03:00')})
    with pytest.raises(ValueError, match='冲突'):
        calculate(payload)


def test_different_people_and_forklifts_accumulate_parallel_time():
    payload = sample()
    payload['resources'].extend([{**deepcopy(payload['resources'][0]), 'id': 'FL-B'},
                                 {**deepcopy(payload['resources'][1]), 'id': 'PERSON-B'}])
    payload['operations'] = [{'id': rid, 'task_id': 'TASK-001', 'resource_id': rid,
                              'start': at('10:00:00'), 'end': at('10:10:00'),
                              **({'labor_cost_category': 'LOADING'} if rid.startswith('PERSON') else {})}
                             for rid in ('FL-A', 'FL-B', 'PERSON-A', 'PERSON-B')]
    result = calculate(payload)
    assert component(result, 'forklift')['seconds'] == 1200
    assert component(result, 'labor')['seconds'] == 1200


def test_same_person_packing_and_loading_go_to_distinct_components():
    payload = sample()
    payload['operations'].append({'id': 'PACK', 'task_id': 'TASK-001', 'resource_id': 'PERSON-A',
                                  'labor_cost_category': 'PRE_PACKING', 'start': at('07:00:00'), 'end': at('07:10:00')})
    result = calculate(payload)
    assert component(result, 'packing_labor')['amount_cents'] == 1000
    assert component(result, 'labor')['amount_cents'] == 1500
    payload['operations'][-1].update(start=at('10:15:00'), end=at('10:16:00'))
    with pytest.raises(ValueError, match='归属冲突'):
        calculate(payload)


@pytest.mark.parametrize('terminal', ['REJECTED', 'CANCELLED'])
def test_rejected_cancelled_and_unknown_liability(terminal):
    payload = sample()
    events = payload['tasks'][0]['events'][:1 if terminal == 'REJECTED' else 2]
    events.append({'id': 'TERMINAL', 'kind': terminal, 'at': at('08:30:00')})
    payload['tasks'][0]['events'] = events
    result = calculate(payload)
    assert component(result, 'transport')['amount_cents'] == 0
    assert component(result, 'cancellation')['status'] == ('UNKNOWN' if terminal == 'CANCELLED' else 'NOT_APPLICABLE')


def test_missing_feedback_is_provisional_and_missing_operations_unknown():
    payload = sample()
    payload['tasks'][0]['events'] = payload['tasks'][0]['events'][:3]
    payload['tasks'][0]['operation_coverage'] = []
    payload['operations'] = []
    result = calculate(payload)
    assert component(result, 'vehicle_wait')['status'] == 'PROVISIONAL'
    assert component(result, 'transport')['status'] == 'PENDING'
    assert component(result, 'labor')['status'] == 'UNKNOWN'
    assert result['actual_summary']['total_cents'] is None


def test_known_packaging_completes_total_and_rescue_reopens_unknown():
    payload = sample()
    payload['tasks'][0]['packaging_costs'] = {'carrier_cents': 10000, 'material_cents': 2000}
    result = calculate(payload)
    assert result['actual_summary']['total_cents'] == 239800
    payload['tasks'][0]['events'].append({'id': 'RESCUE', 'kind': 'RESCUE_CONFIRMED', 'at': at('11:00:00')})
    assert component(calculate(payload), 'rescue')['status'] == 'UNKNOWN'


def test_export_values_and_snapshot_reconcile():
    payload = sample()
    result = calculate(payload)
    expected = ledger_rows(result)
    data, _ = export(payload, 'csv', result['result_hash'])
    rows = list(csv.DictReader(data.decode('utf-8-sig').splitlines()))
    assert len(rows) == len(expected)
    assert sum(int(row['金额（分）']) for row in rows if row['阶段'] == 'actual' and row['金额（分）']) == 227800
    data, _ = export(payload, 'xlsx', result['result_hash'])
    workbook = load_workbook(BytesIO(data))
    assert workbook.sheetnames == ['费用明细', '资源工时', '订单期限', '身份与汇总']
    assert workbook['费用明细'].max_row == len(expected) + 1
    data, _ = export(payload, 'json', result['result_hash'])
    assert json.loads(data) == result
    data, _ = export(payload, 'html', result['result_hash'])
    assert result['result_hash'].encode() in data
    with pytest.raises(ValueError, match='重新核算'):
        export(payload, 'csv', 'stale')


def test_frozen_snapshot_replays_its_amounts_after_new_rates(monkeypatch):
    result = calculate(sample())
    changed = deepcopy(bundle())
    changed['contract']['labor_rate_cents_per_hour'] = 12000
    monkeypatch.setattr('cost_social_fleet.bundle', lambda: changed)
    assert calculate(sample())['actual_summary']['known_subtotal_cents'] == 229300
    assert read_snapshot(result)['actual_summary']['known_subtotal_cents'] == 227800
    data, _ = export(result, 'json', result['result_hash'])
    assert json.loads(data) == result
    damaged = deepcopy(result)
    damaged['snapshot']['input']['tasks'][0]['vehicle_type'] = 'V1'
    with pytest.raises(ValueError, match='哈希'):
        read_snapshot(damaged)


def test_pending_fulfillment_and_unassigned_orders_are_visible():
    payload = sample()
    payload['tasks'] = []
    payload['operations'] = []
    result = calculate(payload)
    assert result['unassigned_orders'] == ['O1', 'O2', 'O3']
    assert result['postcheck']['status'] == 'PENDING'
    assert result['backlog']['unit_count'] == 6


def test_same_vehicle_can_have_distinct_sequential_tasks():
    payload = sample()
    first = payload['tasks'][0]
    first['order_ids'] = ['O1']
    second = deepcopy(first)
    second.update(id='TASK-002', order_ids=['O2', 'O3'], eta_min=at('10:20:00'), eta_max=at('10:30:00'))
    second['events'] = [{'id': 'SECOND-' + kind, 'kind': kind, 'at': at(time)} for kind, time in [
        ('REQUESTED', '10:18:00'), ('ACCEPTED', '10:19:00'), ('ARRIVED', '10:30:00'),
        ('LOADING_STARTED', '10:40:00'), ('DEPARTED', '11:00:00')]]
    payload['tasks'].append(second)
    result = calculate(payload)
    assert len(result['tasks']) == 2
    assert sum(next(i['amount_cents'] for i in t['actual']['items'] if i['component_id'] == 'transport') for t in result['tasks']) == 436600


@pytest.fixture(scope='module')
def api(tmp_path_factory):
    root = tmp_path_factory.mktemp('social-cost-api')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    log = (root / 'backend.log').open('w', encoding='utf-8')
    process = subprocess.Popen([sys.executable, '-B', 'backend.py', '--port', str(port), '--db', str(root / 'showcase.sqlite3')], cwd=ROOT, stdout=log, stderr=log)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + '/api/health', timeout=.3).close()
                break
            except OSError:
                if process.poll() is not None:
                    raise RuntimeError((root / 'backend.log').read_text('utf-8'))
                time.sleep(.05)
        else:
            raise RuntimeError('隔离API启动超时')
        yield base
    finally:
        process.terminate()
        process.wait(timeout=10)
        log.close()


def test_real_http_contract_preview_exports_and_origin(api):
    with urllib.request.urlopen(api + '/api/social-fleet/cost-contract') as response:
        contract = json.load(response)
    assert contract['contract']['strategy_config_id'] == 'SOCIAL_FLEET_V1'
    payload = contract['sample']
    request = urllib.request.Request(api + '/api/social-fleet/cost-preview', json.dumps(payload).encode(), {'Content-Type': 'application/json'})
    with urllib.request.urlopen(request) as response:
        result = json.load(response)
    assert result == calculate(payload)
    for kind in ('json', 'csv', 'xlsx', 'html'):
        request = urllib.request.Request(api + '/api/social-fleet/cost-export', json.dumps({'input': payload, 'format': kind, 'result_hash': result['result_hash']}).encode(), {'Content-Type': 'application/json'})
        with urllib.request.urlopen(request) as response:
            assert response.read() == export(payload, kind)[0] or kind == 'xlsx'
            assert 'attachment' in response.headers['Content-Disposition']
    request = urllib.request.Request(api + '/api/social-fleet/cost-preview', json.dumps(payload).encode(), {'Content-Type': 'application/json', 'Origin': 'https://untrusted.example'})
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request)
    assert error.value.code == 403
