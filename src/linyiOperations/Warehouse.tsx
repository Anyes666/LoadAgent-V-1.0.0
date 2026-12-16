import {useMemo,useState} from 'react'
import {clock,hours,num,pct,money,carrier,names,reasons,ops,roles,roleName,state,zoneAt,type Arm,type Order,type Op,type Dict} from './model'
import {Title,Seek,Arrow,List,Icon,Meter,Toggle,Paginator} from './ui'

const filter:Dict<(q:Order)=>boolean>={
  全部:()=>true,条件回线:q=>q.reentry,隔离:q=>q.zone==='ISO',退接:q=>q.handed!=null,
  迟发:q=>q.onTimeS===false,时钟差:q=>q.onTimeS===true&&q.onTimeA===false,自动托盘:q=>q.kind==='AUTO',专具:q=>q.kind==='FORM'
}
function Room({arm,time,zone,title,hot,pick}:{arm:Arm;time:number;zone:string;title:string;hot:boolean;pick:()=>void}) {
  const z=arm.zones![zone]
  const x=zoneAt(z,time)
  const metrics=arm.audit.intake!.zones[zone]
  const color=zone==='ISO'?'amber':zone==='IN'?'blue':'green'
  return <button className={'room '+color+(hot?' hot':'')} onClick={pick}>
    <div className="room-title">{title}<b>{x[2]} <small>/ {z.cap[2]} 票</small></b></div>
    <div className="racks" aria-hidden="true">{Array.from({length:24},(_,i)=><i key={i} className={i<Math.floor(24*x[2]/z.cap[2])?'full':''}/>)}</div>
    {[['体积',0,1e9,'m³'],['重量',1,1e6,'t']].map(r=>{
      const [label,j,d,u]=r as [string,number,number,string]
      return <div key={j} className="room-axis"><div><span>{label}</span><b>{num(x[j]/d,1)} / {num(z.cap[j]/d)} {u}</b></div><Meter fraction={x[j]/z.cap[j]} tone={color}/></div>
    })}
    <span className="foot">排队峰值 {metrics.queuedPeak} 票</span>
  </button>
}
function Stage({arm,time,q,focus}:{arm:Arm;time:number;q:Order;focus:(q:Order,sec:number)=>void}){
  const active=arm.stage.filter(([, ,s,e])=>s<=time&&e>time)
  const ok=useMemo(()=>new Map(arm.ops.filter(r=>['FORM_TRANSFER','TRANSFER'].includes(r[1])).map(r=>[r[0],r[4]])),[arm])
  const held=active.filter(([id])=>(ok.get(id)??Infinity)<=time)
  return <div className="stage">
    <div className="room-title">出库暂存 <b>{active.length} / {arm.byRole.STAGE.capacity} 位</b></div>
    <div className="bins">
      {Array.from({length:arm.byRole.STAGE.capacity},(_,i)=>{
        const row=active.find(x=>x[1]===('STAGE.'+(i+1)))
        const id=row?.[0]
        const arrived=id&&(ok.get(id)??Infinity)<=time
        return <button key={i} disabled={!id} title={id?(id+(arrived?' 已入位':' 已预留')):'空闲'}
          className={(id?'reserved ':'')+(arrived?'stored ':'')+(id?.startsWith(q.id+'.')?'hot':'')}
          onClick={()=>id&&focus(arm.orders.find(b=>id.startsWith(b.id+'.'))!,time)}><span>{String(i+1).padStart(2,'0')}</span><b>{id??'空闲'}</b></button>
      })}
    </div>
    <div className="stage-foot"><span>已接托 {held.length} 具</span><span>仅预留 {active.length-held.length} 位</span><small>交托结束才释放</small></div>
  </div>
}
function Floor({arm,time,q,focus,toTruck}:{arm:Arm;time:number;q:Order;focus:(q:Order,t:number)=>void;toTruck:(id:string)=>void}){
  const counts:Dict<number>={}
  const stageName=state(q,time)
  for(const order of arm.orders){
    const name=state(order,time)
    counts[name]=(counts[name]||0)+1
  }
  const tasks=arm.ops.filter(([, , ,b,e])=>b<=time&&time<e)
  const running=(op:Op)=>ops[op[1]]+' · '+op[0]
  const focusZone=(name:string)=>{
    const inZone=arm.orders.filter(o=>name==='IN'||o.zone===name)
    const row=inZone.find(o=>name==='IN'?o.inAt!<=time&&time<o.inOut!:o.zoneAt!<=time&&time<o.zoneOut!)
    if(row) focus(row,time)
    else if(inZone.length) focus(inZone[0],(name==='IN'?inZone[0].inAt:inZone[0].zoneAt)!)
  }
  return <div className="floor">
    <div className="flowline">
      {[['到场需求',arm.orders.length-(counts.before||0)],['场外待卸',arm.zones?counts.upstream||0:null],['等预留',counts.reservation||0],['已退接',arm.zones?counts.handed||0:null],['正常离场',counts.departed||0]].map(([k,v],i)=>
        <div key={k!}><small>{k}</small><strong className={i===4?'accent':''}>{v==null?'—':num(+v)}</strong></div>)}
    </div>
    {arm.zones?<div className="rooms">
      {['IN','WAIT','ISO'].map((zone,i)=><Room key={zone} arm={arm} time={time} zone={zone}
        hot={zone==='IN'?q.inAt!<=time&&q.inOut!>time:zone===q.zone&&q.zoneAt!<=time&&q.zoneOut!>time}
        title={['收货区','待核区','隔离区'][i]} pick={()=>focusZone(zone)}/>)}
    </div>:<div className="legacy">旧版只记录留置额度。当前留置 {counts.legacyHold||0} 票，没有退接、收货区和隔离区账本。</div>}
    <div className="work">
      <div className="cells">
        {[['普通托盘线','BELT','CELL','AGV'],['专具线','TABLE','RIG','SHUTTLE'],['接货与复核','RECV','EXPERT','ISOTECH','RETURNBAY']].map(([name,...group])=>{
          const relevant=tasks.filter(op=>op[5].some(x=>group.includes(x.split('.')[0])))
          return <div className="workcell" key={name}>
            <div><span className={relevant.length?'lamp':'lamp gray'}/>{name}<small>{relevant.length} 道在作业</small></div>
            <span>{relevant.length?running(relevant[0]):group.some(g=>arm.byRole[g])?'当前无作业':'旧版未设'}</span></div>
        })}
      </div>
      <Stage arm={arm} time={time} q={q} focus={focus}/>
    </div>
    <div className="bays">
      {['DOCK.1','DOCK.2'].map((bay,i)=>{
        const t=arm.trips.find(x=>x.bay===bay&&x.back<=time&&time<x.exit)
        const event=t&&tasks.find(o=>o[0]===t.id)
        return <button key={i} className={t?'active':''} disabled={!t} onClick={()=>t&&toTruck(t.id)}>
          <Icon id="truck" size={25}/><b>月台 {i+1}</b><span>{event?running(event):t?'等设备 · '+t.id:'空闲'}</span>{t&&<Icon id="next" size={15}/>}</button>
      })}
    </div>
    <div className="caption">分区显示预留额度，移库时两区会短暂同时占位。暂存格显示实际位号。已选 {q.id} 当前处于「{stageName==='put'&&q.zone==='ISO'?'移入隔离区':names[stageName]}」。</div>
  </div>
}

function Staff({arm,time}:{arm:Arm;time:number}) {
  const now=arm.ops.filter(([, , ,b,e])=>time>=b&&time<e)
  const held=arm.locks.filter(([, ,s,e])=>s<=time&&e>time)
  const busy=new Map(now.flatMap(r=>r[5].map(code=>[code,ops[r[1]]] as const)))
  return <div className="staff">
    <p>此刻有 {now.length} 道作业进行中。占用比例按整个作业窗计算，包含持续持有设备的等待。暂停画面可查看设备实例。</p>
    <div className="scroll"><table className="compact"><thead><tr><th>岗位或设备</th><th>配置</th><th>此刻占用</th><th>全程占用</th><th>服务小时</th></tr></thead>
      <tbody>{Object.entries(arm.byRole).map(([key,v])=>{
        const active=held.filter(([,r])=>r.startsWith(key+'.')).map(([uid,r])=>
          r.split('.')[1]+' · '+(busy.get(r)??(key==='STAGE'?'预留或在位':'等待持有'))+' · '+uid)
        return <tr key={key} data-role={key} data-held={active.length}><th>{roles[key]}{v.human&&<small> 人工</small>}</th><td>{v.capacity}</td>
          <td>{active.length?<details><summary>{active.length} 个占用</summary>{active.map(x=><div key={x}>{x}</div>)}</details>:'—'}</td>
          <td>{pct(v.lockedShare)}</td><td>{key==='STAGE'?'—':num(v.serviceS/3600,2)}</td></tr>
      })}</tbody></table></div>
  </div>
}
export function Warehouse({arm,seed,toTruck}:{arm:Arm;seed:string;toTruck:(id:string)=>void}){
  const first=arm.orders.find(q=>q.id===seed)??arm.orders.find(q=>q.reentry)??arm.orders.find(q=>q.onTimeS===false)??arm.orders[0]
  const [key,set]=useState(first.id)
  const [second,go]=useState(first.zoneAt??first.reserved??first.scanStart)
  const [search,type]=useState('')
  const [kind,pick]=useState('全部')
  const [panel,toggle]=useState('仓区状态')
  const [view,change]=useState('票级路径')
  const q=arm.orders.find(x=>x.id===key)!
  const rows=useMemo(()=>arm.orders.filter(x=>filter[kind](x)&&x.id.includes(search.trim().toUpperCase())),[arm,search,kind])
  const joblist=useMemo(()=>arm.ops.filter(([who])=>who===q.id||who.startsWith(q.id+'.')||who===q.trip),[arm,q])
  const at=rows.indexOf(q)
  const previous=(target:Order,t?:number)=>{set(target.id);go(t??target.zoneAt??target.reserved??target.scanStart)}
  const byStage=(target:Order,time:number)=>{pick('全部');type('');previous(target,time)}
  const area=arm.diagnostics.noReceiver
  const now=state(q,second)
  const trg=arm.trips.find(t=>t.id===q.trip)
  const marks:[string,number][]=[['到场',q.scan],['扫描',q.scanStart]]
  if(q.zoneAt!=null)marks.push(['移区',q.zoneAt])
  if(q.reentry)marks.push(['回线',q.zoneOut!])
  if(q.ready!=null)marks.push(['入位',q.ready])
  if(trg)marks.push(['靠台',trg.back],['离场',trg.exit])
  if(q.handed!=null)marks.push(['退接',q.handed])
  return <>
    <div className="workspace">
      <section className="panel">
        <Title action={<Toggle label="现场视图" options={['仓区状态','岗位与设备']} onChange={toggle} value={panel}/>}>作业时钟</Title>
        {panel==='仓区状态'?<Floor arm={arm} time={second} q={q} focus={byStage} toTruck={toTruck}/>:<Staff arm={arm} time={second}/>}
        <Seek key={q.id} end={arm.summary.lastOperation} value={second} setValue={go} rate={300} marks={marks}/>
      </section>
      <section className="panel ticket">
        <Title action={<Paginator at={at} n={rows.length} move={i=>previous(rows[i])} name="票"/>}>逐票追踪</Title>
        <div className="pad">
          <div className="finder">
            <select aria-label="票类" value={kind} onChange={e=>{
              const v=e.currentTarget.value
              pick(v);type('')
              const next=arm.orders.find(filter[v]);if(next)previous(next)
            }}>
              {Object.keys(filter).map(k=><option key={k} value={k}>{k} · {arm.orders.filter(filter[k]).length}</option>)}
            </select>
            <label><Icon id="search" size={16}/><input aria-label="查找票号" value={search} placeholder="查票号" onChange={e=>{
              const v=e.target.value
              type(v)
              const next=arm.orders.find(y=>filter[kind](y)&&y.id.includes(v.trim().toUpperCase()))
              if(next)previous(next)
            }}/></label>
          </div>
          {!rows.length?<div className="no-match" role="status">没有匹配记录。左侧仍显示 {q.id} 的时钟。<button onClick={()=>{pick('全部');type('')}}>清空筛选</button></div>:<>
            <div className="ticket-name"><h3 data-ticket>{q.id}</h3><span>{q.stop}</span><b>{names[now]}</b></div>
            <p className="caption">{q.pieces} 件 · {num(q.weightG/1000,2)} kg · {num(q.declaredMm3/1e9,3)} m³ · {q.reentry?'假设复量后回线':q.reason?reasons[q.reason]||q.reason:carrier[arm.units[q.id+'.1'].carrier]}{q.risk?' · 风险阻断':''}</p>
            <List items={[['到场至扫描',hours(q.scanStart-q.scan)],['按扫描判定',q.onTimeS==null?'未正常出仓':q.onTimeS?'按时':'超时'],
              ['登记合计运费',money(q.freightFen)],['从扫描至离场',q.leadS==null?'无离场记录':hours(q.leadS)]]}/>
            <Toggle options={['票级路径','设备动作']} value={view} onChange={change} label="票级明细"/>
            <div className="route" key={q.id+view}>
              {view==='票级路径'?q.segments.filter(([,b,e])=>e>b).map(([k,b,e])=>
                <button key={k} className={b<=second&&e>second?'current':''} onClick={()=>go(b)}>
                  <i/><span><b>{k==='put'&&q.zone==='ISO'?'移入隔离区':names[k]}</b><small>{clock(b)} 至 {clock(e)}</small></span><strong>{hours(e-b)}</strong>
                </button>):joblist.map(([owner,code,r,b,e,dev],i)=>
                <button key={i} className={b<=second&&e>second?'current':''} onClick={()=>go(b)}>
                  <i/><span><b>{ops[code]} · {owner}</b><small>{clock(b)} · 排队 {hours(b-r)}</small><small>{dev.map(roleName).join(' / ')||'无附加仓内设备'}</small></span><strong>{e-b} 秒</strong>
                </button>)}
            </div>
            {q.trip?<Arrow onClick={()=>toTruck(q.trip!)}>跟踪车次 {q.trip}</Arrow>:<p className="caption">{q.handed?'本票移交外部接收方后不再有站内作业，后续运输未知。':'旧模型未记录后续处置。'}</p>}
          </>}
        </div>
      </section>
    </div>
    {area&&<div className="split lower">
      <section className="panel"><Title>外部接收条件</Title><div className="pad">
        <p>每 4 小时一次接收确认，每次限 240 m³、120 t 和 160 票。实际使用 {area.waves} 个窗口，移交 {arm.summary.transferred} 票。完成外部交接后才释放额度。</p>
        <p className="warning">若没有外部接收且全部留仓，至少 {num(area.minimumOutside)} 票无法同时进入指定的待核区或隔离区。暂不计回线货临时占位，上游和收货区另计。</p>
      </div></section>
      <section className="panel"><Title>预留时等什么</Title><div className="pad">
        <p>{arm.audit.admission!.queuedOrders} 票等待过载具与暂存位，共 {num(arm.audit.admission!.waitSumS/3600,1)} 票小时。</p>
        {Object.entries(arm.audit.admission!.blockedOrderSeconds).map(([k,v])=><div className="row-meter" key={k}><span>{({stageOnly:'仅缺暂存位',stockOnly:'仅缺载具',both:'两者都缺'} as Dict<string>)[k]}</span>
          <Meter fraction={v/(arm.audit.admission!.waitSumS||1)}/><b>{pct(v/(arm.audit.admission!.waitSumS||1))}</b></div>)}
      </div></section>
    </div>}
  </>
}
