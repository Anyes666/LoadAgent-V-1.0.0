import brandLogo from './loadagent-brand.png';
import type {LoadingUnit} from './assets3d/loadingUnitModels';
import {datasetUnavailable,RunResponseError,runResponseError} from './runManagement';
import React, {useEffect,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import './style.css';
import './operations.css';
import {PlanOverview,useLedger,ProcessTimeline,Results} from './Operations';
import {planName,taskName,operatingFacts,dispatchedFleet} from './operationsFacts';
import CompetitionRun from './CompetitionRun';
import {DispatchRunPanel} from './DispatchWizard';
const WarehousePage=React.lazy(()=>import('./WarehousePage'));
const EventsPage=React.lazy(()=>import('./EventsPage'));
const AnalysisPage=React.lazy(()=>import('./AnalysisPage'));
const LoadingPage=React.lazy(()=>import('./LoadingPage'));
const ArchivePage=React.lazy(()=>import('./ArchivePage'));
import {readRoute,navigate,Route} from './navigation';
type Row={unload_seq?:number;units?:{id:string;l:number;w:number;h:number;dimension_source:string;kg:number;can_stack:boolean;max_top_load_kg:number}[];loading_unit?:LoadingUnit;id:string;order?:string;waybill?:string;lane:string;province?:string;province_basis?:string;arrival:string|null;quantity?:number;weight:number|null;volume:number|null;type:string;requirements?:string;dimension_source?:string;row:number;sheet:string;status?:string;historical_freight_yuan?:number|null;raw:Record<string,unknown>};
type Issue={row:number;sheet:string;object:string;field:string;reason:string;severity:string};
type IssueGroup={key:string;issue:Issue;rows:Issue[]};
function groupIssues(issues:Issue[]):IssueGroup[]{
 const groups=new Map<string,IssueGroup>();
 for(const issue of issues){
  const key=JSON.stringify([issue.severity,issue.sheet,issue.field,issue.reason]);
  const group=groups.get(key);
  if(group)group.rows.push(issue);
  else groups.set(key,{key,issue,rows:[issue]});
 }
 return [...groups.values()].sort((a,b)=>Number(b.issue.severity==='错误')-Number(a.issue.severity==='错误'));
}
function issueDescription(issue:Issue){
 return issue.field==='历史运费元'&&issue.reason==='缺失，保留空值'&&issue.severity==='警告'
  ?'历史运费未填写，按未知保留，导入可以继续。'
  :issue.reason;
}
function IssueBadge({issue}:{issue:Issue}){
 const blocking=issue.severity==='错误';
 return <span className={'badge '+(blocking?'error':'warning')}>{blocking?'需处理':issue.severity}</span>;
}
type Dataset={created_at?:string;id:string;version:number;filename:string;source_label:string};
type Plan={contract?:string;source_kind:string;source_label:string;source_description:string;filename:string;sha256:string;cargo:Row[];vehicles:Row[];issues:Issue[];mode:string;can_run:boolean;previewed_at:string;imported_at?:string;dataset_id?:string;version?:number;duplicates?:Dataset[]};
type Run={id:string;dataset_id:string;status:string;display_name?:string};
const stampDate=(seconds:number)=>new Date(seconds*1000).toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'});
const pages=['运输计划','仓储仿真','作业过程','装载分析','车辆装载','作业档案'];
function Icon({name,size=22}:{name:number;size?:number}){const paths=['M12 16V3m-5 5 5-5 5 5M4 14v7h16v-7','M3 10l9-7 9 7v11H3zM8 21v-8h8v8','m3 7 9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4','M4 20V12h4v8m4 0V7h4v13m4 0V3h2v17','M2 5h12v13H2zM14 10h5l3 4v4h-8M5 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6m14 0a3 3 0 1 0 0-6 3 3 0 0 0 0 6','M3 4h18v17H3zM7 4v6h10V4'];return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name%6]}/></svg>}
async function api(path:string,body?:unknown,notifyDataset=true){const r=await fetch('/api/'+path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:undefined);const p=await r.json();if(!r.ok)throw runResponseError(r,p,{notifyDataset});return p}
const fmt=(v:unknown)=>v==null?'—':typeof v==='number'?v.toLocaleString('zh-CN',{maximumFractionDigits:3}):typeof v==='object'?JSON.stringify(v):String(v);
const time=(v:string|null|undefined)=>v?v.replace('T',' ').replace('+08:00',''):'UNKNOWN';
const openingDefaultTask = !location.hash;
const showcaseDataset = 'DS-0898e339edd5';
const showcaseRun = 'RUN-EXP-c92e8a6b00aa4b4ea3ea867d504da98c';
if (openingDefaultTask) history.replaceState(history.state, '', '#page-1');
function App(){
 const [dispatchOpen,setDispatchOpen]=useState(()=>!openingDefaultTask&&readRoute().page!==0&&!!sessionStorage.getItem('showcase.dispatch.draft')),[dispatchRevision,setDispatchRevision]=useState(0);
 const [page,setPage]=useState(()=>readRoute().page),[plan,setPlan]=useState<Plan|null>(null),[datasets,setDatasets]=useState<Dataset[]>([]),[run,setRun]=useState<Run|null>(null),[tab,setTab]=useState(0),[selected,setSelected]=useState<Row|null>(null),[query,setQuery]=useState(''),[province,setProvince]=useState(''),[applied,setApplied]=useState({q:'',p:''}),[lane,setLane]=useState(''),[day,setDay]=useState(''),[match,setMatch]=useState('partial'),[current,setCurrent]=useState(1),[size,setSize]=useState(20),[message,setMessage]=useState(''),[busy,setBusy]=useState(false),[upload,setUpload]=useState<{filename:string;base64:string}|null>(null),[duplicate,setDuplicate]=useState(false);
 const [experimentFleet,setExperimentFleet]=useState<{key:string;vehicles:Row[]}|null>(null);
 const [experimentRuns,setExperimentRuns]=useState<Run[]>([]);
 const reproduction=plan?.contract==='four-lane-reproduction-v1';
 const [showDetails,setShowDetails]=useState(false),[issueGroupKey,setIssueGroupKey]=useState<string|null>(null);
 const input=useRef<HTMLInputElement>(null),tableScroll=useRef<HTMLDivElement>(null);
 useEffect(()=>{if(tableScroll.current)tableScroll.current.scrollTop=0},[tab,current,size,issueGroupKey]);
 const [route,setRoute]=useState<Route>(readRoute);
 const [runPanelVisibility,setRunPanelVisibility]=useState<Record<string,boolean>>({});
 const focusRunPanel=useRef(false);
 const [blockedRun,setBlockedRun]=useState('');
 const [blockedDataset,setBlockedDataset]=useState('');
 const restoreVersion=useRef(0);
 const datasetRef=useRef<string|undefined>(undefined);datasetRef.current=plan?.dataset_id;
 useEffect(()=>{
  let previous=readRoute();
  const sync=()=>{
   const next=readRoute();
   const returningToEmptyHome=next.page===0&&!next.datasetId&&!!previous.datasetId;
   previous=next;
   setRoute(next);
   setPage(next.page);
   if(next.datasetId&&next.datasetId!==datasetRef.current)restore(next.datasetId);
   else if(returningToEmptyHome){
    restoreVersion.current++;
    resetPlanContext();
    setUpload(null);
    setBusy(false);
    setDuplicate(false);
    setDispatchOpen(false);
    clear();
   }
  };
  window.addEventListener('hashchange',sync);
  return()=>window.removeEventListener('hashchange',sync)
 },[]);
 const [warehouseStatus,setWarehouseStatus]=useState('未开始');
 const [warehouseRunId,setWarehouseRunId]=useState('');
 const [warehouseDate,setWarehouseDate]=useState('');
 const [warehouseDataset,setWarehouseDataset]=useState<string|undefined>();
 function shareRun(id:string){setWarehouseRunId(id);setWarehouseDataset(plan?.dataset_id);const key=id||(plan?.dataset_id?'PREVIEW-'+plan.dataset_id:'');if(page===1&&plan?.dataset_id&&route.datasetId===plan.dataset_id&&route.key!==key)navigate({page:1,datasetId:plan.dataset_id,key})}
 const contextKey=route.datasetId===plan?.dataset_id&&route.key?route.key:((page===1||page===2||page===3||page===4||page===5)&&warehouseDataset===plan?.dataset_id&&warehouseRunId?warehouseRunId:(run?.dataset_id===plan?.dataset_id?run?.id:undefined)|| (plan?.dataset_id?'PREVIEW-'+plan.dataset_id:''));
 const recordedPlan=reproduction||plan?.contract==='four-lane-event-plan-v1'||['competition-orders-v1','competition-orders-v2','competition-orders-v3'].includes(plan?.contract??'');
 const ledgerState=useLedger(plan?.dataset_id,contextKey,recordedPlan&&page!==1&&!blockedDataset&&blockedRun!==contextKey,page===3);
 const ledger=ledgerState?.model;const recordedFacts=React.useMemo(()=>ledger?operatingFacts(ledger):null,[ledger]);
 const chosenTask=experimentRuns.find(item=>item.id===contextKey)??{id:contextKey};
 const [showMethods,setShowMethods]=useState(false);useEffect(()=>setShowMethods(false),[contextKey,page]);
 React.useLayoutEffect(()=>{window.scrollTo(0,0)},[page]);
 useEffect(()=>{document.title=pages[page]+' · LoadAgent 物流运营中心'},[page]);
 useEffect(()=>{
  let active=true;
  if(reproduction&&page===0&&plan?.dataset_id&&contextKey.startsWith('RUN-')){
   setSelected(null);
   api('warehouse/experiment-fleet?'+new URLSearchParams({dataset_id:plan.dataset_id,key:contextKey})).then(f=>{if(active)setExperimentFleet(f)}).catch(e=>{if(active)setMessage(e.message)});
  }
  return ()=>{active=false};
 },[page,reproduction,plan?.dataset_id,contextKey]);
 function changePage(next:number){navigate({page:next,datasetId:plan?.dataset_id,key:contextKey||undefined})}
 useEffect(()=>{setBlockedRun('')},[contextKey]);
 useEffect(()=>{
  const blocked=(event:Event)=>{const ids=(event as CustomEvent).detail.runIds||[];if(ids.includes(contextKey)){setBlockedRun(contextKey);setWarehouseStatus('已移入回收站')}};
  const changed=(event:Event)=>{const {runIds,action}=(event as CustomEvent).detail;setDispatchRevision(v=>v+1);if(action==='trash'&&runIds.includes(contextKey)&&plan?.dataset_id){setWarehouseRunId('');setWarehouseDate('');setWarehouseStatus('未开始');setRun(null);navigate({page:5,datasetId:plan.dataset_id,key:'PREVIEW-'+plan.dataset_id,visibility:'active'})}else api('runs').then((rows:Run[])=>setRun(rows.find(r=>r.id===contextKey)||null)).catch(()=>{})};
  window.addEventListener('run-trashed',blocked);window.addEventListener('run-management-changed',changed);return()=>{window.removeEventListener('run-trashed',blocked);window.removeEventListener('run-management-changed',changed)};
 },[contextKey,plan?.dataset_id]);
 function openTrash(){setBlockedRun('');setWarehouseRunId('');setRun(null);navigate({page:5,datasetId:plan?.dataset_id,key:plan?.dataset_id?'PREVIEW-'+plan.dataset_id:undefined,visibility:'trash'})}
 const managingDatasets=page===5&&route.section==='datasets';
 const showRunPanelControls=!contextKey.startsWith('RUN-EXP-')&&!reproduction&&!managingDatasets&&!blockedDataset&&blockedRun!==contextKey&&contextKey.startsWith('RUN-');
 const runPanelPreference='showcase.dispatch.panel-hidden.'+contextKey;
 const runPanelHidden=showRunPanelControls&&(runPanelVisibility[contextKey]??(sessionStorage.getItem(runPanelPreference)!=='0'));
 function toggleRunPanel(hidden:boolean){
  if(hidden)sessionStorage.setItem(runPanelPreference,'1');
  else sessionStorage.setItem(runPanelPreference,'0');
  focusRunPanel.current=!hidden;
  setRunPanelVisibility(current=>({...current,[contextKey]:hidden}));
  if(hidden)requestAnimationFrame(()=>document.getElementById('dispatch-run-panel-open')?.focus());
 }
 function focusPanelClose(button:HTMLButtonElement|null){
  if(button&&focusRunPanel.current){
   focusRunPanel.current=false;
   button.focus();
  }
 }
 const warehouseUnavailable=blockedDataset||(blockedRun===contextKey&&blockedRun?'该运行已移入回收站，恢复后可继续查看。':'');
 function openDatasetManager(){if(blockedDataset)setBlockedDataset('');setDispatchOpen(false);navigate({page:5,datasetId:plan?.dataset_id,key:contextKey||undefined,section:'datasets'})}
 
 useEffect(()=>{
  const unavailable=(event:Event)=>{const {datasetIds,message}=(event as CustomEvent).detail;if(datasetIds.some((id:string)=>[plan?.dataset_id,readRoute().datasetId].includes(id)))setBlockedDataset(message)};
  const updated=(event:Event)=>{const {datasetIds,action}=(event as CustomEvent).detail;api('datasets').then((rows:Dataset[])=>{setDatasets(rows)}).catch(e=>setMessage(e.message));setDispatchRevision(v=>v+1);if(datasetIds.includes(plan?.dataset_id)&&['trash','purge'].includes(action)){restoreVersion.current++;setPlan(null);setRun(null);setWarehouseRunId('');setWarehouseDataset(undefined);setWarehouseDate('');setWarehouseStatus('未开始');setBlockedDataset('');setBlockedRun('');setDispatchOpen(false);navigate({page:5,section:'datasets'})}};
  window.addEventListener('dataset-unavailable',unavailable);window.addEventListener('dataset-management-changed',updated);return()=>{window.removeEventListener('dataset-unavailable',unavailable);window.removeEventListener('dataset-management-changed',updated)};
 },[plan?.dataset_id]);



 useEffect(()=>{
  const linked=readRoute().datasetId;
  const initialVersion=restoreVersion.current;
  const stillOpening=()=>openingDefaultTask && location.hash==='#page-1' && restoreVersion.current===initialVersion;
  api('datasets').then(async(rows:Dataset[])=>{
   setDatasets(rows);
   // An imported dataset may outlive its local demonstration run.
   if(!stillOpening() || !rows.some(row=>row.id===showcaseDataset))return;
   const active:Run[]=await api('runs');
   if(stillOpening() && active.some(r=>r.id===showcaseRun && r.dataset_id===showcaseDataset)){
    location.replace('#page-1?dataset='+showcaseDataset+'&key='+showcaseRun);
   }
  }).catch(e=>setMessage(e.message));
  if(linked)restore(linked);
 },[]);
 function resetPlanContext(){
  setBlockedDataset('');
  setMessage('');
  setPlan(null);
  setRun(null);
  setWarehouseRunId('');
  setWarehouseDataset(undefined);
  setWarehouseDate('');
  setWarehouseStatus('未开始');
 }
 async function restore(id:string){
  const version=++restoreVersion.current;
  resetPlanContext();
  setBusy(false);
  try{
   const next:Plan=await api('datasets/'+id,undefined,false);
   if(version!==restoreVersion.current)return;
   setPlan(next);
   setUpload(null);
   clear();
  }catch(e){
   if(version!==restoreVersion.current)return;
   if(e instanceof RunResponseError&&datasetUnavailable(e.code)){
    setBlockedDataset(e.message);
    return;
   }
   setMessage(e instanceof Error?e.message:String(e));
   return;
  }
  try{
   const runs:Run[]=await api('runs');
   if(version===restoreVersion.current){
     const requestedKey=readRoute().key;
     const choices=runs.filter(r=>r.dataset_id===id);
     setExperimentRuns(choices);
     setRun((requestedKey?choices.find(r=>r.id===requestedKey):choices[0])??null);
    }
  }catch(e){
   if(version===restoreVersion.current)setMessage(e instanceof Error?e.message:String(e));
  }
 }
 function selectDataset(id:string){
  if(readRoute().datasetId===id)restore(id);
  else navigate({page,datasetId:id,section:route.section});
 }
 function clear(){setSelected(null);setQuery('');setProvince('');setApplied({q:'',p:''});setLane('');setDay('');setCurrent(1);setTab(0);setIssueGroupKey(null)}
 async function choose(file:File){
  const version=++restoreVersion.current;
  resetPlanContext();
  setBusy(true);
  setMessage('正在解析工作簿…');
  setUpload(null);
  setDuplicate(false);
  clear();
  if(readRoute().datasetId){
   window.history.replaceState(window.history.state,'','#page-0');
   setRoute(readRoute());
  }
  try{const base64=await new Promise<string>((res,rej)=>{const reader=new FileReader();reader.onload=()=>res(String(reader.result).split(',')[1]);reader.onerror=rej;reader.readAsDataURL(file)});const data={filename:file.name,base64};const p=await api('preview',data);if(version!==restoreVersion.current)return;setUpload(data);setPlan(p);setMessage(`已识别${p.cargo.length.toLocaleString()}条货物、${p.vehicles.length}条车辆记录 · ${p.mode}`)}catch(e){if(version===restoreVersion.current)setMessage(String(e))}finally{if(version===restoreVersion.current)setBusy(false)}}
 async function validate(){if(!upload)return;setBusy(true);try{setPlan(await api('preview',upload));setMessage('预览校验完成，可在「校验结果」查看详情。');clear()}catch(e){setMessage(String(e))}finally{setBusy(false)}}
 async function save(choice?:string){if(!upload)return;if(plan?.duplicates?.length&&!choice){setDuplicate(true);return}setBusy(true);try{const p=await api('import',{...upload,choice});setPlan(p);setDuplicate(false);setDatasets(await api('datasets'));setMessage(`已保存独立数据集 ${p.dataset_id} · 版本 ${p.version}`)}catch(e){setMessage(String(e))}finally{setBusy(false)}}
 function createRun(){sessionStorage.removeItem('showcase.dispatch.draft');setDispatchOpen(true)}
 async function dispatchCreated(r:any){setDispatchOpen(false);setDatasets(await api('datasets'));await restore(r.dataset_id);setRun(r);setWarehouseRunId(r.id);setWarehouseDataset(r.dataset_id);navigate({page:r.id.startsWith('RUN-EXP-')?5:1,datasetId:r.dataset_id,key:r.id});setDispatchRevision(v=>v+1)}
 const recordedFleet=React.useMemo<Row[]>(()=>ledger&&!reproduction?dispatchedFleet(ledger).map((row,index)=>({id:row.id,type:row.type,lane:[...row.lanes].join('、'),arrival:new Date(row.arrival*1000).toLocaleString('sv-SE',{timeZone:'Asia/Shanghai'}),weight:row.weight,volume:row.volume,status:`已发车 ${row.trips} 次`,row:index,sheet:'作业回放',raw:{}})):[],[ledger,reproduction]);
 const cargo=plan?.cargo||[],vehicles=reproduction?(experimentFleet?.key===contextKey?experimentFleet.vehicles:[]):recordedFleet.length?recordedFleet:plan?.vehicles||[],issues=plan?.issues||[];
 const plannedOrders=React.useMemo(()=>new Set((plan?.cargo??[]).map(row=>row.order||row.id)).size,[plan]);
 const provinces=[...new Set(cargo.map(c=>c.province||'待确认省份'))].sort(),lanes=[...new Set(cargo.map(c=>c.lane))].sort();
 const filtered=cargo.filter(c=>(!applied.q||[c.order,c.id,c.waybill].some(v=>match==='exact'?v===applied.q:v?.includes(applied.q)))&&(!applied.p||c.province===applied.p)&&(!lane||c.lane===lane)&&(!day||c.arrival?.startsWith(day)));
 const issueGroups=React.useMemo(()=>groupIssues(plan?.issues??[]),[plan?.issues]);
 const issueGroup=issueGroups.find(group=>group.key===issueGroupKey);
 const issueSummary=tab===2&&!issueGroup;
 const detailVisible=tab!==2&&showDetails;
 const rows=tab===0?filtered:vehicles;
 const count=tab===2?(issueGroup?.rows.length??issueGroups.length):rows.length;
 const pagesCount=Math.max(1,Math.ceil(count/size)),start=(current-1)*size,end=current*size;
 function selectIssueGroup(key:string|null){setIssueGroupKey(key);setCurrent(1)}
 function openRecord(row:Row){setSelected(row);setShowDetails(true)}
 function apply(){const q=query.trim();setApplied({q,p:province});setCurrent(1);setTab(0);const found=cargo.filter(c=>(!q||[c.order,c.id,c.waybill].some(v=>match==='exact'?v===q:v?.includes(q)))&&(!province||c.province===province)&&(!lane||c.lane===lane)&&(!day||c.arrival?.startsWith(day)));setSelected(found.length===1?found[0]:selected&&found.includes(selected)?selected:null)}
 useEffect(()=>{if(tab===0&&selected&&!filtered.includes(selected))setSelected(null);setCurrent(1)},[lane,day,applied,match]);
 useEffect(()=>{if(page===0&&route.orderId&&plan){const q=route.orderId;setQuery(q);setProvince('');setApplied({q,p:''});setMatch('exact');setLane('');setDay('');setTab(0);setCurrent(1);const matches=plan.cargo.filter(c=>c.order===q);if(matches.length===1)openRecord(matches[0]);else setSelected(null)}},[page,route.orderId,plan]);
 function reset(){clear()}
 const errors=issues.filter(i=>i.severity==='错误').length,warnings=issues.filter(i=>i.severity==='警告').length;
 return <div className="app ops-shell"><aside className="sidebar"><div className="brand"><span className="brand-mark"><img src={brandLogo} alt=""/></span><span>LoadAgent</span></div><p className="brand-sub">智慧物流动态配载<br/>与仓储协同决策系统</p><nav aria-label="业务导航">{pages.map((name,i)=><button key={name} className={page===i?'nav active':'nav'} onClick={()=>changePage(i)} aria-current={page===i?'page':undefined}><Icon name={i}/><span>{name}</span><small>0{i+1}</small></button>)}</nav></aside>
 <div className="workspace"><header className="global ops-global"><div><span>运输计划</span><select aria-label="运输计划选择" value={plan?.dataset_id||''} onChange={e=>e.target.value&&selectDataset(e.target.value)}><option value="">{plan?'待保存计划':'选择计划'}</option>{datasets.map((d,index)=><option key={d.id} value={d.id}>{planName(d.filename)}{datasets.some((v,j)=>j!==index&&v.filename===d.filename)?' · '+(d.created_at?.slice(5,16).replace('T',' ')||'第'+d.version+'版')+'（'+(index+1)+'）':''}</option>)}</select></div><div><span>当前任务</span><b>{contextKey?taskName(chosenTask):'待选择'}</b></div><div><span>作业日期</span><b>{(page===0||page===2||page===3||page===5)&&ledger?stampDate(ledger.start):warehouseDate||'—'}</b></div><div><span className="badge neutral">{ledger&&(page===0||page===2||page===3||page===5)?'已保存回放':page===0?run?.status||'待准备':warehouseStatus}</span></div><details className="ops-system"><summary>任务管理</summary><div>{runPanelHidden&&<button id="dispatch-run-panel-open" onClick={()=>toggleRunPanel(false)}>查看任务详情</button>}<button onClick={openDatasetManager}>管理业务数据</button><button onClick={createRun}>新建任务</button></div></details></header>
 {showRunPanelControls&&<DispatchRunPanel key={contextKey+dispatchRevision} runId={contextKey} hidden={runPanelHidden} onNewRun={()=>createRun()} closeButtonRef={focusPanelClose} onClose={()=>toggleRunPanel(true)} onReady={()=>setDispatchRevision(v=>v+1)}/>}
 {dispatchOpen&&<CompetitionRun initialDatasetId={plan?.dataset_id} onClose={()=>setDispatchOpen(false)} onCreated={dispatchCreated}/>}
 {plan?.contract==='loading-unit-plan-v2'&&<section className="notice" aria-label="打包单元输入统计"><b>打包单元 · 仿真规格</b>　{new Set(plan.cargo.map(c=>c.order)).size}票订单 · {plan.cargo.length}个装载单元 · 内部{plan.cargo.reduce((n,c)=>n+(c.loading_unit?.inner_count||0),0)}件 · 净重{plan.cargo.reduce((n,c)=>n+(c.loading_unit?.net_kg||0),0).toFixed(1)}kg · 毛重{plan.cargo.reduce((n,c)=>n+(c.weight||0),0).toFixed(1)}kg · 占用{plan.cargo.reduce((n,c)=>n+(c.volume||0),0).toFixed(3)}m³</section>}
 {blockedDataset&&!managingDatasets&&page!==1?<main><div className="archive-alert" role="alert"><span>{blockedDataset}</span><button onClick={openDatasetManager}>前往数据集管理</button></div></main>:blockedRun===contextKey&&blockedRun&&!managingDatasets&&page!==1?<main><div className="archive-alert" role="alert"><span>该运行已移入回收站，恢复后可继续查看。</span><button onClick={openTrash}>前往回收站</button></div></main>:page===0?<main className="plan-import-page"><section className="page-heading"><div><h1>运输计划</h1><p>统一查看订单、到货和可用车辆，安排各线路的运输作业。</p></div></section>
 {message&&<div className="notice" role="status">{message}<button aria-label="关闭提示" onClick={()=>setMessage('')}>×</button></div>}
 {plan&&<PlanOverview rows={cargo} vehicleCount={vehicles.length||null} ledger={ledger} ready={!!run||plan.can_run} lane={lane} onLane={v=>{setLane(v);setTab(0)}} onOpen={()=>changePage(1)}/>}
 <details className="ops-import" key={plan?.dataset_id||"new"} open={!plan||undefined}><summary>导入计划与数据说明</summary><div className="actions"><a className="button outline" href="/api/competition/template" download>下载订单模板</a>{plan&&!reproduction&&<><span title={!upload?'请先选择Excel文件':''}><button disabled={!upload||busy} onClick={validate}>◇ 预览校验</button></span><span title={!plan?'请先选择Excel文件':plan.dataset_id?'当前数据集已保存':''}><button className="primary" disabled={!plan||!!plan.dataset_id||busy} onClick={()=>save()}>✓ 确认导入</button></span><button className="green" disabled={busy} onClick={()=>createRun()}>▷ 创建运行</button></>}</div>
 <section className="upload-strip"><div><b>{plan?.contract?.startsWith('competition-orders-v')||!plan?'单页订单模板，每行一个装载单元':'运输计划工作簿'}</b><span>支持 .xlsx · 北京时间 UTC+08:00 · 重传将替换整份预览</span></div><button onClick={()=>input.current?.click()} disabled={busy}>↑ {plan?'重新上传工作簿':'选择 Excel 文件'}</button><input ref={input} type="file" accept=".xlsx" hidden onChange={e=>{const f=e.target.files?.[0];if(f)choose(f);e.target.value=''}}/></section>

 {plan&&<div className={"source-banner "+(plan.source_kind==='SYNTHETIC_DEMO'?'demo':plan.source_kind==='ENTERPRISE_HISTORICAL'?'enterprise':'unverified')} role="note" aria-label="数据来源类型"><b>{plan.source_label}</b><span>{plan.source_description}</span></div>}
 {plan&&<p className="ops-note">{errors?`${errors} 条数据需补充，请在「数据检查」查看影响行。`:'数据检查无错误。'}{warnings?` 另有 ${warnings} 条提醒。`:''}</p>}</details>
 {plan&&<>
 {recordedPlan&&experimentRuns.length>0&&<section className="readiness"><label>历史任务　<select aria-label="切换历史任务" value={contextKey} onChange={e=>{const id=e.target.value;setRun(experimentRuns.find(r=>r.id===id)||null);navigate({page:0,datasetId:plan.dataset_id,key:id})}}>{experimentRuns.filter(r=>r.dataset_id===plan.dataset_id).map(r=><option key={r.id} value={r.id}>{taskName(r,experimentRuns.indexOf(r))}</option>)}</select></label><button onClick={()=>changePage(1)}>进入作业回放</button></section>}
 <section className={'lower'+(detailVisible?' has-details':'')}>
 <article className="list-card">
 <div className="import-list-header">
 <div className="tabs" role="tablist" aria-label="计划清单">{['订单列表',recordedFleet.length?'已出车车辆':'车辆计划','数据检查'].map((label,i)=><button role="tab" aria-selected={tab===i} className={tab===i?'chosen':''} key={i} onClick={()=>{setTab(i);setSelected(null);selectIssueGroup(null)}}><Icon name={i===0?2:i===1?4:3} size={19}/>{label}<span>{[cargo.length,vehicles.length,issues.length][i].toLocaleString()}</span></button>)}</div>
 {tab!==2&&!showDetails&&<button type="button" className="show-import-details" onClick={()=>setShowDetails(true)}>{tab===0?'搜索与详情':'查看详情'}</button>}
 </div>
 {tab===0&&<div className="filters"><label>专线</label><select aria-label="专线筛选" value={lane} onChange={e=>setLane(e.target.value)}><option value="">全部专线</option>{lanes.map(l=><option key={l}>{l}</option>)}</select><label>到场日期</label><input aria-label="到场日期" type="date" value={day} onChange={e=>setDay(e.target.value)}/><button type="button" onClick={reset}>↻ 重置全部条件</button></div>}
 {tab===2&&plan&&<div className="import-validation">
 <strong><span className={errors?'validation-blocking':''}>{errors.toLocaleString()} 条需补充</span><span>{warnings.toLocaleString()} 条警告</span></strong>
 {issueGroup&&<><span>{issueGroup.issue.field} · {issueGroup.rows.length.toLocaleString()} 条明细</span><button type="button" onClick={()=>selectIssueGroup(null)}>返回校验汇总</button></>}
 </div>}
 <div className="table-wrap" ref={tableScroll} tabIndex={0} role="region" aria-label={tab===0?'货物明细清单':tab===1?'车辆明细清单':'校验清单'}>
 <table><thead><tr>{(tab===0?['订单号',...(plan?.contract==='loading-unit-plan-v2'?['包装规格','内部件数','净重 / kg']:[]),'目的地线路','到货时间',plan?.contract==='loading-unit-plan-v2'?'单元数':'件数','重量 / kg','体积 / m³','订单状态']:tab===1?['车辆ID','车型',reproduction?'归属专线':'适用专线',reproduction?'首次到场':'到场时间','最大载重 / kg','最大容积 / m³','状态']:issueSummary?['严重程度','工作表','问题字段','问题原因','影响行数','明细']:['Excel行号','工作表','数据对象','问题字段','问题原因','严重程度']).map(h=><th key={h} scope="col">{h}</th>)}</tr></thead>
 <tbody>{tab===2?(issueSummary?issueGroups.slice(start,end).map(({key,issue,rows})=><tr key={key}><td><IssueBadge issue={issue}/></td><td>{issue.sheet}</td><td>{issue.field}</td><td className="reason">{issueDescription(issue)}</td><td>{rows.length.toLocaleString()}</td><td><button className="issue-detail-button" type="button" aria-label={'查看行号：'+issue.field+'，'+issue.severity+'，'+rows.length.toLocaleString()+' 条'} onClick={()=>selectIssueGroup(key)}>查看行号</button></td></tr>)
 :issueGroup?.rows.slice(start,end).map((issue,index)=><tr key={start+index}><td>{issue.row}</td><td>{issue.sheet}</td><td>{issue.object||'—'}</td><td>{issue.field}</td><td className="reason">{issue.reason}</td><td><IssueBadge issue={issue}/></td></tr>))
 :rows.slice(start,end).map((row)=><tr key={row.row} tabIndex={0} aria-selected={selected===row} className={selected===row?'selected':''} onClick={()=>openRecord(row)} onKeyDown={e=>e.key==='Enter'&&openRecord(row)}>{(tab===0?[row.order||row.id,...(row.loading_unit?[row.loading_unit.profile.id,row.loading_unit.inner_count,row.loading_unit.net_kg]:[]),row.lane,time(row.arrival),row.quantity,row.weight,row.volume,recordedFacts?(ledger?.business.seven?.exceptions?.[row.order||row.id]?'异常待核验':recordedFacts.complete.has(row.order||row.id)?'已发运':recordedFacts.admitted.has(row.order||row.id)?'待发运':'未纳入本次作业'):row.status||'已列入计划']:[row.id,row.type,row.lane,time(row.arrival),row.weight,row.volume,row.status]).map((v,i)=><td key={i} title={fmt(v)}>{fmt(v)}</td>)}</tr>)}</tbody></table>
 {!count&&<div className="empty">{plan?(tab===0?'未找到符合条件的货物记录':tab===1?'未提供车辆计划':'校验通过，未发现问题'):'上传工作簿后，在这里查看计划明细'}</div>}
 </div>
 <footer className="pagination"><span>共 <b data-testid="result-count">{count.toLocaleString()}</b> {issueSummary?'类问题':'条记录'}</span>{(!issueSummary||pagesCount>1)&&<div><select aria-label="每页条数" value={size} onChange={e=>{setSize(Number(e.target.value));setCurrent(1)}}><option value={10}>每页 10 条</option><option value={20}>每页 20 条</option><option value={50}>每页 50 条</option></select><button aria-label="上一页" disabled={current===1} onClick={()=>setCurrent(current-1)}>‹</button><b>{current} / {pagesCount}</b><button aria-label="下一页" disabled={current>=pagesCount} onClick={()=>setCurrent(current+1)}>›</button></div>}</footer></article>
 {detailVisible&&<aside className="details"><div className="details-heading"><h2><Icon name={5} size={20}/>{tab===1?'车辆记录详情':'货物记录详情'}</h2><button aria-label="关闭详情" onClick={()=>setShowDetails(false)}>×</button></div><form className="detail-search" onSubmit={e=>{e.preventDefault();apply()}}><input aria-label="货物单号搜索" placeholder="输入运单号、订单号或货物ID" value={query} onChange={e=>setQuery(e.target.value)}/><div className="province"><label htmlFor="province">目的地省份</label><select id="province" value={province} onChange={e=>setProvince(e.target.value)}><option value="">全部省份</option>{provinces.map(p=><option key={p}>{p}</option>)}</select><button className="primary" type="submit">查询</button></div><div className="search-options"><select aria-label="匹配方式" value={match} onChange={e=>setMatch(e.target.value)}><option value="partial">部分字符匹配</option><option value="exact">精确匹配</option></select><button type="button" onClick={reset}>重置条件</button></div></form>
 <div className="detail-scroll">{selected?<><h3>{tab===1?'车辆信息':'货物信息'}</h3><dl>{(tab===1?[['车辆ID',selected.id],['车型',selected.type],[reproduction?'归属专线':'适用专线',selected.lane],[reproduction?'首次到场':'到场时间',time(selected.arrival)],['最大载重',fmt(selected.weight)+' kg'],['最大容积',fmt(selected.volume)+' m³'],['状态',selected.status]]:[['订单号',selected.order],['货物ID',selected.id],['运单号',selected.waybill||'UNKNOWN'],['专线',selected.lane],['目的地省份',selected.province],['到场时间',time(selected.arrival)],['件数',selected.quantity],['重量',fmt(selected.weight)+' kg'],['体积',fmt(selected.volume)+' m³'],['货物类型',selected.type],['装载要求',selected.requirements],['历史运费',selected.historical_freight_yuan==null?'—':fmt(selected.historical_freight_yuan)+' 元']]).map(([k,v])=><React.Fragment key={k}><dt>{k}</dt><dd>{fmt(v)}</dd></React.Fragment>)}</dl>{selected.units&&<section><h3>装载单元 · 第 {selected.unload_seq} 站卸货</h3>{selected.units.map(u=><p key={u.id}><b>{u.id}</b> · {[u.l,u.w,u.h].map(n=>Number((n*100).toFixed(6))).join(' × ')} cm · {u.kg} kg · {u.can_stack?'顶部许用 '+u.max_top_load_kg+' kg':'顶部禁压'} · {u.dimension_source}</p>)}</section>}<details><summary>来源信息</summary><dl>{[['数据来源',plan?.filename],[reproduction?'来源表':'所属Excel工作表',selected.sheet],[reproduction?'来源表记录行号':'原始行号',selected.row],['导入时间',plan?.imported_at?time(plan.imported_at):'尚未确认导入'],['尺寸来源',selected.dimension_source==='synthetic'?'模拟尺寸（synthetic）':selected.dimension_source||'UNKNOWN'],['省份依据',selected.province_basis||'—'],['时间口径','UTC+08:00 · 原值保留'],['预览时间',time(plan?.previewed_at)]].map(([k,v])=><React.Fragment key={k}><dt>{k}</dt><dd>{fmt(v)}</dd></React.Fragment>)}</dl></details><details><summary>原始字段与来源值</summary><dl>{Object.entries(selected.raw).map(([k,v])=><React.Fragment key={k}><dt>{k}</dt><dd>{fmt(v)}</dd></React.Fragment>)}</dl></details></>:<div className="detail-empty"><Icon name={5} size={32}/><p>选择一条记录查看详情</p><small>支持货物编号与省份联合查询</small></div>}</div></aside>}</section>
 </>}
 {duplicate&&<div className="modal-backdrop"><section className="modal" role="dialog" aria-modal="true" aria-label="重复文件"><h2>该文件已导入</h2><p>选择使用已有数据集，或保留原数据并创建独立新版本。</p><div><button onClick={()=>save('existing')}>使用已有数据集</button><button className="primary" onClick={()=>save('new')}>创建新版本</button><button onClick={()=>setDuplicate(false)}>取消</button></div></section></div>}
 </main>:page===1?<React.Suspense fallback={<main/>}><WarehousePage planCargo={plan?.cargo} key={(plan?.dataset_id||'')+':'+contextKey+':'+dispatchRevision+':'+!!warehouseUnavailable} availabilityMessage={warehouseUnavailable} onManageData={blockedDataset?openDatasetManager:openTrash} datasetId={warehouseUnavailable?undefined:plan?.dataset_id} runId={!warehouseUnavailable&&contextKey.startsWith('RUN-')?contextKey:undefined} onStatus={setWarehouseStatus} onRun={shareRun} onDate={setWarehouseDate} navigation={route.datasetId===plan?.dataset_id&&route.eventId?{key:contextKey,eventId:route.eventId}:undefined}/></React.Suspense>:recordedPlan&&contextKey.startsWith('RUN-')&&!ledgerState&&page>=2&&!blockedDataset&&blockedRun!==contextKey?<main className="ops-page" role="status">正在读取作业档案…</main>:page===2&&ledger&&!showMethods?<><ProcessTimeline key={contextKey} model={ledger} target={route.eventId}/>{ledger.business.experiment&&<button className="ops-secondary" onClick={()=>setShowMethods(true)}>更多作业查询</button>}</>:page===2?<React.Suspense fallback={<main/>}>{showMethods&&<button className="ops-secondary" onClick={()=>setShowMethods(false)}>返回作业时间轴</button>}<EventsPage key={(plan?.dataset_id||'')+':'+contextKey} datasetId={plan?.dataset_id} requestedKey={contextKey} targetEventId={route.eventId} onRun={shareRun} onDate={setWarehouseDate} onStatus={setWarehouseStatus} onLocate={target=>navigate({page:1,datasetId:target.dataset_id,key:target.key,eventId:target.event_id})} onKey={key=>navigate({page:2,datasetId:plan?.dataset_id,key})}/></React.Suspense>:page===3&&ledger&&!showMethods?<><Results plannedOrders={plannedOrders} key={contextKey} model={ledger}/>{ledger.business.experiment&&<button className="ops-secondary" onClick={()=>setShowMethods(true)}>查看详细分析与数据检查</button>}</>:page===3?<React.Suspense fallback={<main/>}>{showMethods&&<button className="ops-secondary" onClick={()=>setShowMethods(false)}>返回经营概览</button>}<AnalysisPage key={(plan?.dataset_id||'')+':'+contextKey} datasetId={plan?.dataset_id} contextKey={contextKey} onRun={shareRun} onDate={setWarehouseDate} onStatus={setWarehouseStatus}/></React.Suspense>:page===4?<React.Suspense fallback={<main/>}><LoadingPage packagingReplay={!!ledger} recorded={ledger&&!ledger.business.experiment?ledger:undefined} requestedVehicleId={route.vehicleId} key={(plan?.dataset_id||'')+':'+contextKey} datasetId={plan?.dataset_id} contextKey={contextKey} onRun={shareRun} onDate={setWarehouseDate} onStatus={setWarehouseStatus}/></React.Suspense>:page===5?<React.Suspense fallback={<main/>}><ArchivePage plannedOrders={plannedOrders} recorded={ledger??undefined} key={(plan?.dataset_id||'')+':'+contextKey} initialSection={route.section} initialVisibility={route.visibility||'active'} datasetId={plan?.dataset_id} contextKey={contextKey} onRun={shareRun} onDate={setWarehouseDate} onStatus={setWarehouseStatus}/></React.Suspense>:<main className="blank" aria-label={pages[page]+'空白主体'}/>}
 </div></div>
}
createRoot(document.getElementById('root')!).render(<App/>);
