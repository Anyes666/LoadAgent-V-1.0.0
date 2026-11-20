"""UI06 business archive. Every SQLite connection is read-only and query_only."""
import json,sqlite3,hashlib,math
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse,parse_qs
from backend import Store,source_info
from warehouse import WarehouseStore
from loading_service import LoadingService
from analysis_service import AnalysisService
from event_index import normalize
from experiment_loading import vehicle_sources
from dispatch_read import metadata, unpublished_results
from run_management import management_map

@contextmanager
def readonly(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
    try:
        db.execute('PRAGMA query_only=ON');yield db
    finally:db.close()
class ReadStore(Store):
    def __init__(self,path):self.path=Path(path)
    def db(self):return readonly(self.path)
class ReadWarehouse(WarehouseStore):
    def __init__(self,path):self.path=Path(path)
    def db(self):return readonly(self.path)

def text(v):
    if v is None or v in ('UNKNOWN',''):return '未提供'
    if isinstance(v,(list,dict)):return json.dumps(v,ensure_ascii=False)
    return str(v)
def wording(v):return text(v).replace('synthetic','模拟生成尺寸').replace('UNKNOWN','未提供').replace('Placement','装载位置')
def safe_sum(items,field):return sum(i[field] for i in items) if all(isinstance(i.get(field),(int,float)) and not isinstance(i[field],bool) for i in items) else None
def paginate(rows,q,columns):
    query=q.get('q','').strip();field=q.get('field','');sort=q.get('sort',columns[0] if columns else '')
    if field and field not in columns:raise ValueError('筛选字段不可用')
    if sort not in columns:raise ValueError('排序字段不可用')
    if query:rows=[r for r in rows if any(query.casefold() in text(r.get(k)).casefold() for k in ([field] if field else columns))]
    rows=sorted(rows,key=lambda r:(r.get(sort) is None,0 if isinstance(r.get(sort),(int,float)) else 1,r.get(sort) if isinstance(r.get(sort),(int,float)) else text(r.get(sort)).casefold()),reverse=q.get('direction')=='desc')
    page=int(q.get('page',1));size=int(q.get('size',20))
    if size not in (10,20,50,100) or page<1:raise ValueError('分页参数无效')
    page=min(page,max(1,math.ceil(len(rows)/size)));return dict(items=rows[(page-1)*size:page*size],total=len(rows),page=page,size=size,columns=columns)

class ArchiveService:
    def __init__(self,input_path,warehouse_path):
        self.store=ReadStore(input_path);self.wstore=ReadWarehouse(warehouse_path);self.loading=LoadingService(self.store,self.wstore);self.analysis=AnalysisService(self.store,self.wstore,None)
    def scope(self,dataset,key):return self.loading.scope(dataset,key)
    def datasets(self):return self.store.datasets()
    def state(self,run,m,key):
        with self.wstore.db() as db:attempts=db.execute('SELECT COUNT(*) FROM attempt WHERE key=?',(key,)).fetchone()[0]
        anomalies=len((m or {}).get('conflicts',[]));return {'status':'复算完成' if (m or {}).get('business',{}).get('experiment') else run['status'] if run else '数据集预览','anomaly_count':anomalies,'attempt_errors':attempts,'result_status':'规划结果已保存' if (m or {}).get('business',{}).get('status')=='COMPUTED' else '仓储预览已保存' if m else '尚无仿真结果'}
    def catalog(self,q):
        datasets={d['id']:d for d in self.datasets()}
        summaries=self.model_summaries()
        with self.store.db() as db:runs=[dict(r) for r in db.execute('SELECT * FROM run ORDER BY created_at DESC,id')]
        runs=[{**r,**metadata(self.store,r['id'])} for r in runs if r['dataset_id'] in datasets]
        visibility=q.get('visibility','active')
        if visibility not in ('active','trash'):raise ValueError('运行范围须为active或trash')
        active_runs=[r for r in runs if not r.get('trashed_at')]
        selected=[r for r in runs if bool(r.get('trashed_at'))==(visibility=='trash')]
        items=[]
        for run in selected:
            if q.get('dataset_id') and run['dataset_id']!=q['dataset_id']:continue
            brief=summaries.get(run['id'],{})
            if brief.get('fleet') is not None and run['id'] not in unpublished_results(self.store):
                from warehouse_api import context
                p,scoped_runs,_=context(self.store,run['dataset_id'],run['id'],include_trashed=True)
                m={'business':{'status':brief['status'],'strategy':brief['strategy'],'experiment':True}}
            else:p,scoped_runs,m=self.loading.scope(run['dataset_id'],run['id'],include_trashed=True)
            run=next((r for r in scoped_runs if r['id']==run['id']),run)
            b=(m or {}).get('business',{});d=datasets[run['dataset_id']]
            item={**run,**self.state(run,m,run['id']),'filename':d['filename'],'source_kind':d['source_kind'],'source_label':d['source_label'],'version':d['version'],'strategy':b.get('strategy'),'orders':len({c['order'] for c in p['cargo']}),'cargo_records':len(p['cargo']),'physical_units':safe_sum(p['cargo'],'quantity'),'vehicles':len(p['vehicles']),'placements':len(b.get('placements',[])) if b.get('status')=='COMPUTED' else None,'simulation_date':min((c['arrival'] for c in p['cargo'] if c['arrival']),default='')[:10]}
            if brief.get('fleet') is not None:
                item.update(vehicles=brief['fleet'],placements=brief['placements'],strategy_version=brief['version'],dispatch_rule=brief.get('dispatch_rule'))
            item['strategy']=run.get('strategy_id') or b.get('strategy')
            item['strategy_version']=run.get('strategy_version') or b.get('strategy_version') or brief.get('version') or item.get('strategy_version')
            item['actual_strategy']=run.get('actual_strategy') or b.get('strategy')
            search=q.get('q','').strip().casefold();haystack=[run['id'],run.get('display_name'),run.get('note'),d['filename'],item['strategy']]+[c.get('order') for c in p['cargo']]+[v['id'] for v in p['vehicles']]
            if search and not any(search in str(v or '').casefold() for v in haystack):continue
            if q.get('dataset_id') and run['dataset_id']!=q['dataset_id']:continue
            if q.get('source_kind') and item['source_kind']!=q['source_kind']:continue
            if q.get('strategy') and item['strategy']!=q['strategy']:continue
            state=q.get('status');
            if state and not (state==item['status'] or state=='存在异常' and (item['anomaly_count'] or item['attempt_errors'])):continue
            date=item['simulation_date']
            if (q.get('start') or q.get('end')) and not date:continue
            if q.get('start') and date<q['start']:continue
            if q.get('end') and date>q['end']:continue
            items.append(item)
        if q.get('start') and q.get('end') and q['start']>q['end']:raise ValueError('结束日期须不早于开始日期')
        page=int(q.get('page',1));size=int(q.get('size',10))
        if size not in (10,20,50) or page<1:raise ValueError('分页参数无效')
        page=min(page,max(1,math.ceil(len(items)/size)))
        return dict(items=items[(page-1)*size:page*size],total=len(items),page=page,size=size,date_field='simulation_date',datasets=list(datasets.values()),visibility=visibility,stats=dict(runs=len(active_runs),datasets=len(datasets),saved_results=self.saved_result_count(summaries)),strategies=self.strategies(summaries),statuses=sorted({('复算完成' if summaries.get(r['id'],{}).get('fleet') is not None else r['status']) for r in runs}))
    def model_summaries(self):
        with self.wstore.db() as db:
            rows=db.execute("""select key,dataset_id,json_extract(payload,'$.business.status'),
                json_extract(payload,'$.business.strategy'),json_extract(payload,'$.business.strategy_version'),
                json_extract(payload,'$.business.experiment.fleet'),json_array_length(payload,'$.business.placements'),
                json_extract(payload,'$.business.competition.dispatch_rule')
                from simulation""")
            return {r[0]:dict(zip(('dataset','status','strategy','version','fleet','placements','dispatch_rule'),tuple(r)[1:])) for r in rows}
    def saved_result_count(self,summaries=None):
        managed=management_map(self.store)
        from dataset_management import dataset_states
        hidden=dataset_states(self.store)
        unpublished=unpublished_results(self.store)
        if summaries is None:summaries=self.model_summaries()
        return sum(k not in unpublished and not hidden.get(v['dataset'],{}).get('trashed_at') and not managed.get(k,{}).get('trashed_at') and v['status']=='COMPUTED' for k,v in summaries.items())
    def strategies(self,summaries=None):
        unpublished=unpublished_results(self.store)
        if summaries is None:summaries=self.model_summaries()
        values={v['strategy'] for k,v in summaries.items() if k not in unpublished}-{None}
        with self.store.db() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='dispatch_binding'").fetchone():values.update(r[0] for r in db.execute('SELECT DISTINCT strategy_id FROM dispatch_binding'))
        return sorted(values)
    def bundle(self,dataset,key,*,include_events=True):
        plan,runs,m=self.scope(dataset,key);run=next((r for r in runs if r['id']==key),None)
        f=self.analysis.facts(dataset,key,binding=run);summary={**f['summary']};b=(m or {}).get('business',{});cursor=(m or {}).get('cursor');summary['completed_simulation_units']=sum(l.get('end',float('inf'))<=cursor for v in (m or {}).get('vehicles',[]) for l in v.get('loads',[])) if cursor is not None and b.get('status')=='COMPUTED' else None
        if plan.get('contract')=='loading-unit-plan-v2':
            from dispatch_loading_units import totals
            summary.update(totals(plan),manual_seconds=b.get('manual_execution',{}).get('seconds'),manual_cost_cents=b.get('manual_execution',{}).get('cost_cents'))
        vehicles=[self.loading.project_vehicle(dataset,key,v,plan,m) for v in vehicle_sources(plan,m)]
        events=list(normalize(m,plan)) if m and include_events else []
        quality=[{**q,'basis':wording(q['basis'])} for q in f['quality']]
        costs={'总运输成本':None,'单车运输成本':None,'平均等待时间':None,'订单完成数量':None,'准时完成数量':None}
        if b.get('strategy') in ('COST_NATIVE','COST_V2'):costs['新增车次责任费用（元）']=b.get('costs',{}).get('actual_payable_cents')/100 if b.get('costs',{}).get('actual_payable_cents') is not None else None
        if b.get('seven'):
            values=b['seven']['metrics']
            costs={'仿真运输费（元）':values['totals']['transport']/100,'车辆收费等待（元）':values['totals']['wait']/100,
                   '叉车作业（元）':values['totals']['forklift']/100,'人工（元）':values['totals']['labor']/100,
                   '可核算费用（元）':values['known_cost_cents']/100,'待异常核验（票）':sum(values['exception_reasons'].values())}
        if b.get('experiment'):
            e=b['experiment'];costs={'仿真运输费（元）':e['transport'],'仿真等待费（元）':e['wait'],'仿真综合成本（元）':e['total'],'收尾发运票数':e['shipped'],'收尾未发票数':e['pending'],'发车车次':e['trips']}
            metrics=b.get('competition',{}).get('metrics',{})
            if 'receipt_cents' in metrics:
                costs.update({'已发订单运费（元）':metrics['receipt_cents']/100,
                              '运费扣运输及等待费后贡献（元）':metrics['contribution_cents']/100,
                              '负贡献车次':metrics['loss_trips']})
        return dict(dataset_id=dataset,key=key,run_id=run['id'] if run else None,run=run,filename=plan['filename'],version=plan.get('version'),source_kind=plan['source_kind'],source_label=plan['source_label'],imported_at=plan.get('imported_at'),batch_id=plan.get('batch_id'),input_sha=(m or {}).get('input_sha',summary.get('input_sha')),model_start=(m or {}).get('start'),model_end=(m or {}).get('end'),cursor=cursor,**self.state(run,m,key),summary=summary,quality=quality,vehicles=vehicles,events=events,plan=plan,costs=costs,issues=plan['issues'],unmatched_records=summary['unassigned_records'])
    def detail(self,dataset,key):
        b=self.bundle(dataset,key,include_events=False);return {k:v for k,v in b.items() if k not in ('events','plan','vehicles')}|{'vehicles':[dict(vehicle=v['vehicle'],mode=v['mode'],statistics=v['statistics'],issues=v['issues']) for v in b['vehicles']],'exports':{'pdf':True,'xlsx':True,'zip':True,'html_vehicles':[v['vehicle_id'] for v in b['vehicles'] if v['mode']=='spatial']}}
    def rows(self,b,category):
        p=b['plan'];scope={'数据集编号':b['dataset_id'],'运行编号':b['run_id'] or '数据集预览','数据来源':b['source_label']}
        def scoped(rows):return [{**r,**scope} for r in rows]
        if category=='orders':
            groups={}
            for c in p['cargo']:groups.setdefault(c['order'],[]).append(c)
            return scoped([{'订单号':o,'货物记录数':len(cs),'物理件数':safe_sum(cs,'quantity'),'重量（kg）':safe_sum(cs,'weight'),'体积（m³）':safe_sum(cs,'volume'),'历史运费（元）':next((c['historical_freight_yuan'] for c in cs if c.get('historical_freight_yuan') is not None),None) if p.get('contract')=='loading-unit-plan-v2' else safe_sum(cs,'historical_freight_yuan'),**({'装载单元数':len(cs),'内部件数':sum(c['loading_unit']['inner_count'] for c in cs),'净重（kg）':sum(c['loading_unit']['net_kg'] for c in cs)} if p.get('contract')=='loading-unit-plan-v2' else {})} for o,cs in groups.items()])
        if category=='cargo':return scoped([{**({'装载单元ID':c['id'],'包装规格':c['loading_unit']['profile']['id'],'规格版本':c['loading_unit']['profile']['version'],'内部件数':c['loading_unit']['inner_count'],'净重（kg）':c['loading_unit']['net_kg'],'毛重（kg）':c['loading_unit']['gross_kg'],'重量来源':c['loading_unit']['weight_source'],'规格依据':'SIMULATION'} if c.get('loading_unit') else {}),'货物ID':c['id'],'订单号':c['order'],'运单号':c.get('waybill'),'专线':c['lane'],'目的地省份':c.get('province'),'到场时间（北京时间）':c.get('arrival'),'件数':c.get('quantity'),'重量（kg）':c.get('weight'),'体积（m³）':c.get('volume'),'尺寸来源':wording(c.get('dimension_source')),'历史运费（元）':c.get('historical_freight_yuan'),'原始工作表':c['sheet'],'原始行号':c['row']} for c in p['cargo']])
        if category=='vehicles':
            return scoped([{'车辆ID':v['vehicle_id'],'车型':v['vehicle']['type'],'专线':v['vehicle']['lane'],'内部尺寸（m）':v['vehicle']['inner_m'],'最大载重（kg）':v['vehicle']['max_weight'],'声明最大容积（m³）':v['vehicle']['max_volume'],'车厢几何容积（m³）':v['vehicle']['geometry_volume'],'有效容积（m³）':v['vehicle']['effective_volume'],'到场时间（北京时间）':v['vehicle']['arrival'],'已规划件数':v['statistics']['planned_units'],'完成仿真件数':v['statistics']['completed_simulation_units'],'规划重量（kg）':v['statistics']['weight'],'规划体积（m³）':v['statistics']['volume'],'载重利用率（%）':100*v['statistics']['weight']/v['vehicle']['max_weight'] if v['statistics']['weight'] is not None and v['vehicle']['max_weight'] else None,'容积利用率（%）':100*v['statistics']['volume']/v['vehicle']['effective_volume'] if v['statistics']['volume'] is not None and v['vehicle']['effective_volume'] else None,'计划仿真离场（北京时间）':time_text(v['vehicle']['departure'])} for v in b['vehicles']])
        if category=='placements':return scoped([{**({'装载单元ID':r['cargo_id'],'包装规格':r['loading_unit']['profile']['id'],'内部件数':r['loading_unit']['inner_count'],'净重（kg）':r['loading_unit']['net_kg'],'毛重（kg）':r['loading_unit']['gross_kg']} if r.get('loading_unit') else {}),'车辆ID':v['vehicle_id'],'装载序号':r['load_seq'],'订单号':r['order_id'],'货物ID':r['cargo_id'],'运单号':r['waybill'],'物理件编号':r['physical_id'],'装载位置编号':r['id'],'单件重量（kg）':r['weight'],'单件体积（m³）':r['volume'],'X（m，最小角）':r['position_m'][0] if r['position_m'] else None,'Y（m，最小角）':r['position_m'][1] if r['position_m'] else None,'Z（m，最小角）':r['position_m'][2] if r['position_m'] else None,'放置尺寸（m）':r['size_m'],'朝向':r['orientation'],'规划放置完成（北京时间）':time_text(r['end']),'尺寸来源':wording(r['dimension_source']),'坐标校验': '已核验' if v['mode']=='spatial' else '待核验','原几何引用':r['placement_ref']} for v in b['vehicles'] for r in v['placements']])
        if category=='events':return scoped([{'事件ID':e['event_id'],'事件时间（北京时间）':e['time_text'],'事件类型':e['name'],'作业对象':e['entity_label']+' '+e['entity_id'],'关联订单':e['order_id'],'关联货物':e['cargo_id'],'关联车辆':e['vehicle_id'],'事件描述':e['description'],'事件来源':e['source_label'],'时间口径':e['time_semantics']} for e in b['events']])
        if category=='quality':return scoped([{'检查项':q['field'],'状态':q['state'],'数量':q['count'],'依据':q['basis']} for q in b['quality']]+[{'检查项':i['field'],'状态':i['severity'],'数量':1,'依据':i['reason'],'原始行号':i['row']} for i in b['issues']])
        if category=='metrics':
            labels={'orders':'订单数量','cargo_records':'货物记录数','physical_units':'物理货物件数','vehicles':'车辆数量','planned_units':'计划装载件数','placements':'最终装载位置数','completed_simulation_units':'已完成仿真装载件数','event_count':'作业事件数','required_missing':'必填字段缺失','synthetic_dimension_records':'模拟尺寸记录数','unknown_business_attributes':'待确认属性数','missing_historical_freight':'历史运费缺失记录数'}
            if p.get('contract')=='loading-unit-plan-v2':labels.update(loading_units='装载单元数',inner_pieces='内部件数',net_kg='货物净重（kg）',gross_kg='单元毛重（kg）',occupied_volume_m3='占用体积（m³）',order_income_yuan='整票收入合计（元）',manual_seconds='人工辅助仿真工时（秒）',manual_cost_cents='人工辅助费用（分，已计入责任费用）')
            return scoped([{'指标':n,'数值':b['summary'].get(k),'口径':'当前保存的规划结果/输入或回放游标'} for k,n in labels.items()]+[{'指标':k,'数值':v,'口径':'当前实验结算记录' if v is not None else '未保存此指标'} for k,v in b['costs'].items()])
        if category=='overview':return scoped([{'项目':k,'内容':v} for k,v in [('运行编号',b['run_id']),('数据集名称',b['filename']),('数据集版本',b['version']),('保存状态',b['status']),('结果状态',b['result_status']),('策略',b['summary'].get('strategy')),('导入时间',b['imported_at']),('输入快照',b['input_sha']),('说明','规划装载回放，尺寸来源逐件标注；实际运输完成信息未提供')]])
        if category=='datasets':
            return [{'数据集编号':d['id'],'数据集名称':d['filename'],'版本':d['version'],'数据来源':d['source_label'],'导入时间':d['created_at']} for d in self.datasets() if d['id']==b['dataset_id']]
        if category=='runs':return [{'运行编号':b['run_id'],'数据集编号':b['dataset_id'],'创建时间':(b['run'] or {}).get('created_at'),'保存状态':b['status'],'结果状态':b['result_status']}]
        raise ValueError('业务数据类别不可用')
    def browse(self,q):
        category=q.get('category','cargo');b=self.bundle(q['dataset_id'],q['key'],include_events=category=='events');rows=self.rows(b,category)
        if q.get('vehicle_id'):
            if q['vehicle_id'] not in [v['vehicle_id'] for v in b['vehicles']]:raise ValueError('车辆不属于当前运行')
            rows=[r for r in rows if r.get('车辆ID',r.get('关联车辆'))==q['vehicle_id']]
        for field,param in [('事件类型','event_type'),('关联订单','order_id'),('关联货物','cargo_id')]:
            if q.get(param):rows=[r for r in rows if r.get(field)==q[param]]
        columns=list(dict.fromkeys(k for r in rows for k in r));result=paginate(rows,q,columns) if columns else dict(items=[],total=0,page=1,size=20,columns=[])
        return {**result,'dataset_id':b['dataset_id'],'key':b['key'],'category':category}
    def event(self,dataset,key,event_id):
        b=self.bundle(dataset,key);e=next((e for e in b['events'] if e['event_id']==event_id),None)
        if not e:raise ValueError('事件不属于当前运行')
        return {k:e[k] for k in ['event_id','name','time_text','time_semantics','description','source_label','order_id','cargo_id','vehicle_id','target']}
    def get(self,path):
        u=urlparse(path);q={k:v[0] for k,v in parse_qs(u.query).items()}
        if u.path=='/api/archive/catalog':return self.catalog(q)
        if u.path=='/api/archive/detail':return self.detail(q['dataset_id'],q['key'])
        if u.path=='/api/archive/data':return self.browse(q)
        if u.path=='/api/archive/vehicle':return self.loading.vehicle(q['dataset_id'],q['key'],q['vehicle_id'])
        if u.path=='/api/archive/event':return self.event(q['dataset_id'],q['key'],q['event_id'])
        raise ValueError('档案查询接口不存在')

def time_text(at):
    if at is None:return None
    from datetime import datetime,timezone,timedelta
    return datetime.fromtimestamp(at,timezone(timedelta(hours=8))).isoformat(timespec='seconds')
