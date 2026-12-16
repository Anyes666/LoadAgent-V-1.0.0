import React,{useState} from 'react'
import {createRoot} from 'react-dom/client'
import {readData,type Data} from './data'
import {Mark} from './common'
import {Costs} from './Costs'
import {Truck} from './Truck'
import {WindowView} from './Window'
import {Source} from './Source'
import './style.css'

const tabs=['全仓费用','整车试算','时效与毛利','货源与装具']
const titles=['制备后再交回委托，多花在哪里','货已经备好，改发整车划算吗','48 小时内，哪些货量值得再查','历史能确认多少货源']
const views=[Costs,Truck,WindowView,Source]
function App({f}:{f:Data}){
  const [idx,set]=useState(0)
  const Page=views[idx]
  return <>
    <header><div className="wrap top">
      <div className="brand"><svg width="31" height="31" viewBox="0 0 32 32" aria-hidden="true">
        <path fill="currentColor" fillRule="evenodd" d="M16 1 30 8v16L16 31 2 24V8L16 1Zm0 4L8 9l8 4 8-4-8-4ZM6 12v9.5l8 4V16l-8-4Zm12 4v9.5l8-4V12Z"/>
      </svg>Load<span>Agent</span></div>
      <nav aria-label="经营研究">{tabs.map((s,i)=><button key={i} data-tab={i} aria-current={idx===i?'page':undefined}
        onClick={()=>set(i)}><Mark n={i}/>{s}</button>)}</nav>
      <div className="version">{f.version}</div>
    </div></header>
    <main className="wrap"><div className="intro"><div><span>临沂零担　 /　 自主组车与委托运输</span><h1>{titles[idx]}</h1></div>
      <span className="tag">开发数据　·　30 天模拟　·　单位为元</span></div>
      <Page f={f}/>
      <footer>首日 1,399 个企业模板　·　固定扩展流 41,334 票　·　仅核算已有仿真记录　·　不作实际发车依据</footer>
    </main>
  </>
}
const target=document.getElementById('root')!
void readData().then(f=>createRoot(target).render(<React.StrictMode><App f={f}/></React.StrictMode>)).catch(()=>{
  target.textContent='数据校验失败。请使用完整原文件和支持本地解压的新版浏览器。'
  target.setAttribute('role','alert')
})
