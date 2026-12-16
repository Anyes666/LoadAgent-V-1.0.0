import React,{useState} from 'react'
import {cash,change,estimate,mm,states,type Data,type Fill} from './model'
import {Fields,Note,Out,Pick,Table,Readout} from './common'
function Cargo({x}:{x:Fill}){
 const s=.054
 const [l,w]=x.preload.mm,[a,b]=x.preload.xyz
 return <svg className="truck" viewBox="0 0 1000 172" role="img" aria-label={'底货占长'+mm(l)+'，'+states[x.geom.code]}>
  <rect width={17500*s} height={2450*s} x="20" y="20" strokeWidth="4" stroke="#36525d" fill="#edf4f2"/>
  <rect x={20+a*s} y={20+b*s} width={l*s} height={w*s} rx="3" fill="#425e70"/>
  <text x="570" y="96" fill="#fff" fontSize="29" textAnchor="middle">底货 38 票　·　占长 {mm(l)}</text>
  {x.positions.map((z,i)=><rect key={i} x={20+z[2]*s} y={20+z[3]*s} width={z[5]*s} height={z[6]*s} rx="2" fill={x.geom.pressure?.[1]?'#d98836':'#129481'} stroke="#fff"/>)}
 </svg>
}
function Space({f}:{f:Data}){
 const [day,date]=useState('1'),[shape,set]=useState('P'),[fill,used]=useState('95')
 const row=f.fill.find(x=>x.day===+day&&x.mode===shape&&x.fill===+fill)!
 const all=f.fill.filter(x=>x.mode===shape&&x.fill===+fill)
 return <section className="panel"><div className="row"><h2>已有底货，尾部还放得下吗</h2><Out f={f} c="09" title="下载填充明细"/></div>
 <p>同一车厢按 2.30 × 2.80 m 截面折算底货。填充率越低，空隙越多，底货越占长度。下图仅检查附加票。</p>
 <div className="selectors">
   <Fields id="visit" value={day} onChange={date} label="到货日" options={f.costs.visits.map(v=>[String(v.day),'D'+v.day])}/>
   <Fields id="shape" value={shape} onChange={set} label="摆法" options={[['S','单列'],['P','并排'],['R','全平转'],['D60','两层 60 kg'],['T120','三层 120 kg'],['RT','三层平转']]}/>
   <Pick id="fill" value={fill} onChange={used} options={[['100','填充 100%'],['95','95%'],['90','90%']]}/>
 </div><Cargo x={row}/>
 <div className="row"><b id="kept">{all.filter(x=>x.positions.length).length} / 5 次能装入</b>
 <span>本次{states[row.geom.code]} · 剩余 {row.spareMm} mm · 仅按长度至少需填充 {(row.minimumBps/100).toFixed(2)}%</span></div>
 <p className="caption">深蓝为假设底货。{!row.positions.length?'该次未装入，保留原班。':row.geom.pressure?.[1]?'橙色附加货有倾覆提示。':'绿色附加货未触发倾覆提示。'}未检查底货内部固定。本图不改变上方已完成五次服务的分账。</p>
 </section>
}
export function Buy({f}:{f:Data}){
 const [pct,pay]=useState(100),[secs,tick]=useState(0),[both,station]=useState('yes'),[fee,bill]=useState(0)
 const visits=f.costs.visits
 const rows=visits.map(x=>estimate(x,secs,pct,fee,both==='yes'))
 const all=rows.reduce((t,v)=>t+v.total,0)
 const positive=rows.filter(v=>v.total>0).length
 const direct=rows.reduce((t,v)=>t+v.direct,0)
 const min=Math.min(...rows.map(r=>r.worked))
 function preset(d:number,p:number){
   tick(d);pay(p);station('yes');bill(0)
 }
 return <>
  <div className="split">
   <section className="panel">
    <div className="row"><h2>五次底货发车 · 每次加装一票</h2><button className="export" id="reset" onClick={()=>preset(0,100)}>重置</button></div>
    <p>底货照常发车，比较本地 5 票加装与留在原购位班次。下列调整只用于本页试算。</p>
    <Pick value={both} onChange={station} id="ends" options={[['yes','始发固定 + 到站拆除'],['no','只增加始发时间']]}/>
    <div className="sliders">
     <label htmlFor="refund">可退原班金额比例 <b>{pct}%</b></label>
     <input id="refund" type="range" min={0} max={100} value={pct} onChange={e=>pay(+e.target.value)}/>
     <label htmlFor="seconds">每次每端增加时间 <b>{secs} 秒</b></label>
     <input id="seconds" type="range" min={0} max={1800} step={1} value={secs} onChange={e=>tick(+e.target.value)}/>
     <label htmlFor="newFee">每次新增收费 <b>{cash(fee)} 元</b></label>
     <input id="newFee" type="range" min={0} max={3000} step={1} value={fee} onChange={e=>bill(+e.target.value)}/>
    </div>
    <div className="examples"><button onClick={()=>preset(0,0)}>不可退款</button><button onClick={()=>preset(90,100)}>各 90 秒</button><button onClick={()=>preset(254,100)}>各 254 秒</button><button onClick={()=>preset(300,100)}>各 5 分钟</button></div>
   </section>
   <section className="panel right">
    <h2>对公司结余的影响</h2><p>原班冻结 · 工资不变 · 元</p>
    <div className={'balance '+(all>0?'positive':'')}><span>五次合计</span><strong id="total">{change(all)}</strong></div>
    <Readout list={[['正增量次数',<span id="wins">{positive} / 5</span>],['最小单次增量',change(Math.min(...rows.map(x=>x.total)))],
       ['按秒用工合计',<span id="direct">{change(direct)}</span>],['最低单车作业后余额',<span id="minBal">{cash(min)}</span>]]}/>
    <p>原班按票向下取分。加收底货和本地货物等待，双端时计到站人工与车等候。按秒用工另计始发两人。此范围内均在原离场时限内。</p>
   </section></div>
   <Note>下表沿用固定班表和空闲岗位假设。真实改配权、退款条款和底货固定未知。逐车余额沿用原登记扣项，无法确认新车实际毛利 B。前述额外时间只计入加装的增量。</Note>
   <section className="panel"><div className="row"><h2>逐次拆账 · 元</h2><Out f={f} c="08" title="下载未调参对照"/></div>
   <Table label="加装明细" head={['到货日','本地净额','零退原差额','实际退费','新增等待','到站增支','另收费','本次增量']} rows={rows.map((r,i)=>
   ['D'+r.day,cash(visits[i].net),change(visits[i].combinedZero),cash(r.paid),cash(r.cargo),cash(r.station),cash(fee),change(r.total)])}/>
   <p>零退原差额已含原时钟下的票级变化、底货等待及目的站追加作业。上方试算只对加装生效。</p>
   </section>
   <Space f={f}/>
   <section className="panel"><div className="row"><h2>同样五票，三种采购</h2><Out f={f} c="10" title="下载独立车明细"/></div>
   <p>这里恢复初始账。H09 底货及其收入在各组中相同。每次均假设车辆和月台可用。独立叫车只计加装票的专车支出变化。</p>
   <Table label="同责采购" head={['采购方式','原班全退增量 / 元','原班零退增量 / 元','谁负担整车费']} rows={[
    ['部分舱位','0.00','0.00','承运人经营原班'],['已有底货加装',change(f.buy.frozen),change(f.buy.zero),'公司已负担底货车'],
    ...f.buy.extraTrucks.map(q=>['独立车 · '+mm(q.mm),change(q.full),change(q.zero),'公司另付整车费'])]}/>
   <p>若允许原委托班次重新分组和排队，全流程重排的增量为 {change(f.buy.fullChange)} 元。其中其他订单及补差联动为 {change(f.buy.mixEffect)} 元，不能叠加到原班冻结收益上。</p>
   </section></>
}
