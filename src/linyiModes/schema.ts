export type Modes='C4E'|'C4I'|'M2'|'M3'|'A'|'D'|'R'|'M1'
export const keys:Modes[]=['C4E','C4I','M2','M3','A','D','R','M1']
export const tabs=['经营对照','班次回放','价格试算','证据核查'] as const
type Dict=Record<string,number>
type Stats={n:number,p50:number,p95:number,max:number,total:number}
type Case={
 id:Modes; n:number; sent:number; used:number; left:number;offered:number
 empty:number;scan48:number;proxy48:number;proxyMissing:number;incrementalLoss:number
 timing:Record<string,Stats>; total:Dict;pay:Dict;account:Dict|null;loadTeams:number;goalBoth:number|null
}
type Limits={peak:number[],limit:number[],overLimit:number}
type Rate={rate:[number,number],protected:number,fullStaff:number}
export type Arm={
 scope:null|{idle:number,groups:Record<string,{groups:number,denied:number,tickets:number,stops:number,dates:number}>}
 c:Case;cap:null|{outside:{peak:number[],limit:number[],overSeconds:number,passes:boolean},originalSlots:Limits,
 bookedCuts:Limits,lowerLoadingTeams:number,capacityPass:boolean}
 rights:null|{maxDay:number,maxCut:number,overPool:number,overPoolWindows:number,volumeRightsSufficient:boolean,
 dayLimit:number,waveLimit:number,fixedPoolSufficient:boolean,dailyShort:number,windowTickets:number,
 combinedShort:number,affectedTickets:number,dayEnvelope:number,slotEnvelope:number}
 risk:null|{terms:Dict,prices:Record<string,Rate>,fixedMinimum:{sellerMinimum:number,buyerMaximum:number|null,intersects:boolean}}
 quote:null|{alreadyMeets:{buyer_max_rate_fen:number|null,seller_min_rate_fen:number|null},protectedGrid:null|{maxRate:number}}
}
export type Data={
 revision:2;
 version:string; arms:Record<string,Arm>; data:Record<string,[string,string]>; names:Record<Modes,string>;
 rate:[number,number]; pools:{key:string,model:string,cap:number[]}[];evidence:Record<string,string>
 proof:Record<string,{freeWaitBudget:number,groups:Record<string,Dict>}>
 origin:Dict; missing:Record<string,Dict>; settlement:Record<string,Dict>;release:false
}
export type T=[string,string,string,number,number,number,number|null,number|null,number|null,number|null,number|null,number|null,number,number|null,number,number,number,number,string,number|null,number,string,number,number|null,number]
export type Bus=[number,number,number,number,number,number,number,number,number,number,number,number,number,boolean|null]
export type Table={t:T[],b:Bus[]}

export async function decode<T>(sha:string,body:string):Promise<T>{
 const binary=atob(body), bytes=new Uint8Array(binary.length)
 for(let i=0;i<bytes.length;i++)bytes[i]=binary.charCodeAt(i)
 const raw=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
 const h=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',raw)),x=>x.toString(16).padStart(2,'0')).join('')
 if(h!==sha)throw Error('本地数据校验失败')
 return JSON.parse(new TextDecoder().decode(raw))
}

export const number=(x:number,k=0)=>x.toLocaleString('zh-CN',{minimumFractionDigits:k,maximumFractionDigits:k})
export const yuan=(f:number|null|undefined)=> f==null?'—':number(f/100,2)
export const signed=(x:number)=>x>0?'pos':x<0?'neg':''
export const title=(x:Modes)=>x==='C4I'?'C4-I':x==='C4E'?'C4-E':x
export const num2=(x:number)=>String(x).padStart(2,'0')
export const stamp=(t:number|null)=>t==null?'—':'D'+num2(1+Math.floor(t/86400))+' '+num2(Math.floor(t/3600)%24)+':'+num2(Math.floor(t/60)%60)+':'+num2(t%60)
export const hrs=(s:number|undefined)=>s==null?'—':number(s/3600,2)+' 小时'
export const status=['待判定','已发车','未触发自组','未通过承运筛查','无同点参照','超单班额度','到期未发','移交过晚']
export const grade=(c:string)=>({STANDARD:'普通',ISO:'隔离',EXPERT:'专项'}[c]||c)
export function csv(filename:string,rows:(number|string|null)[][]){
 const text=rows.map(r=>r.map(x=>'"'+String(x??'').replaceAll('"','""')+'"').join(',')).join('\r\n')
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob(['\ufeff'+text],{type:'text/csv;charset=utf-8'}))
 a.download=filename+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}
