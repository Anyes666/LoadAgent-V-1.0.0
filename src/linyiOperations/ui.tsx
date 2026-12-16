import {useEffect,useRef,useState,type ReactNode} from 'react'
import {clock,hours} from './model'

const paths={
  compare:'M3 3v18h18M8 16v-5m5 5V6m5 10V9',
  warehouse:'m2 9 10-6 10 6v12H2zM6 21V11h12v10M7 15h10M7 18h10',
  truck:'M2 6h12v11H8m-4 0H2V6m12 4h4l4 4v3h-2m-6 0h2M8 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0m12 0a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
  ledger:'M4 3h16v18H4zm4 5h8m-8 4h3m3 0h2m-8 4h3m3 0h2',
  down:'M12 3v13m-5-5 5 5 5-5M4 16v5h16v-5',next:'M9 5l7 7-7 7',prev:'M15 5l-7 7 7 7',
  link:'M4 12h16m-7-7 7 7-7 7',check:'m4 12 5 5L20 6',play:'m7 4 13 8-13 8Z',pause:'M7 5v14M17 5v14',
  info:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5M12 8h.01', close:'M5 5l14 14M19 5 5 19',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6', reboot:'M3 10a9 9 0 1 1 1 7M3 4v6h6'
}
export function Icon({id,size=18}:{id:keyof typeof paths;size?:number}) {
  return <svg className="icon" aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill={id==='play'?'currentColor':'none'}
    stroke="currentColor" strokeWidth={id==='pause'?3.3:1.85} strokeLinecap="round" strokeLinejoin="round"><path d={paths[id]}/></svg>
}
export function Title({children,action}:{children:ReactNode;action?:ReactNode}){
  return <div className="panel-title"><h2>{children}</h2>{action}</div>
}
export function Stat({label,value,small,suffix}:{label:string;value:ReactNode;small:ReactNode;suffix?:string}){
  return <div className="stat"><span>{label}</span><div className="number">{value}{suffix&&<small>{suffix}</small>}</div><div className="subtle">{small}</div></div>
}
export function Meter({fraction,tone='green'}:{fraction:number;tone?:string}) {
  return <div className={'meter '+tone}><span style={{width:Math.min(fraction*100,100)+'%'}}/></div>
}
export function Toggle({options,value,onChange,label}:{options:string[];value:string;onChange:(v:string)=>void;label:string}){
  return <div className="toggles" role="group" aria-label={label}>{options.map(x=>
    <button key={x} aria-pressed={value===x} onClick={()=>onChange(x)}>{x}</button>)}</div>
}
export function Seek({start=0,end,value,setValue,rate,marks=[]}:{start?:number;end:number;value:number;setValue:(v:number)=>void;rate:number;marks?:[string,number][]}) {
  const [playing,play]=useState(false)
  const [speed,setSpeed]=useState(rate)
  const issued=useRef(value)
  const ref=useRef({value,playing,setValue})
  ref.current={value,playing,setValue}
  useEffect(()=>{
    // A ticket or operation click replaces the clock. Do not let an old animation override it.
    if(playing&&issued.current!==value)play(false)
  },[value,playing])
  useEffect(()=>{
    if(!playing)return
    let last=performance.now(),s=ref.current.value
    let loop=0
    function tick(now:number) {
      if(!ref.current.playing)return
      if(now-last>=42){
        s=Math.min(end,s+Math.min(500,now-last)/1000*speed)
        issued.current=Math.floor(s)
        ref.current.setValue(issued.current)
        last=now
        if(s>=end){play(false);return}
      }
      loop=requestAnimationFrame(tick)
    }
    loop=requestAnimationFrame(tick)
    return ()=>cancelAnimationFrame(loop)
  },[playing,speed,start,end])
  useEffect(()=>{play(false)},[start,end])
  const go=(s:number)=>{play(false);setValue(s)}
  return <div className="seek">
    <div className="controls"><button aria-label={playing?'暂停回放':'播放记录'} className="play" onClick={()=>{
        issued.current=value>=end?start:value
        if(value>=end)setValue(start)
        play(!playing)
      }}><Icon id={playing?'pause':'play'} size={20}/></button>
      <time>{clock(value)}</time>
      <input type="range" min={start} max={end} step="1" aria-label="回放时间" value={value}
        onChange={e=>go(+e.currentTarget.value)} style={{background:'linear-gradient(90deg, var(--teal) '+(value-start)/(end-start)*100+'%, #d4e0e4 0)'}}/>
      <select aria-label="播放速度" value={speed} onChange={e=>setSpeed(+e.target.value)}>
        {[0.1,1,5,20,60,300,900,1800,3600].map(x=><option key={x} value={x}>{x}×</option>)}
      </select>
    </div>
    <div className="marks"><button onClick={()=>go(start)}><Icon id="reboot" size={15}/>起点</button>
      {marks.map(([title,s])=><button key={title} onClick={()=>go(s)}>{title}</button>)}
      <button onClick={()=>go(end)}>末态</button><span>全长 {hours(end-start)}</span></div>
  </div>
}
export function List({items}:{items:[string,ReactNode][]}) {
  return <dl className="keyvals">{items.map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
}
export function Arrow({children,onClick}:{children:ReactNode;onClick:()=>void}) {
  return <button className="arrow" onClick={onClick}>{children} <Icon id="link" size={16}/></button>
}
export function Paginator({at,n,move,name}:{at:number;n:number;move:(next:number)=>void;name:string}){
  return <div className="paginator">
    <button disabled={at<=0} aria-label={'上一'+name} onClick={()=>move(at-1)}><Icon id="prev" size={14}/></button>
    <span>{n?at+1:0} / {n}</span>
    <button disabled={!n||at>=n-1} aria-label={'下一'+name} onClick={()=>move(at+1)}><Icon id="next" size={14}/></button>
  </div>
}
