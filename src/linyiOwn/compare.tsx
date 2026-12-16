import React,{useState} from 'react'
import {View,Mode,days,name,money,diff,num,tone,hours,csv} from './model'

export function Heading({title,note}:{title:string;note?:string}){
 return <div className="cardHead"><h2>{title}</h2>{note&&<small>{note}</small>}</div>
}
export function Stat({title,value,sub,color='',id}:{title:string;value:string;sub:string;color?:string;id?:string}){
 return <div className="stat"><span>{title}</span><strong data-testid={id} className={color}>{value}</strong><small>{sub}</small></div>
}
const pieces=[['ownShipment','加装订单本身'],['trip','基础车等待与卸货'],['otherOrders','其余订单等待'],['topup','委托班次补差'],['salary','在岗工资']]
export function Change({day,mode,data}:View){
 const group=data.windows[day],comp=data.comp[day],pair=comp.pairs[mode],s=group[mode].summary,base=group[pair.prior].summary
 const add=base.finance.profit-group.EXT.summary.finance.profit,c=pair.components
 const scale=Math.max(...Object.values(c).map(Math.abs),1)
 return <>
  <article className="panel overview">
   <div className="verdict">
    <span className="kicker">配对结余差额 · 元</span>
    <strong className={tone(pair.gain)} data-testid="gain">{diff(pair.gain)}</strong>
    <div>{pair.gain>0?'同货源下，整体结余增加':'同货源下，整体结余减少'}</div>
   </div>
   <div className="stats">
    <Stat id="prior" title="仅运基础货 · 元" value={money(base.finance.profit)} sub={'另有 '+num(base.external)+' 票委托'}/>
    <Stat id="balance" title="基础货加装后 · 元" value={money(s.finance.profit)} sub={num(s.external)+' 票委托，收入相同'}/>
    <Stat id="mixed" title="本仓加装票数" value={s.own+' / '+num(s.n)} sub={s.trips+' 辆车 · '+pair.distinctTemplates+' 个订单模板'}/>
   </div>
  </article>
  <div className="columns">
   <section className="panel">
    <Heading title="哪些费用改变了结余" note="节省为正 · 单位元"/>
    <div className="bars" role="group" aria-label="结余差额分解">
     {pieces.map(([k,label])=>{
      const x=c[k]
      return <div className="bar" key={k}>
       <span>{label}</span><div className="track" aria-hidden="true"><i className={tone(x)} style={{width:(Math.abs(x)/scale*49)+'%'}}/></div>
       <b data-effect={k} className={tone(x)}>{diff(x)}</b>
      </div>})}
     <div className="bar sum"><span>合计</span><span className="axis">← 开销增加　 节省 →</span><b className={tone(pair.gain)}>{diff(pair.gain)}</b></div>
    </div>
    <p className="caption">若其余订单和原委托班次保持不变，只移走加装票，结余变化为 <strong data-testid="fixed">{diff(pair.fixed.noRebatch)} 元</strong>。有 {num(pair.changed.shiftedOthers)} 票其他订单改变离场时间。</p>
   </section>
   <section className="panel">
    <Heading title="把基础货的收益单独列出" note="元"/>
    <div className="moneylist">
     <div><span>本仓全委托</span><b>{money(group.EXT.summary.finance.profit)}</b></div>
     <div><span>承接 {s.trips} 批基础货</span><b className={tone(add)}>{diff(add)}</b></div>
     <div><span>再加装 {s.own} 票本仓货</span><b className={tone(pair.gain)}>{diff(pair.gain)}</b></div>
     <div className="sum"><span>企业模拟结余</span><b>{money(s.finance.profit)}</b></div>
    </div>
    <p className="caption">预装批次来自 1 条匿名历史记录。重签、异地货源可用、包价和开封权均为假设。{mode==='WROOM'?'按每 7 日重复一次计算。':'本窗口仅在首日提供一次机会。'}</p>
   </section>
  </div>
  <section className="panel footpanel">
   <Heading title="各观察窗口的同货源比较" note="窗口相互包含，不能相加"/>
   <div className="strips">
    {days.map(d=>{
     const p=data.comp[d].pairs[mode],x=data.windows[d][mode].summary
     return <div key={d} data-selected={d===day}><span>{d} 天 · {x.mixed} 辆加装</span>
      <strong className={tone(p.gain)}>{diff(p.gain)} <small>元</small></strong>
      <small>{x.finance.profit<=0?'企业总账为负':p.gain>0?'该窗口内加装增利':'总账为正，加装减利'}</small></div>})}
   </div>
  </section>
  <p className="endnote"><b>经营基准暂不通过。</b> 真实承运权和实物安全仍缺证据。收入按整批承接和全部本仓原票净运费分别记一次。已计 29 岗整班工资及委托增量成本补差。真实回款、税费、折旧与超时罚额未知。单次对照的原截面与宽截面仅基础车体积取整不同，已核对无加装时的时钟和费用一致。</p>
 </>
}

export function Bounds({data,day,mode}:View){
 const [clock,setClock]=useState<'LOCAL'|'EXT'>('LOCAL')
 const v=data.levels.capacity[clock].byVehicle,a0=data.windows[day][mode].summary
 const e=data.terms.windows[day].cases[mode],u=e.own!,serv=e.service
 return <>
  <div className="columns">
   <section className="panel">
    <Heading title="先核对谁有权承运" note="同一历史日"/>
    <div className="pipeline">{[['14','有价单任务批'],['6','合同车且同点'],['1','可选整批通过'],['0','货权已核实']].map(([n,k])=><div key={k}><strong>{n}</strong><small>{k}</small></div>)}</div>
    <p className="caption">若 6 批均属必接合约，仍有 5 批 {data.terms.eligibility.unserved.tickets} 票没有落实承运。历史车源标记不能证明整车放行权，名义 13 米原车的重量也未通过本模型校验。按 17.5 米重签属于模拟。</p>
   </section>
   <section className="panel">
    <Heading title="委托供应的前提" note={day+' 天 · 加装组'}/>
    <div className="moneylist compact">
     <div><span>固定分池缺口</span><b>{num(a0.supply.fixedShort)} 班 / {num(a0.supply.fixedTickets)} 票</b></div>
     <div><span>同类同档额度可调剂后</span><b>缺 {a0.supply.classShort} 班</b></div>
     <div><span>达到逐车目标仍需原客贡献</span><b>{num(a0.supply.needsPrior)} / {num(a0.supply.used)} 班</b></div>
    </div>
    <p className="caption">若承运方原客付完干线费后没有结余，由我方补到每车目标，企业结余为 {money(serv.ifNoPriorNet)} 元。实际协议未知。</p>
   </section>
  </div>
  <section className="panel">
   <div className="actionline"><Heading title="不引入基础货，本仓能否独立支撑一车？"/><select value={clock} aria-label="本仓扫描时钟" onChange={e=>setClock(e.target.value as 'LOCAL'|'EXT')}><option value="LOCAL">本仓备货时钟</option><option value="EXT">全委托时钟</option></select></div>
   <p className="caption">单独核查 30 天完整到货流，包含重复样本。按同一目的点统计，最早和最晚扫描完成相差不超过 48 小时。金额单位为元。收入上界低于门槛即可排除，高于门槛仍需审查。</p>
   <div className="scroll"><table className="limits"><thead><tr>{['合同车型','单车车费','车费加目标','直立单层上界','仅限重量和体积','未排除窗口数'].map(x=><th key={x}>{x}</th>)}</tr></thead>
    <tbody>{Object.entries(v).map(([k,a])=><tr key={k}><th>{+k/1000} 米</th><td>{money(a.feeFen)}</td><td>{money(a.thresholdFen)}</td>
      <td data-floor={k} className="down">{money(a.maxFen.floor)}</td><td>{money(a.maxFen.unlimited)}</td>
      <td>{a.passingWindowCount.floor} 单层 / {a.passingWindowCount.unlimited} 只限重方</td></tr>)}</tbody>
   </table></div>
   <p className="caption">仅限制重量和体积时忽略承压、摆放、通道和其他费用。这里的窗口大多相互重叠，不能换算成可发车次。</p>
  </section>
  <section className="panel">
   <Heading title="发车和到达分开看" note={day+' 天 · 加装组'}/>
   <div className="stats">
    <Stat title="扫描后 48 小时内离场" value={num(a0.onTime)+' 票'} sub={'分母 '+num(a0.n)+' 票 · 含清场'}/>
    <Stat title="预计 48 小时内到点" value={num(serv.pointProxyWithinH['48'])+' 票'} sub="历史路时仅供情景估算"/>
    <Stat title="观察期末尚未离场" value={num(serv.unsettled.n)+' 票'} sub={'预计在途 '+num(serv.inTransit.n)+' 票'}/>
   </div>
   <p className="caption">预装批的最早扫描为假设。预计到达时间未经签收记录验证。当前 {u.n} 辆车仅来自 {u.support} 条历史整批记录。</p>
  </section>
 </>
}
const titles=['情景','本仓备货','本仓随车','回退','承接整车','双口径达标','委托班数','迟发票','调剂后缺班','收入（元）','成本（元）','结余（元）']
export function Matrix({data,day,mode}:View){
 const all=data.arms.map(x=>{const a=data.windows[day][x.id].summary
  return [x.id+' · '+x.name,a.prepared,a.own,a.back,a.trips,a.trips?a.passes+' / '+a.trips+' 辆':'—',a.supply.used,a.late,a.supply.classShort,
     ...[a.finance.revenue,a.finance.cost,a.finance.profit].map(f=>(f/100).toFixed(2))]})
 const current=data.windows[day][mode].summary
 return <section className="panel">
  <div className="actionline"><Heading title="同一批本仓订单的九种处理方式"/><button className="outline" onClick={()=>csv('经营情景_'+day+'天',[titles,...all])}>导出九组对照</button></div>
  <p className="caption">本仓共 {num(current.n)} 票。加装组在当前时间窗内的货等车均值为 {hours(current.timing.ownWait.total/current.own)}。表内所有结余均在原货包价、委托班次和回款假设下计算。</p>
  <div className="scroll"><table><thead><tr>{titles.map(x=><th key={x}>{x.replace('（元）','')}</th>)}</tr></thead>
   <tbody>{all.map((a,i)=><tr key={i} data-pick={data.arms[i].id===mode}>{a.map((c,j)=>j===0?<th key={j}>{c}</th>:
    <td key={j} className={j===11?tone(+c):''}>{j>=9?num(+c,2):typeof c==='number'?num(c):c}</td>)}</tr>)}</tbody></table></div>
  <p className="caption">固定分池与调剂后能力是两套假设。调剂后若仍缺班，受影响的预约和金额只作诊断。无受控车时达标率留空。1 天与 7 天仅有一次合同机会，每周组与对应的单次组不可当作独立样本。</p>
 </section>
}
