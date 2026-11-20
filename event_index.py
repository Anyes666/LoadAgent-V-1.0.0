"""Rebuildable read model over UI02 events. Query paths never write source data."""
from __future__ import annotations
import hashlib,json,sqlite3,math
from pathlib import Path
from datetime import datetime,timezone,timedelta
from contextlib import contextmanager
from urllib.parse import urlparse,parse_qs

TZ=timezone(timedelta(hours=8))
NAMES={'MANUAL_REVIEW_WAIT':'等待人工复核','MANUAL_REVIEW_STARTED':'人工复核中','MANUAL_REVIEW_COMPLETED':'人工复核完成','MANUAL_SECURING_STARTED':'整车固定中','MANUAL_SECURING_COMPLETED':'整车固定完成','READY_TO_DEPART':'具备离场条件','CARGO_ARRIVAL':'货物到场','VEHICLE_ARRIVAL':'车辆到场','UNLOAD':'虚拟卸货','RECEIVE':'收货暂存','PUTAWAY':'叉车上架','STORED':'虚拟上架完成','PICK':'虚拟拣选','STAGED':'出库暂存','LOAD':'规划装载','LOADED':'规划放置完成','DEPARTURE':'仿真车辆离场','CONFLICT':'时间冲突'}
EXPERIMENT_NAMES={'ORDER_OPEN':'开单','CALLED':'叫车','START_LOADING':'开始装车','LOADING_COMPLETED':'装车完成','VEHICLE_RETURN':'车辆返场','RESOURCE_BLOCK':'等待作业资源','RESOURCE_ACQUIRED':'占用作业资源','RESOURCE_RELEASED':'释放作业资源','COST_BOOKED':'费用入账','HORIZON_END':'观察期结束','START':'决策启动装车','WAIT':'决策等待集货','NO_PLAN':'本次无可行方案'}
CATEGORIES={'CARGO_ARRIVAL':'cargo_arrival','VEHICLE_ARRIVAL':'vehicle_arrival','LOAD':'loading','LOADED':'loading','DEPARTURE':'departure','CONFLICT':'exception'}
SOURCES={'ENTERPRISE_INPUT':'企业输入计划','SYNTHETIC_INPUT':'合成演示计划','USER_INPUT':'用户输入计划','ALGORITHM_OUTPUT':'算法输出','VIRTUAL_WAREHOUSE':'虚拟仓储仿真','PLANNED_LOADING_REPLAY':'规划装载回放','SIMULATION_RESULT':'仿真执行结果','OTHER':'其他有明确来源的记录'}
def dump(value):return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':'))
def stamp(at):return datetime.fromtimestamp(at,TZ).isoformat(timespec='seconds').replace('T',' ')
def fingerprint(s):return hashlib.sha256(s.encode()).hexdigest()

def normalize(model,plan):
    cargo={c['id']:c for c in model['cargo']};vehicles={v['id']:v for v in model['vehicles']}
    tasks={t['id']:t for t in model['tasks']};task_ends={(t['cargo_id'],t['end']):t for t in model['tasks']}
    loads_start={(l['cargo_id'],v['id'],l['start'],l['load_seq']):l for v in model['vehicles'] for l in v.get('loads',[])}
    loads_end={(l['cargo_id'],v['id'],l['end']):l for v in model['vehicles'] for l in v.get('loads',[])}
    for sequence,e in enumerate(model['events']):
        c=cargo.get(e.get('cargo_id'));v=vehicles.get(e.get('vehicle_id'))
        task=tasks.get(e.get('task_id')) or task_ends.get((e.get('cargo_id'),e['at']))
        if e['kind'] not in ('PUTAWAY','PICK','STORED','STAGED'):task=None
        loaded=loads_start.get((e.get('cargo_id'),e.get('vehicle_id'),e['at'],e.get('load_seq'))) if e['kind']=='LOAD' else loads_end.get((e.get('cargo_id'),e.get('vehicle_id'),e['at'])) if e['kind']=='LOADED' else None
        raw_source=e['source_kind']
        if raw_source=='INPUT_PLAN':source={'ENTERPRISE_HISTORICAL':'ENTERPRISE_INPUT','SYNTHETIC_DEMO':'SYNTHETIC_INPUT'}.get(plan.get('source_kind'),'USER_INPUT');semantics='企业输入计划时间（原始入库时刻）' if source=='ENTERPRISE_INPUT' and c else '输入计划时间'
        elif raw_source=='VIRTUAL_WAREHOUSE':source=raw_source;semantics='虚拟仓储仿真时间'
        elif raw_source=='PLANNED_LOADING_REPLAY':source=raw_source;semantics='算法规划装载回放时间'
        elif raw_source=='BUSINESS_SIMULATION_RULE':source='SIMULATION_RESULT';semantics='仿真执行事件时间'
        else:source='OTHER';semantics='来源记录时间（语义未补充）'
        category=CATEGORIES.get(e['kind'],'warehouse' if raw_source=='VIRTUAL_WAREHOUSE' else 'other')
        entity_type='cargo' if c else 'vehicle' if v else 'time';entity_id=(c or v or {}).get('id','')
        if task and e['kind'] in ('PUTAWAY','PICK'):entity_type='forklift';entity_id=task['forklift_id']
        if c and e['kind']=='STORED':entity_type='rack';entity_id=c['rack_id']
        target={'dataset_id':model['dataset_id'],'key':model['key'],'event_id':e['id'],'event_time':e['at'],'entity_type':entity_type,'entity_id':entity_id,'zone':c.get('zone',0) if c else 0,'source_type':source}
        entity_label={'cargo':'货物','vehicle':'车辆','forklift':'叉车','rack':'货架','time':'时刻'}[entity_type]
        descriptions={'CARGO_ARRIVAL':f"货物{entity_id}到场，保留输入到场时刻",'VEHICLE_ARRIVAL':f"车辆{entity_id}到场，关联虚拟月台{v['dock']:02d}" if v else '',
          'PUTAWAY':f"叉车{entity_id}开始虚拟上架{c['id']}" if c else '', 'PICK':f"叉车{entity_id}虚拟拣选{c['id']}，释放逻辑货位" if c else '',
          'STORED':f"货物{c['id']}存入虚拟货位{c['slot_id']}" if c else '', 'STAGED':f"货物{c['id']}进入出库暂存" if c else '',
          'LOAD':f"车辆{e.get('vehicle_id','')}按原顺序{e.get('load_seq','')}规划装入{e.get('cargo_id','')}",
          'LOADED':f"车辆{e.get('vehicle_id','')}完成一件规划放置：{e.get('cargo_id','')}", 'DEPARTURE':f"车辆{entity_id}按显式仿真规则离场",'CONFLICT':e.get('reason','已记录作业时间冲突')}
        item=dict(event_id=e['id'],event_uid=model['key']+':'+e['id'],key=model['key'],dataset_id=model['dataset_id'],run_id=model.get('run_id'),sequence=sequence,event_type=e['kind'],category=category,name=NAMES.get(e['kind'],e['kind']),at=e['at'],time_text=stamp(e['at']),time_semantics=semantics,source_type=source,source_label=SOURCES[source],entity_type=entity_type,entity_id=entity_id,entity_label=entity_label,order_id=c.get('order','') if c else '',waybill=c.get('waybill','') if c else '',cargo_id=c['id'] if c else '',vehicle_id=v['id'] if v else c.get('vehicle_id','') if c else '',forklift_id=task['forklift_id'] if task else '',lane=(c or v or {}).get('lane',''),description=descriptions.get(e['kind']) or f"{NAMES.get(e['kind'],e['kind'])}：{entity_label}{entity_id}",source_event=e,target=target,task=task,load=loaded,placement_ref=(loaded or {}).get('placement_ref',e.get('placement_ref')),generated_at=None)
        if model.get('business',{}).get('experiment'):
            item['name']=EXPERIMENT_NAMES.get(e['kind'],item['name'])
            item['vehicle_id']=e.get('vehicle_id') or item['vehicle_id'] or ''
            item['lane']=item['lane'] or e.get('route') or e.get('demand_route') or ''
            if raw_source=='DECISION':
                item.update(source_type='ALGORITHM_OUTPUT',source_label=SOURCES['ALGORITHM_OUTPUT'],time_semantics='策略决策时刻')
                item['target']={**item['target'],'source_type':'ALGORITHM_OUTPUT'}
            if e['kind'] in EXPERIMENT_NAMES:
                detail=e.get('reason') or ' · '.join(str(x) for x in (item['vehicle_id'],item['cargo_id'],e.get('pool'),e.get('unit'),e.get('component')) if x is not None and x!='')
                item['description']=item['name']+(' · '+detail if detail else '')
        yield item

class EventIndex:
    def __init__(self,path,store,wstore):
        self.path=Path(path);self.store=store;self.wstore=wstore
        with self.connect(write=True) as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS event_model(key TEXT PRIMARY KEY,dataset_id TEXT,model_sha TEXT,metadata TEXT);
            CREATE TABLE IF NOT EXISTS event(key TEXT,event_id TEXT,at REAL,sequence INTEGER,category TEXT,source_type TEXT,entity_id TEXT,order_id TEXT,waybill TEXT,cargo_id TEXT,vehicle_id TEXT,forklift_id TEXT,lane TEXT,payload TEXT,PRIMARY KEY(key,event_id));
            CREATE INDEX IF NOT EXISTS event_time ON event(key,at,sequence);
            CREATE INDEX IF NOT EXISTS event_category ON event(key,category,at,sequence);
            CREATE INDEX IF NOT EXISTS event_source ON event(key,source_type,at,sequence);
            CREATE INDEX IF NOT EXISTS event_order ON event(key,order_id);
            CREATE INDEX IF NOT EXISTS event_cargo ON event(key,cargo_id);
            CREATE INDEX IF NOT EXISTS event_vehicle ON event(key,vehicle_id);
            CREATE INDEX IF NOT EXISTS event_forklift ON event(key,forklift_id);
            CREATE INDEX IF NOT EXISTS event_waybill ON event(key,waybill);
            CREATE INDEX IF NOT EXISTS event_lane ON event(key,lane,at);
            ''')
        self.refresh()
    @contextmanager
    def connect(self,write=False):
        db=sqlite3.connect(self.path if write else self.path.resolve().as_uri()+'?mode=ro',uri=not write);db.row_factory=sqlite3.Row
        try:
            if not write:db.execute('PRAGMA query_only=ON')
            with db:yield db
        finally:db.close()
    def plan(self,model):
        with self.store.db() as db:
            if model.get('run_id'):
                r=db.execute('SELECT s.payload,s.sha,r.dataset_id FROM run_input_snapshot s JOIN run r ON r.id=s.run_id WHERE s.run_id=?',(model['run_id'],)).fetchone()
                if not r or r['dataset_id']!=model['dataset_id'] or fingerprint(r['payload'])!=r['sha'] or r['sha']!=model['input_sha']:raise ValueError('事件输入快照或归属校验失败')
                plan=json.loads(r['payload'])
            else:
                r=db.execute('SELECT payload FROM dataset WHERE id=?',(model['dataset_id'],)).fetchone()
                if not r:raise ValueError('来源Dataset不存在')
                plan=json.loads(r['payload'])
        from backend import source_info
        return {**plan,**source_info(plan['sha256'])}
    def refresh(self,key=None):
        from dispatch_read import unpublished_results
        hidden = unpublished_results(self.store) if key is None else set()
        with self.wstore.db() as db:keys=[r[0] for r in db.execute('SELECT key FROM simulation'+(' WHERE key=?' if key else ''),(key,) if key else ())]
        for model_key in keys:
            if model_key in hidden:
                continue
            with self.wstore.db() as db:payload=db.execute('SELECT payload FROM simulation WHERE key=?',(model_key,)).fetchone()[0]
            h=fingerprint(payload)
            if '"experiment":{' in payload or '"experiment": {' in payload:h+='-experiment-v2'
            with self.connect() as db:old=db.execute('SELECT model_sha FROM event_model WHERE key=?',(model_key,)).fetchone()
            if old and old[0]==h:continue
            model=json.loads(payload);plan=self.plan(model)
            metadata={k:model.get(k) for k in ['key','dataset_id','run_id','input_sha','start','end','source_label','filename']};metadata.update(dataset_version=plan.get('version'),source_sha=plan['sha256'],generated_at=None)
            data=list(normalize(model,plan))
            with self.connect(write=True) as db:
                db.execute('DELETE FROM event WHERE key=?',(model_key,))
                db.executemany('INSERT INTO event VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',[(model_key,e['event_id'],e['at'],e['sequence'],e['category'],e['source_type'],e['entity_id'],e['order_id'],e['waybill'],e['cargo_id'],e['vehicle_id'],e['forklift_id'],e['lane'],dump(e)) for e in data])
                db.execute('INSERT OR REPLACE INTO event_model VALUES(?,?,?,?)',(model_key,model['dataset_id'],h,dump(metadata)))
    def identity(self,dataset_id,key):
        from run_management import assert_active
        assert_active(self.store,key)
        from dispatch_read import result_available
        if not result_available(self.store,key):
            raise ValueError('回放尚未发布')
        with self.connect() as db:r=db.execute('SELECT metadata FROM event_model WHERE key=? AND dataset_id=?',(key,dataset_id)).fetchone()
        if not r:raise ValueError('当前Dataset与回放不匹配，或尚未生成回放')
        m=json.loads(r[0])
        with self.wstore.db() as db:r=db.execute('SELECT at FROM progress WHERE key=?',(key,)).fetchone()
        m['cursor']=r[0] if r else m['start'];return m
    def context(self,dataset_id,key=None):
        from dataset_management import assert_dataset_active
        assert_dataset_active(self.store,dataset_id)
        with self.connect() as db:
            available=[dict(r) for r in db.execute('SELECT key,metadata FROM event_model WHERE dataset_id=? ORDER BY key',(dataset_id,))]
        models=[{k:v for k,v in json.loads(r['metadata']).items() if k in ('key','dataset_id','run_id','filename','source_label')} for r in available]
        from run_management import management_map,assert_active
        from dispatch_read import unpublished_results
        managed=management_map(self.store)
        hidden=unpublished_results(self.store)
        if key:
            assert_active(self.store,key)
            if key in hidden:raise ValueError('回放尚未发布')
        models=[{**m,**managed.get(m['key'],{})} for m in models if m['key'] not in hidden and not managed.get(m['key'],{}).get('trashed_at')]
        if not models:return {'models':[],'total':0,'counts':{},'lanes':[],'cursor':None}
        key=key or models[0]['key'];m=self.identity(dataset_id,key)
        with self.connect() as db:
            counts={r['category']:r['n'] for r in db.execute('SELECT category,COUNT(*) n FROM event WHERE key=? GROUP BY category',(key,))}
            lanes=[r[0] for r in db.execute("SELECT DISTINCT lane FROM event WHERE key=? AND lane<>'' ORDER BY lane",(key,))]
        return {**m,'models':models,'counts':counts,'total':sum(counts.values()),'lanes':lanes,'sources':SOURCES}
    @staticmethod
    def status(e,cursor):
        return {**e,'status':'已回放' if e['at']<=cursor else '待回放','is_current':math.floor(e['at'])==math.floor(cursor),'is_exception':e['category']=='exception'}
    def query(self,p):
        dataset_id,key=p['dataset_id'],p['key'];m=self.identity(dataset_id,key);where=['key=?'];args=[key]
        category=p.get('category','')
        if category=='loading_departure':where.append("category IN ('loading','departure')")
        elif category:where.append('category=?');args.append(category)
        for k in ('source_type','lane'):
            if p.get(k):where.append(k+'=?');args.append(p[k])
        def instant(value):
            dt=datetime.fromisoformat(value)
            if dt.tzinfo is None:dt=dt.replace(tzinfo=TZ)
            return dt.timestamp()
        start=instant(p['start']) if p.get('start') else None;end=instant(p['end']) if p.get('end') else None
        if start is not None and end is not None and start>end:raise ValueError('结束时间须不早于开始时间')
        if start is not None:where.append('at>=?');args.append(start)
        if end is not None:where.append('at<=?');args.append(end)
        q=p.get('q','').strip()
        if q:
            fields=['event_id','entity_id','order_id','waybill','cargo_id','vehicle_id','forklift_id']
            where.append('('+' OR '.join(f'{field}=?' if p.get('match')=='exact' else f'instr({field},?)>0' for field in fields)+')');args.extend([q]*len(fields))
        state=p.get('status','')
        if state=='played':where.append('at<=?');args.append(m['cursor'])
        elif state=='pending':where.append('at>?');args.append(m['cursor'])
        elif state=='current':where.append('at>=? AND at<?');args.extend([math.floor(m['cursor']),math.floor(m['cursor'])+1])
        elif state=='exception':where.append("category='exception'")
        size=int(p.get('size',20));page=int(p.get('page',1))
        if size not in (20,50,100) or page<1:raise ValueError('分页参数无效')
        condition=' AND '.join(where);direction='DESC' if p.get('sort')=='desc' else 'ASC'
        with self.connect() as db:
            total=db.execute('SELECT COUNT(*) FROM event WHERE '+condition,args).fetchone()[0]
            page=min(page,max(1,math.ceil(total/size)))
            rows=db.execute(f'SELECT payload FROM event WHERE {condition} ORDER BY at {direction},sequence {direction} LIMIT ? OFFSET ?',args+[size,(page-1)*size]).fetchall()
        return {'items':[self.status(json.loads(r[0]),m['cursor']) for r in rows],'total':total,'page':page,'size':size,'cursor':m['cursor'],'key':key,'dataset_id':dataset_id}
    def detail(self,dataset_id,key,event_id):
        meta=self.identity(dataset_id,key)
        with self.connect() as db:r=db.execute('SELECT payload FROM event WHERE key=? AND event_id=?',(key,event_id)).fetchone()
        if not r:raise ValueError('事件不存在于当前运行')
        e=self.status(json.loads(r[0]),meta['cursor']);model=self.wstore.get(key);plan=self.plan(model)
        c=next((c for c in model['cargo'] if c['id']==e['cargo_id']),None);v=next((v for v in model['vehicles'] if v['id']==e['vehicle_id']),None)
        original=next((c for c in plan['cargo'] if c['id']==e['cargo_id']),None)
        vehicle=None
        if v:
            done=[l for l in v.get('loads',[]) if l['end']<=meta['cursor']];cmap={c['id']:c for c in model['cargo']}
            vehicle={k:v.get(k) for k in ['id','type','arrival','dock','load_start','loaded_at','departure']};vehicle.update(loaded_quantity=len(done),loaded_weight=sum(cmap[l['cargo_id']]['weight']/cmap[l['cargo_id']]['quantity'] for l in done))
            clock=meta['cursor'];vehicle['state']='待到场' if clock<v['arrival'] else '已离场' if v.get('departure') is not None and clock>=v['departure'] else '装车完成' if v.get('loaded_at') is not None and clock>=v['loaded_at'] else '规划装车中' if v.get('load_start') is not None and clock>=v['load_start'] else '等待作业'
        process={}
        if e['task']:process={'before':e['task']['origin'],'action':e['name'],'target':e['task']['target']}
        elif e['event_type']=='STORED' and c:process={'action':e['name'],'after':c['slot_id']}
        elif e['event_type']=='LOADED':process={'action':e['name'],'after':'该物理单元完成规划放置'}
        if e['event_type']=='STORED' and c:process['after']=c['slot_id']
        elif e['event_type']=='STAGED':process['after']='虚拟出库暂存区'
        source_ref=dict(e['source_event'].get('source_ref') or {})
        if original:source_ref.update(sheet=original.get('sheet'),row=original.get('row'),lineage=original.get('raw',{}).get('原始时间血缘'))
        if c:c={**c,'province':(original or {}).get('province')}
        e.update(metadata=meta,cargo=c,vehicle=vehicle,process=process,source_ref=source_ref,historical_freight_yuan=(original or {}).get('historical_freight_yuan'))
        return e
    def route(self,path):
        url=urlparse(path);p={k:v[-1] for k,v in parse_qs(url.query).items()}
        if url.path=='/api/events/context':return self.context(p['dataset_id'],p.get('key'))
        if url.path=='/api/events/detail':return self.detail(p['dataset_id'],p['key'],p['event_id'])
        if url.path=='/api/events':return self.query(p)
        raise ValueError('事件接口不存在')
