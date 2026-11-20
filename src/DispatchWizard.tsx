import {runResponseError} from './runManagement';
import React,{useEffect,useState,useRef} from 'react';
import './dispatch.css';
export async function dispatchApi(path:string,body?:unknown,method='POST'){
 const res=await fetch('/api/'+path,body===undefined?undefined:{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const value=await res.json();if(!res.ok)throw runResponseError(res,value);return value;
}
const names:Record<string,string>={COST_V2:'COST_V2',S1:'S1 · 规则启发式调度',COST_NATIVE:'COST · 原生成本优化（小规模）'};
const features:Record<string,string[]>={COST_V2:['独立束搜索','整票与车辆匹配','设备资源可行性检查'],S1:['订单优先级排序','利用率触发','收益筛选','到期兜底','适合快速形成可发运批次'],COST_NATIVE:['订单组合搜索','多车型方案选择','立即发运与等待比较','新增责任费用评价','适合研究动态拼单与成本优化']};
type StrategyCapability={
 strategy_id:string; available:boolean; reason?:string; strategy_version?:string;
 input_guide:{limits:Record<string,number|null>;lanes?:string[];reference_vehicle_types?:string[]};
};
type DispatchIssue={code:string;message:string};
const vehicleIssueTitles:Record<string,string>={
 VEHICLE_VOLUME_UNSUPPORTED:'车辆声明容积低于车厢几何容积',
 VEHICLE_SPEC_INVALID:'车辆规格或来源待核对',
 COST_VEHICLE_LANE:'车辆专线与服务专线不一致',
};

function InputGuide({strategy,cap}:{strategy:string;cap?:StrategyCapability}){
 const s1=strategy==='S1',v2=strategy==='COST_V2',label=v2?'COST_V2':s1?'S1':'COST';
 const guide=cap?.input_guide, limits=guide?.limits;
 return <section className="dispatch-notice dispatch-input-guide" aria-label="策略输入能力">
  <div className="dispatch-guide-heading"><b>{label} 策略输入</b>
   {v2&&<a className="button" href="/api/template?format=loading-unit-plan-v2&strategy=COST_V2" download>下载三类打包单元模板 · 六规格</a>}
   <a className="button" href={`/api/template?strategy=${strategy}`} download>下载 {label} 运行模板</a>
  </div>
  {cap?.available===false&&<p>原生能力暂不可用。{cap.reason}</p>}
  {limits&&(s1?<><p>规模上限 {limits.orders} 票 · {limits.physical_units} 件 · {limits.vehicles??'待确认'} 辆车</p>
   <p>注册专线 {guide?.lanes?.join('、')||'待原生探针确认'}<br/>
   参考车型 {guide?.reference_vehicle_types?.join('、')||'待原生探针确认'}</p></>:
   <><p>{limits.orders_per_lane_window!=null
    ?'多专线滚动 · 每专线窗口最多 '+limits.orders_per_lane_window+' 单 / '+limits.vehicles_per_lane_window+' 辆车'
    :limits.lanes+' 条专线 · 最多 '+limits.orders+' 单 / '+limits.vehicles+' 辆车'}</p>
   <p>{v2?'初始事件按时钟接入，每页 '+limits.event_page_size+' 条':'初始事件上限 '+limits.initial_events+' 条'} · 单车次反馈上限 {limits.trip_feedback_events} 条</p></>)}
  <p>{s1?'在工作簿中填写六项货物属性与仿真报价。参考计费适用于已登记的合成演示。':v2?'车辆按所属专线服务。已登记的合成计划可应用站点运营配置。':'货物和车辆使用同一专线。逐车报价、订单就绪与截止、拼单及资源填写在配置附录。'}</p>
 </section>;
}

export function PreflightIssues({issues}:{issues:DispatchIssue[]}){
 const groups=new Map<string,DispatchIssue[]>();
 const direct:DispatchIssue[]=[];
 for(const issue of issues){
  if(!Object.hasOwn(vehicleIssueTitles,issue.code)){direct.push(issue);continue}
  const group=groups.get(issue.code)??[];
  group.push(issue);
  groups.set(issue.code,group);
 }
 return <>
  {direct.length>0&&<ul className="dispatch-issue-list">{direct.map((item,index)=><li key={index}>{item.message}</li>)}</ul>}
  {[...groups].map(([code,items])=><details key={code} className="dispatch-issue-group">
   <summary>{vehicleIssueTitles[code]} · {items.length} 辆车</summary>
   <ul className="dispatch-issue-list">{items.map((item,index)=><li key={index}>{item.message}</li>)}</ul>
  </details>)}
 </>;
}

type SiteProfile={id:string;label:string;description:string;dataset_sha256?:string;input_contract?:string};

export default function DispatchWizard({onClose,onCreated,initialDatasetId,initialStrategy}:{onClose:()=>void;onCreated:(run:any)=>void;initialDatasetId?:string;initialStrategy?:string}){
 const dialog=useRef<HTMLElement>(null);
 useEffect(()=>{const prior=document.activeElement as HTMLElement;dialog.current?.querySelector<HTMLButtonElement>('button')?.focus();const key=(event:KeyboardEvent)=>{if(event.key==='Escape'){onClose();return}if(event.key!=='Tab')return;const nodes=Array.from(dialog.current?.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),a[href],summary')||[]).filter(n=>n.offsetParent!==null);const first=nodes[0],last=nodes.at(-1);if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus()}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus()}};document.addEventListener('keydown',key);return()=>{document.removeEventListener('keydown',key);prior?.focus()}},[]);
 const [choice,setChoice]=useState(initialStrategy||''),[draft,setDraft]=useState<any>(null),[datasets,setDatasets]=useState<any[]>([]),[dataset,setDataset]=useState(''),[config,setConfig]=useState<any>(null),[text,setText]=useState(''),[check,setCheck]=useState<any>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[step,setStep]=useState(0),[duplicate,setDuplicate]=useState<any>(null),[caps,setCaps]=useState<StrategyCapability[]>([]);
 const [sites,setSites]=useState<SiteProfile[]>([]),[site,setSite]=useState('');
 const [simulationConfirmed,setSimulationConfirmed]=useState(false);
 const activeDataset=datasets.find(d=>d.id===dataset);
 const packaged=activeDataset?.contract==='loading-unit-plan-v2';
 const compatibleSites=sites.filter(item=>(item.input_contract?item.input_contract===activeDataset?.contract:!packaged)&&(!item.dataset_sha256||item.dataset_sha256===activeDataset?.sha));
 const registeredSite=compatibleSites.find(item=>item.dataset_sha256&&item.dataset_sha256===activeDataset?.sha);
 const selectedSite=compatibleSites.find(item=>item.id===site);
 const canApplySite=Boolean(selectedSite&&(packaged?simulationConfirmed:activeDataset?.source_kind==='SYNTHETIC_DEMO'));
 const applyOnCheck=draft?.strategy_id==='COST_V2'&&canApplySite&&!config?.cost&&text===JSON.stringify(config,null,2);
 const activeCapability=caps.find(c=>c.strategy_id===(draft?.strategy_id||choice));
 useEffect(()=>{dispatchApi('datasets').then(setDatasets).catch(e=>setError(e.message));dispatchApi('strategies').then(setCaps).catch(e=>setError(e.message));const id=sessionStorage.getItem('showcase.dispatch.draft');if(id)dispatchApi('run-drafts/'+id).then(d=>{if(d.run_id){sessionStorage.removeItem('showcase.dispatch.draft');return}applyDraft(d);setStep(1)}).catch(()=>sessionStorage.removeItem('showcase.dispatch.draft'))},[]);
 useEffect(()=>{
  dispatchApi('cost-v2/site-profiles').then((profiles:SiteProfile[])=>{
   setSites(profiles);
  }).catch(()=>{setSites([])});
 },[]);
 useEffect(()=>{
  setSimulationConfirmed(false);
  const matching=sites.find(item=>item.input_contract===activeDataset?.contract&&item.input_contract)||sites.find(item=>item.dataset_sha256===activeDataset?.sha&&item.dataset_sha256);
  setSite(current=>matching?.id||(sites.some(item=>item.id===current&&!item.dataset_sha256)?current:''));
 },[activeDataset?.sha,sites]);
 async function applySiteAndCheck(){
  applyDraft(await dispatchApi('run-drafts/'+draft.id+'/site-profile',{profile_id:site,simulation_confirmed:simulationConfirmed}));
  await checkDraft();
 }
 async function useSite(){await action(applySiteAndCheck)}
 function applyDraft(d:any){setDraft(d);setChoice(d.strategy_id);setDataset(d.dataset_id||'');setConfig(d.config);setText(d.config.cost?.site_profile?'':JSON.stringify(d.config,null,2));setCheck(null)}
 async function action(f:()=>Promise<void>){setBusy(true);setError('');try{await f()}catch(e){setError(String(e))}finally{setBusy(false)}}
 async function next(){await action(async()=>{let d=await dispatchApi('run-drafts',{strategy_id:choice});if(initialDatasetId)d=await dispatchApi('run-drafts/'+d.id,{dataset_id:initialDatasetId},'PATCH');sessionStorage.setItem('showcase.dispatch.draft',d.id);applyDraft(d);setStep(1)})}
 async function switchToV2(){await action(async()=>{
  const d=await dispatchApi('run-drafts',{strategy_id:'COST_V2'});
  const bound=await dispatchApi('run-drafts/'+d.id,{dataset_id:dataset},'PATCH');
  sessionStorage.setItem('showcase.dispatch.draft',bound.id);applyDraft(bound);setStep(1);
 })}
 async function bind(id:string){await action(async()=>{applyDraft(await dispatchApi('run-drafts/'+draft.id,{dataset_id:id},'PATCH'))})}
 async function importFile(file:File){await action(async()=>{const base64=await new Promise<string>((ok,no)=>{const r=new FileReader();r.onload=()=>ok(String(r.result).split(',')[1]);r.onerror=no;r.readAsDataURL(file)});const body={filename:file.name,base64};const p=await dispatchApi('preview',body);if(p.duplicates?.length){setDuplicate(body);return}await saveImport(body)})}
 async function saveImport(body:any,choice?:string){const p=await dispatchApi('import',{...body,choice});setDatasets(await dispatchApi('datasets'));applyDraft(await dispatchApi('run-drafts/'+draft.id,{dataset_id:p.dataset_id},'PATCH'));setDuplicate(null)}
 async function usePreset(){await action(async()=>applyDraft(await dispatchApi('run-drafts/'+draft.id+'/preset',{})))}
 async function checkDraft(){setCheck(await dispatchApi('run-drafts/'+draft.id+'/preflight',{}));setStep(2)}
 async function validate(){await action(async()=>{
  setCheck(null);
  if(applyOnCheck){await applySiteAndCheck();return}
  if(!config.cost?.site_profile){
   let c;try{c=JSON.parse(text)}catch{throw new Error('运行配置附录须为有效 JSON。请检查括号、引号和逗号。')}
   applyDraft(await dispatchApi('run-drafts/'+draft.id,{config:c},'PATCH'));
  }
  await checkDraft();
 })}
 async function create(){await action(async()=>{const run=await dispatchApi('runs',{draft_id:draft.id});sessionStorage.removeItem('showcase.dispatch.draft');onCreated(run)})}
 function updateConfig(c:any){setConfig(c);setText(JSON.stringify(c,null,2));setCheck(null)}
 return <div className="dispatch-backdrop"><section ref={dialog} className="dispatch-wizard" role="dialog" aria-modal="true" aria-label="新建调度运行"><header><div><h2>新建调度运行</h2><p>选择策略 → 导入计划 → 配置与检查 → 冻结运行</p></div><button aria-label="关闭新建运行" onClick={onClose}>×</button></header>
 {error&&<p role="alert" className="dispatch-error">{error}</p>}
 {step===0?<><div className="strategy-grid">{['S1','COST_NATIVE','COST_V2'].map(id=><button key={id} className={'strategy-card '+(choice===id?'selected':'')} onClick={()=>setChoice(id)} aria-pressed={choice===id} disabled={!!draft}><strong>{names[id]}</strong><ul>{features[id].map(f=><li key={f}>{f}</li>)}</ul>{caps.find(c=>c.strategy_id===id)?.available===false&&<small>当前能力检查：{caps.find(c=>c.strategy_id===id)?.reason}</small>}</button>)}</div>{draft&&<p>本草稿策略已锁定。运行其他策略请新建草稿。</p>}<footer>{draft?<button onClick={()=>setStep(1)}>返回当前草稿</button>:<button className="primary" disabled={!choice||busy} onClick={next}>继续</button>}</footer></>:<>
 <div className="dispatch-strategy"><strong>{names[draft.strategy_id]}</strong><span>策略已锁定</span><button onClick={()=>setStep(0)}>查看策略</button><button onClick={()=>{sessionStorage.removeItem('showcase.dispatch.draft');setDraft(null);setChoice('');setStep(0);setCheck(null)}}>新建其他运行</button></div>
 <InputGuide strategy={draft.strategy_id} cap={activeCapability}/>
 <label className="dispatch-field">数据集<select aria-label="运行数据集" value={dataset} onChange={e=>bind(e.target.value)} disabled={busy}><option value="">请选择已保存数据集</option>{datasets.map(d=><option key={d.id} value={d.id}>[{d.source_label}] {d.filename} · v{d.version} · {d.id.slice(-4)}</option>)}</select></label>
 {activeDataset&&<div className="dispatch-source" aria-label="运行数据来源">
  <b>{activeDataset.source_label} · v{activeDataset.version}</b><span>{activeDataset.source_description}</span>
  <details><summary>查看数据集与策略版本</summary><dl>
   <dt>文件</dt><dd>{activeDataset.filename}</dd><dt>数据集编号</dt><dd>{activeDataset.id}</dd>
   <dt>文件 SHA-256</dt><dd>{activeDataset.sha}</dd>
   <dt>策略版本</dt><dd>{check?.identity?.strategy_version||activeCapability?.strategy_version||'待确认'}</dd>
  </dl></details>
 </div>}
 {registeredSite&&activeDataset?.source_kind==='SYNTHETIC_DEMO'&&draft.strategy_id!=='COST_V2'&&caps.some(c=>c.strategy_id==='COST_V2'&&c.available)&&
  <div className="dispatch-notice"><p>此数据集有匹配的 COST_V2 站点配置，可按原计划运行多专线仿真。</p>
   <button disabled={busy} onClick={switchToV2}>新建 COST_V2 运行</button></div>}
 <label className="dispatch-upload">导入新的双Sheet计划<input aria-label="运行导入Excel" type="file" accept=".xlsx" disabled={busy} onChange={e=>{const file=e.target.files?.[0];if(file)importFile(file);e.target.value=''}}/></label>
 {duplicate&&<div className="dispatch-notice">该文件已导入。<button onClick={()=>action(()=>saveImport(duplicate,'existing'))}>使用已有数据集（回收站数据需先恢复）</button><button onClick={()=>action(()=>saveImport(duplicate,'new'))}>创建数据集新版本</button></div>}
 {config&&<>
 {draft.strategy_id==='S1'?<label className="dispatch-confirm"><input type="checkbox" disabled={busy||activeDataset?.source_kind!=='SYNTHETIC_DEMO'} checked={activeDataset?.source_kind==='SYNTHETIC_DEMO'&&config.options?.reference_economics_confirmed===true} onChange={e=>updateConfig({...config,options:{...config.options,reference_economics_confirmed:e.target.checked}})}/>合成计划使用原系统参考计费参数</label>:draft.strategy_id==='COST_V2'?<div className="dispatch-notice">
 {packaged&&<label className="dispatch-confirm"><input type="checkbox" checked={simulationConfirmed} onChange={e=>{setSimulationConfirmed(e.target.checked);setCheck(null)}}/>确认六规格及承压为仿真假设；一名辅助员，10秒/单元复核、60秒/车固定，人工60元/小时（只计作业时间），逐车900元仿真报价。</label>}
 <label className="dispatch-field">站点运营配置<select aria-label="站点运营配置" value={site} onChange={e=>{setSite(e.target.value);setCheck(null)}} disabled={busy}>
 <option value="">请选择站点配置</option>{compatibleSites.map(item=><option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
 {canApplySite&&!applyOnCheck&&config.cost?.site_profile?.id!==site&&<button disabled={busy} onClick={useSite}>应用所选站点配置并检查</button>}
 <p>{config.cost?.site_profile?'已应用 '+(config.cost.site_profile.label||'三类打包单元仿真'):selectedSite?.description}</p>
 {config.cost?.manual_hold_orders&&<p>特殊装载要求待人工确认 {Object.keys(config.cost.manual_hold_orders).length.toLocaleString()} 票，保留库存并排除出自动装车。</p>}
 </div>:<div className="dispatch-notice"><button disabled={activeDataset?.source_kind!=='SYNTHETIC_DEMO'||busy} onClick={usePreset}>使用合成演示预设</button><p>已登记的合成演示可使用到场即就绪的直发预设。其他数据集请填写已确认的配置。</p></div>}
 {draft.strategy_id==='S1'?<div className="dispatch-parameters">{[['load_seconds','每件装载时长（秒）'],['departure_seconds','离场处理时长（秒）'],['horizon_seconds','到场后服务尾部（秒）']].map(([field,label])=><label key={field}>{label}<input aria-label={label} type="number" min={1} max={172800} disabled={busy} value={config.options?.[field]??''} onChange={e=>updateConfig({...config,options:{...config.options,[field]:Number(e.target.value)}})}/></label>)}</div>:config.cost?.profile&&<div className="dispatch-parameters">
  <label>等待费率（元／车小时）<input type="number" min={0} step={0.01} disabled={busy||!!config.cost?.site_profile}
   value={config.cost.profile.wait_rate_cents_per_hour==null?'':config.cost.profile.wait_rate_cents_per_hour/100}
   onChange={e=>updateConfig({...config,cost:{...config.cost,profile:{...config.cost.profile,
    wait_rate_cents_per_hour:e.target.value===''?null:Math.round(e.target.valueAsNumber*100)}}})}/></label>
  <label>免费等待（秒）<input type="number" min={0} disabled={busy||!!config.cost?.site_profile}
   value={config.cost.profile.free_wait_seconds??''}
   onChange={e=>updateConfig({...config,cost:{...config.cost,profile:{...config.cost.profile,
    free_wait_seconds:e.target.value===''?null:e.target.valueAsNumber}}})}/></label>
  <p>就绪规则 {config.cost.readiness_rule||'逐单提供'}<br/>费用范围为新增接受车次的责任费用</p>
 </div>}
 {!config.cost?.site_profile&&<details><summary>高级运行配置附录</summary><label className="dispatch-field">费用、期限及资源契约<textarea aria-label="运行配置附录" rows={11} disabled={busy} value={text} spellCheck={false} onChange={e=>{setText(e.target.value);setCheck(null)}}/></label></details>}
 <p className="dispatch-help">运行前检查时保存草稿配置；冻结后修改参数需新建运行。</p>
 </>}
 {check&&<section className={'dispatch-check '+(check.available?'passed':'')} aria-label="运行前检查结果">
  <div role="status"><b>{check.available?'运行前检查通过':'运行前检查阻断'}</b>
   <p>{check.orders??'—'} 个订单 · {check.cargo_records??'—'} 条货物 · {check.physical_units??'—'} 件 · {check.vehicles??'—'} 辆车</p>
  </div>
  <PreflightIssues issues={check.issues??[]}/>
 </section>}
 <footer><button disabled={!dataset||busy||(packaged&&!simulationConfirmed)} onClick={validate}>{applyOnCheck?'应用站点配置并检查':'运行前检查'}</button><button className="primary" disabled={!check?.available||busy||(packaged&&!simulationConfirmed)} onClick={create}>冻结并创建运行</button></footer>
 </>}
 {busy&&<p role="status">正在处理…</p>}
 </section></div>;
}

export function DispatchRunPanel({runId,hidden,closeButtonRef,onClose,onReady,onNewRun}:{runId:string;hidden:boolean;closeButtonRef:React.Ref<HTMLButtonElement>;onClose:()=>void;onReady:()=>void;onNewRun:()=>void}){
 const [run,setRun]=useState<any>(null),[error,setError]=useState('');
 useEffect(()=>{setRun(null);setError('');if(!runId)return;let alive=true;let timer:ReturnType<typeof setTimeout>;let last='';async function refresh(){try{const r=await dispatchApi('runs/'+runId);if(!alive)return;setRun(r);if(last&&['排队中','计算中'].includes(last)&&!['排队中','计算中'].includes(r.status))onReady();last=r.status;if(['排队中','计算中'].includes(r.status))timer=setTimeout(refresh,1000)}catch(e){if(alive)setError(String(e))}}refresh();return()=>{alive=false;clearTimeout(timer)}},[runId]);
 if(!run?.managed)return null;
 return <section id="dispatch-run-panel" className="dispatch-run-panel" aria-label="运行详情" hidden={hidden}><button type="button" ref={closeButtonRef} className="dispatch-run-panel-close" aria-label="关闭运行详情" title="关闭运行详情" onClick={onClose}>×</button><div className="dispatch-run-summary"><b>{names[run.strategy_id]}</b><span>运行：{run.display_name?run.display_name+' · ':''}{run.id}</span><strong>计算状态：{run.status}</strong><span>实际策略：{run.actual_strategy||'尚未执行'}</span></div><DispatchProgress run={run}/>{run.result_summary?.shift&&<p>已发运 {run.result_summary.shift.departed_orders} 票 / {run.result_summary.shift.departed_pieces} 件 · 待发 {run.result_summary.shift.pending_orders} 票 · 离场 {run.result_summary.shift.departed_vehicles} / {run.result_summary.shift.arrived_vehicles} 辆</p>}{run.status==='未开始'&&<button onClick={onNewRun}>新建调度运行</button>}{['COST_NATIVE','COST_V2'].includes(run.strategy_id)&&run.result_summary&&<p>已保存{run.result_summary.decisions}次决策与复核 · 装载位置{run.result_summary.placements}个 · 新增车次责任费用：{run.result_summary.costs?.actual_payable_cents==null?'未提供':(run.result_summary.costs.actual_payable_cents/100).toLocaleString('zh-CN')+' 元'}</p>}{run.result_summary?.manual_seconds!=null&&<p>共享人工辅助：{run.result_summary.manual_seconds}秒 · {(run.result_summary.manual_cost_cents/100).toFixed(2)}元（仿真工序，已计入费用）</p>}{(error||run.error)&&<p role="alert">{error||run.error}</p>}</section>
}

function DispatchProgress({run}:{run:any}){
 // The current backend can stay up while its progress observer is deployed.
 // Older responses still provide truthful job state and timestamps.
 const stages=['检查输入','策略计算','生成回放','保存结果'];
 const ok=run.status==='完成'||run.status==='已收班';
 const completed=ok?4:run.status==='计算中'?1:0;
 const p=run.progress||{stages,completed_steps:completed,current_step:Math.min(completed+1,4),active:run.status==='计算中',message:run.status==='已收班'?'仿真已收班，发运与积压结果已保存':ok?'计算完成，结果已保存':run.status==='计算中'?'正在处理调度任务':run.status==='排队中'?'等待可用计算资源':run.status==='未开始'?'等待启动':run.status};
 const done=p.completed_steps,stopped=['失败','已中断','阻断','部分完成'].includes(run.status);
 const end=run.completed_at?Date.parse(run.completed_at):Date.now(),start=run.started_at?Date.parse(run.started_at):end;
 const elapsed=Math.max(0,Math.floor((end-start)/1000)),duration=elapsed>=60?`${Math.floor(elapsed/60)}分${elapsed%60}秒`:`${elapsed}秒`;
 return <div className={'dispatch-progress '+(ok?'complete':stopped?'stopped':'')}>
  <div className="dispatch-progress-caption"><strong>{ok?'全部步骤已完成':`步骤 ${p.current_step} / ${p.stages.length}`} · {p.message}</strong>{run.started_at&&<span>{p.active?'已用时':'用时'} {duration}</span>}</div>
  <div className="dispatch-progress-track" role="progressbar" aria-label="调度计算进度" aria-valuemin={0} aria-valuemax={p.stages.length} aria-valuenow={done} aria-valuetext={p.message}>
   <span className="dispatch-progress-fill" style={{width:done/p.stages.length*100+'%'}}/>
   {p.active&&<span className="dispatch-progress-current" style={{left:done/p.stages.length*100+'%',width:100/p.stages.length+'%'}}/>}
  </div>
  <ol className="dispatch-progress-steps">{p.stages.map((label:string,i:number)=><li key={label} className={i<done?'done':p.active&&i===done?'current':''}><span>{i<done?'✓':i+1}</span>{label}</li>)}</ol>
 </div>
}
