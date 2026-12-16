import {useCallback, useEffect, useMemo, useState} from 'react'
import {action, carrier, clock, pct, qty, type Arm, type Trip} from './model'
import {contains, loadingAt, schedule, vehicle, type Schedule} from './rig/loading'
import {LoadScene} from './rig/LoadScene'
import {Handoff} from './rig/Handoff'
import './Truck.css'

type Props = {focus?:string;arm:Arm;trip:Trip;trace:(id:string)=>void;balance:()=>void;choose:(id:string)=>void}
const kg = (g:number)=>qty(g/1000,3)+' kg'
const signed = (v:number)=>(v>0?'+':'')+qty(v,2)

function Picker({arm,trip,balance,choose}:Omit<Props,'trace'>) {
  const index = arm.trips.findIndex(t=>t.id===trip.id)
  const failures = arm.trips.filter(t=>!t.projection.centered)
  const next = arm.trips.find((t,i)=>i>index && !t.projection.centered) ?? failures[0]
  return <div className="panel slt-picker">
    <div className="slt-trips">
      <button type="button" aria-label="上一车" disabled={index<=0} onClick={()=>choose(arm.trips[index-1].id)}>‹</button>
      <select value={trip.id} aria-label="选择车次" data-trip-select onChange={e=>choose(e.currentTarget.value)}>
        {arm.trips.map(t=><option key={t.id} value={t.id}>
          {t.id} · {t.stop} · {t.units.length} 个货位{t.mixed?' · 混装':''}{t.projection.centered?'':' · 投影越界'}
        </option>)}
      </select>
      <button type="button" aria-label="下一车" disabled={index===arm.trips.length-1} onClick={()=>choose(arm.trips[index+1].id)}>›</button>
    </div>
    <div className="slt-facts">
      <span>{trip.orders.length} 票 · {trip.units.length} 个货位</span>
      <span>含具 {kg(trip.grossG)}</span>
      <span>占地 {pct(trip.areaMm2/(vehicle.length*vehicle.width))}</span>
    </div>
    <div className="slt-actions">
      {next && (next.id===trip.id ? <span className="slt-fail">本车投影越界</span> :
        <button type="button" className="slt-alert" data-outlier={next.id}
          onClick={()=>choose(next.id)}>{trip.projection.centered?'查看':'切换'}越界车次 · {failures.length}</button>)}
      <button type="button" className="slt-solid" data-balance onClick={balance}>查看本车结算 <span aria-hidden="true">→</span></button>
    </div>
  </div>
}

function Projection({trip}:{trip:Trip}) {
  const {centered,xMm,yMm,dyMm} = trip.projection
  const axes = [
    {title:'纵向位置',value:pct(xMm/vehicle.length),share:xMm/vehicle.length,half:.3,coordinate:'距门 X '+qty(xMm,2),
      rule:'车长 20% 至 80%',excess:Math.max(vehicle.length*.2-xMm,xMm-vehicle.length*.8)},
    {title:'横向偏移',value:signed(dyMm)+' mm',share:yMm/vehicle.width,half:200/vehicle.width,coordinate:'近侧 Y '+qty(yMm,2),
      rule:'中线 ±200 mm',excess:Math.abs(dyMm)-200},
  ]
  return <section className="panel slt-check" data-projection={centered?'inside':'outside'}>
    <div className="slt-line">
      <h3>末态质心投影</h3>
      <strong className={centered?'slt-ok':'slt-fail'}>{centered?'两轴均在范围内':'投影越界'}</strong>
    </div>
    {axes.map(axis=><div className="slt-gauge" data-in-range={axis.excess<=0} key={axis.title}>
      <div className="slt-line"><span>{axis.title}</span><b>{axis.value} · {axis.excess<=0 ? '范围内'
        : '越界 '+(axis.excess<.01?'<0.01':qty(axis.excess,2))+' mm'}</b></div>
      <div className="slt-track" aria-hidden="true">
        <i style={{left:100*(.5-axis.half)+'%',width:200*axis.half+'%'}}/>
        <span style={{left:axis.share*100+'%'}}/>
      </div>
      <div className="slt-line"><small>{axis.rule}</small><small>{axis.coordinate} mm</small></div>
    </div>)}
    <p>按各单元内质量均匀假设，以含具重量加权。两轴同时满足才通过筛查。未核验轴荷、制动或系固强度，不用于实车放行。</p>
  </section>
}

type Pick = {slot:number;box?:number}
type Playback = {from:number;to:number;pin?:Pick;paused?:boolean}

function Replay({plan,trip,trace,focus}:{focus?:string;plan:Schedule;trip:Trip;trace:Props['trace']}) {
  const {items,secure,exit} = plan
  const begin = items[0].start, end = exit[4]
  const [at,setAt] = useState(end)
  const [speed,setSpeed] = useState(8)
  const [play,run] = useState<Playback|null>(null)
  const playing = !!play && !play.paused
  const [fixed,pin] = useState<Pick|null>(()=>({slot:Math.max(0,items.findIndex(i=>i.order.id===focus))}))
  const {count,partial,next,active} = loadingAt(plan,at)
  const picked = fixed?.slot ?? next?.index ?? items.length-1
  const current = items[picked]
  const {unit,order,pos,cycles} = current
  const loaded = picked<count ? cycles.length : picked===count ? partial : 0
  const cycle = cycles[fixed?.box ?? Math.min(loaded,cycles.length-1)]
  const {position,present,load} = cycle
  const loose = unit.carrier==='LOOSE'
  const scope = loose ? '第 '+(cycle.index+1)+' 箱' : '本具'
  const label = next ? (count+1)+' 号位 · '+(next.unit.carrier==='LOOSE' ? '第 '+(partial+1)+' 箱 · ' : '') : ''
  const status = at===end ? '已离场' : label+(active ? action[active[1]] : '等待资源')
  const steps = [position,present,load,secure,exit]
  useEffect(()=>{
    if (!play || play.paused) return
    const {to,pin:target} = play
    let cursor = play.from, last = performance.now(), frame:number
    function tick(now:number) {
      cursor = Math.min(to,cursor+Math.max(0,Math.min(200,now-last))*speed/1000)
      last=now
      setAt(cursor)
      if (cursor<to) frame=requestAnimationFrame(tick)
      else { pin(target ?? null); run(null) }
    }
    frame=requestAnimationFrame(tick)
    return ()=>cancelAnimationFrame(frame)
  },[play,speed])
  const select = useCallback((index:number)=>{
    run(null)
    pin({slot:index})
    const item = items[index]
    setAt(t=>t>=items[items.length-1].end || (item.start<=t && t<item.end) ? t : item.start)
  },[items])
  function seek(value:number,focus:Pick|null=null) {
    run(null)
    setAt(value)
    pin(focus)
  }
  function start(from:number,to:number,target?:Pick) {
    pin(null)
    setAt(from)
    run({from,to,pin:target})
  }
  return <div className="slt-grid" data-current-unit={unit.id} data-current-box={loose?cycle.index+1:undefined}
    data-step={active?.[1] ?? (at===end?'DONE':'WAIT')}>
    <section className="panel slt-cabin">
      <LoadScene items={items} count={count} partial={partial} picked={picked} select={select}/>
      <div className="slt-line slt-foot">
        <span>厢内 17.5 × 2.45 × 3 m · 地板货位</span><span>门洞 {vehicle.doorWidth} × {vehicle.doorHeight} mm</span>
      </div>
      <div className="slt-inspect">
        <div className="slt-line">
          <div className="slt-choose">
            <span className={'slt-side slt-'+order.side}>{order.side} 组</span>
            <select aria-label="选择装载单元" value={picked} data-unit-select onChange={e=>select(+e.currentTarget.value)}>
              {items.map(item=><option key={item.unit.id} value={item.index}>
                {item.index+1} 号位 · {item.unit.id} · {carrier[item.unit.carrier]}
              </option>)}
            </select>
          </div>
          <button className="slt-link" type="button" data-trace={order.id} onClick={()=>trace(order.id)}>
            反查订单 {order.id} <span aria-hidden="true">→</span>
          </button>
        </div>
        <div className="slt-unit">
          <span>近门角 X / Y / Z <b>{pos.join(' / ')} mm</b></span>
          <span>{loose?'整列外廓':'外廓'} <b>{unit.mm.join(' × ')} mm</b></span>
          <span>{unit.pieces} 件 · 含具 <b>{kg(unit.grossG)}</b></span>
          <span>{loose?'本箱':'举升后'}门顶余量 <b>{vehicle.doorHeight-cycle.baseMm-(loose?unit.articleMm[2]:unit.mm[2])-unit.liftMm} mm</b></span>
        </div>
        {loose && <div className="slt-line slt-boxes">
          <div className="slt-jump">
            <select aria-label="选择本列箱次" data-box-select value={cycle.index+1}
              onChange={e=>seek(cycles[+e.currentTarget.value-1].position[3],{slot:picked})}>
              {cycles.map(c=><option key={c.index} value={c.index+1}>第 {c.index+1} / {cycles.length} 箱</option>)}
            </select>
            <button type="button" data-play-box onClick={()=>start(position[3],load[4],{slot:picked,box:cycle.index})}>
              回放本箱
            </button>
          </div>
          <span>本列已装 {loaded} 箱 · 单箱高 {unit.articleMm[2]} mm</span>
        </div>}
      </div>
      <div className="slt-controls">
        <div className="slt-line">
          <div className="slt-time">
            <button type="button" className="slt-solid" data-play={playing} onClick={()=>
              play ? run({...play,from:at,paused:playing}) : start(at===end?begin:at,end)}>
              <svg width="13" height="13" viewBox="0 0 12 12" aria-hidden="true">
                <path fill="currentColor" d={playing?'M1 1H5V11H1ZM7 1H11V11H7Z':'M2 0L12 6L2 12Z'}/>
              </svg>{playing?'暂停':play?'继续':at===end?'回放全车':'播放'}
            </button>
            <strong data-clock>{clock(at)}</strong>
            <span data-activity>{status}</span>
          </div>
          <div className="slt-jump">
            <button type="button" data-play-unit onClick={()=>start(current.start,current.end,{slot:picked})}>
              {loose?'回放本列':'回放本具'}
            </button>
            <button type="button" onClick={()=>seek(end,{slot:picked})}>末态</button>
            <select aria-label="回放速度" value={speed} onChange={e=>{
              if(play) run({...play,from:at})
              setSpeed(+e.currentTarget.value)
            }}>
              {[1,4,8,20,60].map(rate=><option key={rate} value={rate}>{rate}×</option>)}
            </select>
          </div>
        </div>
        <input type="range" min={begin} max={end} step={1} value={Math.floor(at)}
          aria-label="装车仿真时钟" aria-valuetext={clock(at)+' '+status} data-truck-seek
          onChange={e=>seek(+e.currentTarget.value)}/>
        <div className="slt-line slt-bounds">
          <span>首次对位 {clock(begin)}</span><span>通过门岗 {clock(end)}</span>
        </div>
        <div className="slt-steps" role="group" aria-label="跳至工序开始时刻">
          {steps.map((op,i)=><button key={op[1]} type="button" data-op={op[1]}
            aria-current={contains(op,at)?'step':undefined}
            aria-label={action[op[1]]+'，'+(i<3?scope:'整车')+'，'+clock(op[3])+' 至 '+clock(op[4])}
            title={clock(op[3])+' 至 '+clock(op[4])}
            onClick={()=>seek(op[3],{slot:picked})}>
            <b>{action[op[1]]}</b><small>{clock(op[3]).slice(-8)}</small>
            <span>{i<3?scope:'整车'} · {op[4]-op[3]} 秒</span>
          </button>)}
        </div>
        <p>拖动时钟或点击工序定位。总图按入厢工序完成时刻更新，原封散件逐箱显示，其他单元整具显示。{loose
          ? '整列含底垫、顶余和四周边余各 20 mm。门顶余量按本箱直进时的箱顶计算。' : '离场后保留快照。'}</p>
      </div>
    </section>
    <div className="slt-aside">
      <section className="panel"><Handoff item={current} cycle={cycle} at={at}/></section>
      <Projection trip={trip}/>
    </div>
  </div>
}

export function Truck({arm,trip,trace,balance,choose,focus}:Props) {
  const plan = useMemo(()=>schedule(arm,trip),[arm,trip])
  return <div className="slt" data-truck={trip.id}>
    <Picker arm={arm} trip={trip} balance={balance} choose={choose}/>
    {plan ? <Replay plan={plan} trip={trip} trace={trace} focus={focus}/> :
      <p role="alert" className="panel slt-error">车次的装载工序、货位或单元归属未能逐一对应，无法回放。</p>}
  </div>
}
