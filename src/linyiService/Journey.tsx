import {type Arm,type Trip,clock,hours} from './model'
import './journey.css'

export function Journey({arm,v,trace}:{arm:Arm;v:Trip;trace:(id:string)=>void}) {
  const members=v.orders.map(id=>arm.orders.find(r=>r.id===id)!)
  const first=Math.min(...members.map(r=>r.ready!))
  const pieces=members.reduce((s,m)=>s+m.pieces,0)
  const points:[string,number][]=[
    ['首票齐备',first],['全车齐货',v.ready],['关单',v.close],['呼叫车辆',v.call],['抵达门外',v.arrive],['门检完成',v.check],
    ['倒车靠台',v.back],['仓门离场',v.exit],['参考到站',v.arrivalProxy],['参考交接',v.receiptProxy]]
  return <section className="panel sv-pad" data-route={v.id}>
    <header className="sv-card-head"><h2>从仓内齐货到目的点交接</h2>
      <span>{v.stop} · {v.orders.length} 票 · {pieces} 件 · {v.units.length} 具</span></header>
    <ol className="sv-route">{points.map(([label,time],i)=>
      <li key={label} data-after={time>v.exit}><small>{label}</small><b>{clock(time)}</b>
        <span>{i===0?'本车首票':time===points[i-1][1]?'同一时刻':'+'+hours(time-points[i-1][1])}</span></li>)}</ol>
    <div className="sv-note">按全车齐备至门检完成计算，货等车 {hours(Math.max(0,v.check-v.ready))}，
      车等货 {hours(Math.max(0,v.ready-v.check))}。关单在全车齐备后，模拟车辆不会提前等货。
      门检后排月台 {hours(v.back-v.check)}，靠台至离场 {hours(v.exit-v.back)}。</div>
    <p className="sv-sub">到站用同点 {v.roadPairs} 个历史发车至到达登记间隔的中位数 {hours(v.roadProxyS)} 回看。
      假设到站即卸，准备 300 秒、每具 90 秒、交接 180 秒。取最短至最长历史间隔时，交接落在 {clock(v.earlyProxy)} 至 {clock(v.lateProxy)}。
      这些时间没有签收记录或承诺时限作证，48 小时只检查仓门离场。</p>
    <details className="sv-routes"><summary>查看同车各票两种计时结果</summary>
      <div className="sv-scroll">
        <table className="sv-table"><thead><tr>{['研究票号','到场估计','扫描开始','到场至扫描','扫描至离场','到场至离场','扫描口径'].map(k=><th key={k}>{k}</th>)}</tr></thead>
          <tbody>{members.map(r=><tr key={r.id}><td><button className="sv-link" onClick={()=>trace(r.id)}>{r.id} →</button></td>
            <td>{clock(r.scan)}</td><td>{clock(r.scanStart)}</td><td>{hours(r.scanStart-r.scan)}</td><td>{hours(r.leadS)}</td>
            <td>{hours(r.leadA)}</td><td><span className={'sv-tag '+(r.timeS?'':'warn')}>{r.timeS?'按时':'超时'}</span></td></tr>)}</tbody>
        </table>
      </div>
    </details>
  </section>
}
