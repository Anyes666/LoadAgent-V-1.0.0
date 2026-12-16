import React,{useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Data,Mixed,days,decode,valid} from './model'
import {Bounds,Change,Matrix} from './compare'
import {Tickets,Vehicle} from './detail'
import './style.css'

function Logo(){
 return <div className="brand"><svg viewBox="0 0 40 40" aria-hidden="true"><path fill="#113343" d="M20 1 38 11v18L20 39V22l6-3v10l6-3V14L20 8l-9 5-6-3Z"/><path fill="#008476" d="m2 13 15 8v7L8 23v4l9 5v6L2 30Zm12 2 6-3 6 3-6 3Z"/></svg>Load<span>Agent</span></div>
}
const tabs=['结余对照','逐车审查','经营约束','九组全表','逐票追溯']
const titles=['同一批基础货，加装前后差多少？','每辆车能承受多少额外成本？','哪些条件决定这笔生意能不能做？','九种经营情景，使用同一批本仓货','从扫描到离场，核对每一票']
function Ledger({data}:{data:Data}){
 const [tab,choose]=useState(0),[day,window]=useState(30),[mode,change]=useState<Mixed>('WROOM')
 const Pane=[Change,Vehicle,Bounds,Matrix,Tickets][tab]
 return <>
  <header><div className="wrap top"><Logo/><span className="company">临沂 · 自主组车经营台账</span><small className="version">{data.version}</small>
   <span className="badge">模拟结果 · 合同待核</span></div>
   <nav className="wrap" aria-label="经营分析">{tabs.map((x,i)=><button key={i} onClick={()=>choose(i)} aria-pressed={i===tab}>{x}</button>)}</nav>
  </header>
  <main className="wrap">
   <section className="heading">
    <div><span className="eyebrow">企业自主组车　/　{tabs[tab]}</span><h1>{titles[tab]}</h1></div>
    <div className="control">
     {tab!==4&&<select aria-label="基础货机会" value={mode} onChange={e=>change(e.target.value as Mixed)}><option value="WROOM">每周一批</option><option value="ROOM">仅首日一批</option></select>}
     <div className="seg" role="group" aria-label="连续到货天数">{days.map(d=><button key={d} aria-pressed={d===day} onClick={()=>window(d)}>{d} 天</button>)}</div>
    </div>
   </section>
   <Pane key={day+'-'+mode+'-'+tab} data={data} day={day} mode={mode}/>
   <footer><span>临沂零担 · 12 条专线 / 25 个候选点 / 24 个有货点</span><span>本地封存数据　·　AnyLogic 8.9.10 PLE　·　不含真实发车授权</span></footer>
  </main>
 </>
}
const container=document.getElementById('root')!
const proof=document.getElementById('bundle')!
void decode<Data>(proof.dataset.sha!,proof.textContent!).then(valid).then(data=>{
 createRoot(container).render(<Ledger data={data}/>)
}).catch(e=>{
 container.textContent='无法核对本地经营台账。请在支持本地解压与摘要校验的新版浏览器中打开完整文件。'+String(e)
 container.setAttribute('role','alert')
})
