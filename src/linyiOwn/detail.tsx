import React,{useEffect,useState,useMemo} from 'react'
import {View,Mode,Ticket,date,money,num,tid,tone,diff,hours,captions,csv,decode} from './model'
import {Heading,Stat} from './compare'

const stresses:Record<string,string>={fee0:'预装两端包价',fee100:'整车费上涨 1%',fee500:'整车费上涨 5%',fee1000:'整车费上涨 10%',
 sales100:'基础货少结 1%',sales500:'基础货少结 5%',sales1000:'基础货少结 10%',prior1h:'原货多等 1 小时',
 prior2h:'原货多等 2 小时',prior4h:'原货多等 4 小时',prior8h:'原货多等 8 小时',prior28h:'原货前 28 小时均计费',
 priorUnloading:'原货卸货另计',hiredPrice:'改按外调价计费'}
export function Vehicle({data,day,mode}:View){
 const [index,pick]=useState(0)
 const [stress,change]=useState('fee0')
 const group=data.windows[day][mode]
 const t=group.trips[index],e=group.exposure![index],v=group.visits![index],z=group.focus!.find(f=>f.i===t.ids[0])!
 const shock=e.risk[stress],p=shock.ownB,space=e.geometry
 const actual=[['本仓到场',z.arrival],['扫描完成',z.scan],['备货齐套',z.ready],['评审叫车',z.call],['车辆到门',t.arrival],
               ['靠台',t.dock],['装入开始',z.loadStart],['离场',t.exit],['到点估算',t.eta],['可再调用',t.free]] as const
 const calc=[['基础运费',t.baseNet],['本仓净运费',z.net],['合同整车费',-t.fee],['A　运费减车费',t.A],
             ['原登记隐含扣项',-t.residual],['B　延续原扣项',t.B],['本车作业与等待',-t.extra],['新增压力费用',-shock.additional]] as const
 return <>
  <section className="panel">
   <div className="actionline">
    <div className="tripset" aria-label="选择加装车次">{group.trips.map((x,i)=><button key={i} onClick={()=>pick(i)} aria-pressed={i===index}>{tid(i)} · 第 {x.day+1} 天</button>)}</div>
    <label>单项压力 <select aria-label="单项压力" value={stress} onChange={e=>change(e.target.value)}>{Object.entries(stresses).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select></label>
   </div>
   <div className="stats">
    <Stat title="审查结余 · 元" id="screen" value={money(p)} color={p>=300000?'up':'down'} sub={p>=300000?'达到逐车目标':'低于逐车目标'}/>
    <Stat title="距 3,000 元目标 · 元" id="cushion" value={diff(p-300000)} color={tone(p-300000)} sub={'压力费用 '+money(shock.additional)+' 元'}/>
    <Stat title="原价下该票局部贡献 · 元" id="local" value={diff(v.fixedRoster)} color={tone(v.fixedRoster)} sub="固定其他订单及在岗人数"/>
   </div>
  </section>
  <div className="columns reverse">
   <section className="panel">
    <Heading title="逐车毛利复核" note={tid(index)+' · 单位元'}/>
    <div className="moneylist compact">{calc.map(([label,x],j)=><div key={j} className={[3,5].includes(j)?'subtotal':''}><span>{label}</span><b>{money(x)}</b></div>)}
     <div className="sum"><span>作业后审查结余</span><b className={p>=300000?'up':'down'}>{money(p)}</b></div>
    </div>
    <p className="caption">B 从 A 扣除原车运费减原车费再减登记毛利的差额。作业后结余另扣本车应承担的工时。企业总账按整班工资计算，避免重复扣除。</p>
   </section>
   <section className="panel">
    <Heading title="这一票怎样上车" note={z.point+' · 台账第 '+(z.i+1)+' 行'}/>
    <ol className="timeline">{actual.map(([s,t])=><li key={s}><span>{s}</span><b>{date(t)}</b></li>)}</ol>
    <div className="ruletext">备妥后等车 {hours(z.waitS)}，比原委托晚 {hours(z.shiftS)} 离场。车辆到门后 {t.vehicleQueue} 秒靠台，固定作业 415 秒，装入 {t.load} 秒。预装车到场前货已齐，车等货为零。</div>
    <p className="caption">装后 {num(t.mass/1e6,3)} 吨，等效方量 {num(t.cube/1e9,2)} m³。可用车尾 {num(space.usableTail)} mm，补装占 {num(space.addOnSpan)} mm，余 {num(space.headroomMm)} mm。若登记方数未含空隙，基础货占用段至少需要 {num(space.minFillBps/100,2)}% 的填充率。</p>
   </section>
  </div>
  <p className="endnote">D01 为模拟首日。预装体积、原货扫描和路时均有假设。压力测试沿用原车单，按新费用复核门槛，不重排车辆。历史实物、承压和固定情况未知。</p>
 </>
}

function LedgerRows({view,k,entries}:{view:View;k:Mode;entries:Ticket[]}){
 const [q,query]=useState(''),[filter,apply]=useState('all'),[page,step]=useState(0)
 const {day}=view
 const rows=useMemo(()=>{
  const text=q.trim().toUpperCase()
  return entries.map((r,i)=>({r,i})).filter(({r,i})=>
    (filter==='all'||(filter==='own'?Number(r[12])>=0:filter==='fallback'?r[14]===1&&r[12]===-1:r[12]===-1))&&
    (!text||(/^\d+$/.test(text)?i+1===Number(text):r.slice(0,3).some(x=>String(x).toUpperCase().includes(text)))))
 },[q,entries,filter])
 const pages=Math.ceil(rows.length/12),shown=rows.slice(page*12,page*12+12)
 return <>
  <div className="filters">
   <input type="search" value={q} aria-label="筛选台账" placeholder="查订单、模板、目的点或行号" onChange={e=>{query(e.target.value);step(0)}}/>
   <select aria-label="处置路径" value={filter} onChange={e=>{apply(e.target.value);step(0)}}>
    <option value="all">全部订单</option><option value="own">随自组车</option>
    <option value="fallback">备货回退</option><option value="out">全部委托</option>
   </select>
   <span role="status" data-testid="count">{num(rows.length)} 票</span>
   <button className="outline" disabled={!rows.length} onClick={()=>csv('本仓逐票_'+day+'天_'+k,[['台账行号',...captions],...rows.map(({i,r})=>[i+1,...r])])}>导出所选明细</button>
  </div>
  <div className="scroll">
   <table className="tickets"><thead><tr>{['行号','订单代号','目的点','去向','净运费','包装','等待费','购位费','交接费','扫描完成','模拟离场','耗时'].map(x=><th key={x}>{x}</th>)}</tr></thead>
    <tbody>{shown.map(({r,i})=>{
     const x=(n:number)=>Number(r[n])
     return <tr key={i}><th>{i+1}</th><td>{r[0]}</td><td>{r[2]}</td><td className={x(12)>=0?'up':''}>{x(12)>=0?tid(x(12)):(r[14]?'回退 ':'委托 ')+(x(13)+1)}</td>
     {[x(4),x(20),x(15)+x(16)+x(17),x(18),x(19)].map((f,n)=><td key={n}>{money(f)}</td>)}
     <td>{date(x(6))}</td><td>{date(x(11))}</td><td>{hours(x(11)-x(6))}</td></tr>})}</tbody>
   </table>
   {!shown.length&&<p className="empty">当前没有匹配的订单</p>}
  </div>
  <div className="actions"><span>本仓分母 {num(entries.length)} 票 · 金额为元</span>
   <button className="outline" disabled={!page} onClick={()=>step(page-1)}>上一页</button>
   <span data-testid="page">{pages?page+1:0} / {num(pages)}</span>
   <button className="outline" disabled={page+1>=pages} onClick={()=>step(page+1)}>下一页</button>
  </div>
 </>
}
export function Tickets(view:View){
 const {data,day,mode}=view
 const [k,select]=useState<Mode>(mode)
 const [ready,update]=useState<{hash:string;items:Ticket[]}|null>(null)
 const [err,problem]=useState(false)
 const z=data.windows[day][k]
 useEffect(()=>{
   let live=true
   problem(false)
   decode<Ticket[]>(z.hash,data.records[z.hash]).then(items=>{
    if(items.length!==z.summary.n||items.some(row=>row.length!==captions.length))throw Error('明细长度不符')
    if(live)update({hash:z.hash,items})
   }).catch(()=>{if(live)problem(true)})
   return ()=>{live=false}
 },[z,data])
 return <section className="panel">
  <div className="actionline">
   <Heading title="本仓订单及去向" note={'第 1 至 '+day+' 天'}/>
   <select aria-label="台账情景" value={k} onChange={e=>select(e.target.value as Mode)}>{data.arms.map(a=><option key={a.id} value={a.id}>{a.id} · {a.name}</option>)}</select>
  </div>
  {err?<p role="alert">此组明细未通过完整性校验，已停用导出。</p>:ready?.hash===z.hash?<LedgerRows key={k} view={view} k={k} entries={ready.items}/>:<p role="status">正在复核本组明细…</p>}
  <p className="caption">匿名订单仅在本地展开。T 表示自组车，委托班号从 1 开始。下载保留从 0 开始的原始索引，自组索引 −1 表示委托，时刻为自模拟开始起的秒数，金额为分。预装批没有逐票明细，未虚构其票号。</p>
 </section>
}
