import {useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Addons} from './Addons'
import {Screens} from './Screens'
import {Evidence, Key, Span, delta, yuan, pretty, tone, download, openBook} from './ledger'
import './style.css'

function Rights({f}:{f:Evidence}){
  const [key,set]=useState('H09')
  const list=f.rights.contracts
  const a=list.find(item=>item.batch===key)!
  const issue=(v:typeof a)=>v.room.cubeShortfallMm3?'截面空间不足':v.room.targetShortfallFen?'毛利不足':'条件保留'
  const csv=()=>download('整批责任',[
    ['批次','票数','原始净款分','原登记毛利分','扣项分','A分','B分','B星分','宽截面诊断','保留扣项外购留三千上限分','全包外购留三千上限分'],
    ...list.map(v=>[v.batch,v.tickets,v.net,v.balance,v.adjustment,v.direct.A,v.direct.B,v.direct['B*'],issue(v),v.caps?.keepResidual.target,v.caps?.inclusive.target])])
  return <>
    <div className="hero rights"><div className="heroLead"><div>有目的地方向和合同标记的原批</div><strong>1 <em>/ 6 批</em></strong><div>符合假定截面和单车毛利条件</div></div>
     <div className="heroCells"><div><span>原批共计</span><strong>255 <em>票</em></strong><small>从 14 条整批记录筛出</small></div>
     <div><span>全接仍待安排</span><strong>217 <em>票</em></strong><small>5 个完整批次</small></div>
     <div><span>已确认调剂权</span><strong>0 <em>批</em></strong><small>经营场景有条件成立</small></div></div>
    </div>
    <section className="panel">
      <div className="between"><h2>逐批核对</h2><button className="link" id="export" onClick={csv}>导出六批责任 ↓</button></div>
      <p>选批次查看五种车型与外购上限。下表按 17.5 米合同车及 2.30 × 2.80 米预装截面计算，均为原货单发。</p>
      <div className="scroll"><table><thead><tr>{['批次','票','吨','立方米','原登记毛利','运费差 A','登记代理 B','作业后 B*','诊断'].map(v=><th key={v}>{v}</th>)}</tr></thead>
        <tbody>{list.map(v=><tr key={v.batch} className={key===v.batch?'current':''}>
          <td><button className="batch" aria-pressed={key===v.batch} data-batch={v.batch} onClick={()=>set(v.batch)}>{v.batch}</button></td>
          <td>{v.tickets}</td><td>{v.mass/1e6}</td><td>{(v.cube/1e9).toFixed(2)}</td><td>{yuan(v.balance)}</td>
          <td>{yuan(v.direct.A)}</td><td>{yuan(v.direct.B)}</td><td>{yuan(v.direct['B*'])}</td>
          <td className={v.room.capacityAndTargetNotExcluded?'gain':'loss'}>{issue(v)}</td></tr>)}</tbody></table></div>
    </section>
    <div className="split">
      <section className="panel"><h2 id="batch">{a.batch} · 名义容量与费用</h2>
        <p>原车长 {a.mm/1000} 米，登记 {pretty(a.pieces)} 件。原批净款 {yuan(a.net)} 元，登记车费 {yuan(a.ticketsFee)} 元，反推其他扣项 {yuan(a.adjustment)} 元。</p>
        <div className="scroll"><table><thead><tr><th>车长</th><th>超吨数</th><th>超方数</th><th>距毛利目标（元）</th></tr></thead>
          <tbody>{a.catalogue.map(v=><tr key={v.length}><td>{v.length/1000} 米</td>
            <td>{v.massShortfallG/1e6}</td><td>{(v.cubeShortfallMm3/1e9).toFixed(3)}</td>
            <td className={tone(v.marginsFen['B*']-300000)}>{delta(v.marginsFen['B*']-300000)}</td></tr>)}</tbody>
        </table></div><p>名义容积覆盖整厢。按宽截面和两端留空后，17.5 米车{a.room.cubeShortfallMm3?'还差 '+(a.room.cubeShortfallMm3/1e9).toFixed(3)+' 立方米':'通过原批方量检查'}。</p>
      </section>
      <section className="panel">
        <h2>{a.caps?'未承接批次的外购条件':'唯一保留的整批条件'}</h2>
        {a.caps?<><p>假定整批外购服务能完成所有作业，下表列出企业可承担的最高整批服务支出。负值表示免费仍不够。</p>
         <div className="scroll"><table id="caps"><thead><tr><th>扣费口径</th><th>整批保本</th><th>每批留 3,000 元</th></tr></thead>
         <tbody>{Object.entries(a.caps).map(([c,r])=><tr key={c}><td>{c==='inclusive'?'全部包入':'另留原扣项'}</td>
         <td>{yuan(r.breakEven)}</td><td className={tone(r.target)}>{yuan(r.target)}</td></tr>)}</tbody></table></div>
         <p>外购留款按整批假设，承运方能否满足自身逐车毛利仍需另核。这里没有代入未经证实的外包报价。</p>
        </>:<><p>登记的 13 米车运量超出仿真的载重设置。假设允许换 17.5 米合同车，并拥有原货收入、整车责任与开封加装权。</p>
        <dl className="kv"><div><dt>单发 B* 距目标余量</dt><dd>{yuan(a.direct['B*']-300000)} 元</dd></div>
          <div><dt>实际可售余舱</dt><dd>未知</dd></div><div><dt>原批真实堆码与固定</dt><dd>未知</dd></div>
          <div><dt>独立原货记录</dt><dd>1 条</dd></div></dl>
        <p>模拟中一周复用一次。历史记录无法证明每周能取得这样的货。</p></>}
      </section>
    </div>
    <section className="panel caution"><h2>哪些货源能归入企业</h2><p>1,399 个本仓模板里，有 145 个同目的点。再要求发货部门同名，剩 86 个。其中 16 个通过严格准入，8 个单独放在假设余位时通过几何核对。同名不能证明来自同一站场，更不能确认两批货的权益。</p></section>
  </>
}
const tabs=['加装对照','本仓组车','整批责任']
const headers=['原车多带一票，能省多少钱','本仓的货能否撑起一辆车','六批原货，哪些可以承接']
function App({f}:{f:Evidence}){
  const [tab,toggle]=useState(0),[d,day]=useState<Span>('30'),[k,arm]=useState<Key>('N2')
  return <>
    <header><div className="wrap bar">
      <div className="brand"><svg width="34" height="34" viewBox="0 0 32 32" aria-hidden="true">
        <path fill="currentColor" fillRule="evenodd" d="M16 1 30 8v16L16 31 2 24V8L16 1Zm0 4L8 9l8 4 8-4-8-4ZM6 12v9.5l8 4V16l-8-4Zm12 4v9.5l8-4V12Z"/>
      </svg>Load<span>Agent</span></div>
      <nav aria-label="经营台账">{tabs.map((label,i)=><button key={i} data-tab={i} aria-current={tab===i?'page':undefined} onClick={()=>toggle(i)}>{label}</button>)}</nav>
      <div className="badge"><i/>离线研究版</div>
    </div></header>
    <main className="wrap">
      <div className="title"><div><span className="eyebrow">临沂零担　 /　经营可行性　 /　{f.version}</span><h1>{headers[tab]}</h1></div>
        {tab===0?<div className="choices" role="group" aria-label="到货周期">{(['1','30'] as Span[]).map(t=><button key={t} data-span={t} aria-pressed={d===t} onClick={()=>day(t)}>{t==='1'?'首日':'连续 30 天'}</button>)}</div>
        :<div className="tag">{tab===1?'30 天固定流　·　必要条件':'历史登记　·　单批核算'}</div>}
      </div>
      {tab===0?<Addons key={k+d} f={f} d={d} k={k} choose={arm}/>:tab===1?<Screens f={f}/>:<Rights f={f}/>}
      <footer>12 条专线　/　25 个候选点　/　24 个有货点　 ·　 AnyLogic 8.9.10 PLE 记录　 ·　 金额均为元　 ·　 仅供仿真研究</footer>
    </main>
  </>
}
const target=document.getElementById('root')!
void openBook().then(f=>createRoot(target).render(<App f={f}/>)).catch(()=>{
  target.textContent='离线数据未通过校验。请使用完整的原始文件和支持本地解压、SHA-256 的新版浏览器。'
  target.setAttribute('role','alert')
})
