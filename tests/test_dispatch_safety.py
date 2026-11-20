"""P0-A regressions for the public dispatch flow and the result publication boundary."""
import base64
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from openpyxl import load_workbook
import pytest

import test_dispatch_entry as entry
from adapter import source_root
from analysis_service import AnalysisService
from archive_service import ArchiveService
from backend import parse
from dispatch_config import default_config, preflight, preset
from dispatch_safety import validate_cost_recommendation, validate_result
from event_index import EventIndex
from loading_service import LoadingService
from warehouse_api import route_get

ROOT = entry.ROOT
WORKBOOK = ROOT/'tests/fixtures/dispatch_synthetic_17.xlsx'


@pytest.fixture
def isolated_http(tmp_path):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    log_path = tmp_path/'backend.log'
    with log_path.open('wb') as log:
        proc = subprocess.Popen([sys.executable, '-B', 'backend.py', '--port', str(port),
                                 '--db', str(tmp_path/'showcase.sqlite3')],
                                cwd=ROOT, stdout=log, stderr=log)
        def api(path, body=None, method=None):
            data = None if body is None else json.dumps(body).encode()
            request = Request(f'http://127.0.0.1:{port}/api/{path}', data=data,
                              headers={'Content-Type':'application/json'}, method=method)
            try:
                reply = urlopen(request, timeout=40)
            except HTTPError as error:
                reply = error
            with reply:
                return reply.status, json.load(reply)
        try:
            for _ in range(120):
                try:
                    assert api('health')[0] == 200
                    break
                except OSError:
                    assert proc.poll() is None, log_path.read_text('utf-8',errors='replace')
                    time.sleep(.05)
            else:
                pytest.fail('隔离后端未启动')
            yield api
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def upload(api, path, raw=None):
    body = {'filename':path.name, 'base64':base64.b64encode(raw if raw is not None else path.read_bytes()).decode()}
    status, imported = api('import', body)
    assert status == 200, imported
    return imported


def draft(api, sid, dataset, config=None):
    status, value = api('run-drafts', {'strategy_id':sid})
    assert status == 201, value
    path = 'run-drafts/'+value['id']
    body = {'dataset_id':dataset}
    if config is not None:
        body['config'] = config
    status, value = api(path, body, 'PATCH')
    assert status == 200, value
    return path, value


def test_cost_low_price_wrong_lane_blocked_before_freeze_and_worker(isolated_http, tmp_path):
    api = isolated_http
    wb = load_workbook(WORKBOOK)
    sheet = wb['车辆到场计划']
    extra = [cell.value for cell in sheet[2]]
    extra[0], extra[2] = 'CHEAP-OTHER-LANE', '上海'
    sheet.append(extra)
    out = BytesIO()
    wb.save(out)
    wb.close()
    raw = out.getvalue()
    plan = parse(raw, 'wrong-lane.xlsx')
    assert plan['can_run']  # An extra vehicle is valid for import and warehouse preview.
    cfg = preset(entry.approved_plan())
    cfg['cost'].update(evidence_kind='CONTRACT_CONFIRMED', evidence_ref='TEST_ONLY_COST_LANE')
    cfg['cost']['profile']['evidence'] = 'CONTRACT_CONFIRMED'
    quotes = cfg['cost']['vehicles']
    quotes[extra[0]] = {**next(iter(quotes.values())), 'quote_cents':1}
    imported = upload(api, Path('wrong-lane.xlsx'), raw)
    path, value = draft(api, 'COST_NATIVE', imported['dataset_id'], cfg)
    status, check = api(path+'/preflight', {})
    assert status == 200 and not check['available']
    assert len(check['issues']) == 1, check['issues']
    issue = check['issues'][0]
    assert (issue['code'], issue['vehicle_id'], issue['row'], issue['expected_lane']) == (
        'COST_VEHICLE_LANE', extra[0], 3, '沈阳')
    assert api('runs', {'draft_id':value['id']})[0] == 400
    assert api('runs') == (200, [])
    worker_root = tmp_path/'worker'
    result = subprocess.run([sys.executable,'-B','dispatch_worker.py',str(source_root()),str(worker_root)],
                            cwd=ROOT, input=json.dumps({'run_id':'LANE-TEST','plan':plan,'config':cfg}),
                            capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 1 and extra[0] in json.loads(result.stdout)['error']
    assert not (worker_root/'native').exists()
    plan['vehicles'][-1]['lane'] = ''
    assert any(i['code']=='COST_VEHICLE_LANE' for i in preflight(plan,'COST_NATIVE',cfg)['issues'])


def test_cost_recommendation_cannot_inject_foreign_vehicle():
    selected = {'id':'C1', 'trips':[{'vehicle_id':'CHEAP','lane':'沈阳'}]}
    advice = {'economic_winner':'C1', 'recommendation':selected}
    with pytest.raises(ValueError, match='CHEAP.*专线资格'):
        validate_cost_recommendation(advice, {'V0001':'沈阳','CHEAP':'上海'}, '沈阳')

def test_projected_cost_placement_cannot_claim_completion_or_unknown_vehicle():
    plan = entry.approved_plan()
    cargo = plan['cargo'][0]
    physical_id = f"{cargo['lane']}/{cargo['order']}-{cargo['id']}-1"
    result = {'strategy':'COST_NATIVE','actual_strategy':'COST_NATIVE','vehicles':[],
              'placements':[{'physical_id':physical_id,'record_id':cargo['id'],
                             'vehicle_id':plan['vehicles'][0]['id']}]}
    assert validate_result(plan,'COST_NATIVE',result) == (0, False)
    result['placements'][0]['vehicle_id'] = 'CHEAP'
    with pytest.raises(ValueError,match='CHEAP.*专线资格'):
        validate_result(plan,'COST_NATIVE',result)


def test_s1_and_cost_preflight_boundaries():
    plan = entry.approved_plan()
    s1 = default_config()
    s1['options']['reference_economics_confirmed'] = True
    for amount in (0, 'UNKNOWN', -1, 'NaN', True):
        changed = deepcopy(plan)
        changed['cargo'][0]['raw']['仿真报价元'] = amount
        issues = preflight(changed,'S1',s1)['issues']
        assert any('仿真报价元须为有限正数' in i['message'] for i in issues), issues
    changed = deepcopy(plan)
    changed['vehicles'].append({**plan['vehicles'][0],'id':'OTHER','lane':'未注册线路'})
    assert any('未注册线路' in i['message'] for i in preflight(changed,'S1',s1)['issues'])
    changed['vehicles'] = [{**plan['vehicles'][0],'id':f'V{i}'} for i in range(100)]
    assert preflight(changed,'S1',s1)['available']
    changed['vehicles'].append({**plan['vehicles'][0],'id':'V100'})
    assert any('实际101辆' in i['message'] for i in preflight(changed,'S1',s1)['issues'])
    changed = deepcopy(plan)
    changed['cargo'][0]['id'] = 'LONG-'*31
    assert any('事件编号' in i['message'] for i in preflight(changed,'S1',s1)['issues'])

    cost = preset(plan)
    profile = cost['cost']['profile']
    profile.update(wait_rate_cents_per_hour=-1, free_wait_seconds=-1)
    check = preflight(plan,'COST_NATIVE',cost)
    assert {'WAIT_RATE_INVALID','COST_UNIT_INVALID'} <= {i['code'] for i in check['issues']}
    profile.update(wait_rate_cents_per_hour=0, free_wait_seconds=0)
    assert preflight(plan,'COST_NATIVE',cost)['available']


@pytest.mark.parametrize('point', ['result', 'save', 'index'])
def test_failure_keeps_all_result_reads_unpublished(point):
    case = entry.DispatchEntryTests()
    case.setUp()
    try:
        plan = case.plan
        if point == 'result':
            plan['vehicles'].append({**plan['vehicles'][0],'id':'WRONG','lane':'上海','row':3})
            case.dataset = case.store.save(plan,b'controlled-wrong-result','new')['dataset_id']
        d = case.make('S1')
        run = case.service.create({'draft_id':d['id']})
        key, dataset = run['id'], run['dataset_id']
        job = case.service.start(key, {'auto_accept':True})
        cargo = plan['cargo'][0]
        pid = f"{cargo['lane']}/{cargo['order']}-1"
        placement = {'physical_id':pid,'record_id':cargo['id'],'ref':'P'}
        load = {'physical_id':pid,'cargo_id':cargo['id'],'placement':placement,'placement_ref':'P',
                'load_seq':1,'start':1e9,'end':1e9+3}
        fake = {'status':'COMPUTED','strategy':'S1','actual_strategy':'S1','placements':[placement],
                'vehicles':[{'id':'WRONG' if point=='result' else plan['vehicles'][0]['id'],'loads':[load]}],
                'geometry_versions':{},'actions':[]}
        events = EventIndex(case.root/'events.sqlite3',case.store,case.ws)
        case.ws.event_index = events
        loading = LoadingService(case.store,case.ws)
        analysis = AnalysisService(case.store,case.ws,events)
        archive = ArchiveService(case.store.path,case.ws.path)

        def assert_hidden():
            assert route_get('/api/warehouse/result?key='+key,case.store,case.ws) is None
            assert not loading.overview(dataset,key)['has_result']
            assert not analysis.facts(dataset,key)['summary']['computed']
            assert archive.saved_result_count() == 0
            details = archive.detail(dataset,key)
            assert details['result_status'] == '尚无仿真结果'
            assert not details['summary']['computed']
            assert not events.context(dataset)['models']
            with pytest.raises(ValueError,match='尚未发布'):
                events.identity(dataset,key)

        method, target = ('save',case.ws) if point=='save' else ('refresh',events)
        original = getattr(target,method)
        def inject(*args, **kwargs):
            original(*args,**kwargs)
            assert_hidden()
            raise OSError('injected '+point)
        with patch('dispatch_service.execute_s1',return_value=fake), patch.object(target,method,side_effect=inject):
            case.service._execute(key)
        final = case.service.get(key)
        assert final['status'] == '失败' and final['result_ref'] is None, final
        assert ('专线资格' if point=='result' else 'injected '+point) in final['error']
        assert_hidden()
        assert case.service.start(key,{'auto_accept':True})['job_id'] == job['job_id']
        assert case.service.create({'draft_id':d['id']})['id'] == key
        assert len(case.pool.calls) == 1
        assert (case.root/'dispatch'/key/'failure.log').exists()
    finally:
        case.tearDown()


def test_worker_rechecks_queued_input_and_rejects_old_identity():
    case = entry.DispatchEntryTests()
    case.setUp()
    try:
        draft = case.make('S1')
        run = case.service.create({'draft_id':draft['id']})
        key = run['id']
        # Simulate loading a pre-P0-A frozen binding without editing the snapshot.
        from dispatch_config import identity
        legacy = identity('S1')
        legacy.pop('adapter_hashes')
        with patch('dispatch_service.identity',return_value=legacy):
            with pytest.raises(ValueError,match='版本已变化'):
                case.service.start(key,{'auto_accept':True})
        assert case.service.get(key)['status'] == '未开始'
        case.service.start(key,{'auto_accept':True})
        invalid = case.service._snapshot(key)
        invalid['cargo'][0]['raw']['仿真报价元'] = 0
        with patch.object(case.service,'_snapshot',return_value=invalid), patch('dispatch_service.execute_s1') as native:
            case.service._execute(key)
        native.assert_not_called()
        final = case.service.get(key)
        assert final['status'] == '失败' and final['actual_strategy'] is None and final['result_ref'] is None
        assert '仿真报价元' in final['error']
    finally:
        case.tearDown()


def test_original_excel_import_preview_and_blocked_dispatch(isolated_http):
    api = isolated_http
    expected = {340:(748,24),960:(2743,48)}
    files = sorted(ROOT.glob('tests/*/LoadAgent_单日动态计划_*_严格模板版.xlsx'))
    assert len(files) == 2
    for path in files:
        plan = upload(api,path)
        assert plan['can_run'] and plan['source_kind'] == 'USER_IMPORT'
        count = len(plan['cargo'])
        units, vehicles = expected[count]
        dataset = plan['dataset_id']
        status, preview = api('warehouse/start', {'dataset_id':dataset,'params':default_config()['warehouse'],'compute':False})
        assert status == 200 and preview['business']['status'] == 'NOT_COMPUTED', preview.get('error')
        assert (len(preview['cargo']),len(preview['vehicles'])) == (count,vehicles)
        for sid in ('S1','COST_NATIVE'):
            cfg = default_config()
            cfg['options'].update(strategy=sid,reference_economics_confirmed=True)
            path, value = draft(api,sid,dataset,cfg)
            status, check = api(path+'/preflight', {})
            assert status == 200 and not check['available']
            assert (check['orders'],check['cargo_records'],check['physical_units'],check['vehicles']) == (count,count,units,vehicles)
            if sid == 'S1':
                messages = [i['message'] for i in check['issues']]
                assert any('不支持专线' in msg for msg in messages)
                assert any('参考车型' in msg for msg in messages)
                assert any('仿真报价元' in msg for msg in messages)
                assert any('400票/800件' in msg for msg in messages) == (count == 960)
            else:
                assert {'ORDER_SEARCH_LIMIT','VEHICLE_SEARCH_LIMIT','INCOMPATIBLE_LANES',
                        'COST_CONFIGURATION_REQUIRED','LOOP_EVENT_LIMIT','EXECUTION_SCHEDULE_LIMIT'} <= {i['code'] for i in check['issues']}
                assert str(4*units+count+vehicles) in next(i['message'] for i in check['issues'] if i['code']=='LOOP_EVENT_LIMIT')
            assert sum(i['code']=='VEHICLE_VOLUME_UNSUPPORTED' for i in check['issues']) == vehicles
            assert api('runs', {'draft_id':value['id']})[0] == 400
            print(sid,count,units,vehicles,[i['code'] for i in check['issues']])


@pytest.mark.parametrize('sid', ['S1','COST_NATIVE'])
def test_registered_17_units_complete_via_native_http(isolated_http, sid):
    api = isolated_http
    plan = upload(api,WORKBOOK)
    assert plan['source_kind'] == 'SYNTHETIC_DEMO'
    dataset = plan['dataset_id']
    cfg = default_config()
    cfg['options'].update(strategy=sid,reference_economics_confirmed=True)
    path, value = draft(api,sid,dataset,cfg)
    if sid == 'COST_NATIVE':
        status, preset_draft = api(path+'/preset', {})
        assert status == 200, preset_draft
        cfg = preset_draft['config']
        cfg['cost']['vehicles']['V0001'].update(vehicle_id='FOREIGN', lane='上海', inner_length_cm=99999)
        assert api(path,{'config':cfg},'PATCH')[0] == 200
    status, check = api(path+'/preflight', {})
    assert status == 200 and check['available'], check
    status, run = api('runs',{'draft_id':value['id']})
    assert status == 201, run
    key = run['id']
    assert api('runs',{'draft_id':value['id']})[1]['id'] == key
    assert api(f'runs/{key}/start',{})[0] == 400
    status, started = api(f'runs/{key}/start',{'auto_accept':True,'strategy_id':sid})
    assert status == 202, started
    deadline = time.monotonic()+310
    while time.monotonic() < deadline:
        status, final = api('runs/'+key)
        assert status == 200, final
        if final['status'] not in ('排队中','计算中'):
            break
        time.sleep(.25)
    assert (final['status'],final['actual_strategy'],final['result_ref']) == ('完成',sid,key), final
    assert api(f'runs/{key}/start',{'auto_accept':True})[1]['job_id'] == started['job_id']
    status, model = api('warehouse/result?key='+key)
    assert status == 200
    assert len(model['business']['placements']) == 17
    assert len([e for e in model['events'] if e['kind']=='LOADED']) == 17
    assert len([e for e in model['events'] if e['kind']=='DEPARTURE']) == 1
    capacity = model['business']['vehicle_capacities']['V0001']
    assert capacity['source']['dataset_sha256'] == plan['sha256']
    assert capacity['source']['row'] == 2
    assert capacity['effective_volume_m3'] == 18
    assert capacity['max_weight_kg'] == plan['vehicles'][0]['weight']
    if sid == 'COST_NATIVE':
        native_vehicle = model['business']['decisions'][0]['advice']['request']['vehicles'][0]
        assert (native_vehicle['vehicle_id'],native_vehicle['lane'],native_vehicle['inner_length_cm']) == (
            'V0001','沈阳',plan['vehicles'][0]['raw']['车厢内长米']*100)
        assert native_vehicle['capacity_evidence'] == capacity
    query = f'dataset_id={dataset}&key={key}'
    assert api('events/context?'+query)[1]['total'] == len(model['events'])
    assert api('loading/context?'+query)[1]['has_result']
    assert api('archive/detail?'+query)[1]['status'] == '完成'
    print(sid,key,final['status'],final['result_summary'])
