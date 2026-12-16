import React,{useEffect,useRef,useState} from 'react'
import {Icon} from '../linyiAutomation/Icons'
import {clock,duration,hms,step,unitName} from './words'
import type {Op} from './types'

export function Tag({tone='',children}:{tone?:string,children:React.ReactNode}){
  return <span className={'tag '+tone}>{children}</span>
}
export function KV({name,children}:{name:string,children:React.ReactNode}){
  return <div className="kv"><span>{name}</span><b>{children}</b></div>
}
export function Hint({children,tone=''}:{children:React.ReactNode,tone?:string}){
  return <div className={'hint '+tone}><Icon name="info" size={17}/><span>{children}</span></div>
}
export function Empty(){return <div className="empty"><Icon name="list" size={27}/>未找到匹配记录，请调整筛选条件。</div>}
export function Jump({onClick,children}:{onClick:()=>void,children:React.ReactNode}){
  return <button className="link" onClick={onClick}>{children}<Icon name="right" size={15}/></button>
}
export function Grid({rows}:{rows:[string,React.ReactNode][]}) {
  return <div className="gridkv">{rows.map(([n,v])=><KV key={n} name={n}>{v}</KV>)}</div>
}
export function Pager({n,page,set,per}:{n:number,page:number,set:(x:number)=>void,per:number}){
  const pages=Math.max(1,Math.ceil(n/per))
  return <div className="pager"><span>共 {n.toLocaleString('zh-CN')} 条</span>
    <button className="square" aria-label="上一页" disabled={!page} onClick={()=>set(page-1)}><Icon name="left"/></button>
    <span>{page+1} / {pages}</span>
    <button className="square" aria-label="下一页" disabled={page+1>=pages} onClick={()=>set(page+1)}><Icon name="right"/></button>
  </div>
}
export function OpsTable({rows,onPick}:{rows:Op[],onPick?:(op:Op)=>void}){
  return <div className="scroll"><table className="ops-table"><thead><tr>
    <th>工序</th><th>主体</th><th>开始</th><th>排队</th><th>作业</th><th>占用设备与岗位</th></tr></thead><tbody>
    {rows.map((a,i)=><tr key={i}><td>{onPick?<button className="textlink" onClick={()=>onPick(a)}>{step[a[1]]??a[1]}</button>:step[a[1]]??a[1]}</td>
      <td>{a[0]}</td><td>{clock(a[3])}</td><td>{duration(a[3]-a[2])}</td><td>{duration(a[4]-a[3])}</td>
      <td>{a[5].map(unitName).join(' · ')||'外部过程'}</td></tr>)}</tbody></table></div>
}
export function PlaybackBar({start,end,value,set,scale,coarse=false,markers=[],previous,next}:{
    start:number,end:number,value:number,set:(v:number)=>void,scale:number,coarse?:boolean,
    markers?:{t:number,name:string}[],previous?:()=>void,next?:()=>void}){
  const [playing,play]=useState(false)
  const [rate,setRate]=useState(scale)
  const valueRef=useRef(value)
  valueRef.current=value
  const handler=useRef(set);handler.current=set
  const seek=(t:number)=>{play(false);set(Math.min(end,Math.max(start,t)))}
  const jump=(f:()=>void)=>{play(false);f()}
  useEffect(()=>{
    if(!playing)return
    let id=0,stamp=performance.now()
    const stop=(e:Event)=>{
      if(e.target instanceof Element&&e.target.closest('.op-list button,.port-open,.port-stages button,.contact-steps button,.event,.activity-chart button'))play(false)
    }
    window.addEventListener('click',stop,true)
    const frame=(now:number)=>{
      const delta=Math.min(180,now-stamp)
      if(delta>=(coarse?80:28)){
        const v=Math.min(end,valueRef.current+delta/1000*rate)
        valueRef.current=v;handler.current(v);stamp=now
        if(v===end){play(false);return}
      }
      id=requestAnimationFrame(frame)
    }
    id=requestAnimationFrame(frame)
    return ()=>{cancelAnimationFrame(id);window.removeEventListener('click',stop,true)}
  },[rate,playing,end,coarse])
  const track=Math.min(100,Math.max(0,(value-start)/(end-start)*100))
  return <div className={'playbar '+(coarse?'coarse':'')}>
    <div className="transport">
      <button aria-label="回到开头" className="square subtle" onClick={()=>seek(start)}><Icon name="undo"/></button>
      {previous&&<button className="square subtle" aria-label="上一工序" onClick={()=>jump(previous)}><Icon name="prior"/></button>}
      <button className="play-button" aria-label={playing?'暂停':'播放'} onClick={()=>{if(!playing&&value>=end)set(start);play(!playing)}}>
        <Icon name={playing?'pause':'play'} size={19}/></button>
      {next&&<button className="square subtle" aria-label="下一工序" onClick={()=>jump(next)}><Icon name="next"/></button>}
    </div>
    <div className="track">
      <input aria-label={coarse?'整仓时钟':'动作进度'} type="range" min={start} max={end} step={coarse?1:.01}
         value={coarse?Math.floor(value):value} onChange={e=>seek(Number(e.target.value))}
         style={{background:'linear-gradient(to right,#087e77 '+track+'%,#d8e5e8 '+track+'%)'}}/>
      <div className="track-text"><span>{coarse?'04-01 零时':hms(value-start)}</span><span>{coarse?clock(end):hms(end-start)}</span></div>
    </div>
    <select aria-label="播放速度" value={rate} onChange={e=>setRate(Number(e.target.value))}>
      {(coarse?[60,300,1800,3600,7200]:[.1,.25,.5,1,2,5,10,30]).map(r=><option key={r} value={r}>{r}×</option>)}
    </select>
    {!!markers.length&&<div className="markers">{markers.map(m=><button key={m.name} onClick={()=>seek(m.t)}>{m.name}</button>)}</div>}
  </div>
}
