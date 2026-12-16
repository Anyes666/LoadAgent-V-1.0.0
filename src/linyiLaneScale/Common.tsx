import type {ReactNode} from 'react'
import {download,type Data} from './data'

export function Icon({name}:{name:string}){
 const paths:Record<string,ReactNode>={
  supply:<><path d="M4 19V9m5 10V5m5 14v-6m5 6V9M2 21h20"/></>,
  slip:<><path d="M5 21V3h14v18l-3-2-4 2-4-2-3 2ZM9 7h6m-6 4h6m-6 4h3"/></>,
  car:<><path d="M4 17H2V5h13v12H9m6-9h4l3 5v4h-1m-6 0h1m0-4h6"/><circle cx="6.5" cy="17.5" r="2.5"/><circle cx="18.5" cy="17.5" r="2.5"/></>,
  check:<><path d="m12 2 8 3v7c0 5-4 8-8 10-4-2-8-5-8-10V5Zm-4 9 3 3 5-5"/></>,
  down:<path d="M12 3v11m-4-4 4 4 4-4M4 15v5h16v-5"/>,
  arrow:<path d="m9 6 6 6-6 6"/>,
  info:<><circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9h.01"/></>,
  reset:<><path d="M4 5v6h6M4 11a8 8 0 1 1 1.5 6"/></>,
 }
 return <svg viewBox="0 0 24 24" width="19" height="19" stroke="currentColor" fill="none"
   strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
}

export function Metric({title,val,note,id,tone=''}:{title:string,val:ReactNode,note:ReactNode,id?:string,tone?:string}){
 return <div className={'metric '+tone}><span>{title}</span><b id={id}>{val}</b><small>{note}</small></div>
}
export function Select({name,id,value,items,act}:{name:string,id:string,value:string|number,
 items:[string|number,string][],act:(v:string)=>void}){
 return <label className="select"><span>{name}</span>
  <select value={value} id={id} onChange={e=>act(e.target.value)}>{items.map(([k,t])=><option value={k} key={k}>{t}</option>)}</select>
 </label>
}
export function Note({children,kind=''}:{children:ReactNode,kind?:string}){
 return <div className={'note '+kind}><Icon name="info"/><div>{children}</div></div>
}
export function Save({f,no,label}:{f:Data,no:number,label:string}){
 const key=Object.keys(f.exports).find(k=>Number(k.slice(0,2))===no)!
 return <button className="subtle" data-export={no} onClick={()=>download(f,key)}><Icon name="down"/>{label}</button>
}
export function RouteSelect({f,id,code,set}:{f:Data,id:string,code:string,set:(key:string)=>void}){
 return <Select id={id} name="研究专线" value={code} items={f.network.map(l=>[l.code,l.code+' · '+l.name])} act={set}/>
}
