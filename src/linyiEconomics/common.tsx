import {useRef,useLayoutEffect,useState,type ReactNode} from 'react'
import {download,type Data} from './data'

export function Mark({n}:{n:number}){
  const d=[
    'M4 4v16h16M8 15v-5m5 5V5m5 10V8',
    'M3 17V6h11v10m0-7h4l3 4v4h-1m-5 0H9m-4 0H3M9 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm11 0a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z',
    'M12 7v5l3 2m6-2a9 9 0 1 1-18 0 9 9 0 1 1 18 0Z',
    'M12 3 3 7l9 4 9-4-9-4Zm0 8v10M3 7v10l9 4 9-4V7M7.5 5l9 4',
    'M12 3v12m-5-5 5 5 5-5M4 14v6h16v-6',
    'M4 4v5h5m-5 0a8 8 0 1 1 1 8',
  ]
  return <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d[n]}/></svg>
}
export function Pick({id,label,value,set,options}:{id:string;label:string;value:string;set:(s:string)=>void;options:string[][]}){
  return <label className="pick">{label}<select id={id} value={value} onChange={e=>set(e.target.value)}>{options.map(([k,text])=><option key={k} value={k}>{text}</option>)}</select></label>
}
export function Choice({id,label,items,value,set}:{id:string;label:string;items:string[];value:number;set:(n:number)=>void}){
  return <div role="group" className="choice" id={id} aria-label={label}>{items.map((s,i)=><button key={i} aria-pressed={i===value} onClick={()=>set(i)}>{s}</button>)}</div>
}
export function Save({f,n,label}:{f:Data;n:string;label:string}){
  return <button className="save" data-file={n} onClick={()=>download(f,n)}><Mark n={4}/>{label}</button>
}
export function Title({children,side}:{children:ReactNode;side?:ReactNode}){
  return <div className="cap"><h2>{children}</h2>{side}</div>
}
export function Stat({label,value,hint,id,kind=''}:{label:string;value:string;hint:ReactNode;id:string;kind?:string}){
  return <div className={'stat '+kind}><span>{label}</span><strong id={id}>{value}</strong><small>{hint}</small></div>
}
export function Table({head,rows,id}:{head:string[];rows:ReactNode[][];id:string}){
  const box=useRef<HTMLDivElement>(null)
  const [wide,signal]=useState(false)
  useLayoutEffect(()=>{
    const el=box.current!
    const observer=new ResizeObserver(()=>signal(el.scrollWidth>el.clientWidth))
    observer.observe(el)
    observer.observe(el.querySelector('table')!)
    return ()=>observer.disconnect()
  },[])
  return <>{wide&&<div className="swipe">左右滑动可看完整表格 ↔</div>}
    <div ref={box} className="scroll" role="region" aria-label={head.join('、')} tabIndex={wide?0:undefined}><table id={id}><thead><tr>{head.map((s,i)=><th key={i}>{s}</th>)}</tr></thead>
    <tbody>{rows.map((r,i)=><tr key={i}>{r.map((t,j)=>j?<td key={j}>{t}</td>:<th scope="row" key={j}>{t}</th>)}</tr>)}</tbody></table></div></>
}
export function Line({name,value,id}:{name:string;value:string;id?:string}){
  return <div className="line"><span>{name}</span><b id={id}>{value}</b></div>
}
