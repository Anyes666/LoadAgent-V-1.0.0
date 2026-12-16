import {type Arm,type Study,amount,hours,qty,pct} from './model'
import {initial,tally,target} from './settle'

export const note:Record<string,string>={
  BRIDGE:'保留原方案中通过新风险筛查、货名具体的作业票。车辆、关单和场地设定同时变化。',
  TRACE:'只对有干品等线索，且同名历史件均重量与体积均在参考区间的货物假设复核通过。',
  CHECK:'主情景假设一般干货可复量，按目的点每 24 小时关单。两组货源同仓作业，整票同车。',
  GENERIC:'在条件复量基础上，对无风险提示的宽泛货名再假定补充证明有效。',
  SEPARATE:'条件复量的相同订单，按 A、B 两组货源分别包车，目的点和关单周期保持不变。',
  TWELVE:'条件复量的相同订单，将关单周期缩短至 12 小时，车辆供给仍为每两小时 6 个号位。',
  STRETCH:'新复量件的等效外形从等边改为长宽高 2∶1∶1。重算组托、装具、整票入厢与时序。',
  BUFFER:'备货场面积、质量及票位额度同时减半，其他条件沿用主情景。'
}
export function Overview({study,arm,choose,route,sample}:{study:Study;arm:Arm;choose:(key:string)=>void;route:(page:string)=>void;sample:()=>void}){
  const current=tally(arm,initial),s=arm.summary
  const point=s.shipped
  const stages:[string,number,string,string][]=[
    ['原始入样',s.n,'含移交和隔离','cargo'],['模拟离场',point,'整票装完并出门','floor'],
    ['投影通过',current.centeredBills,'按装具均匀质量估计','truck'],
    ['全车守时',current.eligibleBills,'同车每票均在 48 小时内','truck'],
    ['经营通过',current.jointBills,'经营方毛利及各方贡献达标','ledger']]
  const hold=arm.orders.filter(b=>b.hard).length
  const clockChange=s.onTimeS-s.onTimeA
  const other=study.arms[arm.control]
  const max=Math.max(...Object.values(study.arms).map(o=>o.summary.trips))
  return <div className="sv-stack" data-summary={arm.id}>
    <div className="sv-kpis">
      {([
        ['新增条件准入',qty(s.newN),'原未解析 817 票中的 '+pct(s.newN/817),'cargo'],
        ['正常离场',qty(s.shipped),'另有 '+qty(s.transferred)+' 票移交，含隔离 '+hold+' 票','floor'],
        ['发车趟数',qty(s.trips),s.mixed?qty(s.mixed)+' 趟装有两组货源':'两组货源分开发车','truck'],
        ['单票按时离场',qty(s.onTimeS),'占发运票 '+pct(s.onTimeS/point)+'，占入样 '+pct(s.onTimeS/s.n),'floor']
      ] as string[][]).map(([k,val,sub,to])=><button className="panel sv-kpi" key={k} onClick={()=>route(to)}>
        <span>{k}<i aria-hidden="true">↗</i></span><strong>{val}</strong><small>{sub}</small>
      </button>)}
    </div>
    <div className="sv-pair">
      <section className="panel sv-pad sv-funnel">
        <header className="sv-card-head"><h2>每一步还剩多少票</h2><span>按整车逐关累计</span></header>
        <div className="sv-funnel-bars">
        {stages.map(([label,value,reason,to],i)=><button key={label} onClick={()=>route(to)} data-gate={i} aria-label={label+' '+value+' 票，'+reason}>
          <span>{label}</span><span className="sv-track"><i style={{width:100*value/s.n+'%'}}/></span>
          <b>{qty(value)}</b><small>{i===0?'总样本':'−'+qty(stages[i-1][1]-value)}</small>
        </button>)}
        </div>
        <p className="sv-sub">先筛投影，再查整车所有票的扫描时效，最后核算。前面的单票指标允许同车其他票迟到。外廓和投影只能检验模型内部条件。</p>
      </section>
      <section className="panel sv-pad sv-verdict">
        <header className="sv-card-head"><h2>每车能达到 3,000 元吗</h2><span>A 经营混合车</span></header>
        <div className="sv-result"><strong data-qualified>{current.jointBills}</strong><em>/ {qty(s.n)} 票联合通过</em></div>
        <p>最高单车净运费代理为 <b>{amount(current.high)}</b>。{current.high<target?'即使车费为零，也达不到毛利目标。':'还要覆盖整车费，并让每个参与方扣除人时后仍有正贡献。'}</p>
        <div className="sv-note">按每车 7,300 元参考价，发车收入合计 {amount(current.income)}，车费 {amount(initial.price*s.trips)}，全仓直接人时折算 {amount(s.staffS)}。</div>
        <div className="sv-links"><button className="sv-link" onClick={()=>route('ledger')}>核算这组车辆 →</button>
        <button className="sv-link" data-example onClick={sample}>查看低价边界例 →</button></div>
      </section>
    </div>
    <section className="panel sv-pad">
      <header className="sv-card-head"><div><h2>对照八种作业条件</h2><p className="sv-sub">点选行切换情景。每行保留同一天的 1,399 票，车次越少不一定越守时。</p></div>
       <span className="sv-marker">当前选中 {arm.name}</span></header>
      <div className="sv-scroll" tabIndex={0} role="region" aria-label="情景比较表">
      <table className="sv-table sv-compare"><thead><tr>{['情景','新增准入','离场票','发车趟数','扫描起按时','到场起按时','投影未过车辆','直接人时','联合通过票'].map(x=><th key={x}>{x}</th>)}</tr></thead>
        <tbody>{Object.values(study.arms).map(a=>{
          const v=a.summary,b=tally(a,initial)
          return <tr key={a.id} aria-selected={a.id===arm.id} onClick={()=>choose(a.id)} data-case={a.id}>
            <td><button aria-pressed={a.id===arm.id}>{a.name}<small>{a.id}</small></button></td>
            <td>{v.newN}</td><td>{v.shipped}</td><td><span className="sv-mini"><i style={{width:100*v.trips/max+'%'}}/></span>{v.trips}</td>
            <td>{v.onTimeS}</td><td>{v.onTimeA}</td><td>{v.trips-v.centered}</td><td>{hours(v.staffS)}</td><td>{b.jointBills}</td>
          </tr>
        })}</tbody>
      </table>
      </div>
      <p className="sv-sub">{other?'本行对照为「'+other.name+'」。'+note[arm.id]:'新仓参照同时变更多项条件，原模型只用于复现核对。'} 原模型已按 14,165 个事件时刻复现，{study.legacy.shipped} 票离场，{study.legacy.trips} 趟车。</p>
    </section>
    <div className="sv-pair sv-half">
      <section className="panel sv-pad">
        <header className="sv-card-head"><h2>扫描前的等待</h2><button className="sv-link" onClick={()=>route('floor')}>定位排队 →</button></header>
        {([['模拟入库扫描',s.onTimeS],['估计到场',s.onTimeA]] as const).map(([label,val])=><div className="sv-time" key={label}>
          <span>{label}</span><span className="sv-track"><i style={{width:100*val/point+'%'}}/></span><b>{val} 票</b></div>)}
        <p className="sv-sub">把起点提前到估计到场，按时离场少 {clockChange} 票。未入仓队列峰值 {s.outsidePeak} 票。单票时效只统计离场的 {point} 票。</p>
      </section>
      <section className="panel sv-pad">
        <header className="sv-card-head"><h2>装具会占用多少空间</h2><button className="sv-link" onClick={()=>route('truck')}>查看装车 →</button></header>
        <div className="sv-metrics">{[
          ['登记体积率',pct(s.declaredMm3/(study.vehicle.limit_mm3*s.trips))],
          ['外廓体积率',pct(s.outerMm3/(study.vehicle.limit_mm3*s.trips))],
          ['底面占用率',pct(s.areaMm2/(17200*2300*s.trips))]
        ].map(([k,v])=><div key={k}><small>{k}</small><b>{v}</b></div>)}</div>
        <p className="sv-sub">含具质量 {qty(s.grossG/1000000,2)} 吨，载具增加 {qty(s.tareG/1000000,2)} 吨。底面积以扣除端部与门洞余量后的 39.56 平方米为分母。</p>
      </section>
    </div>
  </div>
}
