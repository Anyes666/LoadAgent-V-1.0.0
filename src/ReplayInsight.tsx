import React,{useEffect,useRef,useState} from 'react';
import {navigate} from './navigation';
import {eventNames,stamp} from './warehouseState';
import {numberText,type Ledger,type operatingFacts} from './operationsFacts';

type Insight={model:string;text:string;evidence:{id:string;at:number;kind:string}[]};
export default function ReplayInsight({model,peer,facts,baseline}:{model:Ledger;peer?:string;facts:ReturnType<typeof operatingFacts>;baseline:ReturnType<typeof operatingFacts>|null}){
 const [topic,setTopic]=useState('summary'),[vehicle,setVehicle]=useState(model.vehicles[0]?.id||'');
 const [result,setResult]=useState<Insight|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [provider,setProvider]=useState('DeepSeek'),request=useRef<AbortController|null>(null);
 useEffect(()=>{const abort=new AbortController();fetch('/api/analysis/model',{signal:abort.signal}).then(r=>r.json()).then(data=>{if(data.model)setProvider(data.model)}).catch(()=>{});return()=>{abort.abort();request.current?.abort()}},[]);
 function reset(){request.current?.abort();request.current=null;setBusy(false);setError('');setResult(null)}
 async function generate(){
  reset();const abort=new AbortController();request.current=abort;setBusy(true);
  try{const response=await fetch('/api/analysis/insight',{method:'POST',signal:abort.signal,headers:{'Content-Type':'application/json'},body:JSON.stringify({dataset_id:model.dataset_id,key:model.key,topic,peer:topic==='comparison'?peer:undefined,vehicle:topic==='vehicle'?vehicle:undefined})});
   const data=await response.json();if(!response.ok||!data.text){const message=String(data.error||'暂未生成解读。');throw Error(/record_id|分析接口不存在/.test(message)?'请关闭后重新打开主工作台，以启用新版经营解读。':message)}
   if(request.current===abort)setResult(data);
  }catch(err){if(!abort.signal.aborted)setError(err instanceof Error?err.message:'生成失败，请重试。')}
  finally{if(request.current===abort)setBusy(false)}
 }
 const trip=model.vehicles.find(row=>row.id===vehicle);
 return <section className="ops-panel replay-insight"><h2>智能经营解读</h2><div className="insight-tabs" aria-label="解读主题">{[['summary','本次作业'],['comparison','方案差异'],['vehicle','单车安排']].map(([id,label])=><button key={id} aria-pressed={topic===id} onClick={()=>{if(topic!==id){reset();setTopic(id)}}}>{label}</button>)}</div>
 {topic==='vehicle'&&<label>选择车次 <select value={vehicle} onChange={event=>{reset();setVehicle(event.target.value)}}>{model.vehicles.map(trip=><option key={trip.id} value={trip.id}>{trip.lane} · {trip.id}</option>)}</select></label>}
 <small>{result?'模型解读 · '+result.model:'档案摘要'}</small>
 {result?<><p className="insight-text">{result.text}</p>{result.evidence.length>0&&<div><small>关联作业记录</small>{result.evidence.map(row=><button key={row.id} onClick={()=>navigate({page:2,datasetId:model.dataset_id,key:model.key,eventId:row.id})}>{stamp(row.at).slice(5,16)} · {eventNames[row.kind]||'作业记录'} ↗</button>)}</div>}</>:<p>{topic==='summary'?`本次已发运 ${numberText(facts.shipped)} 票，共 ${numberText(facts.trips)} 车次。${facts.wait==null?'':'车辆到场后平均等待 '+numberText(facts.wait,2)+' 分钟开始装车。'}${facts.cargoWaitHours==null?'':'整票货物就绪后平均等待 '+numberText(facts.cargoWaitHours,2)+' 小时开始装车。'}`:topic==='comparison'?baseline?`当前方案发车 ${numberText(facts.trips)} 次，对照方案发车 ${numberText(baseline.trips)} 次。${facts.wait==null||baseline.wait==null?'':'车辆到场至开装平均等待分别为 '+numberText(facts.wait,2)+' 和 '+numberText(baseline.wait,2)+' 分钟。'}${facts.cargoWaitHours==null||baseline.cargoWaitHours==null?'':'整票就绪至开装平均等待分别为 '+numberText(facts.cargoWaitHours,2)+' 和 '+numberText(baseline.cargoWaitHours,2)+' 小时。'}`:'请先在对照表中选择条件相符的方案。':trip?trip.lane+'线路 · '+(trip.loads?.length??0)+' 个装载位置。可查看该车次的装车决策依据。':'暂无已保存车次。'}</p>}
 {error&&<p role="alert">{error}</p>}
 <button className="primary" disabled={busy||topic==='comparison'&&!peer||topic==='vehicle'&&!trip} onClick={generate}>{busy?'正在生成…':result?'重新生成':'生成经营解读'}</button>
 {busy&&<button onClick={reset}>取消显示</button>}
 <small>由 {provider} 按需生成，仅发送本次解读所需的摘要与决策依据。</small></section>;
}
