"""All new competition runs use the economic dispatch profile and publish only on save."""
import time
import pytest
from uuid import uuid4

from test_dispatch_safety import isolated_http
from workbench.competition.input import SAMPLE, SHEET, ECONOMIC_RULE, WORKBENCH_POLICY, WORKBENCH_STRATEGY_NAME


def test_builtin_order_source_is_tied_to_bytes():
    from backend import parse, source_info
    plan = parse(SAMPLE.read_bytes(), SAMPLE.name)
    assert plan['source_kind'] == 'SYNTHETIC_DEMO'
    assert '30 票' in plan['source_description']
    assert source_info('0' * 64)['source_kind'] == 'USER_IMPORT'


def test_single_strategy_archive_lifecycle(isolated_http):
    api = isolated_http
    status, sample = api('competition/sample', {})
    assert status == 200
    dataset = sample['dataset_id']
    rule,policy=ECONOMIC_RULE,WORKBENCH_POLICY
    idle=api('competition/state')[1]
    assert idle['dispatch_rules']==[rule] and idle['new_task']==dict(fleet_scenario='UNLIMITED_SOCIAL',strategy=policy,dispatch_rule=rule,name=WORKBENCH_STRATEGY_NAME)
    request=dict(dataset_id=dataset,request_id=str(uuid4()))
    for unsupported in ({'strategy':'COST_V2_REFERENCE_RESERVE_V1'},{'dispatch_rule':'NATIVE'},{'dispatch_rule':'unknown'}):
        assert api('competition/start',{**request,**unsupported})[0]==400
    before = len(api('runs')[1])
    status, job = api('competition/start', request)
    assert status == 202, job
    assert api('competition/start', {**request, 'request_id': str(uuid4())})[0] == 409
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        state = api('competition/state')[1]
        if state['state'] != 'running':
            break
        time.sleep(.1)
    assert state['state'] == 'ready', state
    assert state['dispatch_rule']==state['summary']['dispatch_rule']==rule
    assert api('competition/start',dict(request,dispatch_rule='NATIVE'))[0]==400
    assert state['summary']['shipped'] == state['summary']['orders'] == 30
    assert len(api('runs')[1]) == before
    key = job['id']
    for _ in range(2):
        assert api('competition/save', {'id': key})[0] == 201
    assert len(api('runs')[1]) == before + 1
    assert api('competition/start',dict(request,strategy=policy,dispatch_rule=rule))[1]['state']=='saved'
    assert next(r for r in api('runs')[1] if r['id']==key)['display_name'].startswith(WORKBENCH_STRATEGY_NAME)
    assert api('runs/'+key+'/metadata', {'display_name':'现场改名'}, 'PATCH')[0] == 200
    assert api('runs/trash', {'run_ids':[key]})[0] == 200
    trash = api('archive/catalog?visibility=trash')[1]['items']
    row = next(r for r in trash if r['id'] == key)
    assert (row['display_name'], row['strategy_version'], row['dataset_id']) == ('现场改名', policy, dataset)
    assert row['filename'] == '四方向实验订单示例.xlsx'
    assert api('runs/restore', {'run_ids':[key]})[0] == 200
    args = '?dataset_id='+dataset+'&key='+key
    assert api('events/context'+args)[1]['total'] > 0
    assert len(api('archive/detail'+args)[1]['vehicles']) == state['summary']['trips']
    replay = api('warehouse/result?key='+key)[1]
    assert row['dispatch_rule']==replay['business']['competition']['dispatch_rule']==rule
    summary=state['summary']
    assert summary['contribution_cents']==summary['receipt_cents']-summary['cost_cents']
    assert sum(v['dispatch_economics']['receipt_cents'] for v in replay['vehicles'])==summary['receipt_cents']
    starts=[e['decision_detail'] for e in replay['events'] if e['kind']=='START']
    assert len(starts)==summary['trips'] and all(e['dispatch_rule']==rule for e in starts)
    assert replay['business']['geometry_contract']=='competition-orders-v3'
    assert summary['blocking_pairs']==0
    from urllib.parse import urlencode
    from workbench.competition.input import PACKAGING
    inbound={p['physical_id']:p for c in replay['cargo'] for p in c['inbound_pieces']}
    assert len(inbound)==40 and {p['packaging_kind'] for p in inbound.values()}==set(PACKAGING.values())
    for trip in replay['vehicles']:
        q=urlencode(dict(dataset_id=dataset,key=key,vehicle_id=trip['id']))
        code,detail=api('loading/vehicle?'+q)
        assert code==200 and detail['mode']=='spatial'
        for placement,load in zip(detail['placements'],trip['loads'],strict=True):
            unit=inbound[load['physical_id']]
            assert placement['physical_id']==unit['physical_id']
            assert placement['packaging_kind']==load['packaging_kind']==unit['packaging_kind']
            assert placement['size_m']==pytest.approx(unit['size'])
    stops=set()
    for trip in replay['vehicles']:
        if not trip['loads']:continue
        assert {r['rule_id'] for r in trip['rule_results']}=={f'R{i:03}' for i in range(1,15)}
        assert trip['blocking_pairs']==0
        stops.add(len({l['unload_seq'] for l in trip['loads']}))
        for l in trip['loads']:
            assert l['dimension_source']=='构造示例'
            assert l['source_dimensions']==[l['placement'][a]/100 for a in ('dim_x','dim_y','dim_z')]
    assert max(stops)>1
    assert replay['params']['forklifts'] == 8
    docks = replay['business']['experiment']['dock_by_route']
    assert list(sorted(docks.values())) == [1, 2, 3, 4]
    tasks = {(t['physical_id'], t['kind']): t for t in replay['tasks']}
    assert len(tasks) == len(replay['tasks']) == 2 * state['summary']['units']
    assert {p.get('layout_version') for p in replay['business']['placements']} == {'multi-stop-explicit-v2'}
    # A version tag alone must not let the old centre-aligned arrangement pass.
    centres = []
    for vehicle in replay['vehicles']:
        loads = vehicle['loads']
        if loads:
            moment = sum(l['unit_weight'] * (l['placement']['x'] + l['placement']['dim_x']/2) for l in loads)
            centres.append(moment / sum(l['unit_weight'] for l in loads) / (100*vehicle['inner_m'][0]))
        dock = docks[vehicle['lane']]
        assert dock == vehicle['dock']
        previous = None
        for load in vehicle['loads']:
            assert load['placement']['layout_version'] == 'multi-stop-explicit-v2'
            feed = tasks[load['physical_id'], 'FEED']
            load_task = tasks[load['physical_id'], 'LOAD_FROM_B2']
            assert feed['forklift_id'] == f'FL-{2*dock-1:02d}'
            assert load_task['forklift_id'] == f'FL-{2*dock:02d}'
            assert feed['end'] == load_task['start']
            assert feed['target'] == load_task['origin']
            assert (feed['start'], load_task['end']) == (load['start'], load['end'])
            if previous:
                assert feed['start'] == previous['start'] and feed['end'] == previous['end']
            previous = load_task
    assert centres and max(centres) > .55 and all(.3-1e-8 <= centre <= .7+1e-8 for centre in centres)


def test_new_task_with_missing_freight_cannot_be_published(isolated_http):
    from base64 import b64encode
    from io import BytesIO
    from openpyxl import load_workbook
    workbook=load_workbook(SAMPLE)
    sheet=workbook[SHEET]
    missing=sheet['A2'].value
    sheet['P2'].value=None
    buf=BytesIO()
    workbook.save(buf)
    workbook.close()
    api=isolated_http
    status,dataset=api('competition/import',{'filename':'缺运费.xlsx','base64':b64encode(buf.getvalue()).decode()})
    assert status==200
    status,job=api('competition/start',dict(dataset_id=dataset['dataset_id'],request_id=str(uuid4())))
    assert status==202,job
    until=time.monotonic()+60
    while time.monotonic()<until:
        job=api('competition/state')[1]
        if job['state']!='running':
            break
        time.sleep(.1)
    assert job['state']=='failed',job
    assert str(missing) in job['error'] and '整票收入' in job['error']
    assert not api('runs')[1]


def test_long_unit_does_not_trigger_a_vehicle_call_at_twenty_hours(isolated_http):
    from base64 import b64encode
    from io import BytesIO
    from openpyxl import load_workbook

    wb=load_workbook(SAMPLE)
    sheet=wb[SHEET]
    sheet.delete_rows(5,sheet.max_row)
    sheet['D2']=1800  # longer than the 17.5 m vehicle
    out=BytesIO()
    wb.save(out)
    wb.close()
    api=isolated_http
    status,ds=api('competition/import',{'filename':'长货与普货.xlsx','base64':b64encode(out.getvalue()).decode()})
    assert status==200,ds
    status,job=api('competition/start',dict(dataset_id=ds['dataset_id'],request_id=str(uuid4())))
    assert status==202,job
    until=time.monotonic()+60
    while time.monotonic()<until:
        job=api('competition/state')[1]
        if job['state']!='running':break
        time.sleep(.1)
    assert job['state']=='ready',job
    assert (job['summary']['orders'],job['summary']['shipped'],job['summary']['pending'])==(2,1,1)
    assert api('competition/save',{'id':job['id']})[0]==201
    ledger=api('warehouse/result?key='+job['id'])[1]
    assert {v['lane'] for v in ledger['vehicles']}=={'哈尔滨'}
    assert any(e['kind']=='RESOURCE_BLOCK' and e['route']=='兰州' for e in ledger['events'])


@pytest.mark.parametrize('scenario',['BASE','UNLIMITED_SOCIAL'])
def test_four_sizes_use_the_recorded_truck_for_booking_loading_and_fares(isolated_http,scenario):
    from base64 import b64encode
    from io import BytesIO
    from openpyxl import load_workbook
    from workbench.competition.input import LANES
    from warehouse_execution.competition_docks.economic_20h.fleet import QUOTES

    wb=load_workbook(SAMPLE)
    sheet=wb[SHEET]
    sheet.delete_rows(6,sheet.max_row)
    sizes=['6.8米','9.6米','13.75米','17.5米']
    for row,(lane,length) in enumerate(zip(LANES,[550,800,1100,1400]),2):
        sheet.cell(row,1).value=f'ORDER-{row}'
        for col,value in ((4,length),(7,110),(8,1),(12,1),(13,lane),(16,7000)):
            sheet.cell(row,col).value=value
    output=BytesIO()
    wb.save(output)
    wb.close()
    api=isolated_http
    status,data=api('competition/import',dict(filename='四种车型边界验证.xlsx',base64=b64encode(output.getvalue()).decode()))
    assert status==200,data
    status,job=api('competition/start',dict(dataset_id=data['dataset_id'],request_id=str(uuid4()),fleet_scenario=scenario))
    assert status==202,job
    until=time.monotonic()+60
    while time.monotonic()<until:
        job=api('competition/state')[1]
        if job['state']!='running':break
        time.sleep(.1)
    assert job['state']=='ready',job
    assert job['summary']['vehicle_types_used']==dict.fromkeys(sizes,1)
    assert api('competition/save',{'id':job['id']})[0]==201
    replay=api('warehouse/result?key='+job['id'])[1]
    by_lane={v['lane']:v for v in replay['vehicles']}
    expected_fares=[7950,11100,8650,12150]
    for lane,model,inside,fare in zip(LANES,sizes,[6.8,9.6,13.75,17.5],expected_fares):
        trip=by_lane[lane]
        assert trip['type']==model and trip['inner_m']==[inside,2.45,3]
        assert trip['dispatch_economics']['transport_cents']==fare*100==QUOTES[lane][model]
        assert len(trip['rule_results'])==14 and trip['blocking_pairs']==0
        load,=trip['loads']
        assert load['placement']['x']+load['placement']['dim_x']<=inside*100+1e-6
    assert replay['business']['experiment']['transport']==sum(expected_fares)


@pytest.mark.parametrize(('length','count','expected'),[(1400,17,17),(1800,1,0)],
                         ids=['seventeen_one_way_hires','oversized_no_hires'])
def test_unlimited_social_single_lane_booking_boundaries(isolated_http,length,count,expected):
    from base64 import b64encode
    from io import BytesIO
    from openpyxl import load_workbook

    wb=load_workbook(SAMPLE)
    sheet=wb[SHEET]
    sheet.delete_rows(2,sheet.max_row)
    for i in range(count):
        sheet.append([f'ORDER-{i}',f'UNIT-{i}','托盘箱货',length,200,170,1500,1,'否','否',0,1,'长春',
                      '2026-11-20 08:55:00','2026-11-20 09:00:00',500,'构造示例','普货','长方体'])
    output=BytesIO()
    wb.save(output)
    wb.close()
    api=isolated_http
    status,data=api('competition/import',dict(filename='单方向连续叫车.xlsx',base64=b64encode(output.getvalue()).decode()))
    assert status==200,data
    req=dict(dataset_id=data['dataset_id'],request_id=str(uuid4()))
    status,job=api('competition/start',req)
    assert status==202,job
    until=time.monotonic()+90
    while time.monotonic()<until:
        job=api('competition/state')[1]
        if job['state']!='running':break
        time.sleep(.1)
    assert job['state']=='ready',job
    assert api('competition/start',{**req,'fleet_scenario':'BASE'})[0]==400
    summary=job['summary']
    assert summary['fleet_limit'] is None and summary['fleet']==summary['trips']==summary['shipped']==expected
    assert summary['vehicle_types_used']['17.5米']==expected and summary['pending']==count-expected
    assert api('competition/save',{'id':job['id']})[0]==201
    item=next(r for r in api('archive/catalog')[1]['items'] if r['id']==job['id'])
    assert item['vehicles']==expected and item['dispatch_rule']==ECONOMIC_RULE
    trips=api('warehouse/result?key='+job['id'])[1]['vehicles']
    assert len({v['id'].split(' · ')[0] for v in trips})==len(trips)==expected
    if expected:
        assert max(v['departure'] for v in trips)-min(v['requested_at'] for v in trips)<48*3600
        assert all(v['arrival']-v['requested_at']==1800 for v in trips)
