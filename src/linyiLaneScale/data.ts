export type Ratio=[number,number]|null
export type Pool='S1'|'S'|'B1'|'B'|'MATCH1'
export type Code=Exclude<Pool,'MATCH1'>
export type Route={code:string,name:string,points:string[]}
type WindowCheck={location:string,pool:Code,length:number,clock:string,windows:number,
 stockHits:number,netHits:number,cashHits:number,remaining:number,supplyMax:number,feeUpper:number|null}
type Area={location:string,level:string,samples:number,events:number,net:number}&Record<Pool,
 {initial:number,initialNet:number,flow:number,net:number,active:number,p10:number,p50:number,p90:number}>
type Matrix={location:string,pool:Pool,length:number,fee:number,
 mix:{count:number,meanRounded:number|null,meanNeed:Ratio,needGross:Ratio,needCube:Ratio,
 needArea:Ratio,needCharge:Ratio,netCapacity:number|null,netCapacityPass:boolean|null},
 capacity:{minOrders:number|null},cadence:{days:number,needAverageOrders:Ratio,shareOfDevNet:Ratio,
 needAverageNet:Ratio,fleetMinimum:number|null,holdSec:number|null,observationSlots:number,maxWithTwo:number|null}[]}
type Cap={location:string,pool:'S'|'B'|'MATCH1',length:number,mode:string,fit:number,A:number,
 preWork:number,joint:number,net:number}
type Day={day:number,location:string}&Record<string,number>
type Slot={localTickets:number,revenueFen:number,slotFen:number,topupFen:number,transferFen:number,
 waitingFen:number,preSalaryContributionFen:number,buses:number,fixedShort:number,fixedTickets:number}
type Detail={noMinimum:number,noTransfer:number,noWait:number,noPost:number,breakEvenTransfer:number|null,
 equivalentMissingPerTicket:number,quote:number|null}
export type Risk={refundPct:number,extraEachEndS:number,noticeLagS:number,mode:string}
type Grid=Risk&{successFen:number,failureFen:number|null,late:number,missing:number,oneWorstFen:number|null,
 oneBestFen:number|null,strictBps:number|null}
type Terms={retained:number,policy:string,firstStrict:number,everyStrict:number,equalSum:number}
type PriceBand=[number,number]|null
type RateBoundary={maximumRateFenPerBillableTonne:number}
export type Data={
 joint:{conditions:{local:RateBoundary,combined:RateBoundary,targets:{
  transfer:number,retained:number,rate:number,local:PriceBand,combined:PriceBand,counter:{ownSaving:number}
 }[]},lines:{code:string,unrestrictedACharge:number,limitedACharge:number,unrestrictedCombined:number}[]}
 version:string,revision:number,release:boolean,optimization:boolean,
 network:Route[],locations:Area[],matrix:Matrix[],daily:Day[],capacity:Cap[],screens:WindowCheck[],
 pools:Record<Pool,string>,tariffs:{length:number,fee:number,threshold:number,qParity:Ratio}[],
 ledger:{lane:Record<string,Slot>,totals:Slot&{profitFen:number,salaryFen:number,maxAdditionalPerTicketFen:number,
 quote:{maximumRateFenPerBillableTonne:number,netAtMaximumFen:number,netAtNextFen:number},
 timing:{scanOnTime:number,pointProxyWithin48h:number,pendingDepartureAtHorizon:number}}},
 finance:{byLane:Record<string,Detail>,patterns:(Risk&{allPositiveBps:number|null})[]},
 integral:{focus:{upper:number,fee:number},wholeRemaining:number},
 parity:{quotes:Terms[],cashCost:number,residual:number,price:number,feeMaxWorked:number,net:number,
 workBalance:number,addedCash:number},
 reserved:{grid:Grid[],failure:{mode:string,refundPct:number,noticeLagS:number,originalStatic:number,
 newBill:number,conditionalStatic:number}[],turnaround:{mode:string,work:number}[]},
 proof:{legacyTight:{windows:number,remaining:number,byLength:Record<string,{netCap:number}>}},
 exports:Record<string,string>,counts:Record<string,number>
}
export async function loadData(){
 const el=document.getElementById('bundle')!
 const src=Uint8Array.from(atob(el.textContent!),c=>c.charCodeAt(0))
 const raw=await new Response(new Blob([src]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
 const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',raw)),x=>x.toString(16).padStart(2,'0')).join('')
 if(hash!==el.dataset.sha) throw Error('digest')
 const d=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(raw)) as Data
 if(d.version!=='LY-SCALE-1.0'||d.revision!==2||d.release!==false||d.optimization!==false||
   d.network.length!==12||d.locations.length!==37||d.screens.length!==2960||d.daily.length!==1110||
   d.reserved.grid.length!==96||d.proof.legacyTight.remaining!==0||Object.keys(d.exports).length!==26||
   d.joint.lines.length!==12||d.joint.conditions.targets.length!==4||
   d.matrix.length!==925||d.capacity.length!==1665) throw Error('scope')
 return d
}
export function fmt(x:number,digits=2){
 return x.toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits})
}
export function cash(n:number|null|undefined,sign=false){
 return n==null?'—':(n>0&&sign?'+':'')+fmt(n/100)
}
export function val(pair:Ratio,unit=1){
 return pair?fmt(pair[0]/pair[1]/unit):'—'
}
export function pct(n:number|null){return n==null?'—':fmt(n/100)+'%'}
export function keyEq(a:Risk,b:Risk){
 return a.mode===b.mode&&a.refundPct===b.refundPct&&a.extraEachEndS===b.extraEachEndS&&a.noticeLagS===b.noticeLagS
}
export function expected(g:Grid,p:number):number|null{
 if(p===10000)return g.successFen
 return g.failureFen==null?null:(g.successFen*p+g.failureFen*(10000-p))/10000
}
export function download(f:Data,key:string){
 const url=URL.createObjectURL(new Blob([f.exports[key]],{type:'text/csv;charset=utf-8'}))
 const a=document.createElement('a')
 a.href=url
 a.download=key
 a.click()
 window.setTimeout(()=>URL.revokeObjectURL(url),2000)
}
