import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {navigate} from './navigation';
import {stamp} from './warehouseState';
import './runGuide.css';

type Scope={view:'report'}|{view:'truck';vehicle:string;step:number;piece?:string}|{view:'clock';at:number;event?:string;vehicle?:string;lane?:string};
type Binding={dataset_id:string;key:string};
type Message={polished?:boolean;role:'assistant'|'user';text:string;refs?:{event:string;label:string}[]};
type Risk={id:string;title:string;scope:string;text:string;severity:string;records:string[];vehicle:boolean};
type Report={text:string;risks:Risk[];polished:boolean;prepared?:boolean;version?:number};
async function query<T>(path:string,body:object,signal?:AbortSignal):Promise<T>{
 const timeout=AbortSignal.timeout(path==='prepare'?90000:60000);
 const deadline=signal?AbortSignal.any([signal,timeout]):timeout;
 try{
  const response=await fetch('/api/analysis/guide-'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:deadline});
  if(!response.headers.get('content-type')?.includes('application/json'))throw Error('作业服务暂时不可用，请重试。');
  const result=await response.json();
  if(!response.ok)throw Error(result.error||'暂时无法读取作业记录');
  return result;
 }catch(error){
  if(timeout.aborted)throw Error('读取作业记录超时，请重试。');
  if(error instanceof TypeError)throw Error('暂时无法连接作业服务，请检查连接后重试。');
  throw error;
 }
}
const suggestions={report:['这次用了多少辆车？','货备齐后平均等了多久才开装？','空间利用率是什么意思？','哪些资料需要核对？'],truck:['现在装了多少？','整趟车装了多少？','这辆车等了多久？'],clock:['当时为什么这样决定？','这趟车实际什么时候开始装？','已有多少趟车离场？']};
function Conversation({binding,scope,peer}:{binding:Binding;scope:Scope;peer?:string}){
 const [history,setHistory]=useState<Message[]>([]),[question,setQuestion]=useState(''),[waiting,setWaiting]=useState(''),[error,setError]=useState(''),[ready,setReady]=useState(false);
 const [again,retry]=useState(0);const active=useRef<AbortController|null>(null),list=useRef<HTMLDivElement>(null);
 const scopeKey=JSON.stringify([binding,scope]);
 useEffect(()=>{const controller=new AbortController();setReady(false);setHistory([]);setWaiting('');setError('');
 query<Message[]>('history',{...binding,scope},controller.signal).then(rows=>{if(!controller.signal.aborted){setHistory(rows);setReady(true)}}).catch(e=>{if(!controller.signal.aborted)setError(e.message)});
 return()=>{controller.abort();active.current?.abort();active.current=null}},[scopeKey,again]);
 useEffect(()=>{if(list.current)list.current.scrollTop=list.current.scrollHeight},[history,waiting]);
 async function send(text:string){
  const q=text.trim();if(!q||!ready||active.current)return;
  const controller=new AbortController();active.current=controller;setQuestion('');setError('');setWaiting(q);
  try{const a=await query<Message>('answer',{...binding,scope,question:q,peer},controller.signal);
   if(!controller.signal.aborted)setHistory(old=>[...old,{role:'user',text:q},{role:'assistant',text:a.text,refs:a.refs,polished:a.polished}]);
  }catch(e){if(!controller.signal.aborted){setError(e instanceof Error?e.message:'回答暂时未完成');setQuestion(q)}}
  finally{if(active.current===controller){active.current=null;setWaiting('')}}
 }
 return <section className="guide-chat" aria-label="作业问答"><h2>{scope.view==='report'?'问本次作业':'继续提问'}</h2>
 <div className="guide-turns" ref={list} role="log" aria-live="polite">{history.map((m,i)=><div key={i} className={'guide-turn '+m.role}><strong>{m.role==='user'?'你':'LoadAgent'}</strong>
 {m.text.split(/\n\s*\n/).map((p,j)=><p key={j}>{p}</p>)}
 {scope.view==='clock'&&m.role==='assistant'&&<small className="guide-answer-source">{m.polished?'根据仿真档案整理 · 模型参与润色':'根据本地仿真档案整理'}</small>}
 {m.refs?.map(ref=><button key={ref.event} onClick={()=>navigate({page:2,datasetId:binding.dataset_id,key:binding.key,eventId:ref.event})}>{ref.label} ↗</button>)}</div>)}{waiting&&<><div className="guide-turn user"><strong>你</strong><p>{waiting}</p></div><p role="status">正在查这次作业的记录…</p></>}</div>
 <div className="guide-suggestions">{suggestions[scope.view].map(q=><button key={q} disabled={!ready||!!waiting} onClick={()=>send(q)}>{q}</button>)}</div>
 <form onSubmit={e=>{e.preventDefault();send(question)}}><input disabled={!ready||!!waiting} aria-label="你的作业问题" placeholder="输入你想了解的问题…" maxLength={800} value={question} onChange={e=>setQuestion(e.target.value)}/><button disabled={!ready||!!waiting||!question.trim()}>{waiting?'查询中':'发送'}</button></form>
 {scope.view!=='clock'&&history.at(-1)?.polished===false&&!waiting&&<small className="guide-local-status">已通过本地作业记录回答</small>}{error&&<p role="alert">{error} {!ready&&<button onClick={()=>retry(again+1)}>重新读取</button>}</p>}</section>
}

export function useGuideAvailable(){
 const [available,setAvailable]=useState(false);
 useEffect(()=>{const c=new AbortController();fetch('/api/health',{signal:c.signal}).then(r=>r.json()).then(info=>{if(!c.signal.aborted)setAvailable(info.guide_version===1)}).catch(()=>{});return()=>c.abort()},[]);
 return available;
}
export function GuideReport({dataset,run,peer,cargoWaitHours}:{dataset:string;run:string;peer?:string;cargoWaitHours:number|null}){
 const [report,setReport]=useState<Report|null>(null),[error,setError]=useState(''),[again,retry]=useState(0);
 const edit=useRef<AbortController|null>(null);const [editing,setEditing]=useState(false);
 async function prepare(){
  if(edit.current)return;const c=new AbortController();edit.current=c;setEditing(true);
  try{const r=await query<Report>('prepare',{dataset_id:dataset,key:run},c.signal);if(!c.signal.aborted){setReport(r);setError((r.prepared??r.polished)?(r.polished?'':'已核对文字，保留原稿。'):'部分文字沿用本地底稿，可重试润色。')}}
  catch(e){if(!c.signal.aborted)setError(e instanceof Error?e.message:'请重试')}
  finally{if(edit.current===c){edit.current=null;setEditing(false)}}
 }
 useEffect(()=>{const c=new AbortController();setReport(null);setError('');
 query<Report>('report',{dataset_id:dataset,key:run},c.signal).then(r=>{if(!c.signal.aborted)setReport(r)}).catch(e=>{if(!c.signal.aborted)setError(e.message)});return()=>{c.abort();edit.current?.abort();edit.current=null}},[dataset,run,again]);
 return <section className="guide-panel"><header className="guide-report-heading"><h2>本次作业解读</h2><button onClick={event=>event.currentTarget.closest('.guide-panel')?.querySelector<HTMLInputElement>('input')?.focus()}>问本次作业 ↓</button></header><p className="guide-summary">{report?.text||error||'正在读取作业记录…'}{report&&!report.version&&cargoWaitHours!=null&&` 已发运订单从整票就绪到承运车次开装，平均等了 ${cargoWaitHours.toLocaleString('zh-CN',{maximumFractionDigits:2})} 小时。`}</p>{report&&!(report.prepared??report.polished)&&<button disabled={editing} onClick={prepare}>{editing?'正在整理文字…':'润色本次解读'}</button>}{report&&error&&<p role="status">{error}</p>}{!report&&error&&<button onClick={()=>retry(again+1)}>重新读取</button>}
 {report&&report.risks.length>0&&<section className="guide-risks"><h2>待跟进事项</h2>{[true,false].map(confirmed=>{const items=report.risks.filter(r=>(r.severity==='已确认问题')===confirmed);return items.length>0&&<div key={String(confirmed)}><h3>{confirmed?'已发现的问题':'待核对的信息'}</h3>{items.map(r=><article className="guide-risk-row" key={r.id}><h4>{r.title} <small>{r.scope}</small></h4><p>{r.text}</p>{r.records.length>0&&<details><summary>查看相关记录</summary>{r.records.map(id=><button key={id} onClick={()=>navigate({page:r.vehicle?4:0,datasetId:dataset,key:run,...(r.vehicle?{vehicleId:id}:{orderId:id})})}>{r.vehicle?'查看车次':'查看订单'} {id} ↗</button>)}</details>}</article>)}</div>})}</section>}
 <Conversation key={dataset+run} binding={{dataset_id:dataset,key:run}} scope={{view:'report'}} peer={peer}/></section>
}

function GuideDrawer({binding,scope,close}:{binding:Binding;scope:Scope;close:()=>void}){
 const dialog=useRef<HTMLDialogElement>(null);
 useEffect(()=>{const d=dialog.current;d?.showModal();return()=>d?.close()},[]);
 return createPortal(<dialog className="guide-drawer" aria-label="现场追问" ref={dialog} onCancel={e=>{e.preventDefault();close()}}><header><div><small>{scope.view==='clock'?'仓储回放':'车辆装载'}</small><h2>{scope.view==='clock'?stamp(scope.at):scope.view==='truck'?scope.vehicle:''}</h2>{scope.view==='truck'&&<span>第 {scope.step} 步</span>}</div><button onClick={close} aria-label="关闭追问">关闭</button></header>
 <Conversation binding={binding} scope={scope}/></dialog>,document.body)
}
export function AskHere({dataset,run,scope,playing=false,pause}:{dataset:string;run:string;scope:Scope;playing?:boolean;pause?:()=>void}){
 const [snapshot,setSnapshot]=useState<Scope|null>(null);
 const [clockOpen,setClockOpen]=useState(false);
 const available=useGuideAvailable();if(!available)return null;
 if(scope.view==='clock')return <>
  <button type="button" className="guide-trigger" aria-expanded={clockOpen} onClick={()=>{if(!clockOpen)pause?.();setClockOpen(!clockOpen)}}>{clockOpen?'收起追问':'问这次决定'}</button>
  {clockOpen&&<div className="warehouse-decision-query"><time>{stamp(scope.at)}</time>{playing?<button onClick={pause}>暂停并提问</button>:<Conversation key={JSON.stringify(scope)} binding={{dataset_id:dataset,key:run}} scope={scope}/>}</div>}
 </>;
 return <><button type="button" className="guide-trigger" onClick={()=>setSnapshot({...scope})}>问这辆车</button>
 {snapshot&&<GuideDrawer binding={{dataset_id:dataset,key:run}} scope={snapshot} close={()=>setSnapshot(null)}/>}</>
}
