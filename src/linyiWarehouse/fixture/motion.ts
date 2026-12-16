// LY-WH-1.0 supplies the four service intervals and the occupied article grid.
// Internal travel, shoe engagement and restraint timing below are illustrations only.
export interface FixtureUnit {
  id: string
  carrier: string
  mm: number[]
  articleMm: number[]
  gridOriginMm: number[]
  gridPitchMm: number[]
  gridCols: number
  pieces: number
  times: Record<string, number>
  grossG: number
}
export interface FixtureSpec {
  deck_mm: number[]
  edge_mm: number
  gap_mm: number
  cap_mm: number
}
export interface Point { x: number, y: number, z: number }

// Fractional Z intervals on each underside runner. Leave two full-length
// longitudinal channels at ±.26 W for the next handling device.
export const runnerPads = [[-.49,-.355],[-.165,.165],[.355,.49]] as const

export function layout(unit: FixtureUnit, specs: FixtureSpec) {
  // Three's Y is up. The local origin is the centre of the receiver at floor level.
  const mm = (value: number) => value * .001
  const [length, width, height] = unit.mm.map(mm)
  const [l, w, h] = unit.articleMm.map(mm)
  const [x0, z0] = unit.gridOriginMm.map(mm)
  const [dx, dz] = unit.gridPitchMm.map(mm)
  const base = mm(specs.deck_mm[2]), cap = mm(specs.cap_mm)
  const kind = unit.carrier, coil = kind === 'COIL', long = kind === 'LONG'
  const tandem = long || kind === 'PANEL'
  const sourceX = tandem ? 0 : -length - .46, sourceZ = tandem ? -width - .4 : 0
  const rest = .38, deck = rest + base
  // A detachable shoe stays with each package. Its recess is part of both decks,
  // so the contact surface remains exactly at deck_mm[2], even after release.
  const shoe = Math.min(.032, base * .15)
  const gap = Math.min(mm(specs.gap_mm), mm(specs.edge_mm))
  const lug = gap * .24, jaw = gap * .16, open = gap * .28
  const latch = Math.min(.019, h * .14)
  const stations = Array.from({length: unit.pieces}, (_, i) => {
    const x = x0 + Math.floor(i / unit.gridCols) * dx + (l - length) / 2
    const z = z0 + (i % unit.gridCols) * dz + (w - width) / 2
    return { from: {x: x + sourceX, y: deck, z: z + sourceZ}, to: {x, y: deck, z} }
  })
  const shoeCentres = (long ? [-.39, -.13, .13, .39] :
    kind === 'PANEL' ? [-.36, 0, .36] : [-.24, .24]).map(t => t * (coil ? w : l))
  const shoeWidth = Math.min(tandem ? .13 : .075, (coil ? w : l) * .13)
  const clear = deck + h + cap + shoe + (tandem ? .26 : .18)
  const head = h + .16, rail = clear + head + .28
  const park = {x: sourceX - (tandem ? 0 : length*.19), y: clear, z: sourceZ - width*.14}
  // Leave a full shuttle bay between the assembly and receiving stands.
  // The cart is clear of both runner footprints at the beginning and end.
  const idleZ = width + .21, move = 2 * idleZ, slot = base * .51
  const forkXs = (tandem ? [-.31,-.13,.13,.31] : [-.219,.219]).map(x => length*x)
  const forkWidth = length * (tandem ? .087 : .128)
  return {kind, coil, long, tandem, length, width, height, base, cap, l, w, h,
    sourceX, sourceZ, rest, deck, shoe, lug, jaw, open, latch, shoeCentres, shoeWidth,
    stations, clear, head, rail, park, idleZ, move, slot, forkXs, forkWidth}
}
export type Layout = ReturnType<typeof layout>

function ramp(t: number, a: number, b: number) {
  const u = Math.min(1, Math.max(0, (t - a) / (b - a)))
  return u * u * (3 - 2 * u)
}
function lerp(a: Point, b: Point, t: number): Point {
  return {x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t, z: a.z + (b.z - a.z) * t}
}

export function pose(p: Layout, step: string, progress: number) {
  const phase = ['FORM_SETUP','FORM_PICK','FORM_FIX','FORM_TRANSFER'].indexOf(step)
  const t = Math.min(1, Math.max(0, Number.isFinite(progress) ? progress : 0))
  const n = p.stations.length, work = n * (phase < 1 ? 0 : phase > 1 ? 1 : t)
  const index = Math.min(Math.floor(work), n - 1), u = work - index
  const {from, to} = p.stations[index]
  const above = (point: Point) => ({...point, y: p.clear})
  const next = index + 1 < n ? above(p.stations[index + 1].from) : p.park
  const setup = phase === 0 ? t : phase < 0 ? 0 : 1
  const fixed = phase < 2 ? 0 : phase === 2 ? t : 1
  const transfer = phase === 3 ? t : 0
  // Smooth stops before changing axes. The two dwell intervals allow the load
  // to settle on the forks and on the destination runners before release.
  const lift = .105 * (ramp(transfer,.23,.32) - ramp(transfer,.62,.72))
  const travel = p.move * ramp(transfer,.32,.62)
  const carrier = {x: 0, y: p.rest + lift, z: travel}
  const clearance = .055 * (1 - ramp(transfer,.15,.21) + ramp(transfer,.76,.82))
  const trolley = {x: 0, y: carrier.y + p.slot - clearance,
    z: travel + p.idleZ * (1 - ramp(transfer,0,.15) - ramp(transfer,.82,.98))}
  const support = transfer < .21 ? 'assembly' : transfer < .72 ? 'forks' : 'receiver'
  const closed = ramp(u, .12, .19) - ramp(u, .73, .8)
  let tool: Point
  if (phase < 1) tool = lerp(p.park, above(from), ramp(setup, .12, .96))
  else if (u <= .12) tool = lerp(above(from), from, ramp(u, 0, .12))
  else if (u <= .34) tool = lerp(from, above(from), ramp(u, .19, .34))
  else if (u <= .58) tool = lerp(above(from), above(to), ramp(u, .34, .58))
  else if (u <= .8) tool = lerp(above(to), to, ramp(u, .58, .73))
  else if (u <= .9) tool = lerp(to, above(to), ramp(u, .8, .9))
  else tool = lerp(above(to), next, ramp(u, .9, 1))
  const articles = p.stations.map(({from: a, to: b}, i) => {
    if (i > index || (i === index && u < .19)) return {point: a, support: 'feed'}
    if (i === index && u < .73) return {point: tool, support: 'shoes'}
    return {point: {x: b.x, y: b.y + lift, z: b.z + travel}, support: 'deck'}
  })
  const operation = phase === 0 ? '专具对位' : phase === 2 ? '收紧限位' :
    phase === 3 ? (transfer < .15 ? '移载机进叉' : transfer < .23 ? '叉面接托' :
      transfer < .32 ? '承托起升' : transfer < .56 ? '整具转运' : transfer < .62 ? '减速对位' :
      transfer < .72 ? '整具落位' : transfer < .76 ? '仓位接托' : transfer < .82 ? '叉面下降' :
      transfer < .98 ? '空载退叉回位' : '仓位已接收 · 移载机归位') :
    u < .12 ? '下探' : u < .19 ? '接合底托' : u < .34 ? '起升' : u < .58 ? '横移' :
    u < .73 ? '落位' : u < .8 ? '释放' : u < .9 ? '提离' : '回程'
  return {tool, closed, articles, index, setup, fixed, transfer, carrier, trolley, operation, support,
    locator: ramp(setup, 0, .38) - ramp(transfer, .15, .21)}
}
export type Pose = ReturnType<typeof pose>
