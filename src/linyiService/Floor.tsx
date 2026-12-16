import {useEffect, useMemo, useRef, useState} from 'react'
import {action, carrier, clock, hours, pct, qty, role, type Arm, type Lock, type Op, type Order, type Stock} from './model'
import './Floor.css'

const areas = {
  outside: ['场外待入', '等待收货区准入', 'queue'],
  IN: ['收货区', '卸货、扫描与初审', 'scanner'],
  stage: ['线边工位', '整票预留至齐货', 'belt'],
  FLOOR: ['备货场', '整票预留至末具交接', 'pallet'],
  dock: ['装车口', '靠台、承托交接与装载', 'fork'],
  exit: ['发车', '累计通过仓门', 'truck'],
  WAIT: ['待核区', '复核、重组与回线', 'inspect'],
  ISO: ['隔离区', '风险货物单独处置', 'fence'],
  handoff: ['待移交与交接中', '待窗口及正在移交', 'gate'],
} as const

type Area = keyof typeof areas
type Axes = [number, number, number]
type FlowRow = {id: string; label: string; since: number; detail: string}
type Need = {family: string; count: number; floor: Axes}
type EventView = 'all' | 'running' | 'waiting'

const mainAreas: Area[] = ['outside', 'IN', 'stage', 'FLOOR', 'dock', 'exit']
const branchAreas: Area[] = ['WAIT', 'ISO', 'handoff']
const axisNames = ['体积', '重量', '票数']
const zero = (): Axes => [0, 0, 0]
const inside = (at: number, begin: number | null, end: number | null) => begin != null && end != null && begin <= at && at < end
const earned = (at: number, when: number | null) => when != null && when <= at
const group = (name: string) => name.split('.')[0]
const assetName = (name: string) => {
  const dot = name.indexOf('.')
  return dot < 0 ? role[name] ?? name : `${role[name.slice(0, dot)] ?? name.slice(0, dot)} ${name.slice(dot + 1)}`
}
const duration = (seconds: number) => seconds < 60 ? `${seconds} 秒` : seconds < 3600 ? `${qty(seconds / 60, 1)} 分钟` : hours(seconds)
const compareIds = (a: FlowRow, b: FlowRow) => a.since - b.since || a.id.localeCompare(b.id)

function upperBound<T>(rows: readonly T[], second: number, time: (row: T) => number) {
  let start = 0, end = rows.length
  while (start < end) {
    const middle = (start + end) >>> 1
    if (time(rows[middle]) <= second) start = middle + 1
    else end = middle
  }
  return start
}

function addRow<T>(map: Map<string, T[]>, key: string, row: T) {
  const rows = map.get(key)
  if (rows) rows.push(row)
  else map.set(key, [row])
}

function addAxes(total: Axes, delta: readonly number[]) {
  total[0] += delta[0]
  total[1] += delta[1]
  total[2] += delta[2]
}

function intakeNeed(order: Order): Axes {
  return [Math.ceil(order.declaredMm3 * 6 / 5), order.weightG, 1]
}

function peakOf(intervals: [number, number][]) {
  const changes = new Map<number, number>()
  for (const [start, end] of intervals) {
    if (start === end) continue
    changes.set(start, (changes.get(start) ?? 0) + 1)
    changes.set(end, (changes.get(end) ?? 0) - 1)
  }
  let current = 0, count = 0, at = 0
  for (const [second, delta] of [...changes].sort((a, b) => a[0] - b[0])) {
    current += delta
    if (current > count) {
      count = current
      at = second
    }
  }
  return {at, count}
}

function buildIndex(arm: Arm) {
  const byOwner = new Map<string, Op[]>(), byDevice = new Map<string, Op[]>()
  const leases = new Map<string, Lock[]>(), ledger = new Map<string, Stock[]>()
  const demands = new Map<string, Need>()
  const unitReady = new Map<string, number>()
  const seconds = new Set([0, arm.last])
  for (const op of arm.ops) {
    addRow(byOwner, op[0], op)
    op[5].forEach(device => addRow(byDevice, device, op))
    if (op[1] === 'TRANSFER' || op[1] === 'FORM_TRANSFER' || op[1] === 'DOLLY') unitReady.set(op[0], op[4])
    seconds.add(op[2]); seconds.add(op[3]); seconds.add(op[4])
  }
  byOwner.forEach(rows => rows.sort((a, b) => a[3] - b[3]))
  byDevice.forEach(rows => rows.sort((a, b) => a[3] - b[3]))
  for (const lock of arm.locks) {
    addRow(leases, lock[1], lock)
    seconds.add(lock[2]); seconds.add(lock[3])
  }
  leases.forEach(rows => rows.sort((a, b) => a[2] - b[2]))
  for (const row of arm.stock) {
    addRow(ledger, row[1], row)
    seconds.add(row[0])
  }
  ledger.forEach(rows => rows.sort((a, b) => a[0] - b[0]))
  const queued: [number, number][] = [], short: [number, number][] = []
  let queuedCount = 0, queuedSeconds = 0, shortCount = 0, shortSeconds = 0
  for (const order of arm.orders) {
    seconds.add(order.scan)
    queued.push([order.scan, order.inAt])
    const units = order.unitIds.map(id => arm.units[id])
    if (!units.length) continue
    const family = units[0].carrier
    const count = family === 'TOTE' ? order.pieces : units.length
    const floor: Axes = [0, 0, 1]
    for (const unit of units) {
      floor[0] += unit.mm[0] * unit.mm[1]
      floor[1] += unit.grossG
    }
    floor[0] = Math.ceil(floor[0] * 6 / 5)
    demands.set(order.id, {family, count, floor})
    const {queueAt, reserved} = order
    if (queueAt == null || reserved == null || queueAt >= reserved) continue
    queuedCount++
    queuedSeconds += reserved - queueAt
    const rows = ledger.get(family) ?? []
    let position = upperBound(rows, queueAt, row => row[0])
    let from = queueAt, balance = rows[position - 1]?.[3] ?? 0
    let lacksStock = false
    while (from < reserved) {
      const to = Math.min(reserved, rows[position]?.[0] ?? reserved)
      if (balance < count && from < to) {
        short.push([from, to])
        shortSeconds += to - from
        lacksStock = true
      }
      from = to
      while (position < rows.length && rows[position][0] === from) balance = rows[position++][3]
    }
    if (lacksStock) shortCount++
  }
  const tripLoads = new Map(arm.trips.map(trip => {
    const all = (byOwner.get(trip.id) ?? []).filter(op => op[1] === 'LOAD')
    let cursor = 0
    const ends = trip.units.map(id => {
      const u = arm.units[id]
      cursor += u.carrier === 'LOOSE' ? u.pieces : 1
      if (!all[cursor-1]) throw new Error('货位缺少进厢记录')
      return all[cursor-1]
    })
    if (cursor !== all.length) throw new Error('车内装载循环未闭合')
    return [trip.id,ends] as const
  }))
  return {byOwner, byDevice, leases, ledger, demands, unitReady, tripLoads, seconds: [...seconds].sort((a, b) => a - b),
    orders: new Map(arm.orders.map(row => [row.id, row])), trips: new Map(arm.trips.map(row => [row.id, row])),
    outsidePeak: peakOf(queued), shortagePeak: peakOf(short), queuedCount, queuedSeconds, shortCount, shortSeconds}
}

type Index = ReturnType<typeof buildIndex>

function currentOp(index: Index, owner: string, time: number) {
  const rows = index.byOwner.get(owner) ?? []
  const position = upperBound(rows, time, row => row[3])
  const current = rows[position - 1]
  if (current && time < current[4]) return action[current[1]] ?? current[1]
  const next = rows[position]
  return next && next[2] <= time ? `等待${action[next[1]] ?? next[1]}` : null
}

function measure(arm: Arm, index: Index, time: number) {
  const rows: Record<Area, FlowRow[]> = {
    outside: [], IN: [], WAIT: [], ISO: [], stage: [], FLOOR: [], dock: [], handoff: [], exit: [],
  }
  const used = {IN: zero(), WAIT: zero(), ISO: zero(), FLOOR: zero()}
  const balance = new Map<string, number>()
  for (const [key, entries] of index.ledger) {
    balance.set(key, entries[upperBound(entries, time, row => row[0]) - 1]?.[3] ?? 0)
  }
  const locks = new Map<string, Lock[]>(), service = new Map<string, Op>()
  for (const [asset, entries] of index.leases) {
    const lock = entries[upperBound(entries, time, row => row[2]) - 1]
    if (!lock || time >= lock[3]) continue
    const kind = group(asset)
    addRow(locks, kind, lock)
    const ops = index.byDevice.get(asset) ?? []
    const op = ops[upperBound(ops, time, row => row[3]) - 1]
    if (op && time < op[4]) service.set(asset, op)
  }
  const pending: {order: Order; need: Need; blockers: string[]}[] = []
  let arrived = 0, handed = 0, departed = 0, readyInFloor = 0
  for (const order of arm.orders) {
    if (order.scan > time) continue
    arrived++
    const {id, stop, scan, inAt, inOut, zone, zoneAt, zoneOut, assessed, confirm, handed: hand, queueAt, reserved, ready, floorOut, exit} = order
    const need = index.demands.get(id)
    const row = (since: number, label: string, detail = stop) => ({id, since, label, detail})
    if (time < inAt) rows.outside.push(row(scan, `已等 ${duration(time - scan)}`))
    if (time >= inAt && time < inOut) {
      rows.IN.push(row(inAt, currentOp(index, id, time) ?? (zone ? '等待异常区额度' : '等待线边准入')))
      addAxes(used.IN, intakeNeed(order))
    }
    if (zone && zoneAt != null && inside(time, zoneAt, zoneOut)) {
      rows[zone].push(row(zoneAt, currentOp(index, id, time) ?? (order.reentry ? '等待回线准入' : '等待移交窗口')))
      addAxes(used[zone], intakeNeed(order))
    }
    if (reserved != null && inside(time, reserved, ready)) {
      const finished = order.unitIds.filter(unit => (index.unitReady.get(unit) ?? Infinity) <= time).length
      const working = currentOp(index, id, time) ?? order.unitIds.map(unit => currentOp(index, unit, time)).find(Boolean)
      rows.stage.push(row(reserved, working ?? '线边工位已预留', `${finished}/${order.unitIds.length} 具已齐货 · ${stop}`))
    }
    if (need && reserved != null && inside(time, reserved, floorOut)) {
      const allReady = earned(time, ready)
      if (allReady) readyInFloor++
      rows.FLOOR.push(row(reserved, allReady ? '整票已齐，待末具交接' : '已预占，整票未齐'))
      addAxes(used.FLOOR, need.floor)
    }
    if (assessed != null && inside(time, assessed, hand)) {
      rows.handoff.push(row(assessed, currentOp(index, id, time) ?? (earned(time, confirm) ? '已确认，等待交接' : '等待移交窗口')))
    }
    if (earned(time, hand)) handed++
    if (earned(time, exit)) departed++
    if (need && inside(time, queueAt, reserved)) pending.push({order, need, blockers: []})
  }
  const floorCap = arm.capacity.zones.FLOOR.capacity
  for (const waiting of pending) {
    const {need, blockers} = waiting
    if ((balance.get(need.family) ?? 0) < need.count) blockers.push('载具库存')
    if (rows.stage.length >= arm.capacity.stage.capacity) blockers.push('线边工位')
    if (need.floor.some((amount, i) => amount + used.FLOOR[i] > floorCap[i])) blockers.push('备货场额度')
  }
  for (const [id, device, start] of locks.get('DOCK') ?? []) {
    const trip = index.trips.get(id)
    if (!trip) continue
    const loaded = upperBound(index.tripLoads.get(id) ?? [], time, op => op[4])
    const unit = trip.units[loaded]
    const activeOrder = unit?.slice(0, unit.lastIndexOf('.'))
    rows.dock.push({id, since: start, label: currentOp(index, id, time) ?? '持有装车口，等待设备',
      detail: `${assetName(device)} · 已完成 ${loaded}/${trip.units.length} 个货位${activeOrder ? ` · ${activeOrder}` : ''}`})
  }
  for (const trip of arm.trips) {
    if (trip.exit <= time) rows.exit.push({id: trip.id, label: '已离场', since: trip.exit, detail: `${trip.stop} · ${trip.orders.length} 票`})
  }
  rows.outside.sort((a, b) => a.since - b.since || index.orders.get(a.id)!.inAt - index.orders.get(b.id)!.inAt || a.id.localeCompare(b.id))
  rows.exit.sort((a, b) => -compareIds(a, b))
  pending.sort((a, b) => (a.order.queueAt ?? 0) - (b.order.queueAt ?? 0))
  return {rows, used, balance, locks, service, pending, arrived, handed, departed, readyInFloor}
}

type Snapshot = ReturnType<typeof measure>

function intakePressure(arm: Arm, index: Index, snapshot: Snapshot) {
  const available = arm.capacity.zones.IN.capacity.map((limit, i) => limit - snapshot.used.IN[i])
  const first = snapshot.rows.outside[0]
  const cohort = first ? snapshot.rows.outside.filter(row => row.since === first.since) : []
  const orders = cohort.map(row => index.orders.get(row.id)!)
  const head = orders.find(order => intakeNeed(order).some((amount, i) => amount > available[i])) ?? orders[0]
  return {available, head}
}

function axisText(value: number, axis: number, floor = false) {
  if (axis === 0) return `${qty(value / (floor ? 1e6 : 1e9), 3)} ${floor ? 'm²' : 'm³'}`
  if (axis === 1) return `${qty(value / 1e6, 3)} t`
  return `${qty(value)} 票`
}

function Meter({value, limit, warning = false, label}: {value: number; limit: number; warning?: boolean; label: string}) {
  return <div className="lyf-meter" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={Math.max(1, limit)} aria-valuenow={value} data-warning={warning || undefined}>
    <i style={{width: `${Math.min(100, value * 100 / (limit || 1))}%`}} />
  </div>
}

function ZoneCapacity({area, arm, snapshot}: {area: keyof Snapshot['used']; arm: Arm; snapshot: Snapshot}) {
  const zone = arm.capacity.zones[area]
  return <div className="lyf-axes">{snapshot.used[area].map((amount, i) => {
    const label = i === 0 && area === 'FLOOR' ? '面积' : axisNames[i]
    return <div key={label}>
      <span>{label}</span><b>{axisText(amount, i, area === 'FLOOR')} / {axisText(zone.capacity[i], i, area === 'FLOOR')}</b>
      <Meter value={amount} limit={zone.capacity[i]} warning={amount >= zone.capacity[i]} label={label} />
    </div>
  })}</div>
}

function FlowTile({area, arm, snapshot, selected, onSelect}: {area: Area; arm: Arm; snapshot: Snapshot; selected: boolean; onSelect: () => void}) {
  const [title, hint, icon] = areas[area]
  const count = snapshot.rows[area].length
  const limit = area === 'stage' ? arm.capacity.stage.capacity : area === 'dock' ? arm.roles.DOCK?.capacity : arm.capacity.zones[area]?.capacity[2]
  const note = area === 'handoff' ? `累计移交 ${qty(snapshot.handed)} 票` : area === 'exit' ? `累计正常离场 ${qty(snapshot.departed)} 票` : hint
  return <button type="button" className="lyf-zone" onClick={onSelect} aria-pressed={selected}
    data-floor-zone={area} data-count={count} data-active={count > 0 || undefined}>
    <span className="lyf-zone-illus" aria-hidden="true"><span className={`lyf-icon lyf-icon-${icon}`}><i /><i /><i /><i /></span><i className="lyf-lamp" /></span>
    <span className="lyf-zone-title">{title}</span>
    <strong>{qty(count)}<small>{limit != null && ` / ${qty(limit)}`} {area === 'dock' || area === 'exit' ? '车' : area === 'stage' ? '位' : '票'}</small></strong>
    <span className="lyf-zone-note">{note}</span>
  </button>
}

function RoomList({arm, area, index, snapshot, time, owner, pick, stageQueue, setStageQueue}: {arm: Arm; area: Area; index: Index; snapshot: Snapshot; time: number; owner: string; pick: (id: string) => void; stageQueue: boolean; setStageQueue: (active: boolean) => void}) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(0)
  const showingQueue = area === 'stage' && stageQueue
  const source = showingQueue ? snapshot.pending.map(({order, need, blockers}) => ({
    id: order.id, since: order.queueAt ?? 0, label: blockers.join('、') || '等待整票预留',
    detail: `${carrier[need.family] ?? need.family}需 ${qty(need.count)}，余 ${qty(snapshot.balance.get(need.family) ?? 0)}`,
  })) : snapshot.rows[area]
  const ordered = source.filter(row => row.id.toLowerCase().includes(search.trim().toLowerCase()))
  const pages = Math.max(1, Math.ceil(ordered.length / 7))
  const current = Math.min(pages - 1, page)
  const distinct = showingQueue ? '待预留票据' : area === 'exit' ? '已离场车次' : area === 'dock' ? '占台车次' : '当前票据'
  const {available, head: first} = intakePressure(arm, index, snapshot)
  const misses = area === 'outside' && first ? intakeNeed(first).flatMap((amount, i) => amount > available[i] ? [axisNames[i]] : []) : []
  return <aside className="lyf-room" data-floor-inspector={area}>
    <div className="lyf-room-top"><div><h3>{areas[area][0]}</h3><span>{distinct} {qty(source.length)}</span></div>
      <input className="lyf-search" type="search" aria-label="筛选当前区域编号" placeholder="查编号" value={search} onChange={event => {setSearch(event.currentTarget.value); setPage(0)}} />
    </div>
    {area === 'outside' && first && <div className="lyf-room-note" data-floor-queue-head={first.id}>先到待入 {first.id} {misses.length ? `当前差在${misses.join('、')}额度` : '等待队列放行'}</div>}
    {area === 'handoff' && <div className="lyf-room-note">每 {qty(arm.capacity.handoff.periodS / 3600)} 小时确认一次，窗口最多 {qty(arm.capacity.handoff.capacity[2])} 票。</div>}
    {area === 'FLOOR' && <div className="lyf-room-note">{qty(snapshot.readyInFloor)} 票已齐货，按末具交接时刻释放。</div>}
    {area === 'stage' && <div className="lyf-segment lyf-room-modes" role="group" aria-label="线边工位列表">
      <button type="button" aria-pressed={!showingQueue} onClick={() => {setStageQueue(false); setPage(0)}}>已占工位 {qty(snapshot.rows.stage.length)}</button>
      <button type="button" aria-pressed={showingQueue} onClick={() => {setStageQueue(true); setPage(0)}}>等预留 {qty(snapshot.pending.length)}</button>
    </div>}
    <div className="lyf-room-list">
      {ordered.slice(current * 7, current * 7 + 7).map(row => <button type="button" key={row.id} onClick={() => pick(row.id)}
        className="lyf-room-row" data-floor-owner={row.id} aria-pressed={owner === row.id}>
        <span><b>{row.id}</b><small>{row.detail}</small></span><span><b>{row.label}</b><small>{clock(row.since)}</small></span>
      </button>)}
      {!ordered.length && <p className="lyf-empty">{search ? '没有匹配的编号' : '当前时刻没有记录'}</p>}
    </div>
    {pages > 1 && <div className="lyf-paging">
      <button type="button" aria-label="上一页票据" disabled={current === 0} onClick={() => setPage(current - 1)}>‹</button>
      <span>{current + 1} / {pages} 页</span>
      <button type="button" aria-label="下一页票据" disabled={current + 1 >= pages} onClick={() => setPage(current + 1)}>›</button>
    </div>}
    {area in snapshot.used && <ZoneCapacity arm={arm} snapshot={snapshot} area={area as keyof Snapshot['used']} />}
    {area === 'stage' && <p className="lyf-caption">工位在齐货时释放，全程峰值 {qty(arm.capacity.stage.peak)} 位。</p>}
    {area === 'dock' && snapshot.rows.dock.length > 0 && <p className="lyf-caption">装车口按资源持有时段显示，含等设备。</p>}
    {area === 'exit' && <p className="lyf-caption">截至 {clock(time)} 已正常离场 {qty(snapshot.departed)} 票。</p>}
  </aside>
}

function Bottlenecks({arm, index, snapshot, onJump, pick}: {arm: Arm; index: Index; snapshot: Snapshot; onJump: (time: number, area: Area) => void; pick: (id: string) => void}) {
  const outside = arm.capacity.outside
  const {available, head} = intakePressure(arm, index, snapshot)
  const shortages = snapshot.pending.filter(({need}) => (snapshot.balance.get(need.family) ?? 0) < need.count)
  const example = shortages[0]
  return <section className="panel lyf-card lyf-waits" aria-labelledby="lyf-waits-title">
    <h3 id="lyf-waits-title">此刻为什么在等</h3>
    <div className="lyf-wait-block">
      <header><h4>场外等待收货区额度</h4><button type="button" className="lyf-text-btn" onClick={() => onJump(index.outsidePeak.at, 'outside')} data-floor-jump="outside">看场外峰值</button></header>
      <p>全程 {qty(outside.queuedOrders)} 票等过准入，峰值 {qty(outside.peakOrders)} 票，最长 {duration(outside.waitMaxS)}。</p>
      {head && <div className="lyf-diagnostic">
        <div><button type="button" className="lyf-text-btn" onClick={() => pick(head.id)}>{head.id}</button><span>先到待入票</span></div>
        {intakeNeed(head).map((amount, i) => <div key={i} data-warning={amount > available[i] || undefined}>
          <span>{axisNames[i]}</span><b>需 {axisText(amount, i)} / 余 {axisText(available[i], i)}</b>
        </div>)}
      </div>}
      <p className="lyf-caption">准入依到场顺序，体积含 20% 作业余量。收货区额度到货物接出时释放。</p>
    </div>
    <div className="lyf-wait-block">
      <header><h4>整票等待预留</h4><button type="button" className="lyf-text-btn" disabled={!index.shortCount} onClick={() => onJump(index.shortagePeak.at, 'stage')} data-floor-jump="shortage">看载具短缺峰值</button></header>
      <p>全程 {qty(index.queuedCount)} 票等过预留，共 {qty(index.queuedSeconds / 3600, 1)} 票小时。其中 {qty(index.shortCount)} 票曾遇到载具不足。</p>
      <div className="lyf-wait-metrics">
        {['载具库存', '线边工位', '备货场额度'].map((label, i) => <div key={label} data-floor-blocker={i}>
          <span>{label}</span><b>{qty(snapshot.pending.filter(x => x.blockers.includes(label)).length)}<small> 票</small></b>
        </div>)}
      </div>
      {example && <p className="lyf-wait-example"><button type="button" className="lyf-text-btn" onClick={() => pick(example.order.id)}>{example.order.id}</button> 需 {qty(example.need.count)} 件{carrier[example.need.family]}配额，当前余 {qty(snapshot.balance.get(example.need.family) ?? 0)}。</p>}
      <p className="lyf-caption">同一票可受多项约束。按库存余额回看，载具不足的票时为 {qty(index.shortSeconds / 3600, 1)} 票小时。</p>
    </div>
  </section>
}

function Inventory({arm, index, snapshot, time, seek, pick}: {arm: Arm; index: Index; snapshot: Snapshot; time: number; seek: (time: number) => void; pick: (id: string) => void}) {
  const [chosen, choose] = useState('')
  const shortages = new Map<string, number>()
  for (const {need, blockers} of snapshot.pending) {
    if (blockers.includes('载具库存')) shortages.set(need.family, (shortages.get(need.family) ?? 0) + 1)
  }
  const families = Object.entries(arm.capacity.stock).sort(([a], [b]) => (shortages.get(b) ?? 0) - (shortages.get(a) ?? 0) || a.localeCompare(b))
  const family = chosen || families[0]?.[0] || ''
  const data = index.ledger.get(family) ?? []
  const upto = upperBound(data, time, row => row[0])
  const next = data.slice(upto).find(row => row[2] > 0)
  return <section className="panel lyf-card lyf-stock" aria-labelledby="lyf-stock-title">
    <h3 id="lyf-stock-title">载具库存</h3>
    <p className="lyf-caption">整票预留时领用，按周期补库。点选载具查看最近流水。</p>
    <div className="lyf-stock-grid">{families.map(([key, item]) => {
      const amount = snapshot.balance.get(key) ?? 0
      const short = shortages.get(key) ?? 0
      return <button type="button" key={key} className="lyf-stock-tile" aria-pressed={family === key} onClick={() => choose(key)}
        data-floor-stock={key} data-balance={amount} data-short={short}>
        <span>{carrier[key] ?? key}</span><b>{qty(amount)} <small>/ {qty(item.capacity)}</small></b>
        <span className="lyf-stock-track" data-warning={short > 0 || undefined}><i style={{width: `${Math.min(100, amount * 100 / item.capacity)}%`}} /></span>
        <small className="lyf-stock-alert">{short ? `${qty(short)} 票缺配额` : ' '}</small>
      </button>
    })}</div>
    <div className="lyf-stock-log">
      <header><h4>{carrier[family] ?? family}流水</h4><span>{next ? `下次补入 ${clock(next[0])}` : '后续无补入流水'}</span></header>
      {data.slice(Math.max(0, upto - 3), upto).reverse().map(([at, , amount, after, who], i) =>
        <button type="button" key={`${at}-${who}-${i}`} onClick={() => {seek(at); if (who !== 'SUPPLY') pick(who)}}>
          <time>{clock(at)}</time><b data-positive={amount > 0 || undefined}>{amount > 0 ? `+${qty(amount)}` : qty(amount)}</b><span>余 {qty(after)}</span><span>{who === 'SUPPLY' ? '周期补库' : who}</span>
        </button>)}
      {!upto && <p className="lyf-empty">当前尚无库存变动</p>}
    </div>
  </section>
}

function Resources({arm, snapshot, chooseResource}: {arm: Arm; snapshot: Snapshot; chooseResource: (device: string) => void}) {
  const [tab, setTab] = useState('equipment')
  const people = new Set(arm.people)
  const roles = Object.entries(arm.roles).filter(([key]) => people.has(key) === (tab === 'people'))
    .sort(([a, left], [b, right]) => (right.lockedS / (right.capacity || 1)) - (left.lockedS / (left.capacity || 1)) || a.localeCompare(b))
  const busyPeople = arm.people.reduce((total, key) => total + (snapshot.locks.get(key) ?? []).filter(row => snapshot.service.has(row[1])).length, 0)
  return <section className="panel lyf-card lyf-resources" aria-labelledby="lyf-res-title">
    <div className="lyf-section-head"><div><h3 id="lyf-res-title">设备与人时</h3><p className="lyf-caption">全程 {qty(arm.summary.staffS / 3600, 2)} 人小时 · 此刻 {qty(busyPeople)} 人在作业</p></div>
      <div className="lyf-segment" role="group" aria-label="资源类别">
        <button type="button" aria-pressed={tab === 'equipment'} onClick={() => setTab('equipment')}>设备与工位</button>
        <button type="button" aria-pressed={tab === 'people'} onClick={() => setTab('people')}>人员岗位</button>
      </div>
    </div>
    <div className="lyf-table-wrap" tabIndex={0} aria-label="资源占用明细">
      <table className="lyf-table">
        <thead><tr><th scope="col">{tab === 'people' ? '岗位' : '资源'}</th><th scope="col">当前作业 / 持有 / 配置</th><th scope="col">全程持有率</th><th scope="col">{tab === 'people' ? '模拟人时' : '设备作业小时'}</th><th scope="col">持有未作业小时</th></tr></thead>
        <tbody>{roles.map(([key, item]) => {
          const held = snapshot.locks.get(key)?.length ?? 0
          const working = (snapshot.locks.get(key) ?? []).filter(row => snapshot.service.has(row[1])).length
          return <tr key={key} data-floor-role={key} data-held={held} data-working={working}>
            <th scope="row"><button type="button" className="lyf-text-btn" onClick={() => chooseResource(key)}>{role[key] ?? key}</button></th>
            <td>{key === 'STAGE' ? '—' : working} / {held} / {item.capacity}</td><td>{pct(item.lockedS / (item.capacity * arm.last || 1))}</td>
            <td>{key === 'STAGE' ? '—' : qty((tab === 'people' ? item.personS : item.serviceS) / 3600, 2)}</td>
            <td>{key === 'STAGE' ? '—' : qty(item.lockedIdleS / 3600, 2)}</td>
          </tr>
        })}</tbody>
      </table>
    </div>
    <p className="lyf-caption">持有率按配置数乘全程时长计算。线边位只记预留占用。点选资源查看对应作业。</p>
  </section>
}

function Operations({arm, index, time, owner, resource, seek, reset, trace, openTrip}: {arm: Arm; index: Index; time: number; owner: string; resource: string; seek: (time: number) => void; reset: () => void; trace: (id: string) => void; openTrip: (id: string) => void}) {
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState<EventView>(owner || resource ? 'all' : 'running')
  const [selected, select] = useState<Op | null>(null)
  const [page, setPage] = useState(0)
  const order = index.orders.get(owner)
  const trip = index.trips.get(owner)
  const candidates = useMemo(() => {
    const source = order ? [order.id, ...order.unitIds].flatMap(id => index.byOwner.get(id) ?? []) : trip ? index.byOwner.get(trip.id) ?? [] : arm.ops
    const term = query.trim().toLowerCase()
    const filtered = resource ? source.filter(row => row[5].some(device => group(device) === resource)) : source
    return term ? filtered.filter(([id, op, , , , assets]) => `${id} ${op} ${action[op] ?? ''} ${assets.map(assetName).join(' ')}`.toLowerCase().includes(term)) : filtered
  }, [arm.ops, index, order, trip, query, resource])
  const filtered = useMemo(() => mode === 'all' ? [...candidates].sort((a, b) => a[3] - b[3]) : null, [candidates, mode])
  const rows = filtered ?? candidates.filter(op => mode === 'running' ? inside(time, op[3], op[4]) : inside(time, op[2], op[3]))
  const pages = Math.max(1, Math.ceil(rows.length / 6)), current = Math.min(pages - 1, page)
  const scopedTrip = trip?.id ?? order?.trip
  const submitQuery = (value: string) => {setQuery(value); setPage(0); select(null); if (value.trim()) setMode('all')}
  return <section className="panel lyf-card lyf-ops" aria-labelledby="lyf-ops-title" data-floor-events={owner || resource || 'all'}>
    <div className="lyf-section-head"><div><h3 id="lyf-ops-title">原生作业查询</h3><p className="lyf-caption">{order ? `${order.id} · ${order.unitIds.length} 个单元` : trip ? `${trip.id} · ${trip.orders.length} 票` : resource ? `资源 ${role[resource] ?? resource}` : '按票号、单元、车次、动作或资源查询'}</p></div>
      {(owner || resource) && <button type="button" className="lyf-text-btn" onClick={reset}>清除范围</button>}
    </div>
    {(order || scopedTrip) && <div className="lyf-op-links">
      {order && <button type="button" className="lyf-text-btn" onClick={() => trace(order.id)}>逐票追踪 {order.id} →</button>}
      {scopedTrip && <button type="button" className="lyf-text-btn" onClick={() => openTrip(scopedTrip)}>查看车次 {scopedTrip} →</button>}
    </div>}
    <div className="lyf-event-filters"><input className="lyf-search" type="search" aria-label="搜索原生作业" placeholder="搜索编号或动作" value={query} onChange={event => submitQuery(event.currentTarget.value)} />
      <div className="lyf-segment" role="group" aria-label="原生作业时段">
        {([['running', '作业中'], ['waiting', '等待中'], ['all', '全时段']] as const).map(([key, label]) =>
          <button type="button" key={key} aria-pressed={mode === key} onClick={() => {setPage(0); setMode(key); select(null)}}>{label}</button>)}
      </div>
    </div>
    <div className="lyf-event-list">{rows.slice(current * 6, current * 6 + 6).map((op, i) =>
      <button type="button" className="lyf-event-row" key={`${op[0]}-${op[1]}-${op[3]}-${i}`} aria-pressed={selected === op} onClick={() => select(op)} data-op-code={op[1]} data-op-owner={op[0]}>
        <span><b>{action[op[1]] ?? op[1]}</b><small>{op[0]}</small></span><time>{clock(op[3])}</time><span>{op[3] > op[2] ? `等 ${duration(op[3] - op[2])}` : '即时开始'}</span>
      </button>)}
      {!rows.length && <p className="lyf-empty">{order?.queueAt != null && order.reserved != null && inside(time, order.queueAt, order.reserved) ? '此票正等待整票预留，此段由预留时钟记录。' : '该条件下没有作业记录'}</p>}
    </div>
    {pages > 1 && <div className="lyf-paging"><button type="button" aria-label="上一页原生作业" disabled={current === 0} onClick={() => setPage(current - 1)}>‹</button><span>{current + 1} / {pages} 页 · {qty(rows.length)} 项</span><button type="button" aria-label="下一页原生作业" disabled={current + 1 >= pages} onClick={() => setPage(current + 1)}>›</button></div>}
    {selected && <div className="lyf-event-detail" data-floor-event-detail={selected[1]}>
      <h4>{action[selected[1]] ?? selected[1]} · {selected[0]}</h4>
      <div>{[['入队', selected[2]], ['开始', selected[3]], ['结束', selected[4]]].map(([title, at]) => <button type="button" key={title} onClick={() => seek(Number(at))}>{title} {clock(Number(at))}</button>)}</div>
      <p>{selected[5].length ? selected[5].map(assetName).join('、') : '无专用资源记录'} · 作业 {duration(selected[4] - selected[3])}</p>
    </div>}
  </section>
}

export function Floor({arm, trace, openTrip}: {arm: Arm; trace: (id: string) => void; openTrip: (id: string) => void}) {
  const index = useMemo(() => buildIndex(arm), [arm])
  const [time, setTime] = useState(index.outsidePeak.at)
  const [playing, play] = useState(false)
  const [speed, setSpeed] = useState(900)
  const [area, setArea] = useState<Area>('outside')
  const [stageQueue, setStageQueue] = useState(false)
  const [owner, setOwner] = useState('')
  const [resource, setResource] = useState('')
  const events = useRef<HTMLDivElement>(null)
  const snapshot = useMemo(() => measure(arm, index, time), [arm, index, time])

  useEffect(() => {
    if (!playing) return
    const timer = window.setInterval(() => setTime(second => Math.min(arm.last, second + speed / 10)), 100)
    return () => window.clearInterval(timer)
  }, [arm.last, playing, speed])
  useEffect(() => {if (time >= arm.last) play(false)}, [arm.last, time])

  const seek = (second: number) => {play(false); setTime(second)}
  const jump = (second: number, nextArea: Area) => {seek(second); setArea(nextArea); setStageQueue(nextArea === 'stage')}
  const openEvents = () => events.current?.scrollIntoView({block: 'nearest', behavior: 'instant'})
  const chooseOwner = (id: string) => {setOwner(id); setResource('')}
  const displayOwner = index.orders.get(owner)
  const displayTrip = index.trips.get(owner)
  const previousEvent = index.seconds[upperBound(index.seconds, time - 1, at => at) - 1] ?? 0
  const nextEvent = index.seconds[upperBound(index.seconds, time, at => at)] ?? arm.last
  const tile = (key: Area) => <FlowTile key={key} area={key} arm={arm} snapshot={snapshot} selected={key === area} onSelect={() => {setArea(key); setStageQueue(false)}} />

  return <div className="lyf" data-floor-arm={arm.id}>
    <section className="panel lyf-card lyf-replay" aria-labelledby="lyf-replay-title">
      <div className="lyf-section-head lyf-replay-heading"><div><h2 id="lyf-replay-title">仓内作业回放</h2><p className="lyf-caption">按仿真时钟查看仓区占用、整票交接和离场。</p></div>
        <div className="lyf-time" data-floor-clock={time}><span>仿真时钟</span><strong>{clock(time)}</strong></div>
      </div>
      <div className="lyf-controls">
        <div className="lyf-transport">
          <button type="button" className="lyf-step" aria-label="上一事件" title="上一事件" onClick={() => seek(previousEvent)} disabled={time === 0}>‹</button>
          <button type="button" className="lyf-play" data-floor-play={playing} onClick={() => {if (time >= arm.last) setTime(0); play(!playing)}}><i aria-hidden="true" />{playing ? '暂停' : '播放'}</button>
          <button type="button" className="lyf-step" aria-label="下一事件" title="下一事件" onClick={() => seek(nextEvent)} disabled={time >= arm.last}>›</button>
        </div>
        <label className="lyf-time-slider"><span className="lyf-sr">仿真时刻</span><input type="range" min={0} max={arm.last} step={1} value={time} onChange={event => seek(Number(event.currentTarget.value))} aria-valuetext={clock(time)} data-floor-seek />
          <span><span>4/1 00:00</span><span>{clock(arm.last)} 清场</span></span>
        </label>
        <label className="lyf-speed"><span className="lyf-sr">播放倍率</span><select value={speed} onChange={event => setSpeed(Number(event.currentTarget.value))}>
          <option value={300}>每秒 5 分钟</option><option value={900}>每秒 15 分钟</option><option value={3600}>每秒 60 分钟</option>
        </select></label>
      </div>
      <div className="lyf-quick" aria-label="跳转仿真时刻">
        <button type="button" onClick={() => seek(0)}>起点</button>
        <button type="button" onClick={() => jump(index.outsidePeak.at, 'outside')}>场外峰值</button>
        <button type="button" disabled={!index.shortagePeak.count} onClick={() => jump(index.shortagePeak.at, 'stage')}>载具短缺</button>
        {arm.cuts.filter(([at]) => at > 0 && at < arm.last).map(([at]) => <button type="button" key={at} onClick={() => seek(at)}>{qty(at / 3600)} 小时</button>)}
        <button type="button" onClick={() => jump(arm.last, 'exit')}>清场</button>
      </div>
      <div className="lyf-overview">
        <div className="lyf-map">
          <div className="lyf-map-head"><h3>仓区流程</h3><p><b>{qty(snapshot.arrived)}</b> 票已到场 · <b>{qty(snapshot.departed)}</b> 票已离场 · <b>{qty(snapshot.handed)}</b> 票已移交</p></div>
          <div className="lyf-lane-label">正常发运流向</div>
          <div className="lyf-lane lyf-main-lane">{mainAreas.map(tile)}</div>
          <div className="lyf-lane-label lyf-branch-label">收货分流 · 待核确认可回线，待核与隔离可移交</div>
          <div className="lyf-lane lyf-branch-lane">{branchAreas.map(tile)}</div>
          <p className="lyf-caption lyf-map-note">仓区显示额度占用。跨区接驳与整票预留会产生重叠占用，各区票数分别读取。</p>
        </div>
        <div className="lyf-side">
          <RoomList key={area} arm={arm} area={area} index={index} snapshot={snapshot} time={time} owner={owner} pick={chooseOwner} stageQueue={stageQueue} setStageQueue={setStageQueue} />
          {(displayOwner || displayTrip) && <div className="lyf-selection">
            <div><strong>{owner}</strong><span>{displayOwner?.stop ?? displayTrip?.stop}</span></div>
            <div><button type="button" className="lyf-text-btn" onClick={openEvents}>作业明细 ↓</button>
              {displayOrderLinks(displayOwner, displayTrip?.id, trace, openTrip)}
            </div>
          </div>}
        </div>
      </div>
    </section>
    <div className="lyf-bottom">
      <Bottlenecks arm={arm} index={index} snapshot={snapshot} onJump={jump} pick={chooseOwner} />
      <Inventory arm={arm} index={index} snapshot={snapshot} time={time} seek={seek} pick={chooseOwner} />
      <Resources arm={arm} snapshot={snapshot} chooseResource={key => {setOwner(''); setResource(key); openEvents()}} />
      <div ref={events} className="lyf-op-anchor">
        <Operations key={`${owner}-${resource}`} arm={arm} index={index} time={time} owner={owner} resource={resource} seek={seek}
          reset={() => {setOwner(''); setResource('')}} trace={trace} openTrip={openTrip} />
      </div>
    </div>
  </div>
}

function displayOrderLinks(order: Order | undefined, trip: string | undefined, trace: (id: string) => void, openTrip: (id: string) => void) {
  return order ? <button type="button" className="lyf-text-btn" onClick={() => trace(order.id)}>逐票追踪 →</button>
    : trip ? <button type="button" className="lyf-text-btn" onClick={() => openTrip(trip)}>查看车次 →</button> : null
}
