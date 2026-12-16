import type {Arm, Op, Order, Trip, Unit} from '../model'

export const vehicle = {length:17500, width:2450, height:3000, doorWidth:2400, doorHeight:2900}
export const padMm = 20
export type Cycle = {index:number;baseMm:number;position:Op;present:Op;load:Op}
export type Load = {
  index:number; unit:Unit; order:Order; pos:number[]
  cycles:Cycle[]; start:number; end:number
}
export type Schedule = {items:Load[]; secure:Op; exit:Op}

function validColumn(unit:Unit) {
  const {articleMm:a,mm,pieces}=unit
  return Number.isInteger(pieces) && pieces>0 && pieces<=3 && unit.last-unit.first+1===pieces && a?.length===3 &&
    a.every((d,i)=>Number.isInteger(d) && d>0 && mm[i]===2*padMm+d*(i===2?pieces:1))
}

// Keep the native trip-owner sequence. A placement reserves a whole footprint,
// but LOOSE visits that footprint once per article, from the bottom upwards.
export function schedule(arm:Arm, trip:Trip):Schedule|null {
  const steps = ['POSITION','PRESENT','LOAD','SECURE','EXIT']
  const ops = arm.ops.filter(r=>r[0]===trip.id && steps.includes(r[1]))
  const n = trip.placements.length
  const secure = ops.at(-2), exit = ops.at(-1)
  if (!n || n!==trip.units.length || secure?.[1]!=='SECURE' || exit?.[1]!=='EXIT' || exit[4]!==trip.exit) return null
  if (ops.some((r,i)=>!(r[2]<=r[3] && r[3]<r[4]) || (i>0 && r[2]!==ops[i-1][4]))) return null
  const orders = new Map<string, Order>()
  const tickets = new Set(trip.orders)
  if (tickets.size!==trip.orders.length) return null
  for (const order of arm.orders) {
    if (order.trip!==trip.id) continue
    if (!tickets.delete(order.id) || !order.unitIds.length) return null
    for (const id of order.unitIds) {
      if (orders.has(id)) return null
      orders.set(id,order)
    }
  }
  if (tickets.size || orders.size!==n || new Set(trip.units).size!==n) return null
  const items:Load[] = []
  let j = 0
  for (const [index,[id,...pos]] of trip.placements.entries()) {
    const unit = arm.units[id], order = orders.get(id)
    if (!order || unit?.id!==id || id!==trip.units[index] || pos[2]!==0) return null
    const loose = unit.carrier==='LOOSE'
    if (loose && !validColumn(unit)) return null
    const count = loose ? unit.pieces : 1
    const allowance = 3*Math.ceil((pos[0]+Math.ceil(unit.mm[0]/2))/1000)
    const prefix = order.kind==='FORM' ? 'FORM_' : ''
    const times = unit.times
    // Frozen input times still describe preparation by column. C1 reapplies
    // the single-piece base time for each separate trip through the door.
    if (loose && (times.POSITION!==8 || times.PRESENT!==26 || times.LOAD!==40+24*count)) return null
    const loadSeconds = loose ? 64 : times[prefix+'LOAD']
    const cycles:Cycle[] = []
    for (let k=0;k<count;k++) {
      const position=ops[j++], present=ops[j++], load=ops[j++]
      if (position?.[1]!=='POSITION' || present?.[1]!=='PRESENT' || load?.[1]!=='LOAD' ||
          position[4]-position[3]!==times.POSITION || present[4]-present[3]!==times[prefix+'PRESENT'] ||
          load[4]-load[3]!==loadSeconds+allowance || load[3]!==present[4]) return null
      cycles.push({index:k,baseMm:loose ? padMm+k*unit.articleMm[2] : 0,position,present,load})
    }
    items.push({index,unit,order,pos,cycles,start:cycles[0].position[3],end:cycles[count-1].load[4]})
  }
  return j===ops.length-2 ? {items,secure,exit} : null
}

export function contains(op:Op, at:number) {
  return op[3]<=at && at<op[4]
}

// The scene commits only native LOAD completions. A partially filled column is
// still one open slot, including waits before the next position or handover.
export function loadingAt({items,secure,exit}:Schedule, at:number) {
  const next = items.find(item=>at<item.end)
  const cycle = next?.cycles.find(c=>at<c.load[4])
  const active = [cycle?.position,cycle?.present,cycle?.load,secure,exit].find(op=>op && contains(op,at))
  return {count:next?.index ?? items.length,partial:cycle?.index ?? 0,active,next,cycle}
}

function progress(at:number,op:Op) {
  return Math.min(1,Math.max(0,(at-op[3])/(op[4]-op[3])))
}

// The diagram compresses distances and enlarges contact surfaces. Its
// subdivisions and interpolated heights are illustrative, not PLE events.
export function handoff(item:Load, cycle:Cycle, at:number) {
  const p = progress(at,cycle.position), t = progress(at,cycle.present), l = progress(at,cycle.load)
  const ease = (x:number) => {
    const u = Math.max(0,Math.min(1,x))
    return u*u*(3-2*u)
  }
  const enter = ease(l/.48), down = ease((l-.48)/.16)
  const retract = ease((l-.64)/.13), back = ease((l-.77)/.23)
  const reach = ease(t/.56), raise = ease((t-.56)/.44)
  const {unit} = item, loose = unit.carrier==='LOOSE'
  // Keep the top edge clear of the door lintel even at peak lift.
  const height = loose ? Math.min(58/unit.pieces,Math.max(15,unit.articleMm[2]*.065)) : Math.min(54,28+unit.mm[2]/55)
  const level = cycle.index*height
  const lift = raise*level+(raise-down)*unit.liftMm*.14
  const bottomMm = (loose ? padMm : 0)*(1-raise)+raise*cycle.baseMm+(raise-down)*unit.liftMm
  const travel = 168*enter
  const stage = at<cycle.position[3] ? '等待对位' : p<1 ? '叉具对位'
    : at<cycle.present[3] ? '等待交接' : t<.56 ? '插入承托' : t<1 ? '交接抬升'
    : at<cycle.load[3] ? '承托等待' : l<.48 ? '纵向直进' : l<.64 ? '垂直落放'
    : l<.77 ? '叉具抽离' : l<1 ? '空载回位' : loose ? '本箱已装入' : '本具已装入'
  return {
    stage, height, lift, bottomMm, cargoX:139+travel, forkLift:lift*(1-back), dockHeight:8*(1-raise),
    forkX:68+20*ease(p)+49*(reach-retract)+travel-188*back,
  }
}
