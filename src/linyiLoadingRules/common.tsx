import React from 'react'
import {type Data,download} from './model'

export function Icon({name}:{name:string}){
 const path:Record<string,string>={
  truck:'M2 6h12v11H2zM14 10h4l4 4v3h-8M5 17a2 2 0 1 0 4 0m7 0a2 2 0 1 0 4 0',
  pack:'M12 2 2 7v10l10 5 10-5V7zM2 7l10 5 10-5M12 12v10M7 4.5l10 5',
  cash:'M3 5h18v14H3zM12 9a3 3 0 1 0 .1 0M6 12h.4M18 12h-.4',
  time:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 7v5l3 2',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  prev:'m15 5-7 7 7 7',next:'m9 5 7 7-7 7',alert:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 7v6m0 4v-.2',
  aim:'M4 12a8 8 0 1 0 16 0 8 8 0 1 0-16 0M12 2v5m0 10v5M2 12h5m10 0h5',
 }
 return <svg width="18" height="18" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round"
  strokeWidth="1.8" viewBox="0 0 24 24" aria-hidden="true"><path d={path[name]}/></svg>
}
export function Out({f,c,title}:{f:Data,c:string,title:string}){
 return <button data-export={c} className="export" onClick={()=>download(f,c)}><Icon name="download"/>{title}</button>
}
export function Facts({items}:{items:[string,React.ReactNode,string][]}){
 return <dl className="facts">{items.map(([k,v,s])=><div key={k}><dt>{k}</dt><dd>{v}</dd><small>{s}</small></div>)}</dl>
}
export function Readout({list}:{list:[string,React.ReactNode][]}){
 return <dl className="readout">{list.map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
}
export function Note({children}:{children:React.ReactNode}){
 return <div className="note"><Icon name="alert"/><div>{children}</div></div>
}
export function Fields({label,value,options,onChange,id}:{label:string,value:string,options:[string,string][],onChange:(s:string)=>void,id:string}){
 return <div className="field"><label htmlFor={id}>{label}</label><select value={value} id={id} onChange={e=>onChange(e.target.value)}>
  {options.map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></div>
}
export function Pick({id,options,value,onChange}:{id:string,options:[string,string][],value:string,onChange:(s:string)=>void}){
 return <div id={id} className="picks">{options.map(([k,v])=>
  <button key={k} data-key={k} aria-pressed={value===k} onClick={()=>onChange(k)}>{v}</button>)}</div>
}
export function Table({head,rows,label}:{head:string[],rows:React.ReactNode[][],label:string}){
 return <div className="scroll" role="region" aria-label={label} tabIndex={0}>
  <table aria-label={label}><thead><tr>{head.map(h=><th key={h} scope="col">{h}</th>)}</tr></thead>
  <tbody>{rows.map((row,k)=><tr key={k}>{row.map((v,j)=>j===0?<th key={j} scope="row">{v}</th>:<td key={j}>{v}</td>)}</tr>)}</tbody>
  </table></div>
}
