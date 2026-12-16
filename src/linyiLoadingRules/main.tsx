import React,{useState} from 'react'
import {createRoot} from 'react-dom/client'
import {type Data,readData} from './model'
import {Icon,Out} from './common'
import {Layout} from './Layout'
import {Packaging} from './Packaging'
import {Buy} from './Buy'
import {Flow} from './Flow'
import './style.css'

const names=['车厢核查','包装分账','运力采购','跨日货源']
const icons=['truck','pack','cash','time']
const titles=['同一组货，换个摆法能省钱吗？','保留原箱后，能少付多少钱？','顺带加装，什么时候还有收益？','多等一天，能凑够一车吗？']
const notes=['按货组查装入条件和整车账。可逐柱查看装入次序，或直接选择下方样例。','对照相同的 41,334 票和相同班次，逐笔拆开材料、购位、补差和人工。','原有底货与收入义务保持不变。调整可退金额、额外耗时和收费，看小额增益能否保住。','按同一目的点汇集货物。先用乐观上界排除不成立的条件，再看重复到货与改配时间。']
const views=[Layout,Packaging,Buy,Flow]
function App({f}:{f:Data}){
 const [page,tab]=useState(0)
 const Page=views[page]
 return <>
  <header><div className="wrap top"><div className="brand">
   <svg viewBox="0 0 36 36" width="35" height="35" aria-hidden="true"><path fill="#057f77" d="M18 1 34 10v16l-16 9V18L2 9z"/><path fill="#113949" d="M2 12v14l13 7.5v-7L8 22v-7z"/><path d="m11 9 9 5 7-4" fill="none" stroke="white" strokeWidth="2.2"/></svg>
   <strong>Load<span>Agent</span></strong></div>
   <nav aria-label="核查项目">{names.map((name,i)=><button data-tab={i} aria-pressed={i===page} key={name} onClick={()=>tab(i)}><Icon name={icons[i]}/>{name}</button>)}</nav>
   <span className="tag"><i/>本地开发样本</span></div></header>
  <main className="wrap">
   <div className="intro"><div><div className="label">临沂零担物流　/　{names[page]}</div><h1>{titles[page]}</h1><p>{notes[page]}</p></div>
   <div className="stamp"><b>30 天</b><span>模拟期 · 12 条候选专线</span></div></div>
   <Page f={f}/>
   <details className="panel downloads"><summary>下载本页内置数据表（全部 11 张）</summary><div className="examples">{Object.keys(f.exports).sort().map(k=><Out key={k} f={f} c={k.slice(0,2)} title={k.slice(3,-4)}/>)}</div></details>
  </main>
  <footer className="wrap"><span>LY-LOAD-1.0　·　开发资料上的条件试算</span><span>费用和装具含假设，实际固定与采购权限未核实</span></footer>
 </>
}
const root=createRoot(document.getElementById('root')!)
readData().then(f=>root.render(<App f={f}/>)).catch(()=>root.render(<main className="boot"><h1>无法校验装载数据</h1>
 <p>请使用支持压缩流的桌面浏览器打开完整原文件，检查文件摘要后重试。</p></main>))
