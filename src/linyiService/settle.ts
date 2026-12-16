import type {Arm,Study,Side,Trip} from './model'

export type Mode='netFreightFen'|'freightFen'
export type Input={mode:Mode;owner:Side;price:number}
export const target=300000
export const initial:Input={mode:'netFreightFen',owner:'A',price:730000}
export const proxies:{key:Mode;title:string}[]=[{key:'netFreightFen',title:'净运费代理'},{key:'freightFen',title:'合计运费'}]
export const other=(s:Side):Side=>s==='A'?'B':'A'
export const priceName:Record<string,string>={zero:'免费边界',low:'最低',mid:'中位',high:'最高'}
const charge=(a:number,b:number,d:number)=>Number((BigInt(a)*BigInt(b)+BigInt(d)-1n)/BigInt(d))
export const basisName:Record<string,string>={
  declared:'申报体积',envelope:'装具外廓体积',mass:'含具质量',floor:'单元底面积',block:'整段车长',binding:'质量、外廓、占地取大'
}
export function evaluate(v:Trip,x:Input){
  const d=v.account
  const owner:Side=v.mixed?x.owner:d.A?'A':'B'
  const operator=d[owner]!,guest=d[other(owner)]
  const inc=operator[x.mode], second=guest?.[x.mode]??0
  const need=Math.max(target,operator.costFen+1)
  const cap=guest?second-guest.costFen-1:0
  const start=Math.max(0,x.price+need-inc)
  const maxPrice=cap>=0&&inc+cap>=need?inc+cap-need:null
  const feasible=cap>=start
  const shortfall=Math.max(0,-cap)+Math.max(0,start-Math.max(0,cap))
  const pool=inc+second
  const joint=v.projection.centered&&v.timeS&&feasible
  return {v,owner,operator,guest,inc,second,cap,start,maxPrice,feasible,joint,shortfall,
      combined:pool-d.staffS-x.price,buyerMax:pool>d.staffS?pool-d.staffS-1:null,pool}
}
export function purchase(v:Trip,x:Input,vehicle:Study['vehicle']){
  const floor=(vehicle.mm[0]-300)*(vehicle.door_mm[0]-100)
  const full=target+x.price
  const amounts:Record<string,number>={
    declared:charge(v.declaredMm3,full,vehicle.limit_mm3),
    envelope:charge(v.outerMm3,full,vehicle.limit_mm3),
    mass:charge(v.grossG,full,vehicle.payload_g),
    floor:charge(v.areaMm2,full,floor),block:charge(v.depthMm,full,vehicle.mm[0]-300)
  }
  amounts.binding=Math.max(amounts.envelope,amounts.mass,amounts.floor)
  return amounts
}
export function tally(arm:Arm,x:Input) {
  const all=arm.trips.map(v=>evaluate(v,x)),funded=all.filter(r=>r.feasible)
  const eligible=all.filter(r=>r.v.projection.centered&&r.v.timeS)
  const joint=eligible.filter(r=>r.feasible)
  const n=(rows:typeof all)=>rows.reduce((a,r)=>a+r.v.orders.length,0)
  const income=all.reduce((a,r)=>a+r.pool,0)
  return {all,funded,eligible,joint,eligibleBills:n(eligible),jointBills:n(joint),
    centeredBills:n(all.filter(r=>r.v.projection.centered)),income,
    total:income-arm.summary.staffS-x.price*all.length,high:Math.max(...all.map(r=>r.pool)),
    low:Math.max(...all.map(r=>r.maxPrice??-1)),need:all.reduce((a,r)=>a+r.shortfall,0)}
}
export function priceValue(s:string):number|null {
  if(!/^(0|[1-9][0-9]{0,6})(\.\d{1,2})?$/.test(s))return null
  const [integer,fraction='']=s.split('.')
  return Number(integer)*100+Number(fraction.padEnd(2,'0'))
}

export function checkStudy(data:Study) {
  if(data.receipt.correction!=='C1'||data.version!=='LY-SVC-1.0'||data.receipt.release!==false||!data.receipt.controlExact||
    data.quotes.mid!==initial.price||Object.keys(data.arms).length!==8||Object.keys(data.items).length!==1399||
    Object.values(data.items).filter(o=>o.group!=='OUTSIDE').length!==817)throw Error('基准身份不符')
  let totalOps=0,totalLocks=0,totalCycles=0
  for(const [name,a] of Object.entries(data.arms)) {
    const rows=new Map(a.orders.map(b=>[b.id,b])),handled=new Set<string>(),loaded=new Set<string>()
    totalOps+=a.ops.length;totalLocks+=a.locks.length
    const cycles=new Map(a.trips.map(t=>[t.id,0]))
    for(const r of a.ops)if (r[1]==='LOAD') {
      if(!cycles.has(r[0]))throw Error('入厢记录缺失车次')
      cycles.set(r[0],(cycles.get(r[0])??0)+1)
    }
    if(name!==a.id||rows.size!==1399||a.orders.length!==1399||a.summary.trips!==a.trips.length)throw Error('场景覆盖不符')
    for(const t of a.trips) {
      const ids=t.orders.flatMap(id=>{
        const b=rows.get(id)
        if(!b||handled.has(id)||b.hard||b.trip!==t.id||b.exit!==t.exit||b.handed!=null||
            !b.unitIds.length||b.timeS!==(t.exit-b.scanStart<=172800)||b.timeA!==(t.exit-b.scan<=172800))throw Error('票车关系不符')
        handled.add(id)
        return b.unitIds
      })
      if(ids.length!==t.units.length||ids.length!==t.placements.length||t.timeS!==t.orders.every(id=>rows.get(id)!.timeS)||
        t.mixed!==!!(t.account.A&&t.account.B))throw Error('车次状态不符')
      const count=ids.reduce((sum,id)=>sum+(a.units[id]?.carrier==='LOOSE'?a.units[id].pieces:1),0)
      if(count!==cycles.get(t.id))throw Error('进厢次数与箱数或装具不匹配')
      totalCycles+=count
      for(const [i,id] of ids.entries()) {
        if(a.units[id]?.id!==id||id!==t.units[i]||id!==t.placements[i][0]||loaded.has(id))throw Error('装具、顺序或货位不符')
        loaded.add(id)
      }
    }
    if(a.orders.some(b=>!data.items[b.id]||(!handled.has(b.id)&&(b.trip!=null||b.handed==null||b.exit!=null||b.unitIds.length)))||
      handled.size!==a.summary.shipped||loaded.size!==Object.keys(a.units).length)throw Error('移交或覆盖数不符')
  }
  if(data.receipt.totalCycles!==totalCycles||data.receipt.totalOps!==totalOps||data.receipt.totalLocks!==totalLocks)throw Error('作业或设备占用记录不全')
}
