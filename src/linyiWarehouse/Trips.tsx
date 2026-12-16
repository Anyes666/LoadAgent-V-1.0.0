import React,{useState} from 'react'
import {Icon} from '../linyiAutomation/Icons'
import {LoadingButton} from './loading/Loading'
import {Grid,Hint,Jump,OpsTable,Pager,Tag,Empty} from './common'
import {clock,csv,duration,fen,number,pct,txt,unitName,carriers} from './words'
import type {Index,Nav,Trip} from './types'

function Placement({t,ix,nav}:{t:Trip,ix:Index,nav:Nav}){
  const box=ix.data.model.params.truck
  const [length,width]=box.mm
  const sx=625/length
  const base=36, top=40
  return <div className="placement">
    <svg viewBox="0 0 738 237" role="img" aria-label="按整车台账绘制的车厢俯视图">
      <path d="M36 25V15H661V25" fill="none" stroke="#8399ab" strokeWidth="1.4"/>
      <rect x="287" y="4" width="134" height="21" fill="#f3f7f9"/><text x="354" y="19" textAnchor="middle">内长 9,600 mm</text>
      <rect x={base} y={top} width={length*sx} height={width*sx} fill="#fff" stroke="#7891a4" strokeWidth="2" rx={3}/>
      <g stroke="#d7e1e8" strokeDasharray="5 5">{Array.from({length:9},(_,i)=><line key={i} x1={base+(i+1)*sx*1000} x2={base+(i+1)*sx*1000} y1={top} y2={top+width*sx}/>)}</g>
      <path d="M667 54H696L720 77V162L697 184H667Z" fill="#d5e4e9" stroke="#7b95a9"/>
      <path d="M698 70L714 85V155L698 169Z" fill="#7397a9"/>
      <path d="M36 40 9 21M36 199 9 218" fill="none" stroke="#7891a4" strokeWidth="4"/>
      <text x="691" y="124" textAnchor="middle">前</text>
      <text x="35" y="226">门端</text><text x="661" y="226" textAnchor="end">先装深位，后装近门位</text>
      {t.placements.map(([id,x,y],i)=>{
        const unit=ix.units.get(id)!,w=unit.mm[0]*sx,h=unit.mm[1]*sx
        return <g className="load-square" key={id} transform={'translate('+(base+x*sx)+' '+(top+y*sx)+')'}
          tabIndex={0} role="button" aria-label={'查看单元 '+id} onClick={()=>nav.unit(id)} onKeyDown={e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();nav.unit(id)}}}>
          <title>{id} · {number(unit.grossG/1000,3)} kg</title>
          <rect width={w} height={h} rx={2} fill={i%2?'#5eabb2':'#157e7a'}/>
          <path d={'M7 7H'+(w-7)+'V'+(h-7)+'H7Z'} fill="none" stroke="white" opacity=".55"/>
          <text x={w/2} y={h/2+6} textAnchor="middle" style={{fill:'white',fontSize:17,fontWeight:700}}>{i+1}</text>
        </g>
      })}
    </svg>
  </div>
}
export function Trips({ix,nav,open}:{ix:Index,nav:Nav,open:string}){
  const list=ix.run.trips
  const [id,select]=useState(ix.trucks.has(open)?open:(list.find(x=>x.units.length>=4)??list[0]).id)
  const [page,pageTo]=useState(Math.max(0,Math.floor(list.findIndex(v=>v.id===id)/12)))
  const [query,search]=useState(''),[choice,filter]=useState(''),[quote,price]=useState('')
  const get=(q:string,c:string)=>list.filter(v=>(!c||v.carrier===c)&&[v.id,v.stop,...v.orders].join(' ').toUpperCase().includes(q.trim().toUpperCase()))
  const change=(q:string,c:string)=>{search(q);filter(c);pageTo(0);price('');select(get(q,c)[0]?.id??list[0].id)}
  const rows=get(query,choice)
  const t=ix.trucks.get(id)!,v=ix.a.trips[id]
  const amount=/^(?:\d{1,8})(?:\.\d{1,2})?$/.test(quote)?Math.round(Number(quote)*100):null
  const threshold=ix.data.prices.targetFen
  const billings=rows.map(r=>{const z=ix.a.trips[r.id]
    return [ix.s.id,r.id,r.stop,txt(r.carrier),r.orders.join('|'),r.units.length,r.grossG,r.outerMm3,clock(r.ready),
     clock(r.arrive),clock(r.check),clock(r.back),clock(r.exit),z.truckWaitS,z.cargoWaitS,z.dockQueueS,z.outsideWaitS,
     z.freightFen,z.maxQuoteFen,null,null,null,clock(z.proxyArrival),z.historicalN,z.proxyMin-r.exit,z.proxyMax-r.exit,
     z.unloadServiceS,clock(z.proxyReceiptNoQueue),z.sharedOperatorS,z.tareG,z.envelopeCentreFromDoorMm,z.waitingForOfferS]})
  return <>
    <div className="heading"><div><div className="overline">固定车单　/　9.6 米单程外调</div><h1>车次核算</h1></div>
      <button className="primary" onClick={()=>csv(ix.s.id+'-车次核算',[
        ['情景','车次','研究点','载具类型','模拟票号','单元数','毛重克','外廓立方毫米','齐备','到门','完成门检','开始靠台','离场','车等货秒','货等车秒','齐备排队秒','门外排队秒','登记运费分','门槛容许车费分','真实车费分','实际差额分','上报单车毛利分','登记路时回看到达','登记样本数',
         '登记时差最小秒','登记时差最大秒','假设卸车秒','无排队交接估计','随车复核人工秒','载具包装克','假设纵向质心距门毫米','等后续外调波次秒'],...billings])}>
        <Icon name="download"/>导出当前 {rows.length} 车</button></div>
    <div className="ledger-layout">
      <section className="panel ledger-index">
        <div className="searchline"><input aria-label="搜索车次" placeholder="查车次、票号或研究点" value={query} onChange={e=>change(e.target.value,choice)}/>
          <select aria-label="车次筛选" value={choice} onChange={e=>change(query,e.target.value)}>
            <option value="">全部车次</option>{carriers.filter(k=>list.some(v=>v.carrier===k)).map(k=><option value={k} key={k}>{txt(k)}</option>)}
          </select></div>
        <div className="list-cols truck"><span>车次</span><span>研究点</span><span>单元</span><span>容积率</span></div>
        {rows.slice(page*12,(page+1)*12).map(q=><button key={q.id} className="list-cols truck row" aria-pressed={id===q.id}
          onClick={()=>{select(q.id);price('')}}><b>{q.id}</b><span>{q.stop}</span><span>{q.units.length}</span><b>{pct(ix.a.trips[q.id].volumeRate)}</b></button>)}
        {!rows.length&&<Empty/>}
        <Pager n={rows.length} per={12} page={page} set={n=>{pageTo(n);select(rows[n*12].id);price('')}}/>
      </section>
      {!rows.length?<section className="panel block"><Hint>没有符合条件的车次。</Hint></section>:<article className="panel block profile">
        <div className="panel-title"><h2>{t.id}　{t.stop}</h2><Tag tone="blue">{unitName(t.bay)} · {txt(t.carrier)}</Tag></div>
        <div className="metrics-3"><div>外廓容积率<b>{pct(v.volumeRate)}</b></div><div>载重利用率<b>{pct(v.payloadRate)}</b></div><div>纵向占用率<b>{pct(v.lengthRate)}</b></div></div>
        <Placement t={t} ix={ix} nav={nav}/>
        <div className="buttons"><LoadingButton ix={ix} truck={t} id={t.units[0]}/>{t.orders.map(i=><Jump key={i} onClick={()=>nav.bill(i)}>{i} · {ix.tickets.get(i)!.pieces} 件</Jump>)}</div>
        <p className="muted text">{t.units.length} 个单元合计 {number(t.grossG/1000,3)} kg，含载具包装 {number(v.tareG/1000,3)} kg。按单元中心估计，纵向质量中心离门端 {number(v.envelopeCentreFromDoorMm,1)} mm。轴荷、绑扎强度和制动稳定性未知。</p>
        <div className="section-head"><h3>单车毛利目标</h3><strong>{fen(threshold)}</strong></div>
        <Grid rows={[['登记运费合计',fen(v.freightFen)],['达到目标的车费上限',fen(v.maxQuoteFen)],
          ['收入减实际车费',fen(v.grossProxyFen)],['报表单车毛利',fen(v.reportedVehicleGrossFen)]]}/>
        <Hint tone="gold">{v.maxQuoteFen<0?'假设只计本车登记运费，即使车费为零也达不到目标。':'还需有效车费并核对实际扣项。'} 历史结算干线费合计 {fen(v.sourceSettledLineFen)}，不作本车报价。</Hint>
        <div className="try-price"><label>情景车费（元）<input inputMode="decimal" aria-label="情景车费" placeholder="输入金额试算" value={quote} onChange={e=>price(e.target.value)}/></label>
        <div><span>仅收入减假定车费</span><b>{amount===null?(quote?'请输入有效金额':'待输入'):fen(v.freightFen-amount)}</b></div></div>
        <p className="muted text">仅本页试算。没有写入模型，也没有扣除仓内费用、罚款及其他支出。</p>
        <div className="section-head"><h3>等待分解</h3><Jump onClick={()=>nav.floor(t.back)}>定位靠台</Jump></div>
        <Grid rows={[['波次关单',clock(t.close)],['取得外调名额',clock(t.call)],['错过波次后等待',duration(v.waitingForOfferS)],['货等车至到门',duration(v.cargoWaitBeforeArrivalS)],
          ['全车齐备',clock(t.ready)],['抵达门外',clock(t.arrive)],['门外等候',duration(v.outsideWaitS)],['完成门检',clock(t.check)],
          ['货等车至门检完成',duration(v.cargoWaitS)],['车等货',duration(v.truckWaitS)],['齐备后等月台',duration(v.dockQueueS)],['模拟离场',clock(t.exit)]]}/>
        <p className="muted text">货等车显示到门和门检完成两个终点。两项可能重叠，等外调名额也可能与仓内作业并行，不重复累加。</p>
        <div className="section-head"><h3>下游时效回看</h3><Tag>同点 {v.historicalN} 批</Tag></div>
        <Grid rows={[['登记时差中位数',duration(v.proxyArrival-t.exit)],['代理到达',clock(v.proxyArrival)],
          ['假设卸货用时',duration(v.unloadServiceS)],['不排队交接',clock(v.proxyReceiptNoQueue)]]}/>
        <Hint>发到登记间隔仅供事后回看。研究日开始前完整配对为零，未将该信息用于叫车。企业承诺时刻、实际到达、卸货排队和签收均未知。</Hint>
        <div className="section-head"><h3>随车作业</h3><span>从外调确认到出仓</span></div>
        <OpsTable rows={ix.ops.get(t.id)!} onPick={op=>nav.floor(op[3])}/>
      </article>}
    </div>
  </>
}
