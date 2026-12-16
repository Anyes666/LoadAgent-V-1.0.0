// All money is in fen; no unobserved payment is inferred here.
export type Mode = 'EXT'|'LOCAL'|'BASE'|'BOOK'|'OPEN'|'ROOM'|'BACK'|'WBASE'|'WROOM'
export type Mixed = 'ROOM'|'WROOM'
type Cost = Record<string,number>
export type Summary = {
  n:number; own:number; prepared:number; back:number; external:number; trips:number; passes:number; minB:number|null;
  baseTickets:number; late:number; baseLate:number; onTime:number; mixed:number; operationCount:number;
  supply:{used:number; fixedShort:number;fixedTickets:number;classShort:number;classTickets:number;needsPrior:number;stockPass:boolean}
  finance:{revenue:number;cost:number;profit:number;directOnly:number;costs:Cost;local:Cost;base:Cost;shifts:number}
  timing:Record<string,{total:number;p50:number;p95:number;max:number}>
}
type Visit={day:number;fixedRoster:number;direct:number;delayed:number;onTicket:number;truckDelta:number}
type Focus={i:number;day:number;point:string;qty:number;net:number;arrival:number;scan:number;ready:number;call:number;
  loadStart:number;loadEnd:number;exit:number;shiftS:number;waitS:number;before:number;after:number}
type Run={ref:string;day:number;ids:number[];mass:number;cube:number;A:number;B:number;ownB:number;extra:number;
  fee:number;residual:number;baseTickets:number;baseNet:number;arrival:number;dock:number;exit:number;free:number;
  gate:number;complete:number;load:number;road:number;eta:number;vehicleQueue:number;terminalS:number}
type Sensitivity={geometry:{minFillBps:number;headroomMm:number;addOnSpan:number;usableTail:number};remaining:number;
   peakFee:number;maxSeparatePriorSeconds:number;risk:Record<string,{additional:number;ownB:number;passDual:boolean}>}
type Case={summary:Summary;hash:string;trips:Run[];focus?:Focus[];visits?:Visit[];exposure?:Sensitivity[]}
type Trade={prior:Mode;gain:number;items:Cost;components:Cost;conditional:boolean;directLaborGain:number;
 fixed:{noRebatch:number;nonRefundable:number;perSecond:number;rebatchAndQueues:number};distinctTemplates:number;
 changed:{shiftedOthers:number;otherMoreWait:number;otherLessWait:number;shiftedScans:number}}
type Compare={pairs:Record<Mixed|'BACK'|'OPEN'|'LOCAL',Trade>;oneOffBase:number;contractedBase:number;allFailed:number;probabilityBreakEvenBps:number}
type Terms={eligibility:{unserved:{tickets:number};mandatory:{tickets:number}};windows:Record<number,{cases:Record<Mode,{
  service:{ifNoPriorNet:number;ifNewTruck:number;unsettled:{n:number};pointProxyWithinH:Cost;inTransit:{n:number};maxAdditionalPerOrderFen:number|null};
  own:null|{n:number;additionalHeadroom:number;fits:Cost;minFillBps:number;maxWaitS:number;support:number}
}>}>}
type Limits={thresholdFen:number;feeFen:number;maxFen:Cost;passingWindowCount:Cost}
type Level={capacity:Record<'EXT'|'LOCAL',{byVehicle:Record<string,Limits>}>}
export type Data={version:string;release:false;revision:number;arms:{id:Mode;name:string}[];
 windows:Record<number,Record<Mode,Case>>;comp:Record<number,Compare>;levels:Level;terms:Terms;columns:string[];
 records:Record<string,string>;inputs:{native:string[]}}
export type View={data:Data;day:number;mode:Mixed}
export type Ticket=(number|string|null)[]
export const days=[1,7,14,30]
export const num=(v:number,d=0)=>v.toLocaleString('zh-CN',{minimumFractionDigits:d,maximumFractionDigits:d})
export const money=(f:number|null)=>f==null?'—':num(f===0?0:f/100,2)
export const diff=(f:number)=>(f>0?'+':'')+money(f)
export const tone=(f:number)=>f===0?'':f>0?'up':'down'
const pad=(x:number)=>String(x).padStart(2,'0')
export const date=(t:number)=>'D'+pad(1+Math.floor(t/86400))+' '+pad(Math.floor(t/3600)%24)+':'+pad(Math.floor(t/60)%60)+':'+pad(t%60)
export const hours=(s:number)=>num(s/3600,2)+' 小时'
export const captions=['订单代号','模板代号','目的点','件','运费分','到场秒','扫描完成秒','备妥秒','交接开始或叫车秒','装入开始秒','装入结束秒','离场秒','自组索引','委托班索引','已备货','进场等待分','备妥等待分','出仓等待分','采购分','交接分','包装分','克','方量mm³','卸货开始秒','移交完成秒','截单秒','人工秒','到点代理秒','通道','货形']
export const tid=(idx:number)=>'T'+String(idx+1).padStart(2,'0')
export const name=(data:Data,k:Mode)=>data.arms.find(a=>a.id===k)!.name
export async function decode<T>(sha:string,body:string):Promise<T>{
 const bin=atob(body), bytes=new Uint8Array(bin.length)
 for(let i=0;i<bytes.length;i++)bytes[i]=bin.charCodeAt(i)
 const raw=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
 const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',raw)),x=>x.toString(16).padStart(2,'0')).join('')
 if(digest!==sha)throw Error('文件内容与封存摘要不符')
 return JSON.parse(new TextDecoder().decode(raw))
}
export function csv(file:string,rows:Ticket[]){
 const safe=(x:Ticket[number])=>(typeof x==='string' && /^[=+@-]/.test(x) && !/^-\d+\.\d{2}$/.test(x)?"'":'')+String(x??'')
 const text=rows.map(r=>r.map(v=>'"'+safe(v).replaceAll('"','""')+'"').join(',')).join('\r\n')
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob(['\ufeff'+text],{type:'text/csv;charset=utf-8'}))
 a.download=file+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}
export function valid(data:Data){
 if(data.version!=='LY-OWN-1.0'||data.release!==false||data.revision!==1||
    data.arms.length!==9||data.columns.length!==captions.length)throw Error('经营模型版本或覆盖错误')
 for(const day of days){
  const w=data.windows[day]
  for(const k of data.arms){
   const a=w[k.id],s=a.summary,f=s.finance
   if(!data.records[a.hash]||s.own+s.external!==s.n||s.n!==w.EXT.summary.n||s.trips!==a.trips.length||
      f.profit!==f.revenue-f.cost||f.cost!==Object.values(f.costs).reduce((a,b)=>a+b,0))throw Error('票车或成本未能对平')
  }
  for(const mode of ['ROOM','WROOM'] as const){
   const b=data.comp[day].pairs[mode]
   if(w[mode].summary.finance.profit-w[b.prior].summary.finance.profit!==b.gain||
      Object.values(b.components).reduce((s,x)=>s+x,0)!==b.gain)throw Error('同货源结余不一致')
  }
 }
 return data
}
