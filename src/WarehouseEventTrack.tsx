import React,{useEffect,useMemo,useRef,useState} from 'react';
import {Event,eventNames,eventColor,stamp} from './warehouseState';

export default function WarehouseEventTrack({events,start,end,daily,onJump,activeEventId}:{events:Event[];start:number;end:number;daily:boolean;onJump:(e:Event)=>void;activeEventId?:string}){
 const ref=useRef<HTMLDivElement>(null),[width,setWidth]=useState(500),[hover,setHover]=useState<number|null>(null);
 const label=(at:number)=>daily?(at===end?'24:00:00':stamp(at).slice(11)):stamp(at);
 useEffect(()=>{const observer=new ResizeObserver(([entry])=>setWidth(entry.contentRect.width));if(ref.current)observer.observe(ref.current);return()=>observer.disconnect()},[]);
 const groups=useMemo(()=>{
  const bins=Math.max(1,Math.floor(width/34)),map=new Map<number,Event[]>();
  for(const e of events){const bin=end===start?0:Math.min(bins-1,Math.floor((e.at-start)/(end-start)*bins));if(!map.has(bin))map.set(bin,[]);map.get(bin)!.push(e)}
  return [...map].map(([bin,items])=>({bin,items,left:(bin+.5)/bins*100}));
 },[events,width,start,end]);
 useEffect(()=>setHover(null),[events]);
 const active=hover==null?undefined:groups[hover];
 return <div className="event-track" ref={ref} aria-label={daily?"当天事件分布":"全部日期事件分布"}>
  {groups.map((group,index)=>{return <button className={'event-cluster '+(group.items.some(e=>e.id===activeEventId)?'is-target':'')} aria-pressed={group.items.some(e=>e.id===activeEventId)} key={group.bin} data-count={group.items.length} style={{left:`${group.left}%`}} aria-label={`${label(group.items[0].at)}起 ${group.items.length}个事件`} onMouseEnter={()=>setHover(index)} onMouseLeave={()=>setHover(null)} onFocus={()=>setHover(index)} onBlur={()=>setHover(null)} onClick={()=>onJump(group.items[0])}>
   <b>{group.items.length}</b><span className="cluster-colors">{[...new Set(group.items.map(eventColor))].map(color=><i key={color} style={{background:color}}/>)}</span>
  </button>})}
  <div className="event-track-bounds"><span>{daily?'00:00':stamp(start).slice(5,16)}</span><span>{daily?'当日事件分布':'全程事件分布'}</span><span>{daily?'24:00':stamp(end).slice(5,16)}</span></div>
  {active&&<div className="event-cluster-tooltip" role="tooltip" style={{left:`${Math.min(65,Math.max(0,active.left-15))}%`}}><b>{active.items.length}个事件 · {label(active.items[0].at)}—{label(active.items.at(-1)!.at)}</b><p>{[...new Set(active.items.map(e=>e.kind))].map(kind=>`${eventNames[kind]} ${active.items.filter(e=>e.kind===kind).length}项`).join(' · ')}</p>{active.items.slice(0,6).map(e=><div key={e.id}>{label(e.at)} {eventNames[e.kind]} {e.cargo_id||e.vehicle_id||''}</div>)}{active.items.length>6&&<p>另有{active.items.length-6}项，可在事件列表逐项定位。</p>}<small>点击定位首个事件</small></div>}
 </div>
}
