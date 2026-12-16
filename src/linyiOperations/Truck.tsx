import {useMemo,useState} from 'react'
import {clock,hours,num,pct,money,carrier,ops,roleName,type Arm,type Trip,type Op} from './model'
import {Rig,type RigItem} from './rig/Rig'
import {Arrow,Title,Seek,List,Paginator,Toggle} from './ui'

export function positions(arm:Arm,t:Trip,records:Op[]):RigItem[] {
  const loads=records.filter(op=>op[1]==='LOAD'||op[1]==='FORM_LOAD')
  const plates=records.filter(o=>o[1]==='PARTITION')
  const beams=records.filter(o=>o[1]==='BEAM')
  if(t.units.length!==loads.length||plates.length!==t.dividers.length||beams.length!==t.decks.length)throw Error('动作数量不符')
  return t.placements.map(([uid,...pos],i)=>{
    const unit=arm.units[uid]
    const r=loads[i]
    const frame=t.decks.includes(i+1)?'BEAM':t.dividers.includes(i+1)?'PARTITION':undefined
    const job=frame==='BEAM'?beams.shift():frame?plates.shift():undefined
    return {...unit,pos,loadStart:r[3],loadEnd:r[4],frame,frameStart:job?.[3],frameEnd:job?.[4]}
  })
}

export function Truck({arm,seed,example,trace}:{arm:Arm;seed:string;example:(kind:string)=>void;trace:(id:string)=>void}){
  const index=arm.trips.findIndex(t=>t.id===seed)
  const initial=index>=0?index:arm.trips.reduce((a,b,i)=>b.units.length>arm.trips[a].units.length?i:a,0)
  const [idx,pick]=useState(initial)
  const trip=arm.trips[idx]
  const [at,jump]=useState(trip.exit)
  const [uid,select]=useState(trip.units[0])
  const [view,switchView]=useState('车次节点')
  const records=useMemo(()=>arm.ops.filter(o=>o[0]===trip.id),[arm,trip])
  const boxes=useMemo(()=>positions(arm,trip,records),[arm,trip,records])
  const active=records.find(([, , ,b,e])=>b<=at&&at<e)
  const focus=boxes.find(x=>x.id===uid)!
  const detail=arm.units[focus.id]
  const rows=trip.orders.map(k=>arm.orders.find(q=>q.id===k)!)
  const rid=uid.split('.')[0]
  const frame=boxes.find(x=>x.frame)
  const markers:[string,number][]=[['门检',trip.check],['靠台',trip.back],['首具装入',boxes[0].loadStart]]
  if(frame)markers.push([frame.frame==='BEAM'?'安装层梁':'安装隔板',frame.frameStart!])
  markers.push(['末具落位',boxes[boxes.length-1].loadEnd])
  function change(i:number){
    pick(i);select(arm.trips[i].units[0]);jump(arm.trips[i].exit)
  }
  const current=at>=trip.exit?'离场快照':active?ops[active[1]]:at<trip.check?'门外等候':at<trip.ready?'车等货':at<trip.back?'等候靠台':'等待设备'
  return <>
    <div className="workspace rig-grid">
      <section className="panel vehicle">
        <Title action={<span className="tag" data-activity>{current}</span>}>{trip.id}　{trip.vehicle} · {trip.stop}</Title>
        <div className="rigBox"><Rig mm={trip.truckMm} items={boxes} second={at} selected={uid} onSelect={select}/></div>
        <div className="box-buttons">
          {boxes.map((b,i)=><button key={b.id} data-unit={b.id} aria-pressed={b.id===uid} onClick={()=>{select(b.id);jump(b.loadEnd)}}>
            <small>{i+1} · {b.frame==='BEAM'?'上层':b.frame==='PARTITION'?'隔板后':'地板'}</small>
            <b>{b.id}</b>
          </button>)}
        </div>
        <div className="unit-info"><span>{carrier[detail.carrier]} · {detail.pieces} 件 · {detail.mm.join(' × ')} mm · {num(detail.grossG/1000,2)} kg</span><Arrow onClick={()=>trace(rid)}>追踪 {rid}</Arrow></div>
        <Seek key={trip.id} start={trip.call} end={trip.exit} value={at} setValue={jump} rate={20} marks={markers}/>
        <div className="hint">视图固定在车厢坐标系，车门为纵轴零点。虚线表示目标，落位后显示外廓。末态保留离场时的装载快照。未验证叉具轨迹、碰撞和固定强度。</div>
      </section>
      <section className="panel ticket truck-pick">
        <Title action={<Paginator at={idx} n={arm.trips.length} move={change} name="车"/>}>发车档案</Title>
        <div className="pad">
          <select className="full" aria-label="选择车次" value={idx} onChange={e=>change(+e.target.value)}>{arm.trips.map((v,i)=>
            <option value={i} key={v.id}>{v.id} · {v.stop} · {v.vehicle} · {v.units.length}具{v.decks.length?' · 双层':''}{v.dividers.length?' · 隔板':''}</option>)}</select>
          <div className="examples">{['双层样车','隔板样车','车等货样车'].map(x=><button key={x} onClick={()=>example(x)}>{x}</button>)}</div>
          <p className="caption">样车按钮会切换至对应的已运行情景。每个情景独立编号。</p>
          <List items={[['整票 / 单元',trip.orders.length+' 票 / '+trip.units.length+' 具'],['货物 / 载具',num(trip.netG/1000,1)+' / '+num(trip.tareG/1000,1)+' kg'],
            ['层梁与隔板',num(trip.mountG/1000,1)+' kg'],['外廓装载率',pct(trip.outerShare,2)],
            ['载重利用率',pct(trip.massShare,2)],['登记合计运费',money(trip.freightFen)]]}/>
          <Toggle options={['车次节点','整票清单']} value={view} onChange={switchView} label="装车详情"/>
          {view==='车次节点'?<div className="route" key={trip.id}>
            {records.map((op,i)=>{
              const ix=records.slice(0,i).filter(r=>r[1]==='LOAD'||r[1]==='FORM_LOAD').length
              const bx=boxes[ix]
              const unit=bx&&['POSITION','PRESENT','FORM_PRESENT','FORM_LOAD','LOAD','PARTITION','BEAM'].includes(op[1])?bx:null
              return <button key={i} onClick={()=>{jump(op[3]);if(unit)select(unit.id)}} className={active===op?'current':''}>
                <i/><span><b>{ops[op[1]]}{unit?' · '+unit.id:''}</b><small>{clock(op[3])} · 排队 {hours(op[3]-op[2])}</small>
                <small>{op[5].map(roleName).join(' / ')||'无额外仓内资源'}</small></span><strong>{op[4]-op[3]} 秒</strong>
              </button>
            })}
          </div>:<div className="route">{rows.map(q=><button key={q.id} onClick={()=>trace(q.id)}><i/><span><b>{q.id} · {q.unitCount} 具</b><small>{q.pieces} 件 · {q.stop} · {money(q.freightFen)}</small></span><strong>追踪</strong></button>)}</div>}
        </div>
      </section>
    </div>
    <div className="split lower">
      <section className="panel"><Title>等待时间</Title><div className="pad">
        <List items={[['关单',clock(trip.close)],['关单后等车源',hours(trip.afterCloseS)],['全车齐货',clock(trip.ready)],['门检完成',clock(trip.check)],
          ['门外等候',hours(trip.outsideS)],['车等货',hours(trip.truckWaitS)],['货等车',hours(trip.cargoWaitS)],['等月台',hours(trip.dockQueueS)]]}/>
        <p className="caption">取齐货与门检完成两者之差。两者都完成后才开始计算等月台时间。</p></div></section>
      <section className="panel"><Title>离场后的交接估计</Title><div className="pad">
        <List items={[['模拟离场',clock(trip.exit)],['历史配对',trip.roadPairs+' 批'],['代理到达',clock(trip.arrivalProxy)],
          ['假设卸车服务',hours(trip.laneServiceS)],['代理交接',clock(trip.receiptProxy)],['实际签收 / 承诺', '未知']]}/>
        <p className="caption">仅按历史登记时差中位数回看，假设目的站无排队。以历史最短和最长间隔换算，交接介于 {clock(trip.earlyProxy,false)} 和 {clock(trip.lateProxy,false)}，不用于叫车或判罚。</p>
      </div></section>
    </div>
  </>
}
