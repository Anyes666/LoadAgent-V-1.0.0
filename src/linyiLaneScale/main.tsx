import {useState} from 'react'
import {createRoot} from 'react-dom/client'
import {cash,download,fmt,loadData,type Data} from './data'
import {Icon,Note} from './Common'
import {Supply} from './Supply'
import {Account} from './Account'
import {Reserve} from './Reserve'
import './style.css'

function Evidence({f}:{f:Data}){
 const s=f.proof.legacyTight
 return <>
  <div className="columns">
   <section className="panel">
    <div className="row"><h2>长春线的整票核验</h2><span>固定朝向 · 同点</span></div>
    <p>放宽至 640 种常规模板，同日可重复，允许到货即预留。每个起点是一段重叠时间窗，不能当成独立车次。</p>
    <ol className="checks">
    {[[s.windows,'上一轮按 13 米和 17.5 米留下的车型与起点组合'],[155,'原组合中归属 17.5 米的起点，13 米另有 16 个'],
      [46,'17.5 米合并最低作业、退款与双轴约束后的剩余起点'],[s.remaining,'按完整票数复核后未排除的起点']].map(([n,t])=>
      <li key={n}><b>{n}</b><span>{t}</span></li>)}
    </ol>
    <Note>这组 17.5 米窗口的净额上界为 {cash(s.byLength['17500'].netCap)} 元，比车费与 3,000 元目标之和少 40.48 元。</Note>
   </section>
   <section className="panel"><h2>研究边界</h2>
    <dl className="definitions">
     <dt>哪些是企业记录</dt><dd>2026 年 4 月 1 日的 1,399 票开发样本。12 条候选线的 25 个点中有 24 个出现。L12-P03 保留为空。</dd>
     <dt>哪些是条件假设</dt><dd>30 天到货、装具、车厢和路线时间，五档车费、购位费率、人工及等待均含建模假设。收入不因换车增加。</dd>
     <dt>为什么仍未通过</dt><dd>主口径无可同时满足条件的独占整车。底货仅一批历史样本，采购权限、真实固定和持续供应未核实。</dd>
     <dt>如何看待时效</dt><dd>从扫描完成计至离场。全流 {fmt(f.ledger.totals.timing.scanOnTime,0)} 票未超时。到点代理 48 小时内仅 {fmt(f.ledger.totals.timing.pointProxyWithin48h,0)} 票，实际签收未知。</dd>
    </dl>
   </section>
  </div>
  <section className="panel library"><div className="row"><h2>核查表下载</h2>
    <span>{Object.keys(f.exports).length} 张表 · {fmt(Object.values(f.counts).reduce((a,b)=>a+b,0),0)} 行</span></div>
   <div className="downloads">{Object.keys(f.exports).sort().map((k,i)=>
      <button key={k} data-save={i+1} onClick={()=>download(f,k)}><span>{k.slice(0,2)}</span><b>{k.slice(3,-4)}</b>
       <small>{f.counts[k]} 行</small><Icon name="down"/></button>)}</div>
  </section></>
}
const names=['货源门槛','购位账本','底货试算','核验证据']
const headings=['什么货量值得自主组车','委托购位还能留多少钱','底货自运与加装分开算','哪些条件排除了发车机会']
const notes=['按同一批货，核对净额、车厢容量和车辆周转。','原班不重排，按模型可避免支出比较。','先比较整批自运与外包，再试算提前留货的收益与风险。','记录、模型输入与推算结果分开核对。']
function App({f}:{f:Data}){
 const [page,select]=useState(0)
 const [code,route]=useState('L07')
 return <>
  <header><div className="wrap top">
   <div className="brand">
    <svg viewBox="0 0 36 36" width="33" height="33" aria-hidden="true"><path fill="#057f77" d="M18 1 34 10v16l-16 9V18L2 9z"/><path fill="#113949" d="M2 12v14l13 7.5v-7L8 22v-7z"/><path d="m11 9 9 5 7-4" fill="none" stroke="white" strokeWidth="2.2"/></svg>
    <strong>Load<span>Agent</span></strong>
   </div>
   <nav aria-label="经营核查">{names.map((n,i)=>
    <button key={n} data-tab={i} aria-pressed={i===page} onClick={()=>select(i)}><Icon name={['supply','slip','car','check'][i]}/>{n}</button>)}</nav>
   <span className="local"><i/>离线核查</span>
  </div></header>
  <main className="wrap">
   <div className="intro"><div><div className="tag">临沂零担物流　/　企业自主组车研究</div>
    <h1>{headings[page]}</h1><p>{notes[page]}</p></div>
    <div className="stamp"><strong>30</strong> 天<span>开发场景 · 41,334 票</span></div>
   </div>
   <div hidden={page!==0}><Supply f={f} code={code} route={route}/></div>
   <div hidden={page!==1}><Account f={f} code={code} route={route}/></div>
   <div hidden={page!==2}><Reserve f={f}/></div>
   <div hidden={page!==3}><Evidence f={f}/></div>
  </main>
  <footer className="wrap"><span>LY-SCALE-1.0　·　修订 2　·　内部研究</span><span>模型报价、装具与运力含假设　·　不用于实车放行</span></footer>
 </>
}
const root=createRoot(document.getElementById('root')!)
loadData().then(d=>root.render(<App f={d}/>)).catch(()=>root.render(<main className="boot">
<h1>数据校验没有通过</h1><p>请从完整交付包重新解压，用新版桌面浏览器打开原 HTML 文件。</p></main>))
