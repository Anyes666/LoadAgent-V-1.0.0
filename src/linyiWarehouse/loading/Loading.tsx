import React,{useLayoutEffect,useMemo,useRef,useState} from 'react'
import {Icon} from '../../linyiAutomation/Icons'
import {PlaybackBar,Tag} from '../common'
import type {Index,Trip} from '../types'
import {clock,duration,step,txt,unitName} from '../words'
import {prepare,at,handoffs,type Seat} from './plan'
import {display,type Lens} from './display'
import './style.css'

function Port({ix,plan}:{ix:Index,plan:Seat}){
  const {load,standard,seq,clocks,start,end}=plan
  const c=clocks[2]
  const [time,seek]=useState(c[3]+(c[4]-c[3])*(standard ? .42 : .45))
  const [mode,change]=useState<Lens>('跟随')
  const canvas=useRef<HTMLCanvasElement>(null)
  const view=useRef<ReturnType<typeof display>>(null)
  const [flat,fail]=useState(false)
  const frame=useMemo(()=>at(plan,time),[plan,time])
  useLayoutEffect(()=>{
    const el=canvas.current!
    const gpu=display(el,ix.data.building.templates,plan)
    const lost=()=>fail(true)
    el.addEventListener('webglcontextlost',lost)
    fail(!gpu)
    view.current=gpu
    return ()=>{el.removeEventListener('webglcontextlost',lost);gpu?.dispose();view.current=null}
  },[ix,plan])
  useLayoutEffect(()=>{view.current?.update(frame)},[frame])
  const reset=(k:Lens)=>{change(k);view.current?.reset(k)}
  const o=clocks[frame.step]
  const phases=useMemo(()=>handoffs(plan),[plan])
  const prior=plan.group[seq-1]
  const margin=Math.round((prior?prior.at.x*1000-prior.unit.mm[0]/2:9600)-1000*load.at.x-load.unit.mm[0]/2)
  return <>
    <div className="port-canvas" data-owner={frame.owner} data-op={frame.stage}>
      <canvas ref={canvas} onDoubleClick={()=>reset(mode)} role="img" aria-label={frame.action+'，由'+frame.owner+'承托'}/>
      <div className="port-action"><strong>{frame.action}</strong><span>{frame.owner}承托</span></div>
      <div className="port-cams" aria-label="装车视角">{(['跟随','全景','俯视','门端','底架'] as Lens[]).map(k=>
        <button key={k} aria-pressed={mode===k} onClick={()=>reset(k)}>{k}</button>)}</div>
      <div className="port-clock">{clock(time)}<span>{frame.seat?seq+1:seq} / {plan.group.length} 已落位</span></div>
      {flat&&<div className="port-static" role="status">三维视图不可用。台账仍可回放，当前承托方为{frame.owner}。</div>}
    </div>
    <div className="contact-steps" aria-label="承托顺序">
      {phases.map((p,i)=><React.Fragment key={p.owner}>
        {!!i&&<Icon name="right" size={14}/>}
        <button title={'定位到 '+p.owner+' 承托阶段'} onClick={()=>seek(p.centre)}
          aria-current={p.owner===frame.owner?'step':undefined}>{p.owner}</button>
      </React.Fragment>)}
    </div>
    <div className="port-stages">
      {clocks.map(([_,k,,a,b],j)=><button key={k} aria-current={frame.step===j?'step':undefined}
         onClick={()=>seek(a)}><b>{step[k]}</b> {b-a} 秒</button>)}
      <span>{o[5].map(unitName).join(' · ')}　排队 {duration(o[3]-o[2])}</span>
    </div>
    <PlaybackBar start={start} end={end} value={time} set={seek} scale={1}
      previous={()=>seek(clocks[Math.max(0,frame.step-1)][3])}
      next={()=>seek(frame.step===2?end:clocks[frame.step+1][3])}/>
    <div className="port-proof">
      <b>{standard?'普通托 · 双月台逐位轨迹':'专具 · 参数化交接示意'}</b>
      <span>离门中心 {Math.round(load.at.x*1000).toLocaleString('zh-CN')} mm　 {prior?'距前件':'距名义前端'} {margin} mm</span>
    </div>
    <p className="port-note">仅显示本单元和先前已落位的货物。{standard?
      '交接沿用单托龙门试具，进厢读取对应月台与深度的叉车轨迹。':
      '横叉交接后，纵向滑靴经底座槽道托举，降至厢板后退出。滑靴和分段动作为工程假设。'}
      暂存架取局部接货位置，未模拟跨区路径。厢体采用剖视。固定强度和行驶安全未验证。</p>
  </>
}

export function Loading({ix,truck,initial,close}:{ix:Index,truck:Trip,initial:string,close:()=>void}){
  const [id,set]=useState(initial)
  const dialog=useRef<HTMLDialogElement>(null)
  const plan=useMemo(()=>prepare(ix,truck,id),[ix,truck,id])
  useLayoutEffect(()=>{
    const node=dialog.current!
    node.showModal()
    return ()=>node.close()
  },[])
  return <dialog className="port" ref={dialog} aria-label="逐位装车回放" onCancel={e=>{e.preventDefault();close()}}>
    <div className="port-title">
      <div><h2>{truck.id}　逐位装车</h2><Tag>{unitName(truck.bay)} · 9.6 米</Tag></div>
      <div className="port-choose">
        <button className="square" aria-label="前一货位" disabled={!plan.seq} onClick={()=>set(truck.units[plan.seq-1])}><Icon name="left"/></button>
        <select aria-label="装车货位" onChange={e=>set(e.target.value)} value={id}>{truck.units.map((k,i)=>
          <option key={k} value={k}>{i+1} 号位 · {txt(truck.carrier)} · {k}</option>)}</select>
        <button className="square" aria-label="后一货位" disabled={plan.seq===truck.units.length-1} onClick={()=>set(truck.units[plan.seq+1])}><Icon name="right"/></button>
      </div>
      <button className="square close" aria-label="关闭装车回放" onClick={close}><Icon name="x"/></button>
    </div>
    <Port ix={ix} plan={plan} key={id}/>
  </dialog>
}

export function LoadingButton({ix,truck,id}:{ix:Index,truck:Trip,id:string}){
  const [open,show]=useState(false)
  return <>
    <button className="secondary port-open" onClick={()=>show(true)}><Icon name="truck" size={17}/>查看进厢与退叉</button>
    {open&&<Loading key={id} ix={ix} truck={truck} initial={id} close={()=>show(false)}/>}
  </>
}
