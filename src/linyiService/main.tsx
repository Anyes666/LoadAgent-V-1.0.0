import {Component, useState, type ReactNode} from 'react'
import {createRoot} from 'react-dom/client'
import {type Study,type Arm,qty} from './model'
import {type Input,checkStudy,evaluate,initial} from './settle'
import './main.css'
import {Overview} from './Overview'
import {Cargo} from './Cargo'
import {Floor} from './Floor'
import {Truck} from './Truck'
import {Balance} from './Balance'
import {Journey} from './Journey'

const tabs=[
  ['overview','经营总览','M3 4h7v6H3z M14 4h7v10h-7z M3 14h7v6H3z M14 18h7v2h-7z'],
  ['cargo','货物分流','M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5'],
  ['floor','仓内作业','M3 21V8l9-5 9 5v13z M7 21V11h10v10 M7 15h10 M7 18h10'],
  ['truck','装车过程','M2 6h13v11H8m-5 0H2V6m13 3h4l3 5v3h-2m-5 0h1m-8 1a2 2 0 1 1-4 0a2 2 0 0 1 4 0m12 0a2 2 0 1 1-4 0a2 2 0 0 1 4 0'],
  ['ledger','逐车核算','M5 3h14v18H5z M8 7h8m-8 5h1m3 0h1m3 0h.3 M8 16h1m3 0h1m3 0h.3']
]
function Brand(){
  return <div className="sv-brand" aria-label="LoadAgent">
    <svg width="36" height="36" viewBox="0 0 40 40" aria-hidden="true">
      <path d="M20 1 38 11 20 21 2 11Z" fill="#079184"/><path d="M2 14 18 23V39L2 30Z" fill="#123953"/>
      <path d="M38 14 22 23V39L38 30Z" fill="#00746E"/><path d="M11 19v7l7 4" stroke="#fff" strokeWidth="3"/>
      <path d="M13 8 15 8v7l7 4" stroke="#f2faf8" strokeWidth="2.5" fill="none"/>
    </svg>
    <strong>Load<span>Agent</span></strong>
  </div>
}
function exportRows(a:Arm,x:Input){
  const matrix=[['情景','研究车次','目的点','票数','件数','经营方','车费试算_元','运费口径','收入_元','人时_秒','最低转入_元','最高转入_元','可承受车费_元','名义投影','扫码后整车按时','联合条件','实际放行']]
  const val=(n:number|null)=>(n==null?'':(n/100).toFixed(2))
  const yes=(v:boolean)=>v?'是':'否'
  for(const v of a.trips){
    const r=evaluate(v,x)
    matrix.push([a.name,v.id,v.stop,String(v.orders.length),String(v.units.reduce((s,k)=>s+a.units[k].pieces,0)),
      r.owner,val(x.price),x.mode==='netFreightFen'?'净运费代理':'合计运费',val(r.pool),String(v.account.staffS),
      val(r.feasible?r.start:null),val(r.feasible?r.cap:null),val(r.maxPrice),yes(v.projection.centered),yes(v.timeS),yes(r.joint),'禁止'])
  }
  const csv=matrix.map(row=>row.map(c=>'"'+c.replaceAll('"','""')+'"').join(',')).join('\r\n')
  const link=document.createElement('a')
  link.download='承运试算_'+a.id+'_'+x.mode+'_'+x.price+'分_'+x.owner+'.csv'
  link.href=URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}))
  document.body.append(link);link.click();link.remove()
  setTimeout(()=>URL.revokeObjectURL(link.href),5000)
}
function firstTicket(arm:Arm,study:Study){
  return (arm.orders.find(o=>o.kind==='NEW'&&o.unitIds.length>1)||arm.orders.find(o=>study.items[o.id].group!=='OUTSIDE'))!.id
}
function defaultTrip(a:Arm) {
  const pool=a.trips.filter(v=>v.mixed&&v.timeS&&v.projection.centered)
  return (pool.length?pool:a.trips).reduce((x,y)=>x.units.length>=y.units.length?x:y).id
}
function App({study}:{study:Study}){
  const [page,setPage]=useState('overview')
  const [scenario,pick]=useState('CHECK'),arm=study.arms[scenario]
  const [ticket,select]=useState(()=>firstTicket(arm,study)),[car,choose]=useState(()=>defaultTrip(arm))
  const [focus,pin]=useState<string>()
  const [x,set]=useState<Input>(initial),[epoch,change]=useState(0)
  const trip=arm.trips.find(v=>v.id===car)??arm.trips[0]
  function navigate(id:string){
    setPage(id);window.scrollTo(0,0)
  }
  function switchCase(key:string){
    const next=study.arms[key]
    pick(key);choose(defaultTrip(next));set(initial);pin(undefined)
    if(page!=='cargo') select(firstTicket(next,study))
  }
  function showExample(){
    const example={mode:'freightFen',owner:'A',price:study.quotes.low} as const
    const target=study.arms.CHECK.trips.find(t=>t.mixed&&evaluate(t,example).joint)
    if(!target)throw Error('边界样例不可用')
    pick('CHECK');set(example);choose(target.id);change(n=>n+1);navigate('ledger')
  }
  function trace(id:string){select(id);navigate('cargo')}
  function openTrip(id:string){pin(page==='cargo'?ticket:undefined);choose(id);navigate('truck')}
  const active=tabs.find(t=>t[0]===page)!
  const labels:Record<string,string>={overview:'临沂零担承运与结算',cargo:'货物分流与逐票复核',floor:'仓内作业与资源等待',truck:'车厢落位与设备交接',ledger:'逐车经营与舱位结算'}
  return <>
    <header className="sv-top"><div className="sv-container">
      <Brand/>
      <nav aria-label="研究视图">{tabs.map(([id,name,d])=><button key={id} data-page={id}
        aria-current={active[0]===id?'page':undefined} onClick={()=>navigate(id)}>
        <svg width="19" height="19" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" fill="none" aria-hidden="true">
          <path d={d}/></svg>{name}</button>)}</nav>
      <button className="sv-primary" data-export onClick={()=>exportRows(arm,page==='ledger'?x:initial)}>
        <svg width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.9" fill="none" aria-hidden="true"><path d="M12 3v13m-5-5 5 5 5-5M4 15v6h16v-6"/></svg>
        {page==='ledger'?'导出当前试算':'导出基准车账'}</button>
    </div></header>
    <main className="sv-container" data-ready={study.version} data-arm={arm.id} data-current={page}>
      <div className="sv-title"><div>
        <div className="sv-overline"><span>临沂中心仓</span>　2026 年 4 月 1 日　·　1,399 票　·　北京时间</div>
        <h1>{labels[page]}</h1>
      </div>
      <div className="sv-options">
        <span className="sv-seal"><svg viewBox="0 0 24 24" width="17" height="17" stroke="currentColor" strokeWidth="1.8" fill="none" aria-hidden="true"><path d="M12 2 3 6v5q1 7 9 11 8-4 9-11V6zM8 12l3 3 5-6"/></svg>AnyLogic 8.9.10 已复核</span>
        <label className="sv-scenario"><span>情景</span><select aria-label="模拟情景" data-scenario value={scenario} onChange={e=>switchCase(e.target.value)}>
          {Object.values(study.arms).map(a=><option value={a.id} key={a.id}>{a.name} · {a.id}</option>)}
        </select></label>
      </div></div>
      {page==='overview'&&<Overview arm={arm} study={study} choose={switchCase} route={page=>{if(page==='ledger')set(initial);navigate(page)}} sample={showExample}/>}
      {page==='cargo'&&<Cargo key={scenario} study={study} arm={arm} id={ticket} select={select} openTrip={openTrip}/>}
      {page==='floor'&&<Floor key={scenario} arm={arm} trace={trace} openTrip={openTrip}/>}
      {page==='truck'&&<div className="sv-stack"><Truck focus={focus} key={scenario+trip.id} arm={arm} trip={trip} trace={trace} balance={()=>navigate('ledger')} choose={choose}/>
       <Journey arm={arm} v={trip} trace={trace}/></div>}
      {page==='ledger'&&<Balance key={scenario+'-'+epoch} study={study} arm={arm} trip={trip} choose={choose}
         truck={()=>navigate('truck')} config={x} configure={set} sample={showExample}/>}
      <footer className="sv-footer"><span>研究仿真 · {study.version}　装具、时钟和费用含工程假设，禁止用于实际放行</span>
        <span>8 个新情景 · 1 个复现对照 · {qty(study.receipt.totalOps)} 次新情景作业</span></footer>
    </main>
  </>
}
function Failure(){return <main className="sv-container sv-error" role="alert"><h1>无法核验仿真账本</h1><p>请使用受控交付目录中的完整文件，在支持解压和本地校验的浏览器中打开。</p></main>}
class Boundary extends Component<{children:ReactNode},{failed:boolean}>{
  state={failed:false}
  static getDerivedStateFromError(){return {failed:true}}
  render(){return this.state.failed?<Failure/>:this.props.children}
}
async function init(){
  const host=createRoot(document.getElementById('root')!)
  try{
    const el=document.querySelector<HTMLScriptElement>('#bundle')!
    const encoded=atob(el.textContent!.trim())
    const byte=new Uint8Array(encoded.length)
    for(let i=0;i<byte.length;i++)byte[i]=encoded.charCodeAt(i)
    const stream=new Blob([byte]).stream().pipeThrough(new DecompressionStream('gzip'))
    const raw=await new Response(stream).arrayBuffer()
    const fingerprint=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',raw)),n=>n.toString(16).padStart(2,'0')).join('')
    if(fingerprint!==el.dataset.sha)throw Error('数据校验未通过')
    const study=JSON.parse(new TextDecoder().decode(raw)) as Study
    checkStudy(study)
    host.render(<Boundary><App study={study}/></Boundary>)
  }catch{host.render(<Failure/>)}
}
void init()
