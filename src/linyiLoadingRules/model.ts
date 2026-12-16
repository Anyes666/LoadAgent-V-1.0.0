export type Measures=Record<string,number>
export type Tier=[number,number,number,number,number]
export type Pillar=[number,number,number,number,number,number,Tier[],number,number,number,number,number]
export type Car={mm:number[],door_mm:number[],payload_g:number,cost_fen:number}
export type Lot={id:number,day:number,stop:string,tickets:number,pieces:number,net:number,work:number}
export type Pack={state:string,geom:string,row:number,depth:number,n:number,columns:number,stacked:number,mass:number,cube:number,
 pressure:number[]|null,floor:number,weight:number,volume:number,slack:number,cg:number[],save:number|null,noRefund:number|null,worked:number|null,plan:Pillar[]}
export type Fill={day:number,mode:string,fill:number,spareMm:number,minimumBps:number,frozen:number|null,positions:number[][],
 preload:{mm:number[],xyz:number[]},geom:{code:string,pressure:number[]|null}}
export type Rule={code:string,compare:string|null,turn:boolean,layers:number,topG:number,box:string}
export type Bound={scope:string,mode:string,length:number,net:number,pre:number,floorZero:number,floorTarget:number,
 bestA:number,bestCash:number,bestStar:number,bestFee:number,windows:number,tickets:number,targetFee:number,fee:number}
export type Data={
 version:string,revision:number,release:boolean,modes:Rule[],trucks:Car[],batches:Lot[],
 layout:Record<string,Pack[]>,labels:Record<string,string>,byGate:Record<string,Measures>,sales:Measures,
 records:Record<string,Measures>,books:Record<string,Measures>,common:Record<string,Measures>,fees:Record<string,Measures>,
 buy:{fullChange:number,zero:number,frozen:number,mixEffect:number,extraTrucks:Measures[],protected:number,slotProfit:number,fullProfit:number},
 costs:{visits:Measures[],grid:Measures[]},limits:Bound[],focus:{point:string,templates:number,net:number,three:Measures[],
 pointClocks:number,sourceDays:number[],dailyCounts:Measures,rows:{mode:string,mm:number,opportunities:number,first_base:number,
 call_base:number,exit_base:number,window_rotated:number,without1Only_base:number,without3Only_base:number}[]},
 fill:Fill[],exports:Record<string,string>
}
export const labels:Record<string,string>={S:'单列',P:'横向并排',R:'并排平转',D60:'两层 · 60 kg',D120:'两层 · 120 kg',T120:'三层 · 120 kg',RT:'三层平转',C36:'原箱 36',C65:'原箱 65'}
export const states:Record<string,string>={OK:'装入条件通过',NOT_READY:'通知时未齐备',MASS:'超过载重',CUBE:'超过限容',SPAN:'纵向放不下',CG_Y:'横向重心越界',CG_X:'纵向重心越界',DOOR:'门口净空不足',RATIO:'高宽比超限',PIECE_X:'件级纵向越界',PIECE_Y:'件级横向越界',BASE:'底货超界',BASE_CG:'底货重心越界',SWEEP:'搬入路径冲突',ALREADY_STARTED:'原班已开始',LATE:'离场超时'}
export const int=(n:number)=>n.toLocaleString('zh-CN')
const yuan=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
export const cash=(n:number)=>yuan.format(n/100)
export const change=(n:number)=>(n>0?'+':'')+cash(n)
export const mm=(n:number)=>(n/1000).toFixed(2)+' m'
export const time=(x:number)=>Math.floor(x/60)+' 分 '+x%60+' 秒'
export function download(f:Data,key:string){
 const k=Object.keys(f.exports).find(v=>v.startsWith(key+'_'))!
 const a=document.createElement('a')
 a.download=k
 a.href=URL.createObjectURL(new Blob(['\ufeff'+f.exports[k]],{type:'text/csv;charset=utf-8'}))
 a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
export async function readData(){
 const el=document.getElementById('bundle')!
 const src=Uint8Array.from(atob(el.textContent!),c=>c.charCodeAt(0))
 const bytes=await new Response(new Blob([src]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
 const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),c=>c.toString(16).padStart(2,'0')).join('')
 if(hash!==el.dataset.sha)throw Error('文件校验未通过')
 const d=JSON.parse(new TextDecoder().decode(bytes)) as Data
 if(d.release!==false||d.version!=='LY-LOAD-1.0'||d.modes.length!==9||d.trucks.length!==5||d.batches.length!==640||
    d.fill.length!==135||d.limits.length!==80||d.modes.some(m=>d.layout[m.code].length!==3200||
      d.layout[m.code].filter(x=>x.state==='OK').length!==d.records[m.code].eligible))throw Error('完整性检查未通过')
 return d
}
export function estimate(v:Measures,seconds:number,refund:number,fee:number,both:boolean){
 const post=1845+v.service
 const w=39*(Math.ceil((post+seconds)/18)-Math.ceil(post/18))
 const end=both?Math.ceil((v.service+seconds)*5/3)-Math.ceil(v.service*5/3)+2*seconds:0
 const c=Math.floor(v.refund*refund/100),cost=w+end+fee
 return {day:v.day,paid:c,cargo:w,station:end,total:v.combinedZero+c-cost,
 direct:v.directZero+c-cost-2*seconds,worked:v.workProxy-cost-2*seconds}
}
