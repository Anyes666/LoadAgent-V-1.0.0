import React,{useMemo,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Icon,type Glyph} from '../linyiAutomation/Icons'
import {Motion,firstUnit} from './Motion'
import {Floor} from './Floor'
import {Bills} from './Bills'
import {Trips} from './Trips'
import {Comparison} from './Comparison'
import {index,type Data,type Tab,type Nav} from './types'
import {scenarioDetail} from './words'
import './style.css'

const tabs:[Tab,string,Glyph][]=[
 ['现场','设备回放','cube'],['仓内','整仓进度','layers'],['运单','运单追溯','list'],['车次','车次核算','truck'],['情景','情景对照','chart']
]
function App({data}:{data:Data}){
  const [sid,choose]=useState('BASE')
  const s=data.model.scenarios.find(v=>v.id===sid)!
  const [page,show]=useState<Tab>('现场')
  const [article,select]=useState(''),[focus,target]=useState<string|undefined>()
  const [bill,order]=useState(''),[truck,move]=useState(''),[instant,time]=useState(86400)
  const ix=useMemo(()=>index(data,s),[data,s])
  const go=(v:Tab)=>{show(v);window.scrollTo(0,0)}
  const nav:Nav={tab:go,bill:id=>{order(id);go('运单')},trip:id=>{move(id);go('车次')},
    unit:(id,op)=>{select(id);target(op);go('现场')},floor:t=>{time(t);go('仓内')},
    scene:id=>{choose(id);select('');target(undefined);move('');time(86400)}}
  const m=ix.a.summary
  return <div className="warehouse-app" data-scenario={s.id}>
    <header>
      <div className="header-inner">
        <div className="brand"><svg viewBox="0 0 48 48" width="38" height="38" aria-hidden="true">
          <path fill="#088678" d="M24 2 45 13 24 24 3 13Z"/><path fill="#1e4053" d="M45 17 26 27V46L45 36Z"/>
          <path fill="#00615e" d="M3 17 11 21V32L17 35V24L22 27V46L3 36Z"/><path fill="#fff" d="M15 6 36 17 31 20 10 9Z"/>
        </svg><span>Load<span>Agent</span></span></div>
        <nav aria-label="仿真视图">{tabs.map(([k,title,icon])=>
          <button key={k} aria-current={page===k?'page':undefined} onClick={()=>go(k)}><Icon name={icon} size={18}/>{title}</button>)}</nav>
        <div className="scenario" title={scenarioDetail[sid]}><Icon name="layers"/><select aria-label="切换情景" value={s.id} onChange={e=>nav.scene(e.target.value)}>
          {data.model.scenarios.map(v=><option key={v.id} value={v.id}>{v.name}</option>)}
        </select></div>
      </div>
    </header>
    <main>
      <div className="trail"><b>临沂仓配仿真</b><i/>2026 年 4 月 1 日<span>·</span> 12 线 25 个候选点
        <div className="total">全程　<strong>{m.orders.toLocaleString('zh-CN')}</strong> 票　模拟离场 <strong>{m.shipping.n}</strong>　留置 <strong>{m.held.n.toLocaleString('zh-CN')}</strong></div>
      </div>
      {page==='现场'&&<Motion ix={ix} nav={nav} want={article||firstUnit(ix).id} action={focus} key={sid+article+focus}/>}
      {page==='仓内'&&<Floor ix={ix} nav={nav} instant={instant} key={sid+instant}/>}
      {page==='运单'&&<Bills ix={ix} nav={nav} open={bill} key={sid+bill}/>}
      {page==='车次'&&<Trips ix={ix} nav={nav} open={truck} key={sid+truck}/>}
      {page==='情景'&&<Comparison ix={ix} nav={nav}/>}
      <footer><span><Icon name="shield" size={17}/>模型回放 · 不授权实际发运</span><span>入仓时刻与货物外廓为估计　 /　 金额仅限内部研究</span>
        <button onClick={()=>go('情景')} className="textlink">查看证据范围</button></footer>
    </main>
  </div>
}

async function start(){
  const slot=document.getElementById('root')!
  try{
    const compressed=document.getElementById('bundle')!
    const binary=atob(compressed.textContent!.trim())
    const bytes=new Uint8Array(binary.length)
    for(let i=0;i<binary.length;i++)bytes[i]=binary.charCodeAt(i)
    if(!globalThis.DecompressionStream)throw Error('浏览器不支持离线数据读取，请使用新版 Chrome 或 Edge')
    const buffer=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
    const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',buffer))).map(v=>v.toString(16).padStart(2,'0')).join('')
    if(hash!==compressed.dataset.sha)throw Error('内嵌回放记录校验失败')
    const data=JSON.parse(new TextDecoder().decode(buffer)) as Data
    if(data.traces.length!==37||data.model.tickets.length!==1399||data.model.scenarios.length!==6)throw Error('回放输入不完整')
    for(const s of data.model.scenarios){
      const run=data.runs[s.id],a=data.accounts[s.id]
      if(data.confirm.scenarios[s.id].status!=='PASS'||run.orders.length!==1399||a.summary.trips!==run.trips.length||
         a.summary.shipping.n!==run.orders.filter(z=>z.exit!==null).length||run.ops.length!==data.confirm.scenarios[s.id].ops)
        throw Error('情景与独立验收不一致')
    }
    document.documentElement.dataset.verified=hash
    createRoot(slot).render(<App data={data}/>)
  }catch(err){slot.textContent='载入失败。'+String(err)}
}
void start()
