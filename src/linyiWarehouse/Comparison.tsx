import React from 'react'
import {Icon} from '../linyiAutomation/Icons'
import {Hint,Grid,Tag,Jump} from './common'
import {carriers,clock,csv,duration,fen,number,pct,roles,scenarioDetail,txt} from './words'
import type {Index,Nav} from './types'
export function Comparison({ix,nav}:{ix:Index,nav:Nav}){
 const d=ix.data, choices=d.model.scenarios, a=ix.a.summary
 const rows=choices.map(s=>{const m=d.accounts[s.id].summary
   return [s.name,m.orders,m.shipping.n,m.held.n,m.timely,m.late,m.trips,m.cuts[2].exited,m.humanS,m.truckMetrics.volumeRate.mean,
     m.truckMetrics.payloadRate.mean,m.ticketMetrics.dwellS.p50,m.positiveGateBound,m.actualMargin]})
 const paired=d.pairing.BOX_BASE
 const fees=d.prices
 const f=a.fleetBound
 const metrics=d.exposure.scenarios[ix.s.id], basis=metrics.consumption, met=metrics.times
 const delays=met.allDepartures.parts
 const margins=d.access[ix.s.id]
 const stack=d.exposure.paired.threeClocks
 return <>
  <div className="heading"><div><div className="overline">单日样本　/　固定策略</div><h1>情景对照</h1></div>
    <button className="primary" onClick={()=>csv('六情景汇总',[['情景','全部票','模拟离场','留置','48小时内离场','超时离场','车次','72小时截面离场票','人工投入秒','平均外廓容积率','平均载重率','离场票在仓中位秒','非负车费下仍可能达标车次','实测单车毛利'],...rows])}><Icon name="download"/>导出对照</button></div>
  <section className="panel block">
   <div className="panel-title"><h2>六个情景 · 同一批 {number(a.orders)} 票</h2><Tag tone="green">逐票守恒已核对</Tag></div>
   <div className="scroll"><table className="compare"><thead><tr><th>研究情景</th><th>按时 / 全部</th><th>迟发</th><th>留置</th><th>模拟离场</th><th>车次</th><th>外廓容积率</th><th>在仓中位</th><th>人工投入</th></tr></thead>
     <tbody>{choices.map(s=>{const q=d.accounts[s.id].summary;return <tr key={s.id} className={s.id===ix.s.id?'highlight':''}>
       <td><button className="textlink" onClick={()=>nav.scene(s.id)}>{s.name}</button></td>
       <td><b>{q.timely}</b> · {pct(q.timely/q.orders)}</td><td>{q.late}</td><td>{number(q.held.n)}</td><td>{q.shipping.n} 票</td><td>{q.trips}</td>
       <td>{pct(q.truckMetrics.volumeRate.mean,2)}</td><td>{duration(q.ticketMetrics.dwellS.p50)}</td><td>{(q.humanS/3600).toFixed(1)} h</td></tr>})}</tbody></table></div>
   <div className="hintline">{scenarioDetail[ix.s.id]}。在仓中位数仅统计已模拟离场票，按时比例的分母是全体票。人工投入为岗位活动时间之和。</div>
   <Hint>仅普通托与标准情景共有 {paired.common} 票。开放专具后，这批共同票中超时离场从 {paired.commonLateLeft} 票变为 {paired.commonLateRight} 票，在仓时间差中位数为 {duration(paired.dwellDeltaS.p50)}。作业覆盖和时效应一起看。</Hint>
  </section>
  <div className="summary-grid">
    <section className="panel block">
      <div className="panel-title"><h2>全量覆盖与留置</h2><Tag>{ix.s.name}</Tag></div>
      <div className="bars">{([['票数','n'],['件数','pieces'],['重量','weightG'],['申报体积','declaredMm3'],['登记运费','freightFen']] as const).map(([label,k])=>
        <div key={k}><span>{label}</span><i><b style={{width:pct(a.shipping[k]/a.total[k],4)}}/></i><b>{pct(a.shipping[k]/a.total[k],2)}</b></div>)}</div>
      <div className="section-head"><h3>留置原因</h3><b>{number(a.held.n)} 票</b></div>
      <Grid rows={Object.entries(a.holdReasons as Record<string,number>).sort((a,b)=>b[1]-a[1]).map(([k,n])=>[txt(k),n+' 票'])}/>
      <Hint>按目的网点匹配取样，{d.raw.same_department} 票另有同名发货部门。全部进入一个模拟仓是研究假设。</Hint>
    </section>
    <section className="panel block">
      <div className="panel-title"><h2>经营条件核对</h2><Tag tone="amber">未通过</Tag></div>
      <h3 className="hero-num">{fen(f.freightFen)}<span>处理票的登记运费合计</span></h3>
      <Grid rows={[['单车目标',fen(fees.targetFen)],['车次最高登记运费',fen(a.upperBoundMaxFen)],
        ['最低需车数',f.capacityLowerBound+' 辆'],['收入最多支撑',f.maxAffordableVehicles+' 辆'],['单票车次',a.singleBillTrips+' 趟'],['可负担非负车费',a.positiveGateBound+' 趟']]}/>
      <Hint tone="gold">即使车费为零，当前覆盖货量的登记运费也无法支持全部车辆达到目标。最低需车数按单排净距、载具数、核载和外廓体积取最大下界。</Hint>
      <p className="muted text">模拟离场只用于测算资源需求。待核实实际采购价、报表车毛利和超时罚金。尚未验证经营放行。</p>
    </section>
  </div>
  <section className="panel block">
    <div className="panel-title"><h2>分时截面</h2><span className="muted">从研究日零时起算</span></div>
    <div className="scroll"><table><thead><tr><th>观察时刻</th><th>按时离场</th><th>已迟发</th><th>未离场待处理</th><th>已登记留置</th><th>逾期未发</th><th>累计超时暴露</th></tr></thead>
    <tbody>{a.cuts.map((r:any)=><tr key={r.at}><td><Jump onClick={()=>nav.floor(r.at)}>{r.at/3600} 小时</Jump></td>
       <td>{r.timely}</td><td>{r.late}</td><td>{r.queued}</td><td>{r.held}</td><td>{r.lateOpen}</td><td>{r.lateExposure}</td></tr>)}</tbody></table></div>
    <p className="hintline">每票按估计扫描起算。恰好 48 小时不记超时。累计暴露含已迟发和逾期未发，未换算罚款。末车离场在 {clock(a.lastExit)}。</p>
  </section>
  <div className="summary-grid">
    <section className="panel block">
      <div className="panel-title"><h2>专具尺寸敏感性</h2><Tag>9.6 米候选票</Tag></div>
      <div className="scroll"><table><thead><tr><th>形态</th><th>总票</th><th>基准</th><th>扁宽</th><th>窄高</th></tr></thead>
       <tbody>{carriers.slice(1).map(k=>{const v=d.raw.fixture_profiles[k];return <tr key={k}><td>{txt(k)}</td>
        <td>{v.base.tickets}</td><td>{v.base.pass_96}</td><td>{v.squat.pass_96}</td><td>{v.slender.pass_96}</td></tr>})}</tbody></table></div>
      <p className="muted text">三组只改变形状比例，保留原件数、重量、申报体积。仅基准组进入专具作业时钟。</p>
    </section>
    <section className="panel block">
      <div className="panel-title"><h2>作业消耗</h2><Tag>本情景全程</Tag></div>
      <Grid rows={[['人工介入',a.humanInterventions+' 次'],['人工活动',(a.humanS/3600).toFixed(2)+' 人时'],
        ...fees.operatorPools.map((k:string):[string,string]=>[roles[k],(ix.a.resources.byRole[k].activeS/3600).toFixed(2)+' 人时']),
        ['缠膜贴标',a.consumables.wrapAndLabels+' 托'],['入厢作业',a.handledUnits+' 单元'],['整车固定复核',a.trips+' 次']]}/>
      <Hint>按历史试算参数 36 元/人时计，岗位活动折算 {fen(a.illustrationFen)}。未计闲时薪资、设备、能源和运输等费用，不代表实际总成本。</Hint>
    </section>
  </div>
  <section className="panel block">
    <div className="panel-title"><h2>载具占用与运输</h2><Tag>{ix.s.name} · 仅模拟离场</Tag></div>
    <div className="scroll"><table><thead><tr>
      <th>货类</th><th>票数</th><th>迟发票</th><th>单元</th><th>车次</th><th>货重 kg</th><th>载具包装 kg</th><th>申报 m³</th><th>外廓 m³</th></tr></thead>
      <tbody>{carriers.map(k=>{
        const z=basis.byKind[k]
        return <tr key={k}><td>{txt(k)}</td><td>{z.tickets}</td><td>{z.late}</td><td>{z.units}</td><td>{z.trips}</td>
          <td>{number(z.netG/1e3,2)}</td><td>{number(z.tareG/1e3,2)}</td>
          <td>{number(z.declaredMm3/1e9,2)}</td><td>{number(z.outerMm3/1e9,2)}</td></tr>})}
        <tr className="highlight"><td>合计</td><td>{a.shipping.n}</td><td>{a.late}</td><td>{a.handledUnits}</td><td>{a.trips}</td>
          <td>{number(a.shipping.weightG/1e3,2)}</td><td>{number(basis.deadweightG/1e3,2)}</td>
          <td>{number(a.shipping.declaredMm3/1e9,2)}</td><td>{number(basis.volumeMm3/1e9,2)}</td></tr>
      </tbody></table></div>
    <Hint>外廓含空隙、承托和固定用空间。按当前假设，载具包装占随车总重的 {pct(basis.deadweightG/basis.grossG)}。装载率上升可能仅由外廓扩大造成，需同步看登记货重、覆盖和实际成本。</Hint>
  </section>
  <div className="summary-grid">
    <section className="panel block">
      <div className="panel-title"><h2>等待与超时</h2><Tag>模拟离场 {a.shipping.n} 票</Tag></div>
      <Grid rows={[['等载具或存位',met.allDepartures.waitedForEither+' 票'],['仅缺存位累计',number(delays.stageOnlyS.seconds/3600,1)+' 票时'],
        ['仅缺载具累计',number(delays.stockOnlyS.seconds/3600,1)+' 票时'],['同时缺两项',number(delays.bothS.seconds/3600,1)+' 票时'],
        ['货等车',a.cargoWaitCount+' 车'],['车等货',a.truckWaitCount+' 车'],
        ['门外排队',a.outsideWaitCount+' 车'],['已齐备等靠台',a.dockQueueCount+' 车']]}/>
      <p className="muted text">以首个超时节点划分。{met.firstPastDeadline.decision??0} 票在分流结束时已超时，另有 {met.firstPastDeadline.reserve??0} 票在等待整票预占期间超时。票时为各票经历的小时数相加。</p>
      <Hint>标准情景与两组入仓估计共有 {stack.eligible} 票模拟离场。{stack.lateInNClocks['3']} 票在三组中均迟发，{stack.switched} 票随入仓估计变化而改变判断。</Hint>
    </section>
    <section className="panel block">
      <div className="panel-title"><h2>装卸通道核对</h2><Tag>沿门法线直进直出</Tag></div>
      <Grid rows={[['装入与反序卸出',margins.units+' 个单元'],['每个方向查验',margins.pairChecksPerDirection+' 对'],
        ['最小单侧门余量',margins.minimumMm.sideEach+' mm'],['最小门高余量',margins.minimumMm.liftPlusTop+' mm'],
        ['最小相邻间距',margins.minimumMm.prior+' mm'],['最小名义端距',margins.minimumMm.nominalFront+' mm']]}/>
      <p className="muted text">若装具沿行驶方向向前伸出货物 51 mm，{margins.sensitivity.forward.find((v:any)=>v.extraMm===51).exceeded.units} 个位置会超出可用间距。该试算仅改变单个余量参数。</p>
      <Hint tone="gold">门框余量依据货物和载具外廓计算，抬升和机具需共用这部分空间。完整车厢内伸量、实机扫掠和受力未核定。</Hint>
    </section>
  </div>
  <section className="panel block"><div className="panel-title"><h2>证据范围</h2><Tag>LY-WH-1.0 · 作业参数 1.1</Tag></div>
    <p className="text">AnyLogic 8.9.10 个人学习版生成整仓事件。浏览器直接读取该批记录。普通箱有 37 种单托轨迹，专具有六组工程假设。没有完成整仓实体碰撞、货物强度、轴荷或紧急制动认证。</p>
    <p className="note mono">原生批次 {d.proof.run}　 ·　独立核验 {d.proof.verify}　 ·　{d.proof.ticks} 个原生事件时刻</p>
    <p className="note mono">原生结果 SHA-256　{d.proof.result}</p>
  </section>
 </>
}
