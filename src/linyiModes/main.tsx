import React,{useState,useEffect} from 'react'
import {createRoot} from 'react-dom/client'
import {Arm,Data,Modes,Table,decode,tabs,keys,number as fmt,yuan,title,signed,hrs,csv} from './schema'
import {Replay} from './replay'
import {Pricing} from './pricing'
import './style.css'
function Brand(){
 return <div className="brand"><svg viewBox="0 0 40 40" aria-hidden="true"><path fill="#103448" d="M20 1 38 11v18L20 39V22l6-3v10l6-3V14L20 8l-9 5-6-3Z"/><path fill="#047f71" d="m2 13 15 8v7L8 23v4l9 5v6L2 30Zm12 2 6-3 6 3-6 3Z"/></svg>Load<span>Agent</span></div>
}
function Verdict({a}:{a:Arm}){
 if(!a.cap)return <span className="pill neutral">未自组</span>
 if(!a.cap.capacityPass)return <span className="pill warning">超限</span>
 return <span className="pill good">限额内</span>
}
function summary(a:Arm){
 const id=a.c.id
 if(id==='M1')return '冻结仓内自组资格，没有整车被放行。未发货继续占库的后果未知。'
 if(id==='R')return '两条历史参照按原时刻每日重复。预装货为假设矩形块，未见实际可售余舱。'
 if(a.rights)return a.rights.combinedShort?
  '固定分配的单窗和日额度合并后缺 '+fmt(a.rights.combinedShort)+' 班，涉及 '+fmt(a.rights.affectedTickets)+' 票。全覆盖依赖跨池通用的购买权及实际供给。':
  '所需数量在假设额度内，真实班次、单车原有毛利和承运资格待核。'
 if(!a.cap?.capacityPass)return '沿用原交接和外部待发区上限会超限。金额只用于诊断，不作为可执行基准。'
 return '按固定班次核销。需要另行核实承运条件和结算。'
}
function Metric({name,value,unit,note,tone=''}:{name:string,value:string,unit:string,note:string,tone?:string}){
 return <div className="metric"><div>{name}</div><strong className={tone}>{value}<small>{unit}</small></strong><p>{note}</p></div>
}
function Summary({a}:{a:Arm}){
 const {c,cap}=a, net=c.account?.netProtected, count=cap?.outside.peak[2]
 return <section className="metrics" data-testid="metrics">
  <Metric name="扫描后 48 小时内发车" value={fmt(c.sent)} unit={' / '+fmt(c.n)+' 票'} note={fmt(c.left)+' 票未发 · 分母含全部到货'} />
  <Metric name="扣除逐班补差后结余" value={yuan(net)} unit={net==null?'':' 元'} tone={net==null?'':signed(net)} note={net==null?'无委托结算':'基于净运费 · 实收未确认'} />
  <Metric name="外部同时待发峰值" value={count==null?'—':fmt(count)} unit={cap?' / '+cap.outside.limit[2]+' 票':''} tone={cap&&!cap.outside.passes?'neg':''} note={cap?'重、方、票任一超限 '+hrs(cap.outside.overSeconds):'无委托待发区间'}/>
  <Metric name="本批所需外部班次" value={fmt(c.used)} unit=" 班" note={'其中 '+fmt(c.incrementalLoss)+' 班需补差 · 自组 0 车'}/>
 </section>
}
function Money({a}:{a:Arm}){
 const {c}=a,t=c.total,f=c.account
 if(!f)return <section className="panel cash"><h2>整车资格重放</h2><p className="blurb">本窗口没有触发整车放行。无运输收入、无委托账，不计算空样本的达标率。</p>
 <dl><dt>已到货</dt><dd>{fmt(c.n)} 票</dd><dt>总件数</dt><dd>{fmt(t.qty)} 件</dd><dt>总重</dt><dd>{fmt(t.grams/1e6,2)} 吨</dd><dt>总方</dt><dd>{fmt(t.cube/1e9,2)} m³</dd></dl></section>
 const items:[string,number,string][]=[['按量采购',t.price,'#087e73'],['移交',t.transfer,'#457c9d'],['岗位工资',f.salary,'#659eae'],
 ['三段等待',t.readyWait+t.preWait+t.postWait,'#91bdb5'],['包装',t.packing,'#9793b5'],['承运方补差',c.pay.topup,'#cb8832']]
 const total=items.reduce((s,v)=>s+v[1],0)
 return <section className="panel cash"><div className="paneltitle"><h2>买方收支</h2><span>人民币 · 元</span></div>
  <div className="income"><span>已发票净运费代理</span><strong>{yuan(t.net)}</strong></div>
  <div className="stack" aria-label="支出构成">{items.map(([name,v,color])=><span key={name} style={{background:color,width:(v/total*100)+'%'}} title={name+' '+yuan(v)}/>)}</div>
  <dl>{items.map(([name,v,color])=><React.Fragment key={name}><dt><i style={{background:color}}/>{name}</dt><dd>− {yuan(v)}</dd></React.Fragment>)}</dl>
  <div className="total"><span>补差后结余</span><strong data-testid="protected" className={signed(f.netProtected)}>{yuan(f.netProtected)}</strong></div>
  <p className="small">按全部岗位排班，余 <b className={signed(a.risk!.terms.fullStaff)}>{yuan(a.risk!.terms.fullStaff)} 元</b>。罚款、资质和实际回款待核。</p>
 </section>
}
function Overview({data,a,days,setMode,go}:{data:Data,a:Arm,days:number,setMode:(m:Modes)=>void,go:(x:number)=>void}){
 return <><Summary a={a}/><div className="grid">
  <section className="panel choices"><div className="paneltitle"><h2>同一批到货的经营对照</h2><span>点击模式查看明细</span></div>
   <div className="scroll"><table><thead><tr><th>经营模式</th><th>未发票数</th><th>使用班次</th><th>原容量</th><th>补差后结余 / 元</th></tr></thead><tbody>{keys.map(k=>{
    const row=data.arms[days+'_'+k],t=row.c,b=t.account?.netProtected
    return <tr key={k} data-key={k} className={a.c.id===k?'chosen':''} onClick={()=>setMode(k)}>
    <td><button aria-pressed={a.c.id===k} onClick={()=>setMode(k)}><em>{title(k)}</em>{data.names[k]}</button></td>
    <td>{fmt(t.left)}</td><td>{fmt(t.used)}</td><td><Verdict a={row}/></td><td className={b==null?'':signed(b)}>{yuan(b)}</td></tr>
   })}</tbody></table></div>
   <p className="small">C4 两行为事后核对原预约所需供给。容量列仅检查交接与外部待发区，逐车毛利未核证。</p></section>
  <Money a={a}/>
 </div>
 <div className="callout"><div><strong>{title(a.c.id)}　{data.names[a.c.id]}</strong><p>{summary(a)}</p></div>
 <button onClick={()=>go(1)}>查看班次回放　→</button></div></>
}
function Evidence({data,a,days}:{data:Data,a:Arm,days:number}){
 const z=data.proof[days+'_C4E'],p=a.cap,c=a.c,r=a.rights
 const names:Record<string,string>={stop_service:'同点同类',stop:'只限同点',lane:'只限同线',all:'全域放宽'}
 return <div className="evidence"><div className="grid"><section className="panel"><h2>从原始证据到合同假设</h2>
 <ol className="timeline">
 <li><b>企业记录</b><p>首日 1,399 票。未结算 1,095 票，部分结算 2 票。原有外转费可能与新业务重叠，实际回款待核。</p></li>
 <li><b>整车参照</b><p>14 批单任务中，双口径过线 {data.origin.both} 批，能匹配同点、车型和名义重方 {data.origin.nominal} 批。交集 {data.origin.intersection} 批。</p></li>
 <li><b>仿真条件</b><p>12 条专线，25 个候选交接点，24 个点有货。跨日为同一开发流的重采样前缀。无实际舱位合同和新增客户收入凭证。</p></li>
 <li><b>验收结论</b><p>逐车毛利、自营放行、固定安全、资质和实际结算仍缺证据。各窗口不能合并为独立样本。</p></li></ol></section>
 <section className="panel"><h2>当前模式的履约条件</h2><p className="blurb">{summary(a)}</p>
 <dl><dt>外部待发峰值</dt><dd>{p?fmt(p.outside.peak[1]/1e6,2)+' 吨 · '+fmt(p.outside.peak[0]/1e9,2)+' 方':'—'}</dd>
 <dt>超限时长</dt><dd>{p?hrs(p.outside.overSeconds):'—'}</dd><dt>同期装车组峰值</dt><dd>{fmt(c.loadTeams)}</dd>
 {r&&<><dt>只限各池单窗</dt><dd>{fmt(r.overPool)} 班 · {fmt(r.windowTickets)} 票</dd>
 <dt>只限各池单日</dt><dd>{fmt(r.dailyShort)} 班</dd>
 <dt>两项同时限制的缺口</dt><dd data-testid="shortage">{fmt(r.combinedShort)} 班 · {fmt(r.affectedTickets)} 票</dd>
 <dt>全网单窗调用峰值</dt><dd>{fmt(r.maxCut)} / {r.waveLimit} 班</dd>
 <dt>全网单日调用峰值</dt><dd>{fmt(r.maxDay)} / {r.dayLimit} 班</dd></>}
 <dt>扫描至离场第 95 百分位</dt><dd>{hrs(c.timing.outbound?.p95)}</dd>
 <dt>48 小时内预计到站</dt><dd>{fmt(c.proxy48)} / {fmt(c.n)} 票</dd><dt>实车安全与实际签收</dt><dd>未核证</dd></dl></section></div>
 <section className="panel"><div className="paneltitle"><h2>仅靠本批货新开整车的费用下界</h2><span>固定使用 C4-E 货流 · {days} 天</span></div>
 <p className="blurb">免去全部等待费后，按净运费保留一分钱，最高可付 {yuan(z.freeWaitBudget)} 元。下界低于预算也不能证明有可执行方案。</p>
 <div className="scroll"><table><thead><tr><th>放宽条件</th><th>发车次数下界</th><th>车费下界 / 元</th><th>含单车目标 / 元</th></tr></thead>
 <tbody>{Object.entries(z.groups).map(([k,g])=><tr key={k}><td>{names[k]}</td><td>{fmt(g.trips)}</td>
 <td className={g.fee>z.freeWaitBudget?'neg':''}>{yuan(g.fee)}</td><td>{yuan(g.withGoal)}</td></tr>)}</tbody></table></div></section>
 <details className="panel"><summary>本地证据批次</summary>{Object.entries(data.evidence).map(([k,val])=><p key={k}>{k}　<code>{val}</code></p>)}</details></div>
}
function App({data}:{data:Data}){
 const [days,setDays]=useState(30),[mode,setMode]=useState<Modes>('C4E'),[tab,go]=useState(0)
 const key=days+'_'+mode, a=data.arms[key]
 const [loaded,show]=useState<{key:string,table:Table}>()
 const [failure,fail]=useState('')
 useEffect(()=>{
  if(tab===0||tab===3||loaded?.key===key)return
  let valid=true
  fail('')
  decode<Table>(...data.data[key]).then(table=>{
   if(table.t.length!==a.c.n||table.b.length!==a.c.used)throw Error('账本行数不一致')
   if(valid)show({key,table})
  }).catch(()=>{if(valid)fail('明细校验失败，请检查本地文件。')})
  return ()=>{valid=false}
 },[data,key,tab,loaded?.key,a])
 function download(){
  csv('经营核验_'+days+'天',[
   ['模式','天数','全票','已发','未发','使用班次','超原待发容量秒数','已发票净运费代理（元）','补差（元）','条件结余（元）','实际盈利','业务验收','限制窗口和日额度时缺班','相应票数'],
   ...keys.map(k=>{const z=data.arms[days+'_'+k],c=z.c;return [title(k)+' '+data.names[k],days,c.n,c.sent,c.left,c.used,z.cap?.outside.overSeconds??null,c.total.net/100,c.pay.topup/100,c.account?c.account.netProtected/100:null,'未知','未通过',z.rights?.combinedShort??null,z.rights?.affectedTickets??null]})
  ])
 }
 return <>
  <header><div className="bar"><Brand/><nav aria-label="研究视图">{tabs.map((t,i)=><button key={i} aria-pressed={tab===i} onClick={()=>go(i)}>{t}</button>)}</nav><button className="export" onClick={download}><svg width="16" height="16" viewBox="0 0 18 18" aria-hidden="true"><path d="M9 2v9m-4-4 4 4 4-4M2 11v4h14v-4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"/></svg>导出对照</button></div></header>
  <main><div className="intro"><div><div className="eyebrow">临沂零担物流　/　{data.version}</div>
   <div className="heading"><h1>{['运输经营模式核验','逐票与班次回放','承运合同试算','证据与适用边界'][tab]}</h1><span className="pill warning">暂缓优化</span></div></div>
   <div className="controls"><select aria-label="经营模式" value={mode} onChange={e=>setMode(e.target.value as Modes)}>{keys.map(k=><option value={k} key={k}>{title(k)} · {data.names[k]}</option>)}</select>
    <div className="segments" aria-label="天数">{[1,7,14,30].map(d=><button key={d} aria-pressed={days===d} onClick={()=>setDays(d)}>{d}天</button>)}</div></div>
  </div>
  {tab===0?<Overview data={data} a={a} days={days} setMode={setMode} go={go}/>:tab===3?<Evidence a={a} days={days} data={data}/>:
   failure?<p className="panel neg" role="alert">{failure}</p>:loaded?.key!==key?<p className="panel" role="status">校验当前逐票记录…</p>:
   tab===1?<Replay key={key} data={data} a={a} table={loaded.table}/>:<Pricing key={key} data={data} a={a} table={loaded.table}/>}
  <footer><span>仅限本地研究　·　AnyLogic 8.9.10 PLE 原生记录</span><span>跨日为整票重采样　·　结余为模拟值　·　不作发车凭证</span></footer>
 </main></>
}
const target=document.getElementById('root')!
const pack=document.getElementById('bundle')!
decode<Data>(pack.dataset.sha!,pack.textContent!).then(data=>{
 if(data.release!==false||data.version!=='LY-MODE-1.0'||data.revision!==2||Object.keys(data.arms).length!==32)throw Error('版本不匹配')
 pack.remove()
 createRoot(target).render(<App data={data}/>)
}).catch(()=>{target.textContent='无法校验回放。请用新版 Edge 或 Chrome 打开完整的本地 HTML 文件。'})
