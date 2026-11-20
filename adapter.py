import os,sys,json,subprocess,hashlib,math
from pathlib import Path
from functools import lru_cache
from datetime import datetime,timedelta
from dispatch_inputs import (DIMENSION_SOURCES, S1_FLAGS, cargo_size, explicit_flag,
                             positive_number, vehicle_capacity, vehicle_capacity_issues)
ROOT=Path(__file__).resolve().parent
S1_LARGE_DEMO_SHA = 'e34294b23a1d5d890acfcbafd5a3234666f71486d538742945d531fe4c40a710'
def source_root():
    configured=os.environ.get('LOADAGENT_SOURCE_ROOT')
    if configured:return Path(configured).resolve()
    return ROOT/'engines/native'
@lru_cache(maxsize=1)
def capabilities():
    try:
        source=source_root();r=subprocess.run([sys.executable,'-B',str(ROOT/'adapter_worker.py'),str(source),'probe'],capture_output=True,text=True,encoding='utf8',timeout=30)
        if r.returncode:raise ValueError(r.stderr[-1200:])
        return {**json.loads(r.stdout),'available':True,'source':str(source)}
    except Exception as e:return {'available':False,'strategies':[],'lanes':[],'types':[],'reason':str(e)}
def preflight(plan, options=None):
    cap=capabilities();issues=[]
    if not cap['available']:issues.append('原服务不可调用：'+cap.get('reason',''))
    elif 'S1' not in cap['strategies']:issues.append('原生S1入口不可用')
    if not plan['vehicles']:issues.append('缺少车辆到场计划')
    unsupported=sorted({row['lane'] for row in plan['cargo'] + plan['vehicles']} - set(cap['lanes']))
    if unsupported:issues.append('原S1入口不支持专线：'+'、'.join(unsupported))
    bad_types=sorted({v['type'] for v in plan['vehicles']} - set(cap['types']))
    if bad_types:issues.append('缺少已注册参考车型：'+'、'.join(bad_types))
    for field in S1_FLAGS:
        missing = invalid = 0
        for c in plan['cargo']:
            value = c['raw'].get(field)
            try:
                explicit_flag(value, field)
            except ValueError:
                if value is None or str(value).strip().upper() in ('', 'UNKNOWN'):
                    missing += 1
                else:
                    invalid += 1
        if missing:issues.append(f'{field}未明确：{missing}条货物')
        if invalid:issues.append(f'{field}格式无效：{invalid}条货物')
    unknown_source = sum(c['dimension_source'] not in DIMENSION_SOURCES for c in plan['cargo'])
    if unknown_source:issues.append(f'单件尺寸来源待确认：{unknown_source}条货物')
    invalid_quotes = sum(not valid_quote(c['raw'].get('仿真报价元')) for c in plan['cargo'])
    if invalid_quotes:issues.append(f'仿真报价元须为有限正数：{invalid_quotes}条货物；历史运费保持独立')
    large_demo=plan.get('sha256')==S1_LARGE_DEMO_SHA and plan.get('source_kind')=='SYNTHETIC_DEMO'
    order_limit,unit_limit=(2000,4000) if large_demo else (400,800)
    if len(plan['cargo'])>order_limit or sum(c.get('quantity') or 0 for c in plan['cargo'])>unit_limit:issues.append(f'超过原服务{order_limit}票/{unit_limit}件预算，保留完整仓储预览')
    vehicle_limit = cap.get('vehicle_limit', 100)
    if len(plan['vehicles']) > vehicle_limit:issues.append(f'超过原服务{vehicle_limit}辆车预算，实际{len(plan["vehicles"])}辆')
    if not plan['can_run']:issues.append('双表校验尚未通过')
    capacity_issues = vehicle_capacity_issues(plan)
    if not issues and not capacity_issues and options is not None:
        try:
            request = calendar_request(plan, options)
            probe = subprocess.run([sys.executable,'-B',str(ROOT/'adapter_worker.py'),str(source_root()),'validate'],
                                   input=json.dumps(request,ensure_ascii=False,allow_nan=False),
                                   capture_output=True,text=True,encoding='utf8',timeout=30)
            if probe.returncode:
                raise ValueError(probe.stderr.strip().splitlines()[-1] if probe.stderr.strip() else '原服务校验进程失败')
            error = json.loads(probe.stdout).get('error')
            if error:raise ValueError(error)
        except (KeyError, TypeError, ValueError, OverflowError, OSError, subprocess.TimeoutExpired) as e:
            issues.append('原S1输入校验：'+str(e))
    return {'available':not (issues or capacity_issues),'issues':issues+[i['message'] for i in capacity_issues],
            'capacity_issues':capacity_issues,'strategies':cap['strategies'],'source_hashes':cap.get('source_hashes',{})}
def valid_quote(value):
    if isinstance(value, bool):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0

def converted(plan,load_seconds,departure_seconds):
    events=[]
    for c in plan['cargo']:
        raw = c['raw']
        (length, width, height), weight = cargo_size(c)
        payload = {'order_id':c['order'],'quantity':c['quantity'],'unit_length_m':length,'unit_width_m':width,
                   'unit_height_m':height,'unit_weight_kg':weight,'dimension_source':c['dimension_source'],
                   'freight_currency':positive_number(raw.get('仿真报价元'), '仿真报价元')}
        payload.update({native:explicit_flag(raw.get(field), field) for field,native in S1_FLAGS.items()})
        events.append({'event_id':'ORDER-'+c['id'],'kind':'ORDER_ARRIVAL','lane':c['lane'],'at':c['arrival'],'payload':payload})
    for v in plan['vehicles']:
        cap = vehicle_capacity(plan, v)
        length, width, height = cap['inner_m']
        spec = {'schema':'loadagent-vehicle-spec-v1','inner_length_m':length,'inner_width_m':width,
                'inner_height_m':height,'max_weight_kg':cap['max_weight_kg']}
        events.append({'event_id':'VEHICLE-'+v['id'],'kind':'VEHICLE_ARRIVAL','lane':v['lane'],'at':v['arrival'],
                       'payload':{'vehicle_id':v['id'],'vehicle_type_id':v['type'],'vehicle_spec':spec,
                                  'capacity_evidence':cap,'count':1}})
    return {'contract_version':'loadagent-calendar-plan-v1','events':events,'order_transport_policy':'WHOLE_ORDER_SAME_VEHICLE_V1','operations':{'load_seconds':load_seconds,'departure_seconds':departure_seconds,'rolling_matching_enabled':False}}
def calendar_request(plan, options):
    raw = converted(plan, options['load_seconds'], options['departure_seconds'])
    if plan.get('sha256')==S1_LARGE_DEMO_SHA and plan.get('source_kind')=='SYNTHETIC_DEMO':
        raw['generation']={'kind':'SYNTHETIC_DAILY_RATE_V1','scope':'SIMULATION_ONLY',
                           'input_sha256':S1_LARGE_DEMO_SHA,'scale_profile':'S1_MIXED_2000_V1'}
    times = [datetime.fromisoformat(e['at']) for e in raw['events']]
    return dict(plan=raw, start=min(times).isoformat(),
                end=(max(times)+timedelta(seconds=options['horizon_seconds'])).isoformat())

def execute(plan,key,options,*,output_root=None):
    ready=preflight(plan)
    if not ready['available']:raise ValueError('；'.join(ready['issues']))
    if options.get('strategy') not in ready['strategies']:raise ValueError('策略不可调用')
    if options.get('reference_economics_confirmed') is not True:raise ValueError('请确认使用原系统仿真参考计费参数')
    if plan.get('source_kind')!='SYNTHETIC_DEMO':raise ValueError('本轮仅对明确登记的合成计划使用参考计费；企业计划需补充费用证据契约')
    for k in ('load_seconds','departure_seconds','horizon_seconds'):
        if type(options.get(k)) not in (int,float) or not 1<=options[k]<=172800:raise ValueError('请填写有效'+k)
    req=calendar_request(plan, options)
    import uuid
    output=(Path(output_root)/'s1') if output_root else ROOT/'runtime/adapter'/key/uuid.uuid4().hex[:10]
    output.mkdir(parents=True)
    req['run_id']='CAL-'+hashlib.sha256(key.encode()).hexdigest()[:20]
    timeout=900 if plan.get('sha256')==S1_LARGE_DEMO_SHA else 180
    r=subprocess.run([sys.executable,'-B',str(ROOT/'adapter_worker.py'),str(source_root()),'run',str(output)],input=json.dumps(req,ensure_ascii=False),capture_output=True,text=True,encoding='utf8',timeout=timeout)
    (output/'worker.log').write_text(r.stderr,encoding='utf8')
    if r.returncode:raise ValueError('原服务执行失败，日志保留：'+r.stderr[-800:])
    result=json.loads(r.stdout)
    if result.get('actual_strategy') != 'S1':raise ValueError('原生S1执行身份不一致')
    trace=json.loads(Path(result['trace']).read_text(encoding='utf8'))
    business=extract(plan,trace)
    return {**business,'status':'COMPUTED','actual_strategy':result['actual_strategy'],'source_hashes':result['source_hashes'],'options':options,'adapter_directory':str(output)}

def extract(plan,trace):
    unit_map={f"{c['lane']}/{c['order']}-{i}":c['id'] for c in plan['cargo'] for i in range(1,c['quantity']+1)}
    placements={}
    for ref,groups in trace['geometry_versions'].items():
        for group in groups:
            for p in group['result_records']:
                physical_id=group['lane']+'/'+p['cargo_id']
                if physical_id in unit_map:placements[physical_id]={**p,'record_id':unit_map[physical_id],'physical_id':physical_id,'ref':ref}
    from warehouse import epoch
    ledger=trace['terminal']['ledger'];vehicles=[]
    for v in ledger['vehicles']:
        loads=[]
        for a in ledger['actions']:
            if a['kind']=='CARGO_LOADED' and a['vehicle_id']==v['vehicle_id']:
                p=placements.get(a['cargo_id'])
                if not p:raise ValueError('原服务装车事件缺少可追溯Placement')
                loads.append(dict(cargo_id=p['record_id'],physical_id=a['cargo_id'],start=epoch(a['started_at']),end=epoch(a['at']),load_seq=a['load_seq'],placement_ref=p['ref'],placement=p,source_sequence=a['sequence']))
        vehicles.append(dict(id=v['source_vehicle_id'],loads=loads,load_start=epoch(v['loading_started_at']) if v.get('loading_started_at') else None,loaded_at=epoch(v['loaded_at']) if v.get('loaded_at') else None,departure=epoch(v['departed_at']) if v.get('departed_at') else None,departure_basis={'service':'calendar_operations','timing':'显式仿真作业参数','original_at':v.get('departed_at')}))
    return {'vehicles':vehicles,'placements':list(placements.values()),'actions':ledger['actions'],'strategy':'S1','geometry_versions':trace['geometry_versions']}
