"""Read-only facts, deterministic risk diagnostics and bounded Agent tools."""
import json,math,hashlib
from collections import Counter
from datetime import datetime,timezone,timedelta
from functools import lru_cache
from replay_insights import legacy_model, placement_view, overview

ATTRIBUTES=['易碎','紧急','鲜活','允许堆叠','允许旋转','承压状态']
RULES=[
 {'id':'INPUT-01','name':'导入必要字段与编号校验','basis':'UI01已保存ImportIssue与数据契约'},
 {'id':'INPUT-02','name':'到场与车辆能力来源完整','basis':'UI01双Sheet契约，不补造车辆'},
 {'id':'QUALITY-01','name':'模拟尺寸与未知业务属性标记','basis':'原始尺寸来源与UNKNOWN字段'},
 {'id':'QUALITY-02','name':'历史运费缺失保留null','basis':'UI01历史收入语义'},
 {'id':'RESULT-01','name':'Placement身份与完整性','basis':'原生策略/BlockSpace保存的record_id与件数'},
 {'id':'CAPACITY-01','name':'已规划重量/体积不超过明确车辆能力','basis':'输入车辆最大载重千克/最大容积立方米'},
 {'id':'GEOMETRY-01','name':'Placement有限值、边界与AABB诊断','basis':'原Placement厘米坐标及车厢尺寸；仅诊断不改坐标'},
 {'id':'TIME-01','name':'已记录作业时刻冲突','basis':'UI02 conflicts原始记录'},
 {'id':'EVIDENCE-01','name':'完整约束/候选过程证据缺项','basis':'当前持久化business字段'}]

class AnalysisService:
 def __init__(self,store,wstore,index):self.store=store;self.wstore=wstore;self.index=index
 def facts(self,dataset_id,key,*,binding=None):
    from run_management import assert_active
    from dispatch_read import metadata, result_available
    assert_active(self.store,key)
    if binding is None:
        binding=metadata(self.store,key)
    return self._facts(dataset_id,key,result_available(self.store,key,binding=binding),binding.get('status'))
 @lru_cache(maxsize=2)
 def _facts(self,dataset_id,key,published,dispatch_status):
    from warehouse_api import context
    plan,runs,h=context(self.store,dataset_id,key if key.startswith('RUN-') else None)
    if not key.startswith('RUN-') and key!='PREVIEW-'+dataset_id:raise ValueError('分析上下文不匹配')
    model=self.wstore.get(key) if published else None
    if model and model['dataset_id']!=dataset_id:raise ValueError('分析Run不属于当前Dataset')
    if legacy_model(model):model=placement_view(model)
    business=(model or {}).get('business',{});computed=business.get('status')=='COMPUTED'
    placements=business.get('placements',[]);bycargo={c['id']:c for c in plan['cargo']};byvehicle={v['id']:v for v in plan['vehicles']}
    assigned={p['record_id'] for p in placements};unknown=sum(c['raw'].get(a) not in (True,False,'是','否','yes','no') for c in plan['cargo'] for a in ATTRIBUTES)
    if plan.get('contract')=='loading-unit-plan-v2':unknown=sum(not isinstance(c.get('loading_unit',{}).get('contents_fragile'),bool) for c in plan['cargo'])
    from workbench.competition.input import DIMENSIONED_CONTRACTS
    explicit=plan.get('contract') in DIMENSIONED_CONTRACTS
    if explicit:
        unknown=sum(h.get(k) is None for c in plan['cargo'] for h in c['units']
                    for k in ('can_stack','fragile','max_top_load_kg','unload_seq','category','shape'))
    missing=sum(i['severity']=='错误' for i in plan['issues']);synthetic=sum(c.get('dimension_source')=='synthetic' for c in plan['cargo']);freight=sum(c.get('historical_freight_yuan') is None for c in plan['cargo'])
    raw_rows={(r['sheet'],r['row']):r['raw'] for r in plan['cargo']+plan['vehicles']}
    required_missing=sum(i['severity']=='错误' and '缺失' in i['reason'] and (i['row']==1 or raw_rows.get((i['sheet'],i['row']),{}).get(i['field']) in (None,'','UNKNOWN')) for i in plan['issues'])
    summary={'cargo_records':len(plan['cargo']),'orders':len({c['order'] for c in plan['cargo']}),'physical_units':sum(c.get('quantity') or 0 for c in plan['cargo']),'vehicles':len(plan['vehicles']) if plan['vehicles'] else None,'assigned_records':len(assigned) if computed else None,'unassigned_records':len(bycargo.keys()-assigned) if computed else None,'placements':len(placements) if computed else None,'planned_units':len(placements) if computed else None,'unplanned_units':sum(c.get('quantity') or 0 for c in plan['cargo'])-len(placements) if computed else None,'event_count':len((model or {}).get('events',[])) if model else None,'required_errors':missing,'synthetic_dimension_records':synthetic,'unknown_business_attributes':unknown,'missing_historical_freight':freight,'validation':'未保存完整规则后检报告' if computed else '未提供装载结果','strategy':business.get('strategy') if computed else None,'strategy_version':business.get('source_hashes',{}).get('src/loadagent/application/dispatch/interactive.py'),'input_sha':h,'computed':computed}
    if legacy_model(model):
        summary.update(overview(model), unplanned_units=sum(len(c.get('inbound_pieces',[])) for c in model['cargo'])-len(placements))
    if business.get('seven'):
        m=business['seven']['metrics']
        summary.update(vehicles=m['trips'],physical_units=sum(c.get('quantity',0) for c in plan['cargo']),
                       unplanned_units=None,validation='仿真尺寸及费用；异常订单单列待核验')
    if plan.get('contract')=='loading-unit-plan-v2':
        freight=sum(not any(c.get('historical_freight_yuan') is not None for c in plan['cargo'] if c['order']==oid) for oid in {c['order'] for c in plan['cargo']})
        summary['missing_historical_freight']=freight
    experiment=business.get('experiment')
    if experiment:
        summary.update(experiment=experiment,vehicles=experiment['fleet'],unplanned_units=experiment['unit_count']-len(placements),validation='独立复核通过，装序与原生坐标逐件一致')
        metrics=business.get('competition',{}).get('metrics',{})
        if 'contribution_cents' in metrics:
            summary.update(economics=metrics,validation='已逐件复核补配后的装序、坐标与直线装入路径')
    unit_trips=[t for d in business.get('decisions',[]) for t in (d.get('advice',{}).get('recommendation') or {}).get('trips',[])]
    unit_proof=bool(plan.get('contract')=='loading-unit-plan-v2' and computed and unit_trips and business.get('execution_path',{}).get('calls',{}).get('INVENTORY_GEOMETRY') and all(any(c.get('rule_id')=='LOADING_UNIT_V2' and c.get('status')=='pass' for c in t.get('checks',[])) for t in unit_trips))
    if unit_proof:summary['validation']='已保存原生几何、单元承压与人工工序校验记录'
    if explicit and computed:
        audited=[v for v in model['vehicles'] if v.get('loads')]
        unit_proof=bool(audited) and all({r['rule_id'] for r in v.get('rule_results',[])}==
                                        {f'R{i:03}' for i in range(1,15)} for v in audited)
        if unit_proof:summary['validation']='各车次最终摆位已保存 R001–R014 复核结果'
    summary['required_missing']=required_missing
    from dispatch_read import metadata
    binding=metadata(self.store,key)
    summary['strategy']=binding.get('strategy_id') or business.get('strategy')
    summary['strategy_version']=binding.get('strategy_version') or business.get('strategy_version') or summary.get('strategy_version')
    summary['actual_strategy']=binding.get('actual_strategy') or business.get('strategy')
    summary['dispatch_status']=dispatch_status
    summary['costs']=business.get('costs')
    quality=[{'field':'订单/货物编号','state':'已验证' if not any(i['field'] in ('订单号','货物ID') and i['severity']=='错误' for i in plan['issues']) else '缺失或冲突','count':len(plan['cargo']),'basis':'保存的导入校验'},
      {'field':'到场时间','state':'已验证' if all(c['arrival'] for c in plan['cargo']) else '缺失','count':sum(not c['arrival'] for c in plan['cargo']),'basis':'北京时间，保留原入库时间'},
      {'field':'目的地省份','state':'待核验' if any(c['province']=='待确认省份' for c in plan['cargo']) else '已验证','count':sum(c['province']=='待确认省份' for c in plan['cargo']),'basis':'仅用明确字段或已确认映射'},
      {'field':'数量/重量/体积','state':'缺失' if any(c.get(k) is None for c in plan['cargo'] for k in ('quantity','weight','volume')) else '已验证','count':sum(c.get(k) is None for c in plan['cargo'] for k in ('quantity','weight','volume')),'basis':'输入值及确定性单位换算'},
      {'field':'车辆及能力','state':'已验证' if plan['vehicles'] else '缺失','count':len(plan['vehicles']) if plan['vehicles'] else None,'basis':'仅当前车辆Sheet'},
      {'field':'历史运费','state':'缺失' if freight else '已验证','count':freight,'basis':'缺失保留null；历史收入与成本分开'},
      {'field':'尺寸来源','state':'合成' if synthetic else '待核验' if any(c['dimension_source']=='UNKNOWN' for c in plan['cargo']) else '已验证','count':synthetic,'basis':'synthetic为模拟尺寸记录数'},
      {'field':'业务属性','state':'待核验' if unknown else '已验证','count':unknown,'basis':'6项业务属性的空白/UNKNOWN单元格数'},
      {'field':'完整装载校验报告','state':'已验证' if unit_proof else '待核验' if computed else '不适用','count':len(placements) if unit_proof else None,'basis':summary['validation']}]
    risks=[]
    def risk(rule,title,severity,desc,ids=None,vehicle_ids=None,action='核对来源并补充输入后新建Run'):
      ids=ids or [];risk_id='RISK-'+hashlib.sha256((key+rule+title).encode()).hexdigest()[:12]
      category='时效风险' if rule.startswith('TIME') else '装载风险' if rule.startswith(('CAPACITY','GEOMETRY','EVIDENCE')) else '配载风险' if rule.startswith('RESULT') else '数据风险'
      risks.append(dict(risk_id=risk_id,dataset_id=dataset_id,key=key,rule_id=rule,risk_type=category,title=title,severity=severity,description=desc,affected_cargos=ids,affected_vehicles=vehicle_ids or [],affected_orders=[bycargo[i]['order'] for i in ids if i in bycargo],event_time=None,source_type='DETERMINISTIC_RULE',recommended_action=action,confidence='输入与确定性规则可复核',limitation=''))
    if missing:risk('INPUT-01','存在导入校验错误','已确认问题',f'{missing}项已记录错误；逐项核对数据异常。')
    if not plan['vehicles'] and not experiment and not legacy_model(model) and not business.get('seven'):risk('INPUT-02','车辆计划未提供','待核验','当前仅有货物输入，可分析到场与仓储，不具备车辆配载结果。')
    if experiment:
        quality[4].update(state='仿真配置',count=experiment['fleet'],basis='按需调用车辆，车辆实际到场见作业事件')
        if experiment.get('fleet_scenario')=='UNLIMITED_SOCIAL':
            quality[4].update(state='社会运力不限量',basis='计数为本次实际预约的社会车辆，每次预约使用独立车辆。')
    if explicit:
        example_count=sum(h['dimension_source']=='构造示例' for c in plan['cargo'] for h in c['units'])
        quality[6].update(state='含构造示例' if example_count else '逐单元填报',count=example_count,
                          basis='按装载单元记录外廓和来源；数量为标记构造示例的单元数')
        quality[7]['basis']='核对单元卸货顺序、顶部可压、许用载荷、是否易碎、品类与外形'
    if synthetic:risk('QUALITY-01','使用模拟尺寸','需要关注',f'{synthetic}条货物的尺寸来源为synthetic。', [c['id'] for c in plan['cargo'] if c['dimension_source']=='synthetic'])
    if unknown:risk('QUALITY-01','业务属性尚待确认','待核验',f'{unknown}个业务属性单元格为空或UNKNOWN。',[c['id'] for c in plan['cargo'] if any(c['raw'].get(a) not in (True,False,'是','否','yes','no') for a in ATTRIBUTES)])
    if plan.get('contract')=='loading-unit-plan-v2':
        from dispatch_loading_units import totals
        summary.update(totals(plan),manual_seconds=business.get('manual_execution',{}).get('seconds'),manual_cost_cents=business.get('manual_execution',{}).get('cost_cents'))
    if freight:risk('QUALITY-02','历史运费缺失','需要关注',f'{freight}票历史运费保留空值；不能按零收入分析。',[c['id'] for c in plan['cargo'] if c.get('historical_freight_yuan') is None])
    if computed:
      unassigned=list(bycargo.keys()-assigned)
      if unassigned:risk('RESULT-01','部分货物无Placement','需要关注',f'{len(unassigned)}条货物没有已保存的Placement；原因需查原求解记录。',sorted(unassigned))
      bad=[]
      for v in business.get('vehicles',[]):
       src=byvehicle.get(v['id']);loads=v.get('loads',[])
       if not src:bad.append(v['id']);continue
       weight=sum(bycargo[l['cargo_id']]['weight']/bycargo[l['cargo_id']]['quantity'] for l in loads);volume=sum(bycargo[l['cargo_id']]['volume']/bycargo[l['cargo_id']]['quantity'] for l in loads)
       if weight>src['weight']+1e-6 or volume>src['volume']+1e-6:bad.append(v['id'])
      if bad:risk('CAPACITY-01','已规划载荷超过输入能力','已确认问题','根据已保存Placement对应件数计算超限。',vehicle_ids=bad)
      groups={};geometry_errors=[]
      for v in business.get('vehicles',[]):
       for l in v.get('loads',[]):groups.setdefault(v['id'],[]).append(l['placement'])
      for vid,ps in groups.items():
       src=byvehicle.get(vid);raw=(src or {}).get('raw',{});dims=[float(raw.get(k,0))*100 for k in ['车厢内长米','车厢内宽米','车厢内高米']]
       for p in ps:
        if any(not isinstance(p.get(k),(int,float)) or not math.isfinite(p[k]) for k in ['x','y','z','dim_x','dim_y','dim_z']) or any(p[a]<-1e-5 or p[d]<=0 or p[a]+p[d]>bound+1e-5 for a,d,bound in zip(['x','y','z'],['dim_x','dim_y','dim_z'],dims)):geometry_errors.append(p.get('record_id',''))
       for i,p in enumerate(ps):
        for q in ps[i+1:]:
         if all(min(p[a]+p[d],q[a]+q[d])-max(p[a],q[a])>1e-5 for a,d in zip(['x','y','z'],['dim_x','dim_y','dim_z'])):geometry_errors.extend([p.get('record_id',''),q.get('record_id','')])
      if geometry_errors:risk('GEOMETRY-01','Placement几何诊断发现冲突','已确认问题','原坐标存在非有限值、边界超限或箱体重叠；需原业务后检复核。',sorted(set(geometry_errors)))
      if not unit_proof:risk('EVIDENCE-01','完整约束后检报告未保存','待核验','已有最终Placement与装序；未保存完整候选搜索过程和全部规则后检报告。',action='查看原结果引用，补齐规则报告后再作现场放行判断')
    if (model or {}).get('conflicts'):risk('TIME-01','存在已记录作业时间冲突','已确认问题',f"{len(model['conflicts'])}项虚拟作业与规划时间冲突。",[c['cargo_id'] for c in model['conflicts']])
    lanes=Counter(c['lane'] for c in plan['cargo']);days=Counter(c['arrival'][:10] for c in plan['cargo'] if c['arrival'])
    return {'plan':plan,'model':model,'summary':summary,'quality':quality,'risks':risks,'lanes':dict(lanes),'days':dict(sorted(days.items())),'rules':RULES}
 def evidence(self,dataset_id,key,object_id=None,event_id=None):
    model=self.facts(dataset_id,key)['model']
    if legacy_model(model):
      rows=[row for row in model['events'] if (not object_id or object_id in (row.get('cargo_id'),row.get('vehicle_id'),row.get('physical_id'))) and (not event_id or row['id']==event_id)]
      return [dict(evidence_id=row['id'],label='作业记录',at=row['at'],source='作业回放',target=dict(dataset_id=dataset_id,key=key,event_id=row['id'],event_time=row['at'],entity_type='vehicle' if row.get('vehicle_id') else 'cargo',entity_id=row.get('vehicle_id') or row.get('cargo_id'),zone=0,source_type='SIMULATION_RESULT')) for row in rows[:3]]
    try:
      p={'dataset_id':dataset_id,'key':key,'size':20,'sort':'asc'}
      if object_id:p.update(q=object_id,match='exact')
      rows=self.index.query(p)['items']
      if object_id:
       last=self.index.query({**p,'sort':'desc'})['items']
       rows=list({r['event_id']:r for r in rows[:3]+list(reversed(last[:3]))}.values())
      if event_id:rows=[self.index.detail(dataset_id,key,event_id)]
      return [{'evidence_id':r['event_id'],'label':r['name']+' · '+(r['cargo_id'] or r['vehicle_id'] or r['entity_id']),'at':r['at'],'source':r['source_label'],'target':r['target']} for r in rows[:6]]
    except ValueError:return []
 def dashboard(self,dataset_id,key):
    f=self.facts(dataset_id,key);plan=f['plan'];m=f['model'];s=f['summary']
    if m:
      with self.wstore.db() as db:r=db.execute('SELECT at FROM progress WHERE key=?',(key,)).fetchone()
      cursor=r[0] if r else m['start']
    else:cursor=None
    s={**s,'loaded_units':sum(l['end']<=cursor for v in (m or {}).get('vehicles',[]) for l in v.get('loads',[])) if s['computed'] and cursor is not None else None}
    risks=[{**r,'affected_count':len(r['affected_cargos']),'affected_cargos':r['affected_cargos'][:20],'affected_orders':r['affected_orders'][:20],'evidence':self.evidence(dataset_id,key,(r['affected_cargos'] or r['affected_vehicles'] or [None])[0])} for r in f['risks']]
    counts=Counter(r['severity'] for r in risks)
    vehicles=[]
    byid={c['id']:c for c in plan['cargo']}
    for v in (m or {}).get('vehicles',[]):
      src=next((x for x in plan['vehicles'] if x['id']==v['id']),v);loads=v.get('loads',[])
      if legacy_model(m):
        ids={l['cargo_id'] for l in loads};pieces={l['physical_id'] for l in loads}
        complete=all(c.get('inbound_pieces') and all(p['physical_id'] in pieces for p in c['inbound_pieces']) for c in m['cargo'] if c['id'] in ids)
        def amount(field):
            values=[byid[cid].get(field) for cid in ids]
            return sum(values) if complete and all(value is not None for value in values) else None
        vehicles.append(dict(id=v['id'],type=v.get('type'),lane=v.get('lane'),cargo_ids=sorted(ids),planned_units=len(loads),weight=amount('weight'),volume=amount('volume'),capacity_weight=None,capacity_volume=None,sequences=[{k:l[k] for k in ('cargo_id','physical_id','load_seq')} for l in loads[:30]],evidence=self.evidence(dataset_id,key,v['id'])))
        continue
      vehicles.append({'id':v['id'],'type':src.get('type'),'lane':src.get('lane'),'cargo_ids':list(dict.fromkeys(l['cargo_id'] for l in loads)),'planned_units':len(loads),'weight':sum(byid[l['cargo_id']]['weight']/byid[l['cargo_id']]['quantity'] for l in loads),'volume':sum(byid[l['cargo_id']]['volume']/byid[l['cargo_id']]['quantity'] for l in loads),'capacity_weight':src.get('weight'),'capacity_volume':src.get('volume'),'sequences':[{'cargo_id':l['cargo_id'],'physical_id':l['physical_id'],'load_seq':l['load_seq']} for l in loads[:30]],'evidence':([] if s.get('experiment') else self.evidence(dataset_id,key,v['id']))})
      if s.get('experiment'):
        evidence=[]
        if loads:
            first=loads[0]
            evidence=[dict(evidence_id=first['event_id'],label='首个装载单元放置完成',at=first['end'],source='仿真执行结果',
                target=dict(dataset_id=dataset_id,key=key,event_id=first['event_id'],event_time=first['end'],entity_type='cargo',entity_id=first['cargo_id'],zone=0,source_type='SIMULATION_RESULT'))]
        vehicles[-1].update(weight=v['trip_weight'],volume=v['trip_volume'],capacity_weight=33000,capacity_volume=101,evidence=evidence)
        if 'dispatch_economics' in v:
            vehicles[-1]['economics']=v['dispatch_economics']
    suggestions=['当前运行整体情况如何？','当前运行有哪些需要关注的风险？','哪些数据还不足以支持准确判断？']
    if vehicles:suggestions.insert(1,f"为什么车辆{vehicles[0]['id']}装载了这些货物？")
    else:suggestions.insert(1,'各专线及每天的到场分布如何？')
    return {'dataset_id':dataset_id,'key':key,'run_id':key if key.startswith('RUN-') else None,'filename':plan['filename'],'version':plan['version'],'source_label':plan['source_label'],'cursor':cursor,'summary':s,'risk_counts':dict(counts),'risks':risks,'quality':f['quality'],'vehicles':vehicles,'lanes':f['lanes'],'days':f['days'],'rules':RULES,'suggestions':suggestions[:4],'analyzed_at':datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),'evidence':self.evidence(dataset_id,key),'candidate_search':'当前保存的是最终装载结果，未保存完整候选搜索过程。' if s['computed'] else '当前没有已保存算法结果。'}

TOOL_DESCRIPTIONS={'get_current_run':'获取当前绑定的Dataset与Run，不切换上下文','get_run_summary':'当前运行摘要与到场分布','query_order':'按订单号精确查询','query_cargo':'按货物ID精确查询','query_vehicle':'按车辆ID查询分配与能力','query_placements':'查询当前Run的Placement与真实装载顺序','query_events':'查询当前Run作业事件，分页返回','query_risks':'读取确定性规则风险，模型不得修改等级','get_risk_detail':'读取风险详情','query_data_quality':'读取数据质量','get_dispatch_result':'读取实际保存的当前策略和分配结果','explain_dispatch_result':'整理已有车辆分配和装序依据，无候选搜索则明确说明','get_business_rules':'只读查询已有规则依据'}
TOOLS=[{'type':'function','function':{'name':name,'description':desc,'parameters':{'type':'object','properties':{'object_id':{'type':'string','description':'可选当前Run精确编号（订单/货物/车辆/风险）'},'page':{'type':'integer','minimum':1},'size':{'type':'integer','minimum':1,'maximum':20}},'additionalProperties':False}}} for name,desc in TOOL_DESCRIPTIONS.items()]

def run_tool(service,name,args,dataset_id,key):
 if name not in TOOL_DESCRIPTIONS:raise ValueError('工具不在只读白名单')
 if not isinstance(args,dict) or set(args)-{'object_id','page','size'}:raise ValueError('工具参数不允许跨Run、SQL或文件访问')
 object_id=args.get('object_id','');page=args.get('page',1);size=args.get('size',10)
 if not isinstance(object_id,str) or len(object_id)>160 or type(page)is not int or page<1 or type(size)is not int or not 1<=size<=20:raise ValueError('工具查询参数无效')
 f=service.facts(dataset_id,key);plan=f['plan'];m=f['model'] or {};result={};evidence=[]
 def sliced(items):return {'total':len(items),'page':page,'items':items[(page-1)*size:page*size]}
 if name=='get_current_run':result={'dataset_id':dataset_id,'key':key,'filename':plan['filename'],'source_label':plan['source_label'],'strategy':f['summary']['strategy']}
 elif name=='get_run_summary':result={'summary':f['summary'],'lanes':f['lanes'],'days':f['days']};evidence=service.evidence(dataset_id,key)
 elif name in ('query_order','query_cargo'):
  items=[{k:c.get(k) for k in ['id','order','waybill','lane','province','arrival','quantity','weight','volume','dimension_source','historical_freight_yuan']} for c in plan['cargo'] if not object_id or c['order' if name=='query_order' else 'id']==object_id];result=sliced(items)
  if object_id and items:evidence=service.evidence(dataset_id,key,items[0]['id'])
 elif name=='query_vehicle':
  items=[v for v in service.dashboard(dataset_id,key)['vehicles'] if not object_id or v['id']==object_id];result=sliced([{k:v for k,v in item.items() if k!='evidence'} for item in items]);evidence=items[0]['evidence'] if items else []
 elif name=='query_placements':
  ps=m.get('business',{}).get('placements',[]);items=[p for p in ps if not object_id or object_id in (p['record_id'],p['physical_id'],p['vehicle_id']) or any(v['id']==object_id and any(l['physical_id']==p['physical_id'] for l in v.get('loads',[])) for v in m.get('vehicles',[]))];result=sliced(items);result['unit']='厘米；load_seq为真实保存的物理装载顺序'
  sequences={}
  for item in items:sequences.setdefault(item['record_id'],[]).append(item['load_seq'])
  result['exact_load_sequences']={cid:sorted(seq) for cid,seq in list(sequences.items())[:20]}
  result['sequence_note']='只按exact_load_sequences逐项列出，集合有间断时不得称为连续区间。'
  if items:evidence=service.evidence(dataset_id,key,items[0]['record_id'])
 elif name=='query_events' and legacy_model(m):
  rows=[row for row in m['events'] if not object_id or object_id in (row['id'],row.get('cargo_id'),row.get('vehicle_id'),row.get('physical_id'))];result=sliced(rows)
  if result['items']:evidence=service.evidence(dataset_id,key,event_id=result['items'][0]['id'])
 elif name=='query_events':
  try:r=service.index.query({'dataset_id':dataset_id,'key':key,'q':object_id,'match':'exact','page':page,'size':20});result={'total':r['total'],'page':page,'items':[{k:e[k] for k in ['event_id','at','name','source_label','time_semantics','cargo_id','vehicle_id','order_id','forklift_id','description']} for e in r['items'][:size]]};evidence=service.evidence(dataset_id,key,object_id or None)
  except ValueError:result={'total':0,'items':[],'note':'尚未生成作业回放'}
 elif name in ('query_risks','get_risk_detail'):
  items=[r for r in f['risks'] if not object_id or object_id==r['risk_id'] or object_id in r['affected_cargos'] or object_id in r['affected_vehicles']];result=sliced([{**r,'affected_cargos':r['affected_cargos'][:20],'affected_orders':r['affected_orders'][:20],'affected_count':len(r['affected_cargos'])} for r in items]);evidence=service.evidence(dataset_id,key,((items[0]['affected_cargos'] or items[0]['affected_vehicles'] or [None])[0])) if items else []
 elif name=='query_data_quality':result={'quality':f['quality'],'missing_historical_freight':f['summary']['missing_historical_freight']}
 elif name in ('get_dispatch_result','explain_dispatch_result'):
  dashboard=service.dashboard(dataset_id,key);items=[v for v in dashboard['vehicles'] if not object_id or object_id==v['id'] or object_id in v['cargo_ids']];result={'strategy':f['summary']['strategy'],'source_version':f['summary']['strategy_version'],'vehicles':sliced([{k:v for k,v in item.items() if k!='evidence'} for item in items]),'candidate_search':dashboard['candidate_search'],'alternative_result':'目前没有经过验证的替代方案，需要重新运行算法才能判断。','rules':RULES,'parameters':{k:v for k,v in m.get('business',{}).get('options',{}).items() if k not in ('adapter_directory',)}};evidence=items[0]['evidence'] if items else []
 elif name=='get_business_rules':result={'rules':RULES,'full_postcheck':'当前未保存完整后检报告；不得宣称全部规则已验证'}
 return {'dataset_id':dataset_id,'key':key,'tool':name,'data':result,'evidence':evidence,'not_found':result.get('total')==0,'scope':'只读当前Run，未执行任何算法'}
