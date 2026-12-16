import { useLayoutEffect,useRef } from 'react'
import { Icon } from './Icons'
import { text,clock } from './facts'
import type { Cue } from './cues'
import type { Focus,Jump } from './columns'
import type { Playback } from './playback'
import type { CameraName } from './view'

type Panel={sim:Playback;cue:Cue;t:number;focus:Focus;jump:Jump;view:CameraName;camera:(k:CameraName)=>void;playing:boolean}
/** Side section through one pair of fingers, 280 mm from the pallet centre.
 *  The dimensions are the component outlines in machines.py (in millimetres). */
function sideContact(sim:Playback,cue:Cue,t:number){
  const lot=sim.shift.lots.find(u=>u.id===cue.subject)!
  const g='G'+(sim.shift.trips[lot.trip].bay+1)
  const p=sim.at(lot.id,t),head=sim.at(g,t)
  const a=sim.at(g+'.J',t,[sim.geom.jawOut,0,0])![0]
  const aligned=!!p&&!!head&&Math.abs(head[0]-p[0])<.01&&Math.abs(head[1]-p[1])<.01
  const gap=p&&head?p[2]-head[2]:Infinity
  const inserted=aligned&&gap>=-.01&&gap<=sim.geom.pocket+.01?Math.min(199,Math.max(0,500+254-a)):0
  return {a,aligned,gap,inserted}
}
export function SideSection({sim,cue,t}:Pick<Panel,'sim'|'cue'|'t'>){
  const {a,aligned,gap,inserted}=sideContact(sim,cue,t)
  const away=!aligned||gap< -190
  const top=-(115-gap)
  const state=away?'等待对位':gap< -14?'下降或提离':inserted<.01?'叉指已退出':gap>.01?'尚有间隙':'叉面接触托板'
  return <div className="fork-inset">
    <div><b>叉孔剖面</b><span>{state}</span></div>
    <svg viewBox="-940 -303 1880 421" aria-label="横穿左右叉指的托盘截面" role="img">
      <path d="M-500 -150h1000v35h-1000z" fill="#e9b16f"/>
      <path d="M-500 -115h1000" stroke="#a66c34" strokeWidth="8"/>
      <path d="M-500 -260v340 M500 -260v340" strokeDasharray="22 18" stroke="#899ca6" strokeWidth="5"/>
      <path d="M0 -231v278" strokeDasharray="13 13" stroke="#bbccd1" strokeWidth="5"/>
      {!away&&[-1,1].map(s=><g key={s} transform={'translate('+a*s+' '+top+') scale('+(-s)+' 1)'}>
        <rect x="-30" y="-303" width="60" height="351" rx="6" fill="#425969"/>
        <rect x="-27" y="-6" width="281" height="54" rx="6" fill={inserted>.01&&gap<.01?'#078678':'#69818f'}/>
        {inserted>.01&&<line x1={254-inserted} x2="254" y1="0" y2="0" stroke="#13bc94" strokeWidth="10"/>}
      </g>)}
    </svg>
    <div><span>单侧插入 <b>{Math.round(inserted)} mm</b></span><span>竖向间隙 <b>{inserted>.01?Math.max(0,Math.round(gap))+' mm':'—'}</b></span></div>
  </div>
}
/** Longitudinal centre section. Positive screen x points out toward the apron.
 *  Use the driven lip and clamp coordinates even during aborted departures. */
export function DockSection({sim,cue,t}:Pick<Panel,'sim'|'cue'|'t'>){
  const trip=sim.shift.trips.find(u=>u.id===cue.subject)!
  const dock='N'+(trip.bay+6)
  const rear=-(sim.at(trip.id,t)?.[1]??-Infinity)
  const sill=-(sim.at(dock+'.LOCK',t)?.[2]??-1050)
  const reach=-(sim.at(dock+'.LIP',t)?.[1]??0)
  const aligned=Math.abs(rear-sim.geom.truckGap)<.01
  const state=!aligned?'等待靠台':sill<=520.01?'锁车到位':sill>=1049.99?'已解锁':sim.active(dock+'.LOCK',t)?.[9]==='DOCK_RELEASE'?'下降解锁':'上升锁车'
  return <div className="fork-inset dock-inset">
    <div><b>月台纵剖面</b><span>{state}</span></div>
    <svg viewBox="-730 -115 1950 1240" aria-label="车尾横梁、升降锁钩与伸缩桥板纵截面" role="img">
      <path d="M-730 0H-496V222H0V1100H-730Z" fill="#bdcbd1"/>
      <path d="M-496 0H0V222H-496Z" fill="#e2eaed"/>
      <path d="M-730 1100H1220" stroke="#506977" strokeWidth="14"/>
      {rear<1220&&<g transform={'translate('+rear+' 0)'}>
        <path d="M0 0H1380V184H0Z" fill="#7894a3"/>
        <rect x="110" y="404" width="120" height="116" fill="#294b5b"/>
      </g>}
      <rect x="-496" y="0" width={reach} height="88" fill="#7c9199"/>
      <rect x={reach-496} y="0" width="496" height="88" fill="#007d70"/>
      <rect x="578.5" y={sill+30} width="143" height={1058-sill} fill="#536b79"/>
      <path transform={'translate(650 '+sill+')'} d="M-110 0H60V-96H110V30H-110Z" fill="#e09623"/>
      {aligned&&sill>521&&<path d={'M650 520V'+sill} stroke="#dd7424" strokeWidth="13" strokeDasharray="22 13"/>}
    </svg>
    <div><span>钩梁间隙 <b>{aligned?Math.round(sill-520)+' mm':'—'}</b></span><span>伸桥 <b>{Math.round(reach)} mm</b></span></div>
  </div>
}
function Readout({sim,cue,t}:Panel){
  const lot=sim.shift.lots.find(u=>u.id===cue.subject)
  const trip=lot?sim.shift.trips[lot.trip]:sim.shift.trips.find(u=>u.id===cue.subject)!
  const q=trip.bay+1,g='G'+q,f='F'+q,c='C'+q
  const z=cue.id==='recycle'?sim.at(cue.subject+'/tray',t)?.[2]:sim.at(cue.subject,t)?.[2]??sim.at(cue.subject+'/tray',t)?.[2]
  const a=sim.at(g+'.J',t,[sim.geom.jawOut,0,0])![0]
  const fork=sim.at(f,t)
  const arm=sim.at('GRIP',t)
  const mm=(n?:number)=>n==null?'—':Math.round(n)+' mm'
  const car=sim.at(c,t)?.[2]??sim.geom.cartLow
  const contact=sim.data.couplings.find(u=>u[0]===cue.subject&&u[2]<=t&&t<u[3])
  const ring=sim.at('FILM',t)
  const list:[string,string][]=[['托底标高',mm(z)]]
  if(cue.id==='bridge'||cue.id==='landing'){
    const {inserted}=sideContact(sim,cue,t)
    list.push(['左右叉中心距',mm(a*2)],['承托方',contact?.[1]??(z===sim.geom.seat?'托架':z===0?'地面':z===car?c:'待入位')])
    return <div className="motion-values">
      <dl>{list.map(([h,v])=><div key={h}><dt>{h}</dt><dd>{v}</dd></div>)}</dl>
      <div className="contact-meter">
        <span>单侧插入深度</span><i><b style={{width:inserted/199*100+'%'}}/></i>
        <strong>{mm(inserted)}</strong>
      </div>
    </div>
  }
  if(cue.id==='fork'){
    const offset=Math.round((fork?.[0]??sim.geom.dock[trip.bay])-sim.geom.dock[trip.bay])
    list.push(['叉面标高',mm(fork&&fork[2]+115)],['滑座侧移',offset===0?'居中':(offset<0?'左 ':'右 ')+mm(Math.abs(offset))])
  }
  else if(cue.id==='empty')list.splice(0,1,['空车',c],['顶板标高',mm(car)],['托盘位置','暂存架'])
  else if(cue.id==='pad'||cue.id==='cart')list.push(['顶板标高',mm(car)],['执行小车',c])
  else if(cue.id==='grip')list.push(['吸盘标高',mm(arm?.[2])],['已码箱数',sim.data.couplings.filter(v=>v[6]==='VACUUM'&&v[0].startsWith(cue.subject+'#')&&v[3]<=t).length+' / '+lot?.pieces])
  else if(cue.id==='recycle')list.push(['回空升降台',mm(sim.at('TRAY_LIFT',t)?.[2]??460)],['回流标高',mm(sim.geom.overpass)])
  else if(cue.id==='wrap'||cue.id==='print'||cue.id==='seal'){
    const finish=sim.instant(cue.subject,'FILM',true)
    const tag=t<finish-8?'待打印':t<finish-7?'出签中':t<finish-5?'随压头':t<finish-3?'压贴中':'已贴签'
    if(cue.id==='seal'){
      const pose=sim.positions(t),nip=pose.get('NIP')!,theta=pose.rotation.get('NIP')!
      const gap=814-((nip[1]-sim.geom.wrap[1])*Math.cos(theta)-(nip[0]-sim.geom.wrap[0])*Math.sin(theta))
      list.splice(0,1,['夹口间隙',mm(Math.max(0,gap))],['外露膜长',mm((pose.stretch.get('WEB')?.[0]??0)*100)],['膜尾',t<finish-7?'未切断':t<finish-6?'收膜中':'已贴合'])
    }else if(cue.id==='print'){
      const head=sim.at('LABEL',t),stop=sim.at('LABEL',finish-4)!
      list.splice(0,1,['压头行程',mm((head?.[1]??19620)-19620)],['距首箱',mm(Math.max(0,stop[1]-(head?.[1]??19620)))],['标签位置',tag])
    }else list.splice(0,1,['膜卷标高',mm(ring?.[2]??696)],['膜尾',t<finish-8?'待收尾':t<finish-7?'夹合中':t<finish-6?'断膜收尾':'已收尾'],['标签位置',tag])
  }
  else if(cue.id==='measure')list.push(['件数',lot?.pieces+' 件'],['货物净重',(lot?.net??0)/1000+' kg'])
  else if(cue.id==='entry')list.splice(0,1,['车辆',trip.id],['目的地',trip.city],['待靠月台','N'+(q+5)])
  else if(cue.id==='arrival'||cue.id==='sort'||cue.id==='divert')list.push(['链面标高',mm(sim.geom.chain)],['辊面标高',mm(sim.geom.conveyor)])
  else if(cue.id==='supply'||cue.id==='replenish'){
    const b=sim.data.stock.filter(b=>b[0]<=t).at(-1)!
    list.splice(0,1,['机内未领',b[1]+' 张'],['备用',b[4]+' 张'],['夹臂中心距',mm((sim.at('SPLIT',t)?.[0]??840)*2)])
  } else {
    const name='N'+(q+5)
    list.splice(0,1,['月台',name],['锁车',sim.active(name+'.LOCK',t)?'动作中':(sim.at(name+'.LOCK',t)?.[2]??-1050)>-1050?'已锁止':'解除'],
      ['桥板伸出',mm(-(sim.at(name+'.LIP',t)?.[1]??0))])
  }
  return <div className="motion-values"><dl>{list.map(([h,v])=><div key={h}><dt>{h}</dt><dd>{v}</dd></div>)}</dl></div>
}
export function MotionPanel(props:Panel){
  const {cue,t,focus,jump,camera,view,playing}=props
  const steps=cue.steps
  const cursor=steps.reduce((n,q,i)=>q.start<=t&&t<q.end?i:n,-1)
  const scroller=useRef<HTMLDivElement>(null)
  useLayoutEffect(()=>{
    if(cursor<0)return
    const el=scroller.current!,row=el.children[cursor] as HTMLElement
    if(!row)return
    const y=row.offsetTop
    if(y<el.scrollTop||y+row.offsetHeight*1.3>el.scrollTop+el.clientHeight)el.scrollTop=Math.max(0,y-el.clientHeight*.34)
  },[cursor,playing,cue])
  const ready=t>=cue.to
  const simultaneous=steps.filter(q=>q.start<=t&&t<q.end)
  const state=cursor<0?(ready?'片段结束':cue.id==='check'?'复核中':cue.id==='seal'?'收尾准备':'等待联锁'):
    simultaneous.length>1?simultaneous.length+' 项同时作业':steps[cursor].title
  const joint=cue.id==='door'||cue.id==='check'
  const macro=['bridge','landing','fork','pad'].includes(cue.id)
  return <aside className="inspector motion" aria-label="动作分解">
    <div className="motion-head"><span><Icon name="layers" size={16}/> 动作分解</span>
      <button onClick={()=>focus(cue.subject)}>{cue.subject} {cue.subject.startsWith('S')?'托批':'车次'} <Icon name="right" size={14}/></button></div>
    <div className="motion-intro">
      <div className="title-row"><h2>{cue.label}</h2><span className="now"><i/>{state}</span></div>
      <div className="providers">{cue.devices}</div>
      <p>{cue.description}</p>
    </div>
    <Readout {...props}/>
    <div className="motion-title"><b>动作顺序</b><span>点选可定位</span></div>
    <div className="phase-list" ref={scroller}>
      {steps.map((s,i)=><button key={i} className={simultaneous.includes(s)?'is-now':s.end<=t?'done':''}
        onClick={()=>jump(s.start)} aria-pressed={simultaneous.includes(s)}>
        <i>{s.end<=t?<Icon name="check" size={12}/>:String(i+1).padStart(2,'0')}</i>
        <span title={text(s.key)}>{s.title}</span>
        <time>{clock(s.start)}{cue.id==='seal'?'.'+String(Math.round(s.start*100)%100).padStart(2,'0'):''}</time>
      </button>)}
    </div>
    <div className="motion-foot">
      <button onClick={()=>jump(cue.from)}><Icon name="undo" size={15}/>从头查看</button>
      <button className="action-view" onClick={()=>camera(view!==cue.view?cue.view:joint?'joint':macro?'tines':'follow')}>
        <Icon name="focus" size={16}/>{view!==cue.view?'回到工位':joint?'月台剖视':macro?'叉孔特写':'跟随查看'}</button>
    </div>
  </aside>
}
