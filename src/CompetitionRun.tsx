import './competition.css';
import React,{useEffect,useRef,useState} from 'react';
import {dispatchApi} from './DispatchWizard';

type Dataset={id:string;filename:string;version:number};
type MarketTariff={version:string;origin:string;basis:string;quotes_cents:Record<string,Record<string,number>>;yuan_per_km:Record<string,string>};
type Pending={market_tariff?:MarketTariff;geometry_contract?:string;new_task?:{fleet_scenario?:string;strategy:string;dispatch_rule:string;name:string};dispatch_rule?:string;state:'idle'|'running'|'ready'|'failed'|'saved';id?:string;dataset_id?:string;filename?:string;strategy?:string;error?:string;summary?:{tariff_version?:string;vehicle_types_used?:Record<string,number>;resource_profile?:string;orders:number;shipped:number;trips:number;cost_cents:number;pending:number;receipt_cents?:number;contribution_cents?:number;volume_pct?:number|null;weight_pct?:number|null;blocking_pairs?:number;loss_trips?:number}};
type Props={initialDatasetId?:string;onClose:()=>void;onCreated:(r:{id:string;dataset_id:string})=>void};
export default function CompetitionRun({initialDatasetId,onClose,onCreated}:Props){
 const [datasets,setDatasets]=useState<Dataset[]>([]),[dataset,setDataset]=useState(''),[job,setJob]=useState<Pending|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[name,setName]=useState('');
 const panel=useRef<HTMLDialogElement>(null),serial=useRef(0),inFlight=useRef(false);
 async function catalog(preferred?:string){const rows:Dataset[]=await dispatchApi('competition/datasets');setDatasets(rows);setDataset(current=>rows.find(r=>r.id===(preferred||current))?.id||rows[0]?.id||'')}
 async function refresh(){const version=++serial.current;const state:Pending=await dispatchApi('competition/state');if(serial.current===version)setJob(state)}
 useEffect(()=>{const d=panel.current;d?.showModal();catalog(initialDatasetId).catch(e=>setError(String(e)));refresh().catch(e=>setError(String(e)));
  const timer=setInterval(()=>{if(!inFlight.current)refresh().catch(e=>setError(String(e)))},1200);
  return()=>{clearInterval(timer);serial.current++;d?.close()}},[]);
 async function act(fn:()=>Promise<void>){if(inFlight.current)return;inFlight.current=true;serial.current++;setBusy(true);setError('');try{await fn()}catch(e){setError(e instanceof Error?e.message:String(e))}finally{try{await refresh()}catch(e){setError(String(e))}inFlight.current=false;setBusy(false)}}
 async function upload(file:File){
  const base64=await new Promise<string>((ok,no)=>{const r=new FileReader();r.onerror=no;r.onload=()=>ok(String(r.result).split(',')[1]);r.readAsDataURL(file)});
  const data=await dispatchApi('competition/import',{filename:file.name,base64});await catalog(data.dataset_id)
 }
 const working=job?.state==='running',ready=job?.state==='ready',locked=working||ready;
 const profile=job?.geometry_contract==='competition-orders-v3'&&job.market_tariff&&job.new_task?.fleet_scenario==='UNLIMITED_SOCIAL'?job.new_task:undefined;
 const legacy=locked&&profile&&(job.strategy!==profile.strategy||job.dispatch_rule!==profile.dispatch_rule||(ready&&job.summary?.tariff_version!==job.market_tariff?.version));
 const description=legacy?'先前计算的任务':profile?.name;
 const active=locked?job.dataset_id:dataset;
 return <dialog ref={panel} className="competition-dialog" onCancel={onClose} aria-labelledby="competition-title"><header><div><h2 id="competition-title">新建任务</h2><p>{description}</p></div><button onClick={onClose} aria-label="关闭新建任务">×</button></header>
 <fieldset disabled={busy||locked}><legend>订单数据集</legend><div className="competition-source"><select aria-label="订单数据集" value={active||''} onChange={e=>setDataset(e.target.value)}><option value="">选择已导入的订单</option>{datasets.map(d=><option key={d.id} value={d.id}>{d.filename} · v{d.version}</option>)}</select>
 <button onClick={()=>act(async()=>{const d=await dispatchApi('competition/sample',{});await catalog(d.dataset_id)})}>使用构造示例</button>
 <label className="competition-upload">导入订单<input aria-label="导入订单文件" type="file" accept=".xlsx" onChange={e=>{const f=e.target.files?.[0];if(f)act(()=>upload(f));e.target.value=''}}/></label></div>
 <a href="/api/competition/template" download>下载单表订单模板</a> · 每行一个装载单元，选择包装类型并填写含包装的外长、宽、高和毛重。同票填同一订单号，整票收入填一次。</fieldset>
 {profile&&!legacy&&<p className="competition-config">按同线整票配货。重量或体积达到 50%，且整票收入合计扣除所选车型车费和车辆等待费后达到 3,000 元，可提前开装。最老一票入库满 20 小时可按时效开装。</p>}
 {profile&&!legacy&&job?.market_tariff&&<details className="competition-tariff"><summary>四种车型 · {job.market_tariff.origin}始发整车仿真报价</summary>
  <table><caption>单程车费（元/趟）</caption><thead><tr><th>目的地</th>{Object.keys(job.market_tariff.yuan_per_km).map(type=><th key={type}>{type}</th>)}</tr></thead>
  <tbody>{Object.entries(job.market_tariff.quotes_cents).map(([lane,offers])=><tr key={lane}><th scope="row">{lane}</th>{Object.keys(job.market_tariff!.yuan_per_km).map(type=><td key={type}>{(offers[type]/100).toLocaleString()}</td>)}</tr>)}</tbody></table><p>{job.market_tariff.basis}</p></details>}
 {job&&!profile&&!locked&&<p role="status">服务正在更新，请稍后再开始配载。</p>}
 {working&&<>
  <div className="competition-progress" role="progressbar" aria-label="调度计算进度"/>
  <p role="status">正在计算配载方案，完成后可保存至作业档案。</p>
 </>}
 {job?.state==='failed'&&<p role="alert">{job.error}</p>}{error&&<p role="alert">{error}</p>}
 {ready&&job.summary&&<section className="competition-result"><h3>配载完成</h3><p>{job.summary.orders} 票订单 · 已发 {job.summary.shipped} 票 · 待发 {job.summary.pending} 票 · {job.summary.trips} 车次 · 可计量费用 {(job.summary.cost_cents/100).toLocaleString()} 元{job.summary.blocking_pairs!=null&&` · 已发车次卸货遮挡 ${job.summary.blocking_pairs} 对`}</p>{job.summary.vehicle_types_used&&<p>实际发车 · {Object.entries(job.summary.vehicle_types_used).filter(([,count])=>count>0).map(([type,count])=>type+" "+count+" 趟").join("，")||"0 趟"}</p>}{job.summary.receipt_cents!==undefined&&<p>已发订单运费 {(job.summary.receipt_cents/100).toLocaleString()} 元 · 扣运输及等待费后贡献 {((job.summary.contribution_cents??0)/100).toLocaleString()} 元 · 负贡献 {job.summary.loss_trips} 车次{job.summary.volume_pct!=null&&` · 平均体积装载率 ${job.summary.volume_pct.toFixed(2)}%`}</p>}<label>档案名称<input maxLength={80} placeholder="留空使用默认任务名称" value={name} onChange={e=>setName(e.target.value)}/></label></section>}
 <footer>{ready?<><button disabled={busy} onClick={()=>act(async()=>{if(window.confirm('放弃这次未保存的计算结果？'))await dispatchApi('competition/discard',{id:job.id})})}>放弃本次结果</button><button className="primary" disabled={busy} onClick={()=>act(async()=>onCreated(await dispatchApi('competition/save',{id:job.id,name})))}>保存到作业档案</button></>:<button className="primary" disabled={!profile||busy||working||!dataset} onClick={()=>act(async()=>{setName('');setJob(await dispatchApi('competition/start',{dataset_id:dataset,request_id:crypto.randomUUID()}))})}>开始配载</button>}</footer></dialog>
}
