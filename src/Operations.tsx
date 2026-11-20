import {GuideReport,useGuideAvailable} from './RunGuide';
import ReplayInsight from './ReplayInsight';
import React,{useEffect,useMemo,useState} from 'react';
import {eventNames,stamp} from './warehouseState';
import {warehouseApi} from './warehouseApi';
import {navigate} from './navigation';
import {type Ledger,numberText,operatingFacts,decisionCopy,reasonText} from './operationsFacts';

export function useLedger(dataset:string|undefined,key:string,enabled:boolean,includeWeightCapacity=false){
 const [result,setResult]=useState<{dataset:string;key:string;model:Ledger|null;error?:string}>();
 useEffect(()=>{if(!dataset||!key.startsWith('RUN-')||!enabled)return;let active=true;
  warehouseApi('result?key='+encodeURIComponent(key)).then(async data=>{
   if(!active)return;
   let model:Ledger|null=['FOUR_LANE_EXPERIMENT','SOCIAL_SEVEN_V11'].includes(data?.scope)&&data.dataset_id===dataset&&data.key===key?data:null;
   if(includeWeightCapacity&&model?.vehicles.some(trip=>trip.departure!=null&&trip.max_weight==null&&trip.physical_vehicle)){
    const fleet=await warehouseApi('experiment-fleet?'+new URLSearchParams({dataset_id:dataset,key})).catch(()=>null);
    if(Array.isArray(fleet?.vehicles)){
     const capacityById=new Map<string,number|null>(fleet.vehicles.map((vehicle:{id:string;weight:number|null})=>[vehicle.id,vehicle.weight] as const));
     model={...model,vehicles:model.vehicles.map(trip=>{
      const capacity=trip.physical_vehicle?capacityById.get(trip.physical_vehicle):undefined;
      return trip.max_weight==null&&capacity!=null?{...trip,max_weight:capacity}:trip;
     })};
    }
   }
   if(active)setResult({dataset,key,model});
  }).catch(error=>{if(active)setResult({dataset,key,model:null,error:error.message})});return()=>{active=false};
 },[dataset,key,enabled,includeWeightCapacity]);return enabled&&dataset===result?.dataset&&key===result?.key?result:undefined;
}
export function Metrics({items}:{items:[string,React.ReactNode,string][]}){return <section className="ops-metrics">{items.map(([label,value,note])=><article key={label}><span>{label}</span><strong>{value}</strong><small>{note}</small></article>)}</section>}
type PlanRow={id:string;order?:string;quantity?:number;weight:number|null;lane:string;arrival:string|null;loading_unit?:{inner_count:number}};
export function PlanOverview({rows,vehicleCount,ledger,ready,lane,onLane,onOpen}:{rows:PlanRow[];vehicleCount:number|null;ledger?:Ledger|null;ready:boolean;lane:string;onLane:(name:string)=>void;onOpen:()=>void}){
 const info=useMemo(()=>{const lanes=new Map<string,Set<string>>(),orders=new Set<string>(),dates:string[]=[];let units=0,weight=0;for(const row of rows){const id=row.order||row.id;orders.add(id);const list=lanes.get(row.lane)??new Set();list.add(id);lanes.set(row.lane,list);if(row.arrival)dates.push(row.arrival.slice(0,10));units+=row.loading_unit?.inner_count??row.quantity??0;weight+=row.weight??0}dates.sort();return {lanes:[...lanes].sort((a,b)=>b[1].size-a[1].size),orders:orders.size,units,weight:rows.every(r=>r.weight!=null)?weight/1000:null,from:dates[0],to:dates.at(-1)}},[rows]);
 const facts=useMemo(()=>ledger?operatingFacts(ledger):null,[ledger]);const fraction=facts&&info.orders?100*facts.shipped/info.orders:null;
 return <><div className="ops-period">订单范围　{info.from||'—'} 至 {info.to||'—'}<span>按到货日期统计</span></div><Metrics items={[["计划订单",numberText(info.orders),'票 · 所选期间'],['到货件数',numberText(info.units),'件 · 计划货量'],['计划重量',numberText(info.weight),'吨'],[ledger?.business.seven?'已叫车次':ledger?.business.experiment?'可用车辆':facts?'已出车车辆':'计划车辆',numberText(ledger?.business.experiment?.fleet??facts?.used??vehicleCount),ledger?.business.seven?'次 · 按社会车辆预约计数':'辆 · 不按车次重复计数'],['运输线路',info.lanes.length,'条 · 订单目的地']]}/>
 <div className="ops-plan-grid"><section className="ops-panel"><h2>运输线路概览</h2><div className="ops-lanes">{info.lanes.map(([name,orders])=><button key={name} aria-pressed={lane===name} onClick={()=>onLane(lane===name?'':name)}><span>{name||'未指定'}</span><i><b style={{width:`${orders.size/Math.max(1,info.lanes[0][1].size)*100}%`}}/></i><strong>{numberText(orders.size)} 票</strong></button>)}</div></section><section className="ops-panel ops-progress"><h2>作业进度</h2><strong>{fraction==null?(ready?'计划已就绪':'准备运输计划'):numberText(fraction,2)+'%'}</strong><p>{facts?`档案结算：已发运 ${numberText(facts.shipped)} / ${numberText(info.orders)} 票`:'生成作业记录后可查看发运进度'}</p>{fraction!=null&&<progress value={fraction} max={100} aria-label="已发运订单占比"/>}<button onClick={onOpen}>查看仓储作业 →</button></section></div></>;
}
export function ProcessTimeline({model,target}:{model:Ledger;target?:string}){
 const [kind,setKind]=useState(''),[query,setQuery]=useState(''),[page,setPage]=useState(0),[chosen,setChosen]=useState(target||'');
 const ordered=useMemo(()=>{
  const cargoById=new Map(model.cargo.map(row=>[row.id,row]));
  const vehicleLaneById=new Map(model.vehicles.map(row=>[row.id,row.lane]));
  return [...model.events].sort((a,b)=>a.at-b.at).map(row=>{
   const cargo=cargoById.get(row.cargo_id??'');
   const vehicleLane=vehicleLaneById.get(row.vehicle_id??'');
   const destination=cargo?.lane?.trim()||row.route?.trim()||vehicleLane?.trim();
   return {...row,destination,vehicleLane,cargoSearch:cargo&&[cargo.lane,cargo.order].join(' ')};
  });
 },[model]);
 const names=useMemo(()=>[...new Set(ordered.map(e=>e.kind))],[ordered]);
 const filtered=useMemo(()=>ordered.filter(e=>(!kind||e.kind===kind)&&(!query||[e.cargo_id,e.vehicle_id,e.route,reasonText(e.reason),e.physical_id,e.cargoSearch,e.vehicleLane,e.destination].some(id=>id?.includes(query)))),[ordered,kind,query]);
 useEffect(()=>{if(target){const index=ordered.findIndex(e=>e.id===target);if(index>=0){setKind('');setQuery('');setPage(Math.floor(index/15));setChosen(target)}}},[target,ordered]);const visible=filtered.slice(page*15,page*15+15);const event=visible.find(e=>e.id===chosen)??visible[0];const copy=event&&decisionCopy(event);
 return <main className="ops-page"><h1>作业过程</h1><p>沿时间轴查看货物到场、车辆分配、装车和发车，并定位到当时的仓库。</p><div className="ops-toolbar"><label>作业环节 <select value={kind} onChange={e=>{setKind(e.target.value);setPage(0)}}><option value="">全部环节</option>{names.map(name=><option value={name} key={name}>{eventNames[name]||'其他作业'}</option>)}</select></label><input aria-label="查询作业对象" placeholder="搜索货物、车辆或线路" value={query} onChange={e=>{setQuery(e.target.value);setPage(0)}}/><small>{numberText(filtered.length)} 条记录</small></div><div className="ops-process"><section className="ops-panel ops-timeline"><h2>作业时间轴</h2>
 {visible.map(row=><button className="ops-event" key={row.id} aria-pressed={row.id===event?.id} onClick={()=>setChosen(row.id)}>
  <time>{stamp(row.at).slice(5,19)}</time><b>{eventNames[row.kind]||'作业记录'}</b>
  <span>{row.vehicle_id||row.cargo_id||row.route||reasonText(row.reason)||'园区'}</span>
  <span className="ops-event-destination">目的地 {row.destination||'未记录'}</span>
 </button>)}
 {!visible.length&&<p>没有符合条件的作业记录。</p>}<footer><button disabled={!page} onClick={()=>setPage(page-1)}>上一页</button> {page+1} / {Math.max(1,Math.ceil(filtered.length/15))} <button disabled={(page+1)*15>=filtered.length} onClick={()=>setPage(page+1)}>下一页</button></footer></section><aside className="ops-panel">{event?<><small>作业说明 · {stamp(event.at)}</small><h2>{eventNames[event.kind]||'作业记录'}</h2><h3>发生了什么</h3><p>{event.vehicle_id||event.cargo_id||'园区作业'} · {copy?.[0]||eventNames[event.kind]||'已记录'}</p>
 <p><strong>目的地</strong> {event.destination||'未记录'}</p>
 <h3>安排依据</h3><p>{event.decision_detail?.why||reasonText(event.reason)||'该条记录没有单列决策原因。'}</p><h3>已记录动作</h3><p>{copy?.[1]||eventNames[event.kind]||'见作业记录'}</p><button className="primary" onClick={()=>navigate({page:1,datasetId:model.dataset_id,key:model.key,eventId:event.id})}>在三维仓库中查看 →</button><details><summary>记录详情</summary>{event.id} · {event.source_kind}</details></>:<p>选择作业记录查看详情。</p>}</aside></div></main>;
}
function LoadingRisks({model}:{model:Ledger}){
 const affected=model.vehicles.flatMap(trip=>{
  const issues=new Set<string>();
  if((trip.blocking_pairs??0)>0)issues.add('卸货遮挡');
  for(const rule of trip.rule_results??[]){
   if(rule.status!=='fail'&&rule.status!=='warn')continue;
   if(rule.rule_id==='R011')continue; // 装载率属于经营指标。
   issues.add(rule.rule_id==='R006'?'卸货遮挡':rule.rule_name||rule.rule_id);
  }
  return issues.size?[{id:trip.id,issues:[...issues].join('、')}]:[];
 });
 if(!affected.length)return null;
 return <section className="ops-panel loading-risk-summary"><h2>安全风险提示</h2>
 {affected.map(trip=><p key={trip.id}><strong>{trip.issues}</strong>　<button onClick={()=>navigate({page:4,datasetId:model.dataset_id,key:model.key,vehicleId:trip.id})}>查看 {trip.id}</button></p>)}
 </section>;
}
function TripEconomics({model}:{model:Ledger}){
 const [choice,setChoice]=useState('');
 const trips=model.vehicles.filter(v=>v.dispatch_economics);
 const trip=trips.find(v=>v.id===choice)??trips[0], account=trip?.dispatch_economics;
 const metrics=model.business.competition?.metrics;
 if(metrics?.receipt_cents==null||metrics.contribution_cents==null)return null;
 return <section className="ops-panel" aria-label="经营集货结算"><h2>经营集货结算</h2>
 <p>已发订单运费 {numberText(metrics.receipt_cents/100,2)} 元 · 扣运输及等待费后贡献 {numberText(metrics.contribution_cents/100,2)} 元 · 负贡献 {metrics.loss_trips} 车次</p>
 {account&&<><label>单车结算 <select value={trip.id} onChange={e=>setChoice(e.target.value)}>{trips.map(v=><option key={v.id} value={v.id}>{v.lane} · {v.id}</option>)}</select></label>
 <h3>单车装载过程</h3>
 <p>{([["到场",trip.arrival],["开装",trip.load_start],["装完",trip.loaded_at],["发车",trip.departure]] as const).map(([label,at])=>label+" "+(at!=null?stamp(at).slice(5,16):"未记录")).join("　→　")}</p>
 {trip.loaded_at!=null&&trip.load_start!=null&&trip.loaded_at>=trip.load_start&&<p>装车用时 {numberText((trip.loaded_at-trip.load_start)/60,1)} 分钟</p>}
 <p>本车订单应收 {numberText(account.receipt_cents/100,2)} 元，承运商车费 {numberText(account.transport_cents/100,2)} 元，车辆等待费 {numberText(account.wait_cents/100,2)} 元，本车贡献 {numberText(account.contribution_cents/100,2)} 元。</p>
 <p>开装原因 · {account.trigger==='AGED_SERVICE'?'最早一票入库满 20 小时':'装载与经营条件达标'}</p></>}</section>;
}
export function Results({model,plannedOrders}:{model:Ledger;plannedOrders:number}){
 const guideAvailable=useGuideAvailable();
 const facts=useMemo(()=>operatingFacts(model),[model]);
 const latest=[...model.events].reverse().find(e=>e.source_kind==='DECISION'&&e.reason);
 return <main className="ops-page"><h1>装载分析</h1><p>查看装车用时、车次收支和卸货风险。</p><div className="ops-period">作业回放结果　{stamp(model.start).slice(0,10)} 至 {stamp(model.end).slice(0,10)}</div><Metrics items={[
 ["已发运订单",numberText(facts.shipped),`计划 ${numberText(plannedOrders)} 票 · 纳入作业 ${numberText(facts.orders)} 票`],
 ['发车次数',numberText(facts.trips),'车次 · 已有离场记录'],
 ['车厢空间利用率',numberText(facts.space)+(facts.space==null?'':'%'),model.business.seven?'总外廓体积 ÷ 总车厢几何容积':'按车次平均 · 几何容积'],
 ['重量利用率',facts.weightUtilization==null?'—':numberText(facts.weightUtilization)+'%','已发车 · 总装载重量 ÷ 总额定载重'],
 ]}/><LoadingRisks model={model}/><TripEconomics key={model.key} model={model}/><div className="guide-report-layout"><div>{guideAvailable&&model.scope==='FOUR_LANE_EXPERIMENT'&&!model.business.seven?<GuideReport key={model.key} dataset={model.dataset_id} run={model.key} cargoWaitHours={facts.cargoWaitHours}/>:<ReplayInsight key={model.key} model={model} facts={facts} baseline={null}/>}</div><div className="guide-secondary"><section className="ops-panel"><h2>最近决策记录</h2>{latest?<><small>最近一次有依据的决定 · {stamp(latest.at)}</small><h3>{eventNames[latest.kind]||'调度安排'}</h3><p>{latest.reason}</p><p>{latest.vehicle_id||'线路调度'}</p><button onClick={()=>navigate({page:2,datasetId:model.dataset_id,key:model.key,eventId:latest.id})}>查看当时的作业过程 →</button></>:<p>未记录单独的决策理由。</p>}<h3>指标口径</h3><p>空间利用率以装载单元外廓体积除以车厢几何容积。重量利用率以已发车次的总装载重量除以总额定载重。车等货按已发车次统计，包含到场后等货、等月台等开装前的等待。货等车按整票统计，从全票货物就绪算到承运车次开装。只统计已整票发运、可对应同一车次且时间有效的订单。月台占用率按靠台至发车的时段去重，分母为可用月台数 × 作业周期。</p></section></div></div></main>;
}
