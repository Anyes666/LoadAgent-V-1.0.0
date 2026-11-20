"""Deterministic virtual warehouse. Business outcomes only come from adapter."""
import hashlib,json,sqlite3,math,heapq
from pathlib import Path
from datetime import datetime,timezone,timedelta
from contextlib import contextmanager
ROOT=Path(__file__).resolve().parent
VERSION='virtual-warehouse-v2-chronological'
DEFAULTS={'unload_seconds':20,'putaway_seconds':40,'pick_seconds':40,'forklifts':2,'storage_mode':'rack'}
def epoch(s): return datetime.fromisoformat(s).timestamp()
def canonical(v): return json.dumps(v,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':'))
def sha(v): return hashlib.sha256(canonical(v).encode()).hexdigest()
def validate_params(p):
    if set(p)!=set(DEFAULTS): raise ValueError('请确认完整虚拟作业参数')
    for k in ['unload_seconds','putaway_seconds','pick_seconds']:
        if type(p[k]) not in (int,float) or not math.isfinite(p[k]) or not 1<=p[k]<=3600:raise ValueError(k+'须为1–3600秒')
    if type(p['forklifts']) is not int or not 1<=p['forklifts']<=8:raise ValueError('叉车数量须为1–8')
    if p['storage_mode'] not in ('rack','direct'):raise ValueError('请选择货架暂存或直发暂存')
    return p
def build(plan,params,*,business=None):
    validate_params(params)
    v2=(business or {}).get('strategy')=='COST_V2'
    events=[];cargo=[];tasks=[];conflicts=[]
    available=[float('-inf')]*params['forklifts']
    positions=[[-18,0,10+i*2] for i in range(params['forklifts'])]
    def event(kind,t,source,**fields):
        events.append(dict(id=f'E{len(events)+1:07d}',kind=kind,at=t,source_kind=source,**fields))
    def task(c,start,end,a,b,kind):
        # Collect jobs first; scheduling all inbound work before picks starves earlier days.
        t=dict(id=f'T{len(tasks)+1:07d}',forklift_id='FL-01',cargo_id=c['id'],start=start,end=end,origin=a,target=b,home=positions[0],kind=kind)
        tasks.append(t);return t
    for index,c in enumerate(sorted(plan['cargo'],key=lambda c:(c['arrival'] or '',c['row']))):
        if not c['arrival']:raise ValueError('货物到场时间缺失，先在计划导入核对')
        zone=index//180;slot=index%180;rack=slot//30;bay=(slot%30)//3;level=slot%3
        pos=[-9+rack%3*9,1.0+level*2.1,-14+(rack//3)*17+bay*1.3]
        arrival=epoch(c['arrival']);unload=arrival+params['unload_seconds']
        rec={k:c.get(k) for k in ['id','order','waybill','lane','quantity','weight','volume','dimension_source','sheet','row','type','loading_unit']}
        rec.update(arrival=arrival,unloaded_at=unload,zone=zone,rack_id=f'Z{zone+1:03d}-R{rack+1:02d}',slot_id=f'Z{zone+1:03d}-R{rack+1:02d}-B{bay+1:02d}-L{level+1}',level=level+1,slot=pos)
        event('CARGO_ARRIVAL',arrival,'INPUT_PLAN',cargo_id=c['id'],source_ref={'sheet':c['sheet'],'row':c['row'],'original_at':c['arrival']})
        event('UNLOAD',arrival,'VIRTUAL_WAREHOUSE',cargo_id=c['id']);event('RECEIVE',unload,'VIRTUAL_WAREHOUSE',cargo_id=c['id'])
        if params['storage_mode']=='rack':
            t=task(rec,unload,unload+params['putaway_seconds'],[-20,0,-8],pos,'PUTAWAY')
            rec.update(move_start=t['start'],stored_at=t['end'],forklift_id=t['forklift_id'])
            event('PUTAWAY',t['start'],'VIRTUAL_WAREHOUSE',cargo_id=c['id'],task_id=t['id']);event('STORED',t['end'],'VIRTUAL_WAREHOUSE',cargo_id=c['id'],slot_id=rec['slot_id'])
        else:
            rec.update(move_start=unload,stored_at=unload,slot=[17,0,-8],slot_id='DIRECT-STAGING',rack_id='DIRECT',level=0)
            event('STAGED',unload,'VIRTUAL_WAREHOUSE',cargo_id=c['id'])
        cargo.append(rec)
    vehicles=[]
    actual={v['id']:v for v in (business or {}).get('vehicles',[])}
    by_id={c['id']:c for c in cargo}
    for idx,v in enumerate(plan['vehicles']):
        rec={k:v.get(k) for k in ['id','type','lane','weight','volume']};rec.update(arrival=epoch(v['arrival']),dock=idx%3+1)
        dims=[(v.get('raw') or {}).get(k) for k in ('车厢内长米','车厢内宽米','车厢内高米')]
        if all(type(n) in (int,float) and math.isfinite(n) and n>0 for n in dims):rec['inner_m']=dims
        rec.update(actual.get(v['id'],{}));vehicles.append(rec)
        event('VEHICLE_ARRIVAL',rec['arrival'],'INPUT_PLAN',vehicle_id=v['id'],source_ref={'sheet':v['sheet'],'row':v['row'],'original_at':v['arrival']})
        grouped={}
        for loaded in rec.get('loads',[]):grouped.setdefault(loaded['cargo_id'],[]).append(loaded)
        for cargo_id,loads in grouped.items():
            c=by_id.get(cargo_id)
            if not c:raise ValueError('原业务输出货物ID无法与Run匹配')
            first=min(x['start'] for x in loads);last=max(x['end'] for x in loads)
            # Offline virtual preparation is explicitly planned from the frozen allocation.
            if v2:
                c.update(staged_at=c['stored_at'],vehicle_id=v['id'],load_start=first,loaded_at=last,loads=loads)
            else:
                pickup=max(c['stored_at'],first-params['pick_seconds']*len(grouped))
                t=task(c,pickup,pickup+params['pick_seconds'],c['slot'],[18,0,-7+idx%3*8],'PICK')
                c.update(pick_start=t['start'],staged_at=t['end'],vehicle_id=v['id'],load_start=first,loaded_at=last,loads=loads)
                if t['end']>first:
                    conflict=dict(cargo_id=c['id'],reason='虚拟拣选完成晚于原规划装车开始，保留原业务时刻',at=first);conflicts.append(conflict);event('CONFLICT',first,'VIRTUAL_WAREHOUSE',**{k:v for k,v in conflict.items() if k!='at'})
                event('PICK',t['start'],'VIRTUAL_WAREHOUSE',cargo_id=c['id'],task_id=t['id']);event('STAGED',t['end'],'VIRTUAL_WAREHOUSE',cargo_id=c['id'])
            for loaded in loads:
                event('LOAD',loaded['start'],'PLANNED_LOADING_REPLAY',cargo_id=c['id'],vehicle_id=v['id'],placement_ref=loaded['placement_ref'],load_seq=loaded['load_seq'])
                event('LOADED',loaded['end'],'PLANNED_LOADING_REPLAY',cargo_id=c['id'],vehicle_id=v['id'])
        if rec.get('departure') is not None:event('DEPARTURE',rec['departure'],'BUSINESS_SIMULATION_RULE',vehicle_id=v['id'],source_ref=rec.get('departure_basis'))
    # Schedule ready jobs in chronological order, respecting each cargo's putaway dependency.
    inbound={t['cargo_id']:t for t in tasks if t['kind']=='PUTAWAY'}
    picks={t['cargo_id']:t for t in tasks if t['kind']=='PICK'}
    queue=[]
    def enqueue(t,release):heapq.heappush(queue,(release,0 if t['kind']=='PICK' else 1,t['id'],t,t['end']-t['start']))
    for t in tasks:
        if t['kind']=='PUTAWAY' or t['cargo_id'] not in inbound:enqueue(t,t['start'])
    scheduled=[]
    while queue:
        release,_,_,t,duration=heapq.heappop(queue)
        i=min(range(len(available)),key=lambda i:(available[i],i));begin=max(release,available[i]);available[i]=begin+duration
        t.update(start=begin,end=available[i],home=positions[i],forklift_id=f'FL-{i+1:02d}')
        positions[i]=[t['target'][0],0,t['target'][2]];scheduled.append(t)
        c=by_id[t['cargo_id']]
        if t['kind']=='PUTAWAY':
            c.update(move_start=t['start'],stored_at=t['end'],forklift_id=t['forklift_id'])
            if c['id'] in picks:enqueue(picks[c['id']],max(picks[c['id']]['start'],t['end']))
        else:c.update(pick_start=t['start'],staged_at=t['end'])
    tasks=scheduled;conflicts=[]
    events=[e for e in events if e['kind'] not in ('PUTAWAY','STORED','PICK','STAGED','CONFLICT')]
    # Reissue virtual events from the resolved jobs; original business load/departure timestamps stay frozen.
    for c in cargo:
        if c['slot_id']=='DIRECT-STAGING':event('STAGED',c['stored_at'],'VIRTUAL_WAREHOUSE',cargo_id=c['id'])
    for t in tasks:
        c=by_id[t['cargo_id']];pick=t['kind']=='PICK'
        event(t['kind'],t['start'],'VIRTUAL_WAREHOUSE',cargo_id=c['id'],task_id=t['id'])
        event('STAGED' if pick else 'STORED',t['end'],'VIRTUAL_WAREHOUSE',cargo_id=c['id'],slot_id=c['slot_id'])
        if pick and t['end']>c['load_start']:
            conflict=dict(cargo_id=c['id'],reason='虚拟拣选完成晚于原规划装车开始，保留原业务时刻',at=c['load_start']);conflicts.append(conflict)
            event('CONFLICT',c['load_start'],'VIRTUAL_WAREHOUSE',cargo_id=c['id'],reason=conflict['reason'])
    if v2:
        equipment=business['equipment_execution']
        inbound=equipment['inbound_pieces']
        if equipment.get('rolling_staging'):
            events=[e for e in events if e['kind']!='STAGED']
            end=max(e['at'] for e in equipment['events'])
            for c in cargo:
                c.update(inbound_pieces=[],stored_at=end+1)
        ids={p['cargo_id'] for p in inbound}
        events=[e for e in events if not (e['kind']=='STAGED' and e.get('cargo_id') in ids)]
        for cid in ids:
            pieces=[p for p in inbound if p['cargo_id']==cid]
            c=by_id[cid]
            c.update(stored_at=max(p['staged_at'] for p in pieces),inbound_pieces=pieces,slot=pieces[0]['stage'])
            c['staged_at']=c['stored_at']
        from cost_replay import attach
        attach(plan,business,by_id,vehicles,tasks,event)
    for i,e in enumerate(sorted(events,key=lambda e:(e['at'],e['id']))):e['id']=f'E{i+1:07d}'
    events.sort(key=lambda e:(e['at'],e['id']))
    times=[e['at'] for e in events]
    return dict(version=VERSION,params=params,cargo=cargo,vehicles=vehicles,tasks=tasks,events=events,conflicts=conflicts,start=min(times)-5,end=max(times)+30,zones=max(1,math.ceil(len(cargo)/180)),layout_version=VERSION,business=business or {'status':'NOT_COMPUTED','placements':[]},source_label=plan.get('source_label','用户导入'),filename=plan['filename'])

class WarehouseStore:
    def __init__(self,path=None):
        self.path=Path(path or ROOT/'runtime/warehouse.sqlite3');self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:db.executescript('''CREATE TABLE IF NOT EXISTS simulation(key TEXT PRIMARY KEY,dataset_id TEXT,input_sha TEXT,params_sha TEXT,payload TEXT);
        CREATE TABLE IF NOT EXISTS progress(key TEXT PRIMARY KEY REFERENCES simulation(key),at REAL);
        CREATE TABLE IF NOT EXISTS attempt(key TEXT,at TEXT,error TEXT);
        ''')
    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path)
        try:
            with db:yield db
        finally:db.close()
    def get(self,key):
        with self.db() as db:
            r=db.execute('SELECT payload FROM simulation WHERE key=?',(key,)).fetchone()
            if not r:return None
            result=json.loads(r[0]);at=db.execute('SELECT at FROM progress WHERE key=?',(key,)).fetchone();result['cursor']=at[0] if at else result['start'];return result
    def save(self,key,dataset_id,input_sha,params,result):
        result.update(key=key,dataset_id=dataset_id,input_sha=input_sha)
        with self.db() as db:
            old=db.execute('SELECT input_sha,params_sha FROM simulation WHERE key=?',(key,)).fetchone()
            if old:
                if tuple(old)!=(input_sha,sha(params)):raise ValueError('已生成回放参数已冻结；请新建Run')
            else:db.execute('INSERT INTO simulation VALUES(?,?,?,?,?)',(key,dataset_id,input_sha,sha(params),canonical(result)))
        return self.get(key)
    def progress(self,key,at):
        model=self.get(key)
        if model is None:raise ValueError('回放不存在')
        if type(at) not in (int,float) or not math.isfinite(at) or not model['start']<=at<=model['end']:raise ValueError('时间超出Run范围')
        with self.db() as db:db.execute('INSERT OR REPLACE INTO progress VALUES(?,?)',(key,at))
