export type Account=Record<string,number>
export interface Fleet {length:number;fee:number;valid:number;best:number;threshold:string;maxQ:string;upper:number;kg:number;volume:string}
export interface Batch {
  day:number;point:string;tickets:number;id:number;states:string[];call:number;finish:number
  minSlack:number;g:number;v:number;span:number;net:number;bills:number;empty:number
  refunded:number;purchase:number;avoided:number;ownChange:number;workAudit:number;deltaTime:number
}
export type Summary={
  scope:string;group:string;shape:string;length:number;fee:number;windows:number
  net:number;cheaper:number;pre:number;floorZero:number;floorTarget:number
  bestStar:number;bestA:number;bestCash:number;points:string[]
}
export type Data={
  release:boolean;version:string;revision:number
  book:{ext:Account;local:Account;delta:Account;strata:Record<string,Account>;attribution:Account}
  fleet:Fleet[];batches:Batch[];robust:Summary[]
  point:{stop:string;n:number;net:number;strict:number;firstThree:number;cases:{
    length:number;group:string;windows:number;dailyCount:number;lineCount:number;required:number;maxFirst:number;maxLine:number}[]}
  first:{point:string;n:number;net:number;fee:number;perTicket:number;fixed:number;margin:number;leftAfter:number}
  relief:{delays:Account;variants:{stages:string;group:string;remaining:number;reduced:number}[]}
  source:{ladder:{scope:string;total:Account;strict:Account}[];groups:{group:string;tickets:number}[];contractDays:number}
  prep:{categories:{kind:string;tickets:number;units:number;packing:number;extra:number;total:number;net:number;atRisk:number}[];loose:{group:string;tickets:number;total:number;net:number}[]}
  refund:{bus:number;count:number;solo:number[];combined:number}[]
  exports:Record<string,string>
}
const fmt=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
export const money=(v:number)=>fmt.format(v/100)
export const int=(v:number)=>v.toLocaleString('zh-CN')
export const met=(v:number)=>v/1000+' 米'
export const hrs=(v:number)=>Number((v/3600).toFixed(1))+' 小时'
export const plus=(v:number)=>(v>0?'+':'')+money(v)

export async function readData():Promise<Data>{
  const el=document.getElementById('bundle')!
  const bytes=Uint8Array.from(atob(el.textContent!),c=>c.charCodeAt(0))
  const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))
  const raw=await new Response(stream).arrayBuffer()
  const sha=new Uint8Array(await crypto.subtle.digest('SHA-256',raw))
  if(Array.from(sha,b=>b.toString(16).padStart(2,'0')).join('')!==el.dataset.sha)throw Error('摘要不一致')
  const f=JSON.parse(new TextDecoder().decode(raw)) as Data
  if(f.release||f.version!=='LY-ECO-1.0'||f.robust.length!==40||f.batches.length!==640||f.fleet.length!==5||
    f.book.local.cost-f.book.ext.cost!==f.book.delta.cost||f.fleet.some((t,k)=>
      f.batches.filter(q=>q.states[k]==='OK').length!==t.valid))throw Error('核对失败')
  return f
}

export function download(f:Data,n:string){
  const name=Object.keys(f.exports).find(k=>k.startsWith(n+'_'))!
  const csv='\ufeff'+f.exports[name].replace(/\r?\n/g,'\r\n')
  const a=document.createElement('a')
  a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}))
  a.download=name
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),2500)
}
