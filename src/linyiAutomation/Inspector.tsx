import { clock,deviceStatus,duration,live,money,on,severity,text,waiting,activeStep } from './facts'
import { devices,type Focus,type Jump } from './columns'
import { Icon } from './Icons'
import type { Playback } from './playback'
import type { Lot,Trip } from './types'

type Props={sim:Playback; selected:string; t:number; focus:Focus; jump:Jump;openCue?:(id:string,unit?:string)=>void}
export function Badge({children}:{children:string}) {
  return <span className={'badge '+severity(children)}>{children}</span>
}
type Checkpoint=[string,number,string?]
function Steps({rows,t,jump}:{rows:Checkpoint[];t:number;jump:Jump}) {
  const current=Math.max(-1,...rows.map((a,i)=>on(a[1],t)?i:-1))
  return <div className="steps">{rows.map(([name,time,back],i)=>{
    const valid=time>=0 && Number.isFinite(time), hit=on(time,t)
    return <button key={i} className={'step '+(hit?(i===current?'now':'done'):'')}
        disabled={!valid} onClick={()=>jump(time)} title={valid?'定位到'+name:'没有记录'}
        aria-label={'定位'+name+(hit?' '+clock(time):'')}>
      <i/>{name}<time>{hit?clock(time):valid?'定位':back||'—'}</time><Icon name="right" size={13}/>
    </button>
  })}</div>
}
function Subhead({children,extra}:{children:string;extra?:string}) {
  return <div className="subhead"><h3>{children}</h3>{extra&&<span>{extra}</span>}</div>
}
function Duo({items}:{items:[string,string][]}) {
  return <dl className="duo">{items.map(([key,value])=><div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
}
function Vehicle({sim,t,jump,focus,trip}:Props&{trip:Trip}) {
  const i=sim.shift.trips.indexOf(trip),r=sim.data,j=r.trips[i],k=trip.id
  const list=trip.units.map(p=>sim.shift.lots[p]),count=new Set(list.map(u=>u.order)).size
  const done=list.filter(l=>(sim.owner.get(l.id)?.[3]??Infinity)<=t).length
  const current=activeStep(sim.actors.get(k)??[],t)
  const wait=waiting(j,t), state=live(sim,k,t)
  const first=sim.actors.get(k)?.find(q=>q[1]==='LOAD')?.[2]??-1
  const over=r.tickets.find(row=>row[1]===i && row[4]>0 && row[4]<=t && row[7])
  const late=j[4]>=0&&t>=j[4]&&t>trip.deadline&&!on(j[6],t)
  const issue=r.events.find(p=>p[1]===k && p[0]<=t && ['PLAN_HOLD','SAFETY_HOLD','NO_VEHICLE'].includes(p[2]))
  const items:Checkpoint[]=[
    ['抵达门外',j[1]],['全批齐货',j[2]],['倒车靠台',j[3]],['开始叉装',first],
    ['固定复核',sim.instant(k,'SECURE',true)],['驶离仓库',j[4]],['到达网点',j[5]],['交接签收',j[6]],
  ]
  if(j[2]>=0 && (j[2]<j[1]||j[1]<0)) [items[0],items[1]]=[items[1],items[0]]
  return <>
    <div className="title-row"><h2>临沂 <span>→</span> {trip.city}</h2><Badge>{over?'迟交':late?'已过承诺':state}</Badge></div>
    <p className="detail">{trip.truck} · {trip.source==='spot'?'外调车':'合同车'} · N{trip.bay+6} 装车口 · {count} 票</p>
    {issue&&<p className="warn-text">{
      issue[2]==='SAFETY_HOLD'?'固定复核未通过。车辆留在月台，后续同口车辆不能靠台。':
      issue[2]==='NO_VEHICLE'?'未到场，已有货物继续保留在指定托位。':'整票隔离，原车单暂停。其他票不另行拼车。'}</p>}
    {late&&<p className="warn-text">模拟运输延误。当前已超过交接承诺 {duration(t-trip.deadline)}。</p>}
    {over&&<p className="warn-text">完成交接时已晚 {duration(over[7])}，与始发仓超时分开统计。</p>}
    <Subhead extra={done+' / '+list.length+' 托'}>叉装进度</Subhead>
    <div className="batch-progress" aria-label="车上托批">{list.map((u,index)=>{
      const loaded=(sim.owner.get(u.id)?.[3]??Infinity)<=t, stage=sim.instant(u.id,'TRANSFER',true)<=t
      const job=current?.[7]===u.id
      return <button key={u.id} className={job?'moving':loaded?'loaded':stage?'staged':''}
          onClick={()=>focus(u.id)} aria-label={'追踪托批 '+u.id} title={u.id+' · '+(job?'作业中':loaded?'已完成':stage?'已暂存':'待备货')}>
        {loaded?<Icon name="check" size={16}/>:String(index+1).padStart(2,'0')}
      </button>
    })}</div>
    <div className="progress-note">{current?.[1]==='LOAD'?
      <button onClick={()=>focus(current[7],t,'follow')}>正在装入 {current[7]} <Icon name="focus" size={15}/></button>:
      <span>{done===list.length?'本车计划托批全部装完':'点选托位查看原票与货物'}</span>}</div>
    <div className="wait-grid">
      {[['车等货',wait.truck],['货等车',wait.cargo],['齐备排队',wait.together]].map(([label,seconds])=>
        <div key={label}><span>{label}</span><strong>{duration(seconds as number|null)}</strong></div>)}
    </div>
    {wait.open&&t>=r.cut&&<p className="warn-text">等待截至 16:00，后续未观察。这一趟未发车。</p>}
    {j[9]!==null&&j[10]!==null&&<p className="warn-text">教学毛利目标 {money(sim.shift.rules.marginFen)}。
      运费减运输费 {money(j[9])}，登记毛利 {money(j[10])}。口径不同，未据此放行。</p>}
    <Subhead extra="点选定位">车次节点</Subhead>
    <Steps rows={items} t={t} jump={jump}/>
    <p className="micro">交接承诺 {clock(trip.deadline)} · 模拟时钟</p>
  </>
}

function Cargo({sim,t,jump,focus,lot,openCue}:Props&{lot:Lot}) {
  const s=sim.shift,k=lot.id,tr=s.trips[lot.trip],ticket=sim.data.tickets.find(p=>p[0]===lot.order)!
  const siblings=s.lots.filter(l=>l.order===lot.order)
  const load=sim.owner.get(k),locked=sim.data.events.some(x=>x[1]===k&&x[2]==='HOLD_WHOLE_TICKET'&&x[0]<=t)
  const elapsed=t<ticket[2]?null:Math.min(t,ticket[3]<0?sim.data.cut:ticket[3])-ticket[2]
  const label=locked?'已隔离':on(ticket[4],t)?'已签收':on(ticket[3],t)?'已发运':
    (load&&load[2]<=t&&t<load[3])?'叉装中':load&&t>=load[3]?'已装入':live(sim,k,t)
  const rows:Checkpoint[]=[['入库登记',lot.at],['量检完成',sim.instant(k,'DWS',true)]]
  if(lot.review)rows.push(['远程复核',sim.instant(k,'REVIEW',true)])
  if(!lot.full)rows.push(['分托供盘',sim.instant(k,'ISSUE')],['组托开始',sim.instant(k,'ASSEMBLE')],['空盘回流',sim.instant(k,'RECYCLE')],['缠膜完成',sim.instant(k,'FILM',true)])
  rows.push(['自动搬运',sim.instant(k,'CART')],['分线暂存',sim.instant(k,'TRANSFER',true)],
    ['空叉就位',sim.data.ops.find(q=>q[1]==='POSITION'&&q[7]===k)?.[2]??-1],
    ['龙门出托',sim.data.ops.find(q=>q[1]==='PRESENT'&&q[7]===k)?.[2]??-1],
    ['叉车插取',sim.tracks.get('F'+(tr.bay+1))?.find(q=>q[9]==='INSERT'&&q[10]===k)?.[1]??-1],['装车完成',load?.[3]??-1],
    ['整票离场',ticket[3]],['网点签收',ticket[4]])
  return <>
    <div className="title-row"><h2>原票 {lot.order}</h2><Badge>{label}</Badge></div>
    <p className="detail">{tr.city} · {lot.full?'整托直通':'散箱组托'} · 同票 {siblings.length} 托</p>
    <div className="inline-actions">{siblings.map(l=><button key={l.id} aria-pressed={l===lot} onClick={()=>focus(l.id)}>{l.id}</button>)}
      {Number.isFinite(sim.instant(k,'TRANSFER'))&&<button onClick={()=>openCue?.('bridge',k)}>本托交接</button>}
      <button onClick={()=>focus(tr.id)}>同车 {tr.id} <Icon name="right" size={13}/></button></div>
    <Duo items={[[ '本托件数',lot.pieces+' 件'],['含托毛重',lot.gross/1000+' kg'],
      ['底面与含托高度',lot.envelope.join('×')+' mm'],['票已观察仓时',duration(elapsed)]]}/>
    {locked&&<p className="warn-text">整张原票隔离，两托都不得进线。</p>}
    {ticket[2]<0&&<p className="warn-text">入库扫描 {clock(ticket[2])}。本班重新登记时票龄恰为 48 小时。
      {elapsed!==null&&elapsed>s.rules.timeout?'已超时，罚款金额待核。':'当前尚未超时。'}</p>}
    {ticket[3]<0&&t>=sim.data.cut&&<p className="warn-text">仓内等待截至 16:00。未离场，交接时效无法判定。</p>}
    <Subhead extra="整票同车">货物流转</Subhead><Steps rows={rows} jump={jump} t={t}/>
  </>
}

function Equipment({sim,t,jump,focus,selected:k}:Props) {
  const key=k==='GRIP'?'ARM':k==='SPLIT'?'FEEDER':k
  const holds=sim.data.holds.filter(p=>p[0]===key).sort((a,b)=>a[2]-b[2])
  const active=holds.find(v=>v[2]<=t&&t<v[3])
  const sum=holds.reduce((n,v)=>n+Math.max(0,Math.min(t,v[3])-v[2]),0)
  const what=deviceStatus(sim,k,t)
  const past=holds.filter(p=>p[2]<=t).reverse()
  const next=holds.find(v=>v[2]>t)
  return <>
    <div className="title-row"><h2>{k==='DWS'?'量检工位':text(k)}</h2><Badge>{what}</Badge></div>
    <p className="detail">当前保留与历史作业按同一时钟统计</p>
    <Duo items={[[ '当前主体',active?.[1]??'空闲'],['累计占用',duration(sum)],['已开始占用',past.length+' 次'],
      ['当前持续',active?duration(t-active[2]):'—']]}/>
    <div className="inline-actions">
      {active&&<button onClick={()=>focus(active[1])}>查看 {active[1]}</button>}
      <button disabled={!next} onClick={()=>next&&jump(next[2])}>下一次占用 <Icon name="next" size={14}/></button>
    </div>
    <Subhead extra="最近 12 次">占用记录</Subhead>
    {past.length?<div className="log-rows">{past.slice(0,12).map((a,i)=>
      <button key={i} onClick={()=>jump(a[2])}><time>{clock(a[2])}</time><b>{a[1]}</b>
        <span>{on(a[3],t)?duration(a[3]-a[2]):'占用中'}</span><Icon name="right" size={14}/></button>)}</div>:
      <p className="micro">当前时刻还没有占用记录。</p>}
  </>
}

export function Inspector(props:Props) {
  const {selected:k,sim,t,focus}=props,s=sim.shift
  const trip=s.trips.find(a=>a.id===k),lot=s.lots.find(a=>a.id===k)
  const kind=trip?0:lot?1:2
  const group=trip?s.trips.map(j=>[j.id,j.id+'  ·  '+j.city]):lot?
    s.lots.map(l=>[l.id,l.id+'  ·  '+s.trips[l.trip].city+' · '+l.pieces+' 件']):
    devices.map(code=>[code,code==='DWS'?'量检工位':text(code)])
  const index=group.findIndex(v=>v[0]===k)
  const defaults=[trip?.id??(lot?s.trips[lot.trip].id:'T01'),
    lot?.id??(trip?(activeStep(sim.actors.get(k)??[],t)?.[1]==='LOAD'?
      activeStep(sim.actors.get(k)??[],t)![7]:s.lots[trip.units[0]].id):'S001.1'),
    (trip&&t>=sim.instant(k,'PREPARE'))?'F'+(trip.bay+1):'C1']
  const rotate=(n:number)=>focus(group[(index+n+group.length)%group.length][0])
  const back=t>sim.data.cut
  const first=trip?sim.instant(k,'PREPARE'):lot?lot.at:
    sim.data.holds.find(h=>h[0]===(k==='GRIP'?'ARM':k==='SPLIT'?'FEEDER':k))?.[2]??0
  const returnAt=Number.isFinite(first)?first:trip?.gate??0
  return <aside className="inspector" aria-label="跟踪对象">
    <div className="type-tabs">{['车次','托批','设备与岗位'].map((x,i)=>
      <button key={x} className={kind===i?'active':''} aria-pressed={kind===i} onClick={()=>{if(kind!==i)focus(defaults[i])}}>{x}</button>)}</div>
    <div className="object-select">
      <button className="i-btn" aria-label="上一个对象" onClick={()=>rotate(-1)}><Icon name="left"/></button>
      <div className="select"><select aria-label="跟踪对象" value={k} onChange={e=>focus(e.target.value)}>
        {group.map(([key,name])=><option key={key} value={key}>{name}</option>)}
      </select><Icon name="down" size={16}/></div>
      <button className="i-btn" aria-label="下一个对象" onClick={()=>rotate(1)}><Icon name="right"/></button>
    </div>
    <div className="inspect-content" key={sim.data.id+k}>
      {trip?<Vehicle {...props} trip={trip}/>:lot?<Cargo {...props} lot={lot}/>:<Equipment {...props}/>}
    </div>
    <button className="track" onClick={()=>focus(k,back?returnAt:t,'follow')}><Icon name="focus" size={17}/>
      {back?'回仓查看':'跟随'}{trip?'车次作业':lot?'本托货物':'作业位置'}</button>
  </aside>
}
