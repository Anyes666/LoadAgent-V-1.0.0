import React,{useMemo,useState} from 'react'
import {Icon} from '../linyiAutomation/Icons'
import {Grid,Hint,Jump,PlaybackBar,Tag} from './common'
import type {Index,Nav,Op} from './types'
import {clock,duration,number,pct,roles,step,unitName,carriers,txt} from './words'

export const zones=[
  ['收货核验','RFID','REVIEW'],['自动码托','BELT','DWS','CELL','ARM','MAG','LIFT','WRAP','PAD'],
  ['专具作业','TABLE','RIG','TECH','SHUTTLE'],['转运暂存','AGV','GANTRY','STAGE'],['门岗与装车','GATE','PARK','YARD','DOCK','FORK','INSPECTOR']
]
function snapshot(ix:Index,t:number){
  const active=ix.run.ops.filter(r=>r[3]<=t&&t<r[4])
  const assets=new Map(ix.run.locks.filter(r=>r[2]<=t&&t<r[3]).map(row=>[row[1],row]))
  const no=new Set(ix.run.orders.filter(r=>r.scan<=t).map(o=>o.id))
  let held=0, sent=0, late=0, awaiting=0, outside=0,loading=0,pre=0,buffer=0, overflow=0,overMm3=0,holdMm3=0
  const balance=new Map<string,number>()
  for(const [stamp,kind,,amount] of ix.run.stock)if(stamp<=t)balance.set(kind,amount)
  const lacking=[0,0,0]
  const free=ix.data.model.params.stageCount-[...assets.keys()].filter(k=>k.startsWith('STAGE.')).length
  for(const o of ix.run.orders){
    if(!no.has(o.id))continue
    const departed=o.exit!=null&&o.exit<=t
    if(departed)sent++
    else if(o.hold!=null&&o.hold<=t){
      held++
      const size=ix.tickets.get(o.id)!.declaredMm3
      if(o.holdArea==='OVERFLOW'){overflow++;overMm3+=size}else holdMm3+=size
    }
    else if(o.decision>t)pre++
    else if(o.reserved==null||o.reserved>t){
      awaiting++
      const units=ix.tickets.get(o.id)!.units
      const stock=(balance.get(units[0].carrier)??0)<units.length,slots=free<units.length
      if(stock||slots)lacking[stock&&slots?2:stock?0:1]++
    }
    else if(o.ready!=null&&o.ready<=t)buffer++
    else loading++
    if((departed?o.exit!:t)-o.scan>ix.data.model.params.deadlineS)late++
  }
  for(const truck of ix.run.trips)if(truck.arrive<=t && t<truck.check-ix.data.model.params.checkS)outside++
  const reviews=ix.run.ops.filter(o=>o[1]==='REVIEW'&&o[2]<=t&&t<o[3]).length
  const done=ix.run.trips.filter(x=>x.exit<=t).length
  return {n:no.size,pre,awaiting,buffer,loading,held,sent,late,overflow,outside,reviews,done,active,assets,
    overMm3,holdMm3,free,balance,lacking}
}
export function Floor({ix,nav,instant}:{ix:Index,nav:Nav,instant:number}){
  const [at,time]=useState(Math.min(ix.end,Math.floor(instant)))
  const t=Math.floor(at)
  const [role,select]=useState('REVIEW')
  const summary=ix.a.summary
  const q=useMemo(()=>snapshot(ix,t),[ix,t])
  const active=ix.a.resources.byRole[role]
  const visits=useMemo(()=>ix.run.locks.filter(a=>a[1].startsWith(role+'.')).sort((a,b)=>a[2]-b[2]),[ix,role])
  const pick=(id:string,op?:string)=>{
    if(ix.trucks.has(id))nav.trip(id)
    else if(ix.units.has(id))nav.unit(id,op)
    else nav.bill(id)
  }
  const bins:[string,number,string][]=[['待分流',q.pre,'#7f94b2'],['待载具与存位',q.awaiting,'#ba843d'],
    ['加工与转运',q.loading,'#3f77bd'],['齐备待离场',q.buffer,'#49b2b1'],['已离场',q.sent,'#007970'],['留置',q.held,'#d3a15a']]
  const range=Math.min(ix.end,Math.max(3600,ix.end/24))
  const timeline=useMemo(()=>Array.from({length:Math.ceil(ix.end/range)},(_,i)=>{
    let used=0
    for(const r of visits)used+=Math.max(0,Math.min(r[3],(i+1)*range)-Math.max(r[2],i*range))
    return used/(active.capacity*Math.min(range,ix.end-i*range))
  }),[visits,range,ix.end,active])
  const markers=[{t:0,name:'开始'},{t:86400,name:'24 h'},{t:172800,name:'48 h'},{t:259200,name:'72 h'},{t:ix.end,name:'末次作业'}]
  return <>
    <div className="heading"><div><div className="overline">离散事件回放　/　{ix.s.name}</div><h1>整仓进度</h1></div>
      <div className="simdate"><Icon name="clock" size={20}/>{clock(t)}</div></div>
    <section className="panel block timeline">
      <div className="flow-sum">
        <div>累计入仓<b data-testid="arrived">{number(q.n)}<small> 票</small></b></div>
        <div>累计离场<b data-testid="left">{q.sent}<small> 票 · {q.done} 车</small></b></div>
        <div>累计留置<b data-testid="held">{number(q.held)}<small> 票</small></b></div>
        <div>已超 48 小时<b data-testid="at-risk" className={q.late?'orange':''}>{number(q.late)}<small> 票</small></b></div>
        <div>门外待检<b>{q.outside}<small> 车</small></b></div>
      </div>
      <div className="stackbar">{bins.map(([n,v,c])=><i key={n} title={n+' '+v} style={{width:pct(v/Math.max(1,q.n),5),background:c}}/>)}</div>
      <div className="legend">{bins.map(([n,v,c])=><span key={n}><i style={{background:c}}/>{n} <b>{number(v)}</b></span>)}</div>
      <PlaybackBar start={0} end={ix.end} value={at} set={time} scale={1800} coarse markers={markers}/>
    </section>
    <div className="floor-grid">
      <section className="panel block">
        <div className="panel-title"><h2>实时资源占用</h2><div className="legend"><span><i className="busy"/>作业</span><span><i className="lease"/>持有等待</span><span><i className="idle"/>空闲</span></div></div>
        <div className="zonebox">
          {zones.map(([name,...rr])=><div className="zone" key={name}>
            <b>{name}</b>
            <div>{rr.map(k=>{
              const cap=ix.a.resources.byRole[k].capacity
              const arr=Array.from({length:cap},(_,i)=>k+'.'+(i+1))
              const busy=arr.filter(a=>q.assets.has(a)).length
              return <button key={k} data-role={k} aria-pressed={role===k} className="machine" onClick={()=>select(k)}>
               <span>{roles[k]} <small>{busy}/{cap}</small></span><div>{arr.map(a=><i key={a} className={q.assets.has(a)?q.active.some(row=>row[5].includes(a))?'busy':'lease':'idle'}/>)}</div>
              </button>
            })}</div>
          </div>)}
        </div>
        <Hint tone="gold">当前 {number(q.reviews)} 票等待人工复核，{number(q.overflow)} 票超出留置额度。门外和超额需求未分配实体库位。</Hint>
      </section>
      <section className="panel block resource">
        <div className="panel-title"><h2>{roles[role]}</h2><Tag>并行 {active.capacity} 个</Tag></div>
        <div className="resource-list">
          {Array.from({length:active.capacity},(_,i)=>{
            const k=role+'.'+(i+1),lock=q.assets.get(k),op=q.active.find(z=>z[5].includes(k))
            return <div key={k} className="resource-row"><span>{unitName(k)}</span>
              {lock?<><span>{op?step[op[1]]:'持有等待'}</span><Jump onClick={()=>pick(lock[0],op?.[1])}>{lock[0]}</Jump></>:<Tag>空闲</Tag>}</div>
          })}
        </div>
        <div className="section-head"><h3>占用率时序</h3><span>点击柱条定位</span></div>
        <div className="activity-chart">{timeline.map((v,i)=><button key={i} className={Math.floor(t/range)===i?'here':''}
          title={clock(i*range)+' · '+pct(v)} aria-label={clock(i*range)+' 占用率 '+pct(v)}
          onClick={()=>time(Math.floor(i*range+range/2))}><i style={{height:pct(v,3)}}/></button>)}</div>
        <div className="track-text"><span>入仓日零时</span><span>{clock(ix.end)}</span></div>
        <div className="metrics-3"><div>前 72 h 占用<b>{pct(active.occupiedShareCut)}</b></div><div>前 72 h 作业<b>{pct(active.activeShareCut)}</b></div><div>累计占用<b>{(active.occupiedS/3600).toFixed(1)} h</b></div></div>
        <div className="section-head"><h3>下一次占用</h3><span>全部 {visits.length} 段</span></div>
        {visits.filter(v=>v[2]>t).slice(0,3).map(v=><button className="event" key={v[0]+v[1]+v[2]} onClick={()=>time(v[2])}>
          <span>{clock(v[2])}</span><b>{v[0]}</b><span>{duration(v[3]-v[2])}</span></button>)}
        {!visits.some(v=>v[2]>t)&&<p className="muted text">本情景没有后续占用。</p>}
      </section>
    </div>
    <div className="summary-grid">
      <section className="panel block">
        <div className="panel-title"><h2>全票预占与领用</h2><Tag>剩余 {q.free} 个暂存位</Tag></div>
        <div className="metrics-3">{['仅缺载具','仅缺暂存位','两者均缺'].map((v,i)=>
          <div key={v}>{v}<b data-lack={i}>{q.lacking[i]} 票</b></div>)}</div>
        <div className="section-head"><h3>载具可领用量</h3><span>每 8 小时补至上限</span></div>
        <div className="bars">{carriers.map(k=>{
          const left=q.balance.get(k)??0,max=ix.data.model.params.stock[k]
          return <div key={k}><span>{txt(k)}</span><i><b style={{width:pct(left/max,4)}}/></i>
            <b data-stock={k}>{left} / {max}</b></div>
        })}</div>
        <p className="muted text">载具按整票预留，随货离场。这里是可领用余额，供托机每叠八托的动作另行记录。</p>
      </section>
      <section className="panel block">
        <div className="panel-title"><h2>异常与留置需求</h2><Tag tone={q.overflow?'amber':''}>共 {number(q.held)} 票</Tag></div>
        <Grid rows={[[ '待复核',number(q.reviews)+' 票'],['已占用额度',number(q.held-q.overflow)+' 票'],
          ['已占体积',number(q.holdMm3/1e9,3)+' m³'],['留置额度',number(ix.data.model.params.holdMm3/1e9)+' m³'],
          ['超出额度',number(q.overflow)+' 票'],['超额体积',number(q.overMm3/1e9,3)+' m³']]}/>
        <Hint tone="gold">留置额度只控制登记体积。超过额度的货仍由收货端待处置，未模拟场外实物排布、退货和赔付。留置时效继续累积。</Hint>
      </section>
    </div>
    <section className="panel block">
      <div className="panel-title"><h2>当前在执行的作业</h2><Tag>{q.active.length} 项</Tag></div>
      <div className="scroll"><table><thead><tr><th>主体</th><th>工序</th><th>执行资源</th><th>就绪</th><th>开始</th><th>结束</th><th>排队</th><th>作业</th></tr></thead>
        <tbody>{q.active.map((a:Op)=><tr key={a[0]}><td><Jump onClick={()=>pick(a[0],a[1])}>{a[0]}</Jump></td><td>{step[a[1]]}</td><td>{a[5].map(unitName).join(' · ')||'外部过程'}</td>
          {a.slice(2,5).map((v,i)=><td key={i}>{clock(v as number)}</td>)}<td>{duration(a[3]-a[2])}</td><td>{duration(a[4]-a[3])}</td></tr>)}</tbody>
      </table></div>
      {!q.active.length&&<p className="text muted">此刻没有活动。<button className="textlink" onClick={()=>time(ix.run.ops.find(v=>v[3]>t)?.[3]??ix.run.ops[0][3])}>跳到下一项作业</button></p>}
      <p className="muted text">最后一车于 {clock(summary.lastExit)} 离场。超时统计包含已经迟发和当前仍未离场的逾期货，未计算罚金。资源占用含工序之间的持有等待，空闲不等于可撤销岗位。</p>
    </section>
  </>
}
