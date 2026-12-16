import React,{useMemo,useState} from 'react'
import {Icon} from '../linyiAutomation/Icons'
import {Gauge} from './gauge/Gauge'
import {LoadingButton} from './loading/Loading'
import {Fixture} from './fixture/Fixture'
import {Grid,Hint,Jump,PlaybackBar,Tag} from './common'
import {carriers,clock,duration,joinMm,number,step,txt,unitName} from './words'
import type {Index,Nav,Op,Unit} from './types'
import type {FixtureSpec} from './fixture/motion'

const notes:Record<string,string>={
 ADMIT:'输送线接收来料，入料段空出后才接入下一托。',DWS:'量方称重站与入料带同步占用，尺寸与重量由模型输入提供。',
 FEED:'分拣输送线把来料送至码托单元入口。',CELL:'等待到位信号，接收工位取得控制后释放入料带。',
 SUPPLY:'空托机补入下一叠托盘，当前托在入料位置等待。',ISSUE:'分开托盘堆底层，先由升降机构承托，再落至码托工位。',
 ASSEMBLE:'吸盘接触箱面，建立吸附后抬升、移送、放稳，再释放。',RECYCLE:'来料盘经回流辊道与提升机返回，完成工位清空。',
 FILM:'缠膜装置绕货物运动。贴标导向件定位后，压头接触侧面再退回。',RELEASE:'接驳段依次接力，托盘由滚筒面送至移交台。',
 CART:'搬运车空载对位，顶升接货后沿通道驶向暂存区。',TRANSFER:'龙门侧叉接住托盘，卸去车面载荷，横移后落位。',RETURN:'暂存位接货后，潜伏车空载回位。',
 FORM_SETUP:'专台与技师共同核对底座、挡件和夹具状态。',FORM_PICK:'按单元内的件序依次取货、承托、抬升和落位。',FORM_FIX:'技师完成限位和固定复核。结构强度与急刹工况仍未知。',
 FORM_TRANSFER:'移载设备承载整具后转运，交接完成才释放专台。'
}

function stages(ix:Index,u:Unit):Op[]{
  return ix.ops.get(u.id)??[]
}
export function candidates(ix:Index){
  return ix.run.orders.flatMap(o=>o.kind==='HOLD'?[]:ix.tickets.get(o.id)!.units)
}
export function firstUnit(ix:Index,type?:string){
  const list=candidates(ix).filter(u=>!type||u.carrier===type)
  return list.find(u=>u.id==='C0004.1')??list.find(u=>u.carrier==='PALLET'&&u.pieces>1)??list[0]
}
function focusAt(op:Op){
  const t=op[3],len=op[4]-t
  if(op[1]==='ASSEMBLE')return t+Math.floor((len-4)/30)*15+9.5
  if(op[1]==='FILM')return op[4]-5
  return t+len*.53
}

export function Motion({ix,nav,want,action}:{ix:Index,nav:Nav,want:string,action?:string}){
  const all=useMemo(()=>candidates(ix),[ix])
  const u=all.find(v=>v.id===want)??firstUnit(ix)
  const options=all.filter(v=>v.carrier===u.carrier)
  const idx=options.indexOf(u)
  const [t,setTime]=useState(()=>{
    const ops=stages(ix,u)
    return focusAt(ops.find(x=>x[1]===action)??ops.find(x=>x[1]===(u.carrier==='PALLET'?'ASSEMBLE':'FORM_PICK'))??ops[0])
  })
  const allOps=stages(ix,u)
  const i=allOps.findIndex(r=>t<r[4])
  const idxOp=i<0?allOps.length-1:i
  const current=allOps[idxOp],busy=t>=current[3],op=busy?current:allOps[Math.max(idxOp-1,0)]
  const queued=!busy
  const progress=queued?(idxOp===0?0:1):Math.min(1,(t-op[3])/(op[4]-op[3]))
  const ticket=ix.tickets.get(u.id.split('.')[0])!, o=ix.ord.get(ticket.id)!
  const isBox=u.carrier==='PALLET', spec=ix.data.specs.carriers[u.carrier]
  const trace=isBox?ix.data.traces[u.gauge!-1]:null
  const track=trace?.ops.find((z:Op)=>z[1]===(op[1]==='SUPPLY'?'ISSUE':op[1]))
  const position=useMemo(()=>ix.run.ops.filter(r=>r[1]==='ISSUE').sort((a,b)=>a[3]-b[3]).findIndex(o=>o[0]===u.id),[ix,u])
  const refill=allOps.find(o=>o[1]==='SUPPLY')
  const slotCount=ix.data.model.params.magazineN
  const shift=refill&&op[3]>=refill[4]?refill[4]-refill[3]:0
  const local=track?track[2]+shift+(op[1]==='SUPPLY'?op[4]-op[3]:track[3]-track[2])*Math.min(progress,.999999):0
  const total=allOps.reduce((a,v)=>a+v[4]-v[3],0)
  const from=allOps[0][2],until=allOps.at(-1)![4]
  const [full,setFull]=useState(false)
  const skip=(n:number)=>{const j=Math.max(0,Math.min(n,allOps.length-1));setTime(allOps[j][3])}
  const currentTitle=(queued?'等待':'')+step[current[1]]
  const chosen=ix.a.orders[o.id]
  return <>
    <div className="heading">
      <div><div className="overline">作业单元　/　{isBox?'自动码托线':'专用载具线'}</div>
        <h1>设备作业回放</h1></div>
      <div className="toolstrip">
        <button className="secondary" onClick={()=>nav.floor(t)}><Icon name="clock"/>定位到全仓</button>
        <a className="primary" href="./设备交接三维联调.html" target="_blank" rel="noreferrer"><Icon name="cube"/>三维教学仓 <span>↗</span></a>
      </div>
    </div>
    <div className="kindbar" aria-label="货物类别">{carriers.map(c=>{
      const kind=all.filter(z=>z.carrier===c)
      return <button key={c} aria-pressed={c===u.carrier} disabled={!kind.length}
         onClick={()=>nav.unit(firstUnit(ix,c).id)}>{txt(c)}<span>{kind.length}</span></button>
    })}</div>
    <div className="motionlayout">
      <section className={'panel simulation '+(full?'full':'')} onKeyDown={e=>{if(e.key==='Escape')setFull(false)}}>
        <div className="sim-top"><div><span className="pulse"/> <strong>{currentTitle}</strong>
          <span className="muted slim">{isBox?'单托刚体轨迹':'专具动作示意'}</span></div>
          <div><b className="clock">{clock(t)}</b>
           <button className="square" aria-label={full?'退出放大':'放大视图'} onClick={()=>setFull(!full)}><Icon name={full?'x':'expand'}/></button></div>
        </div>
        <div className="viewport" data-carrier={u.carrier} data-step={current[1]}>
          {isBox?<Gauge scene={ix.data.scene} trace={trace} time={local} building={ix.data.building}
            feeder={ix.data.feeder} ordinal={position}/>:
           <Fixture unit={u} specs={spec as FixtureSpec} step={op[1]} progress={progress}/>}
          {isBox&&<div className="canvas-tip">拖拽旋转 · 滚轮缩放 · 双击复位</div>}
          {queued&&<div className="caption">等待交接　{duration(current[3]-t)} 后开始</div>}
        </div>
        <PlaybackBar start={from} end={until} value={t} set={setTime} scale={2}
          previous={()=>skip(idxOp-1)} next={()=>skip(idxOp+1)}/>
        <div className="sim-footer"><span>{queued?'上道作业已结束，等待下游资源可用。':notes[op[1]]}</span>
         <span>{idxOp+1} / {allOps.length}</span></div>
      </section>
      <aside className="panel details">
        <div className="panel-title"><h2>作业单元</h2><Tag tone={isBox?'green':'blue'}>{isBox?'普通托':'专具假设'}</Tag></div>
        <div className="selectrow"><button aria-label="上一单元" className="square" disabled={idx===0} onClick={()=>nav.unit(options[idx-1].id)}><Icon name="left"/></button>
          <select aria-label="选择作业单元" value={u.id} onChange={e=>nav.unit(e.target.value)}>{options.map(m=>
            <option key={m.id} value={m.id}>{m.id} · {m.pieces} 件 · {number(m.grossG/1000,3)} kg</option>)}</select>
          <button className="square" aria-label="下一单元" disabled={idx===options.length-1} onClick={()=>nav.unit(options[idx+1].id)}><Icon name="right"/></button></div>
        <div className="detail-links"><Jump onClick={()=>nav.bill(o.id)}>运单 {o.id}</Jump><Jump onClick={()=>nav.trip(o.trip!)}>车次 {o.trip}</Jump></div>
        <div className="metrics-3"><div>本单元<b>{u.pieces} 件</b></div><div>毛重<b>{number(u.grossG/1000,2)} kg</b></div><div>作业用时<b>{duration(total)}</b></div></div>
        <div className="section-head"><h3>工序定位</h3><span>排队 {duration(until-from-total)}</span></div>
        <div className="op-list">{allOps.map((r,j)=>
          <button key={r[1]} data-op={r[1]} aria-current={j===idxOp?'step':undefined} onClick={()=>setTime(focusAt(r))}>
            <span className={'order-no '+(j<idxOp?'done':'')}>{j<idxOp?<Icon name="check" size={13}/>:String(j+1).padStart(2,'0')}</span>
            <span>{step[r[1]]}</span><small>{r[4]-r[3]} 秒</small>
          </button>)}</div>
        <div className="footline">{current[5].map(unitName).join(' · ')}{isBox&&['ISSUE','SUPPLY'].includes(current[1])?
          <span>　{current[1]==='SUPPLY'?'补入 '+slotCount+' 托':'本垛第 '+(position%slotCount+1)+' 托'}</span>:null}</div>
        <LoadingButton ix={ix} truck={ix.trucks.get(o.trip!)!} id={u.id}/>
      </aside>
    </div>
    <div className="summary-grid">
      <section className="panel block"><div className="panel-title"><h2>货物与承托</h2><Tag>{ticket.stop}</Tag></div>
        <Grid rows={[['单件假设',joinMm(u.articleMm)],['作业外廓',joinMm(u.mm)],['货物净重',number(u.netG/1000,3)+' kg'],
          ['载具与包装',number(u.tareG/1000,2)+' kg'],['本单元件序',u.first+' – '+u.last],['全票单元',ticket.units.length+' 个']]}/>
        <Hint>{isBox?'单托试具 '+u.gauge+' / 37。入仓至暂存按作业时段与试具轨迹对齐。下游装车见车次核算。':
          spec.process.handling+'。'+spec.process.restraint+'。'}</Hint>
      </section>
      <section className="panel block"><div className="panel-title"><h2>时效与证据</h2>
        <Tag tone={chosen.overdueS>0?'amber':'green'}>{chosen.overdueS>0?'超出 48 小时':'48 小时内'}</Tag></div>
        <Grid rows={[['入仓估计',clock(o.scan)],['模拟离场',clock(o.exit)],['全票在仓',duration(chosen.dwellS)],['同票原则','整票同车']]}/>
        <p className="muted text">{isBox?'三维教学仓使用构造班次，可查看叉车进厢、卸叉和关门全过程。单托机械轨迹不代表整车动态安全。':
           '阶段时间来自模型，阶段内的动作是参数化示意。待确认项目包括'+spec.process.unknown+'。'}</p>
      </section>
    </div>
  </>
}
