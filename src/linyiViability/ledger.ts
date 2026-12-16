export type Key = 'D1' | 'D2' | 'N1' | 'N2'
export type Scope = 'ALL' | 'FIRST' | 'SENDER'
export type Span = '30' | '1'

export interface Visit {
  cause:string; day:number; at:number; arrived?:number; ready?:number; scan?:number; release?:number; lead?:number
  arrival:number; exit:number; fill:number; spare:number; load:number; Bdirect:number; A:number; B:number
  ifMidnight:number; ifOneHour:number; ifTwoHours:number; maxPriorWaitS:number; frozen?:number; direct?:number
  shift?:number; needed:number; frozenNonrefundable?:number; scanExit?:number; packing?:number; returnCharge?:number
}
interface Panel {
  events:Visit[]; minPriorSeconds:number; maxFill:number; feeCap:number|null; feeCapFrozen:number|null
  scoreHeadroom:number; minimumRefund:number; saved:number; timeShift:number; netOnBoard:number; unique:number
  unchangedNoTransfer:number; fullNoTransfer:number; proxyWithin:Record<string,number>
  periods:{block:number; n:number; attached:number; deltaBuses:number; local:number; truck:number; topup:number; signed:number}[]
}
interface Scenario {
  n:number; own:number; external:number; prepared:number; back:number; trips:number; baseTickets:number
  minB:number; late:number; baseLate:number; passes:number; beforeEnd:number
  finance:{revenue:number; profit:number; cost:number; priorRequired:number; ifZeroPrior:number}
  supply:{fixedShort:number; fixedTickets:number; classShort:number; used:number; needsPrior:number}
  timing:{scanExit:{max:number; p95:number}; ownWait:{total:number}; truckWaitForGoods:{total:number}}
}
interface Pair {
  prior:string; gain:number; conditional:boolean; components:Record<string,number>; directLaborGain:number
  fixed:{noRebatch:number; nonRefundable:number; perSecond:number; rebatchAndQueues:number}
  changed:{shiftedScans:number; shiftedOthers:number}; distinctTemplates:number
}
export interface Bound {
  clock:string; scope:Scope; length:number; side:string; windows:number; tickets:number
  maxA:number; maxDirect:number|null; gainMax?:number; target:number; cover:number; targetDirect:number|null
  fee:number; positive?:number; jointA?:number; gainAtA?:number
}
interface Rights {
  batch:string; tickets:number; pieces:number; net:number; cube:number; mass:number; mm:number
  ticketsFee:number; balance:number; adjustment:number; direct:{A:number; B:number; 'B*':number}
  room:{cubeShortfallMm3:number; targetShortfallFen:number; capacityAndTargetNotExcluded:boolean}
  caps:null|Record<string,{target:number;breakEven:number}>
  catalogue:{length:number; massShortfallG:number; cubeShortfallMm3:number; targetShortfallFen:number; marginsFen:Record<string,number>}[]
}
export interface Evidence {
  release:boolean; revision:number; version:string
  windows:Record<Span,{cases:Record<string,Scenario>; pairs:Record<Key,Pair>}>
  sensitive:Record<Span,{arms:Record<Key,Panel>}>
  stats:Bound[]; sideNames:Record<string,string>; rights:{contracts:Rights[]}
  geometry:{templates:number; units:number; singles:number; layers:{clearance:number;side:string;reduced:number;area6:number}[]}
}
export const pretty=(v:number)=>v.toLocaleString('zh-CN')
export const yuan=(v:number)=> (v/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
export const delta=(v:number)=>(v>0?'+':'')+yuan(v)
export const tone=(v:number)=>v===0?'':v>0?'gain':'loss'
export const timer=(n:number|undefined)=>{
  if(n===undefined)return '—'
  const t=Math.abs(n)
  return (n<0?'−':'')+[Math.floor(t/3600),Math.floor(t%3600/60),t%60].map(x=>String(x).padStart(2,'0')).join(':')
}
export const clock=(s?:number)=>s===undefined?'—':(s>=86400?'次日 ':'')+timer(s%86400)
export const duty=(k:Key)=>k[0]==='N'?'次日 04:00':'当日 16:00'
export const rule=(k:Key)=>k[1]==='2'?'同点且发货部门同名':'同一目的点'
export const state:Record<string,string>={ATTACHED:'已加装',NO_DECLARATION:'无候选',NOT_READY:'备妥晚于叫车',EXTRA_COST:'未达毛利',F11_LATE:'时效不符',BASE_ONLY:'原货单发'}
export async function openBook():Promise<Evidence>{
  const src=document.getElementById('bundle')!
  const bytes=Uint8Array.from(atob(src.textContent!),c=>c.charCodeAt(0))
  const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))
  const raw=await new Response(stream).arrayBuffer()
  const digest=new Uint8Array(await crypto.subtle.digest('SHA-256',raw))
  if(Array.from(digest,b=>b.toString(16).padStart(2,'0')).join('')!==src.dataset.sha)throw Error('文件摘要不一致')
  const f=JSON.parse(new TextDecoder().decode(raw)) as Evidence
  if(f.release!==false||f.version!=='LY-VIA-1.0'||f.stats.length!==240||f.rights.contracts.length!==6)throw Error('版本不符')
  for(const d of ['1','30'] as const){
    const ref=f.windows[d]
    for(const k of Object.keys(ref.pairs) as Key[]){
      const p=ref.pairs[k],a=ref.cases[k],b=ref.cases[p.prior],visits=f.sensitive[d].arms[k].events
      if(a.own+a.external!==a.n||visits.length!==a.trips||a.finance.revenue!==b.finance.revenue||
         p.gain!==a.finance.profit-b.finance.profit||p.gain!==Object.values(p.components).reduce((s,z)=>s+z,0)||
         a.own!==visits.filter(v=>v.cause==='ATTACHED').length)throw Error('配对核算失败')
    }
  }
  return f
}
export const download=(filename:string,records:(string|number|undefined|null)[][])=>{
  const csv=records.map(row=>row.map(t=>'"'+String(t??'').replaceAll('"','""')+'"').join(',')).join('\r\n')
  const a=document.createElement('a')
  a.href=URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8;'}))
  a.download=filename+'.csv'
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),3000)
}
