import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { FlatView,HallView,cameraNames,type Mode,type View,type CameraName } from './view'
import { Icon, type Glyph } from './Icons'
import { MotionPanel,SideSection,DockSection } from './MotionPanel'
import type { Cue } from './cues'
import type { Assets } from './types'
import type { Playback } from './playback'
import { devices,type Focus,type Jump } from './columns'
import { clock, duration,deviceStatus,live,text,on,summary } from './facts'
import { Badge,Inspector } from './Inspector'

type Props={sim:Playback; selected:string; t:number; focus:Focus; jump:Jump; blocks:Assets;cue?:Cue;cues:Cue[];preferred?:string;openCue:(id:string,unit?:string)=>void; mode:Mode;
  camera:(k:CameraName,top?:boolean)=>void; playing:boolean; play:()=>void; speed:number; setSpeed:(x:number)=>void
  full:boolean; changeHorizon:(all:boolean)=>void; expanded:boolean; setExpanded:(e:boolean)=>void}
const cameras=['hall','inlet','packing','handoff','bridge','dock','gate'] as const
function Tool({icon,label,action,active,disabled}:{icon:Glyph;label:string;action:()=>void;active?:boolean;disabled?:boolean}) {
  return <button className="i-btn" aria-pressed={active} disabled={disabled} aria-label={label} title={label} onClick={action}>
    <Icon name={icon} size={17}/></button>
}
function WarehouseScene({sim,selected,t,mode,camera,focus,blocks,expanded,setExpanded,cue}:Props) {
  const el=useRef<HTMLDivElement>(null), api=useRef<View|undefined>(undefined)
  const [flat,setFlat]=useState(false),[labels,setLabels]=useState(true),[routes,setRoutes]=useState(false)
  const [choice,setChoice]=useState<{revision:number;cut:boolean}>()
  const cutViews=['joint','inside','tines','dock','gate','follow','outbound']
  const section=choice?.revision===mode.revision?choice.cut:['joint','inside','tines','dock','follow'].includes(mode.key)
  const subject=sim.shift.lots.find(l=>l.id===selected)
  const trackKey=cue?.id==='empty'&&subject?'C'+(sim.shift.trips[subject.trip].bay+1):
    cue?.id==='recycle'?selected+'/tray':cue?.id==='grip'?'GRIP':undefined
  const handler=useRef((_:string)=>{})
  handler.current=key=>{
    if(key==='shelf') {camera('hall',true);return}
    if(key==='aisle') {camera('transfer');return}
    if(key==='zone') {camera('bridge');return}
    focus(key)
  }
  useLayoutEffect(()=>{
    const root=el.current!
    let view:View
    try {
      view=new HallView(root,sim.shift,blocks,k=>handler.current(k))
    } catch(err) {
      root.replaceChildren()
      view=new FlatView(root,blocks.plant)
      setFlat(true)
      console.warn('已切换到平面模式',err)
    }
    api.current=view
    return ()=>{view.dispose();api.current=undefined}
  },[sim.shift,blocks])
  useLayoutEffect(()=>{
    api.current?.draw({sim,time:t,selected,mode,labels,routes,section,trackKey})
  },[sim,t,selected,mode,flat,labels,routes,section,trackKey])
  const tracked=trackKey??selected
  const position=sim.leg(tracked,t)
  const active=devices.includes(tracked)?deviceStatus(sim,tracked,t):
    position&&position[2]>t?text(position[9]):live(sim,selected,t)
  const occupied=new Set(sim.data.holds.filter(q=>q[2]<=t&&t<q[3]).map(p=>p[0]))
  const exception=sim.data.events.find(e=>e[0]<=t&&['SAFETY_HOLD','NO_VEHICLE','PLAN_HOLD'].includes(e[2]))
  const status=exception?exception[1]+' · '+text(exception[2]):sim.data.id==='MAINT'&&t>=900&&t<1800?'码托检修 · 等待复机':
    sim.data.id==='AGE'&&summary(sim.data,t).aged?'期初积压 · 始发超时':
    sim.data.id==='ARRIVE'&&on(sim.data.trips[0][2],t)&&!on(sim.data.trips[0][1],t)?'T01 · 货等车':null
  return <section className="scene" aria-label="仓库场景">
    <div ref={el} className="canvas-box"/>
    <div className="view-top">
      <div className="view-tabs" aria-label="机位">
        {cameras.map(k=><button key={k} aria-pressed={mode.key===k} onClick={()=>camera(k)}>
          {k==='hall'&&<Icon name="cube" size={15}/>}{cameraNames[k]}</button>)}
        {!cameras.some(k=>k===mode.key)&&<button aria-pressed={true} onClick={()=>camera('hall')}>{cameraNames[mode.key]} <Icon name="x" size={12}/></button>}
      </div>
      <div className="inline-tools">
        <Tool icon="tag" label="场内标牌" action={()=>setLabels(v=>!v)} active={labels}/>
        <Tool icon="route" label="搬运通道" action={()=>setRoutes(v=>!v)} active={routes}/>
        <Tool icon={expanded?'x':'expand'} label={expanded?'退出大图':'放大场景'} action={()=>setExpanded(!expanded)}/>
      </div>
    </div>
    <div className="rail">
      <div className="north" aria-label="北向"><span>N</span><svg width="14" height="15" viewBox="0 0 14 16" aria-hidden="true">
        <path d="M7 0 0 16l7-4Z" fill="#087869"/><path d="M7 0v12l7 4Z" fill="#96acae"/></svg></div>
      <Tool icon="plus" label="放大" action={()=>api.current?.zoom(1.28)}/>
      <Tool icon="minus" label="缩小" action={()=>api.current?.zoom(1/1.28)}/>
      <Tool icon="layers" label="垂直俯视" disabled={flat} action={()=>camera(mode.key,!mode.top)} active={mode.top}/>
      {!flat&&cutViews.includes(mode.key)&&<Tool icon="truck" label="货厢剖视" active={section}
        action={()=>setChoice({revision:mode.revision,cut:!section})}/>}
      <Tool icon="fit" label="复位机位" action={()=>camera(mode.key,false)}/>
    </div>
    {status&&<button className="exception" onClick={()=>exception?focus(exception[1]):
      focus(sim.data.id==='MAINT'?'GRIP':sim.data.id==='AGE'?'S001.1':'T01')}>
      <Icon name="alarm" size={15}/>{status}</button>}
    {mode.key==='joint'&&cue&&['door','check'].includes(cue.id)&&<DockSection sim={sim} cue={cue} t={t}/>}
    {mode.key==='tines'&&cue&&['bridge','landing'].includes(cue.id)&&<SideSection sim={sim} cue={cue} t={t}/>}
    <div className="scene-lower">
      <button className="target" aria-label="跟随当前对象" onClick={()=>camera('follow')}>
        <Icon name="focus" size={17}/><b>{tracked.endsWith('/tray')?'回空盘':tracked}</b><span>{active}</span></button>
      <div className="docklights">{flat&&<em>平面模式</em>}{['N6','N7'].map(k=><button key={k}
        className={occupied.has(k)?'busy':''} onClick={()=>focus(k)}><i/>{k} {occupied.has(k)?'占用':'空闲'}</button>)}</div>
    </div>
  </section>
}

function Transport({sim,selected,t,focus}:Props) {
  return <section className="transit">
    <div className="section-title"><h2>运输与交接</h2><span>教学时长 · 无道路定位</span></div>
    <p>进度按已行驶时间与情景路时计算。预约等待、卸车与签收单独计时。</p>
    <div className="transit-rows">
      {sim.data.trips.map((r,i)=>{
        const [id,,, ,d,arrival,sign]=r,tr=sim.shift.trips[i]
        const f=d<0||t<d?0:Math.min(1,(t-d)/(arrival-d))
        const active=tr.id===selected || sim.shift.lots.some(u=>u.id===selected&&u.trip===i)
        const status=on(sign,t)?(sign>tr.deadline?'迟交':'已交接'):t>tr.deadline&&d>=0?'已过承诺':live(sim,id,t)
        return <button className={active?'chosen':''} key={id} onClick={()=>focus(id)}>
          <span><b>{id}</b> {tr.city}</span>
          <div className="road"><i style={{width:(100*f)+'%'}}/><span style={{left:(100*f)+'%'}}><Icon name="truck" size={17}/></span></div>
          <Badge>{status}</Badge><time>{on(sign,t)?clock(sign):on(d,t)?duration(t-d):'未发车'}</time>
        </button>
      })}
    </div>
    <button className="line-button" onClick={()=>focus(selected,sim.data.cut-1,'hall')}>返回仓内班末 <Icon name="right" size={15}/></button>
  </section>
}

function Timeline({sim,t,play,playing,speed,setSpeed,jump,full,changeHorizon,cue,cues,openCue,focus,preferred}:Props) {
  const r=sim.data,min=cue?.from??0,max=cue?.to??(full?r.ends:r.cut)
  const points=cue?[...new Set([min,...cue.steps.flatMap(z=>[z.start,z.end]),max])].sort((a,b)=>a-b):sim.instants
  const prev=points.filter(v=>v<t-.003).at(-1)??min,next=points.find(v=>v>t+.003&&v<=max)??max
  const steps=[.25,.5,1,1.5,2,3,4,5,8,10,30,60,120,300,600,1800,3600,7200]
  const shortcuts=['supply','grip','recycle','wrap','pad','bridge','landing','fork','exit']
  return <div className="timeline">
    <div className="clock-tools">
      <div className="clock"><time>{clock(t,false)}</time><span>12 月 {13+Math.floor((t+28800)/86400)} 日 · 模拟时刻</span></div>
      <div className="play-tools">
        <Tool icon="undo" label={cue?'回到片段起点':'回到开班'} action={()=>jump(min)}/>
        <Tool icon="prior" label="上一事件" action={()=>jump(prev)} disabled={t<=min}/>
        <button className="play" aria-label={playing?'暂停':t>=max?'重新播放':'播放'} title="空格键播放或暂停" onClick={play}>
          <Icon name={playing?'pause':'play'} size={21}/></button>
        <Tool icon="next" label="下一事件" action={()=>jump(next)} disabled={t>=max}/>
      </div>
      <div className="slider">
        <input aria-label="仿真时间轴" aria-valuetext={clock(t)} type="range" min={min} max={max} step={full?'.1':'.01'}
          value={Math.max(min,Math.min(max,t))} style={{'--done':(t-min)/(max-min)*100+'%'} as CSSProperties} onChange={e=>jump(Number(e.target.value))}/>
        {cue&&<div className="markings" aria-hidden>{points.filter(x=>x>min&&x<max).map(x=>
          <i key={x} style={{left:100*(x-min)/(max-min)+'%'}}/>)}</div>}
        <div className="ticks">{[0,.25,.5,.75,1].map(p=>
          <span key={p}>{cue?clock(min+p*(max-min)):full?(p===0?'开班':p===1?'末趟交接':(Math.round(p*max/360)/10)+'h'):clock(p*max).slice(0,5)}</span>)}</div>
      </div>
      <div className="select speed"><select aria-label="播放倍速" value={speed} onChange={e=>setSpeed(+e.target.value)}>
        {steps.map(x=><option key={x} value={x}>{x}×</option>)}
      </select><Icon name="down" size={15}/></div>
      <div className="range-choice">
        <button aria-pressed={!!cue} disabled={!cues.length} onClick={()=>openCue(cue?.id??'bridge')}>片段</button>
        <button aria-pressed={!cue&&!full} onClick={()=>changeHorizon(false)}>仓内</button>
        <button aria-pressed={full} onClick={()=>changeHorizon(true)}>全程</button>
      </div>
    </div>
    <div className="jump-tools">
      <div className="select excerpts"><Icon name="list" size={14}/>
        <select aria-label="选择作业片段" value={cue?.id??''} disabled={!cues.length} onChange={e=>openCue(e.target.value)}>
          <option value="" disabled>{preferred?(cues.length?'本托作业':'隔离未进线'):'全部示例'}</option>
          <optgroup label={preferred?preferred+' · 仅列适用片段':'全仓示例 · 不同托盘'}>
            {cues.map((s,i)=><option key={s.id} value={s.id}>{String(i+1).padStart(2,'0')}  {s.label} · {s.subject}</option>)}
          </optgroup>
        </select>
      <Icon name="down" size={14}/></div>
      {preferred&&<button className="unpin" onClick={()=>openCue('examples')} title="取消托盘筛选，查看全仓示例"
        aria-label="查看全仓示例">{preferred} <Icon name="x" size={13}/></button>}
      <div className="chips">{cues.filter(s=>shortcuts.includes(s.id)).map(s=>
        <button key={s.id} aria-pressed={cue?.id===s.id} onClick={()=>openCue(s.id)}>{s.label}</button>)}</div>
      <button className="finish-button" onClick={()=>focus('T01',r.ends,'hall')}>最终状态 <Icon name="right" size={13}/></button>
    </div>
  </div>
}

export function Scene(props:Props) {
  const {sim,t,expanded}=props
  const x=summary(sim.data,t),late=x.late+x.aged
  const stats:[string,number,number,string][]=[
    ['已扫描',x.active,40,'票'],['已暂存',x.staged,46,'托'],['叉装完成',x.loaded,46,'托'],['离场',x.exits,8,'趟'],['交接',x.signed,40,'票'],
  ]
  const road=t>sim.data.cut
  return <>
    {!expanded&&<div className="scene-caption">
      <div className="heading"><h1>临沂自动化仓</h1><span>动态仓配仿真</span></div>
      <div className="metrics" aria-label="此刻作业进度">
        {stats.map(([key,num,total,unit])=><div key={key}><span>{key}</span><strong>{num}</strong><em>/ {total} {unit}</em></div>)}
        {(x.warnings>0||late>0)&&<span className="alert">{x.warnings>0?x.warnings+' 趟异常':late+' 票超时或迟交'}</span>}
      </div>
    </div>}
    <div className={'field-grid'+(expanded?' expanded':'')}>
      {road?<Transport {...props}/>:<WarehouseScene {...props}/>}
      {!expanded&&(props.cue?<MotionPanel {...props} cue={props.cue} view={props.mode.key}/>:<Inspector {...props} jump={at=>props.focus(props.selected,at)}/>)}
      {expanded&&road&&<button className="exit-map" onClick={()=>props.setExpanded(false)}>退出大图</button>}
    </div>
    <Timeline {...props}/>
  </>
}
