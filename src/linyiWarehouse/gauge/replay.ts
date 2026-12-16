import { Playback } from '../../linyiAutomation/playback'
import type { Assets, Lot, Order, Pos, Result, Shift, Trip } from '../../linyiAutomation/types'
import type { CameraName, ViewState } from '../../linyiAutomation/view'

export type GaugeTrace = Result & {
  sample: { index: number; lot: Lot; trip: Trip; order: Order }
  unit_state: string
  truck_state: string
  reason?: string
}

function requireGauge(ok: unknown, reason: string): asserts ok {
  if (!ok) throw new Error(reason)
}

function matches(a: number[] | undefined, b: number[]) {
  return a?.length === b.length && b.every((v, i) => Math.abs(v - a[i]) < 1e-6)
}

/**
 * Both partners use the same acceleration law. On each subinterval between
 * recorded endpoints they either hold still or move in a common time window.
 * Read the actual endpoints and interior of both paths before accepting a trace.
 */
function supported(sim: Playback, material: string, carrier: string, from: number, to: number,
                   offset: Pos = [0, 0, 0]) {
  const times = new Set([from, to])
  for (const id of [material, carrier]) {
    for (const row of sim.tracks.get(id) ?? []) {
      if (from < row[1] && row[1] < to) times.add(row[1])
      if (from < row[2] && row[2] < to) times.add(row[2])
    }
  }
  const stamps = [...times].sort((a, b) => a - b)
  for (const [i, t] of stamps.entries()) {
    for (const time of i ? [(stamps[i-1] + t)/2, t] : [t]) {
      const base = sim.at(carrier, time)
      requireGauge(base && matches(sim.at(material, time), base.map((x, j) => x + offset[j])),
        '货物与承托设备的位置不一致')
    }
  }
}

// The teaching Vite overlay must supply the half-mm Playback implementation.
// Derive only the isolated fixture's actor roster, never a new movement ledger.
export function prepareGauge(scene: Shift, building: Assets, trace: GaugeTrace) {
  requireGauge(scene.source === 'SYNTHETIC_TRAINING' && !scene.realRelease && !scene.production &&
    trace.id === 'NORMAL' && trace.release === false && !trace.reason &&
    trace.unit_state === 'CYCLE_DONE' && trace.truck_state === 'DONE', '单托教学轨迹未完成')
  const { lot, trip, order } = trace.sample
  const key = lot.id, bay = trip.bay, g = scene.geom
  requireGauge([0,1].includes(bay) && trip.units.length === 1 && trip.units[0] === 0 &&
    matches(trip.box, scene.trips[0].box) && trip.id === scene.trips[0].id &&
    lot.trip === 0 && order.id === lot.order && order.trip === trip.id && !lot.full &&
    trace.trips.length === 1 && trace.trips[0][7] === 1 && trace.trips[0][11] === false,
    '需要单托单车教学工况')
  const [d,w,h] = lot.article
  requireGauge([d,w,h,lot.pieces].every(n => Number.isSafeInteger(n) && n > 0) &&
    lot.pieces <= Math.min(9, Math.floor(1200/d)*Math.floor(1000/w)) && lot.tiers === 1 &&
    matches(lot.envelope, [1000,1200,150+h]), '箱体超出单层托盘')
  const cups = building.templates.vacuum.filter(part => part[2] === 0)
  requireGauge(cups.length === 4 && cups.every(([x,y,,dx,dy]) =>
    2*Math.abs(x)+dx <= w && 2*Math.abs(y)+dy <= d), '吸盘超出箱面')
  const caps = building.plant.filter(row => row[0] === 16200 && row[2] === 998 && row[3] === 1164)
  requireGauge(caps.length === 1 && matches(caps[0].slice(0,6) as number[],[16200,19192,998,1164,135,27]),
    '贴标机盖板版本不一致')
  const shift: Shift = {...scene, lots:[{...lot, rank:0}], trips:[trip], orders:[order],
    cases:scene.cases.filter(c => c.id === trace.id)}
  const sim = new Playback(shift, trace, building.plan)
  for (const rows of sim.tracks.values()) {
    for (const [i, row] of rows.entries()) {
      const prev = rows[i-1]
      requireGauge(row[1] < row[2] && (!prev || (prev[2] <= row[1] &&
        matches(prev.slice(6,9) as number[],row.slice(3,6) as number[]))), '设备轨迹不连续')
    }
  }
  const links = trace.couplings
  const chain = ['BOTTOM', ...Array(lot.pieces).fill('VACUUM'), 'RECYCLE', 'CART', 'INBOUND', 'OUTBOUND', 'LOAD', 'EXIT']
  requireGauge(links.length === chain.length && links.every((row,i) => row[6] === chain[i] && row[2] < row[3]),
    '承托交接记录缺失')
  for (const [i, [box, tool, a, b]] of links.slice(1, 1+lot.pieces).entries()) {
    requireGauge(tool === 'GRIP' && box === key+'#'+i, '抓取顺序不一致')
    supported(sim, box, tool, a, b, [0,0,-h])
    requireGauge(matches(sim.positions(a-.001).get(box), sim.at(box,a)!) &&
      matches(sim.positions(b).get(box), sim.at(box,b)!), '接料或落箱位置不一致，请核对半毫米坐标')
  }
  const [cart, inbound, outbound, load, exit] = links.slice(-5)
  const drive = bay+1
  requireGauge(cart[1] === 'C'+drive && inbound[1] === 'G'+drive && outbound[1] === inbound[1] &&
    load[1] === 'F'+drive && exit[1] === trip.id && cart[3] === inbound[2] && inbound[3] < outbound[2] &&
    outbound[3] < load[2] && load[3] < exit[2] && exit[3] === sim.instant(trip.id,'EXIT',true),
    '装卸工位与交接时刻不匹配')
  for (const [cargo, tool, a, b] of [links[0],links[lot.pieces+1],cart,inbound,outbound,load])
    supported(sim,cargo,tool,a,b)
  const pad = sim.tracks.get(key)?.find(row => row[9] === 'PAD_LOWER')
  requireGauge(pad && pad[2] <= cart[2], '缺少接驳台下降动作')
  supported(sim,key,'PAD',pad[1],cart[2])
  supported(sim,key,trip.id,load[3],exit[3],[lot.place[0]-g.dock[bay],lot.place[1],0])
  for (const [a, b, target] of [
    [inbound[3],outbound[2],[...lot.slot,g.seat]],
    [outbound[3],load[2],[g.dock[bay],lot.slot[1],0]],
  ] as const) {
    requireGauge(matches(sim.at(key,a),[...target]) && matches(sim.at(key,b),[...target]) &&
      !sim.tracks.get(key)?.some(r => r[1] < b && r[2] > a), '暂存或落托位置不一致')
  }
  const print = sim.instant(key,'FILM',true)-4
  const center = [g.wrap[0]-(Math.floor(1000/w)-1)*w/2,g.wrap[1]-Math.floor(1200/d)*d/2,g.conveyor+150+h/2]
  requireGauge(matches(sim.at('LABEL',print),center) && matches(sim.positions(print+2).get('tag'+key),center),
    '压头与首箱贴标中心不一致')
  return sim
}

/** An absolute-time cut list. Camera changes do not change the underlying pose. */
export function gaugeFrame(sim: Playback, time: number): ViewState {
  const lot = sim.shift.lots[0], trip = sim.shift.trips[0], pallet = lot.id, truck = trip.id
  const cart = 'C'+(trip.bay+1), gantry = 'G'+(trip.bay+1), fork = 'F'+(trip.bay+1)
  const shot = (key: CameraName, trackKey?: string, section = false): ViewState => ({
    sim, time, selected:pallet, trackKey, labels:false, routes:false, section,
    mode:{key,top:false,revision:0},
  })
  const before = (step:string) => time < sim.instant(pallet,step,true)
  const until = (step:string) => time < sim.instant(truck,step,true)
  const phase = (key:string) => sim.active(key,time)?.[9] ?? ''
  if (before('ADMIT')) return shot('follow', pallet+'/tray')
  if (before('DWS')) return shot('measure')
  if (before('CELL')) return shot('follow', pallet+'/tray')
  if (before('ISSUE')) return shot('feed')
  if (before('ASSEMBLE')) return shot('packing')
  if (before('RECYCLE')) {
    if (['TRAY_OUT','TRAY_BRIDGE'].includes(phase(pallet+'/tray'))) return shot('follow',pallet+'/tray')
    return shot('cycle')
  }
  if (before('FILM')) {
    if (phase(pallet) === 'ROLLER') return shot('follow')
    if (phase('LABEL')) return shot('print')
    return shot('wrapper')
  }
  if (before('RELEASE')) return shot(phase(pallet) === 'OUTFEED' ? 'follow' : 'handoff')
  if (before('CART')) {
    if (phase(cart) === 'FETCH') return shot('follow',cart)
    if (['CART_DOCK','CART_TOUCH','AGV_PICK'].includes(phase(cart))) return shot('handoff')
    return shot('follow')
  }
  if (['G_CLOSE','G_TOUCH','G_PROVE'].includes(phase(gantry))) return shot('tines')
  if (before('TRANSFER')) return shot('bridge')
  if (before('RETURN')) return shot('follow',cart)
  if (time < sim.instant(truck,'CHECKIN')) return shot('follow')
  if (until('BACK')) return shot('outbound')
  if (until('PREPARE')) return shot('dock',undefined,true)
  if (until('POSITION')) return shot('inside',undefined,true)
  if (until('PRESENT')) return shot('landing')
  if (until('LOAD')) {
    if (['INSERT','CONTACT','FORK_PROVE','FORK_PICK'].includes(phase(fork))) return shot('tines')
    return shot('inside',undefined,true)
  }
  if (until('SECURE')) return shot('dock',undefined,true)
  if (until('EXIT')) return shot('outbound',undefined,true)
  return shot('gate')
}
