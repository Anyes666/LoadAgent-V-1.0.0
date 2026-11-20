import json,hashlib,threading
from urllib.parse import urlparse,parse_qs
from warehouse import WarehouseStore,build,DEFAULTS,sha,validate_params
from adapter import capabilities,preflight,execute
from dispatch_read import metadata, result_available
from experiment_loading import recorded_trip_view
from run_management import assert_active
LOCK=threading.Lock()
def context(store,dataset_id,run_id=None,*,include_trashed=False):
    if not include_trashed:assert_active(store,run_id)
    plan=store.get(dataset_id,include_trashed=include_trashed)
    provenance={k:plan[k] for k in ('source_kind','source_label','source_description')}
    with store.db() as db:
        runs=[dict(r) for r in db.execute('SELECT * FROM run WHERE dataset_id=? ORDER BY rowid DESC',(dataset_id,))]
        if run_id:
            run=next((r for r in runs if r['id']==run_id),None)
            if not run:raise ValueError('Run与Dataset不匹配')
            snap=db.execute('SELECT payload,sha FROM run_input_snapshot WHERE run_id=?',(run_id,)).fetchone()
            if not snap or hashlib.sha256(snap[0].encode()).hexdigest()!=snap[1]:raise ValueError('Run输入快照缺失或哈希不匹配')
            plan=json.loads(snap[0]);plan.update(provenance)
            input_sha=snap[1]
        else:input_sha=sha(plan)
    runs=[{**r,**metadata(store,r['id'])} for r in runs]
    if not include_trashed:runs=[r for r in runs if not r.get('trashed_at') and not r.get('dataset_trashed_at')]
    return plan,runs,input_sha
def route_get(path,store,wstore):
    url=urlparse(path);q=parse_qs(url.query)
    if url.path=='/api/warehouse/experiment-fleet':
        dataset=q['dataset_id'][0];key=q['key'][0]
        assert_active(store,key)
        with store.db() as db:
            row=db.execute('SELECT f.payload FROM experiment_fleet f JOIN run r ON r.id=f.run_id JOIN run_input_snapshot s ON s.run_id=r.id AND s.sha=f.input_sha WHERE r.dataset_id=? AND r.id=?',(dataset,key)).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='experiment_fleet'").fetchone() else None
        if not row:raise ValueError('该运行没有复现实验车队记录')
        return {'key':key,'vehicles':json.loads(row[0])}
    if url.path=='/api/warehouse/context':
        dataset=q['dataset_id'][0];run=q.get('run_id',[None])[0]
        plan,runs,input_sha=context(store,dataset,run)
        binding=wstore.dispatch.get(run) if run and hasattr(wstore,'dispatch') else None
        return {'runs':runs,'preflight':preflight(plan),'defaults':DEFAULTS,'input_sha':input_sha,'source_label':plan['source_label'],'dispatch':binding}
    if url.path=='/api/warehouse/result':
        key=q['key'][0]
        assert_active(store,key)
        return recorded_trip_view(wstore.get(key)) if result_available(store,key) else None
    raise ValueError('仓储接口不存在')
def route_post(path,body,store,wstore):
    assert_active(store,body.get('key') or body.get('run_id'))
    if path=='/api/warehouse/progress':
        if not result_available(store,body['key']):raise ValueError('回放尚未发布')
        wstore.progress(body['key'],body['at'])
        return {'saved':True}
    if path!='/api/warehouse/start':raise ValueError('仓储接口不存在')
    dataset=body['dataset_id'];run=body.get('run_id');key=run or 'PREVIEW-'+dataset
    plan,runs,input_sha=context(store,dataset,run);params=validate_params(body['params']);options=body.get('options',{})
    if body.get('compute'):
        raise ValueError('请通过新建调度运行选择策略，并在冻结运行后开始仿真')
    if run and hasattr(wstore,'dispatch') and wstore.dispatch.get(run).get('managed'):
        raise ValueError('该Run已绑定策略，请通过独立调度入口开始仿真')
    with LOCK:
        old=wstore.get(key)
        if old:
            if old['input_sha']!=input_sha or old['params']!=params:raise ValueError('该回放输入和参数已冻结，请新建Run')
            if bool(body.get('compute')) != (old['business']['status']=='COMPUTED'):raise ValueError('该Run已有不同类型回放，请新建Run')
            if body.get('compute') and old['business'].get('options')!=options:raise ValueError('该Run业务仿真参数已冻结，请新建Run')
            return old
        business=None
        if body.get('compute'):
            if not run:raise ValueError('完整仿真需先在计划导入创建Run')
            business=execute(plan,key,options)
        result=build(plan,params,business=business);result['run_id']=run
        result['scope']='规划装载回放 · 虚拟仓储仿真' if business else '虚拟仓储预览'
        saved=wstore.save(key,dataset,input_sha,params,result)
        if hasattr(wstore,'event_index'):wstore.event_index.refresh(key)
        return saved
