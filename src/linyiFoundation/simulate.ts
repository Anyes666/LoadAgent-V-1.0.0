import type { Geometry, Leg, Lot, Pos, Result, ScenarioCode, Shift, Trip, Variation, XY } from './types'

/** Offline discrete events. The engine accepts a scenario selector, never a planned timeline. */
const priority = [
  'UNLOAD', 'RECEIPT', 'STOP_WAIT', 'ROAD', 'EXIT', 'SECURE', 'LOAD', 'PREPARE', 'BACK', 'CHECKIN',
  'RETURN', 'TRANSFER', 'CART', 'RELEASE', 'FILM', 'ASSEMBLE', 'SUPPLY', 'CELL', 'FEED', 'REVIEW',
  'DWS', 'ADMIT', 'REGISTER', 'TRAVEL_IN', 'BOOK',
]
const rank = new Map(priority.map((k, i) => [k, i]))
const close = 8 * 3600
const open = -1
const zeros = (length: number) => Array<number>(length).fill(open)
const ensure = (ok: unknown, msg: string) => { if (!ok) throw new Error(msg) }
const resources = (keys: string) => keys ? keys.split(',') : []
type Post = 'desk' | 'supplyPost' | 'filmPost'
type Actor = {
  id: string; trip: number; truck: Trip; lot?: Lot; incoming: string
  step: string; since: number; until: number; blocked: string; waitingFrom: number
  slot: number; lane: number; arrival: number; count: number; locks: string; note: string
}
function create(shift: Shift, i: number, lot?: Lot): Actor {
  const truck = shift.trips[i], id = lot?.id ?? truck.id, since = lot?.at ?? truck.call
  return {id, trip: i, truck, lot, incoming: lot && !lot.full ? id+'/tray' : id,
    step: lot ? 'REGISTER' : 'BOOK', since, until: open, blocked: '', waitingFrom: since,
    slot: open, lane: open, arrival: open, count: 0, locks: '', note: ''}
}
const isLocal = (a: Actor) => !['ROAD','STOP_WAIT','UNLOAD','RECEIPT'].includes(a.step)
function compare(a: Actor, b: Actor) {
  return rank.get(a.step)!-rank.get(b.step)! || a.since-b.since || (a.id<b.id ? -1 : a.id>b.id ? 1 : 0)
}

class Track {
  log: Leg[]
  key: string
  time: number
  p: Pos
  constructor(log: Leg[], key: string, at: number, xy: XY, z: number) {
    this.log = log
    this.key = key
    this.time = at
    this.p = [...xy,z]
  }
  go(seconds: number, dest: Pos, phase: string, ref: string) {
    ensure(Number.isSafeInteger(seconds) && seconds>=0 && (seconds || dest.every((v,i)=>v===this.p[i])), '非法轨迹 '+this.key)
    if (seconds) this.log.push([this.key,this.time,this.time+seconds,...this.p,...dest,phase,ref])
    this.p = dest
    this.time += seconds
    return this
  }
  pause(dt: number, phase: string, ref: string) { return this.go(dt,this.p,phase,ref) }
  xy(x: number, y: number, speed: number, phase: string, ref: string) {
    const [a,b,h] = this.p
    ensure(x===a || y===b, '非直行通道 '+this.key)
    return this.go(Math.ceil((Math.abs(x-a)+Math.abs(y-b))/speed),[x,y,h],phase,ref)
  }
}

export function carton(g: Geometry, u: Lot, j: number, source: boolean): Pos {
  const [d,w,h] = u.article, cols = Math.floor(1000/w), rows = Math.floor(1200/d)
  return [(source ? g.feed : g.pack)[0]+(j%cols)*w-Math.floor((cols-1)*w/2),
    g.pack[1]+(Math.floor(j/cols)%rows)*d-Math.floor((rows-1)*d/2),
    g.conveyor+150+Math.floor(j/(cols*rows))*h]
}

export function simulate(s: Shift, code: ScenarioCode): Result {
  ensure(s.source==='SYNTHETIC_TRAINING' && !s.production && !s.realRelease && !s.optimization &&
    !s.rules.manualOverride && !s.rules.split && !s.rules.crossLane && s.rules.penaltyFen===null &&
    s.rules.timeout===172800 && s.rules.marginFen===300000 && s.rules.authority==='SIMULATION_ONLY', '只允许教学构造班次')
  const variation = s.cases.find(x=>x.id===code)
  if (!variation) throw new Error('情景不存在')
  const v: Variation = variation
  const {geom:g,sec,speed} = s
  const n=s.trips.length
  const trucks=s.trips.map((_,i)=>create(s,i)), items=s.lots.map(lot=>create(s,lot.trip,lot))
  const actors=trucks.concat(items), orders=new Map(s.orders.map(o=>[o.id,o]))
  ensure(n===8 && s.orders.length===40 && items.length===46 && new Set(actors.map(a=>a.id)).size===54, '教学批次不符')
  ensure(s.lots.every(l=>l.handling==='DRY_BOX_SIM' && !l.physicalVerified &&
    s.trips[l.trip].id===orders.get(l.order)?.trip && s.trips[l.trip].stop===orders.get(l.order)?.stop), '准入或同车约束失败')
  const gates=zeros(n), ready=zeros(n), dock=zeros(n), departed=zeros(n), arrived=zeros(n), signed=zeros(n)
  const occupied=new Map<string,{owner:Actor; start:number}>()
  const sorted=Array<boolean>(g.sortLimit).fill(false)
  const lanes=Array.from({length:g.feederLanes},()=>[] as Actor[])
  const stable=lanes.map(()=>0), belt: Actor[]=[]
  let now=0, next=Infinity, ended=false, serial=0, isolated=0
  let freeEntry=0, indexed=0, tail=0, magazine=sec.emptyLot, spare=g.sparePallets
  let personAt: Post='filmPost'
  let moving: Actor | undefined
  const data: Result={id:code,ops:[],legs:[],holds:[],waits:[],events:[],
    stock:[[0,magazine,'OPEN','',spare]],tickets:[],trips:[],ends:0,cut:close,release:false}
  const track=(key:string,xy:XY,z:number,t=now)=>new Track(data.legs,key,t,xy,z)
  const post=(task:string):Post=>task==='REVIEW'?'desk':task==='SUPPLY'?'supplyPost':'filmPost'
  const record=(a:Actor,event:string)=>data.events.push([now,a.id,event,a.trip])
  const wake=(t:number)=>{ if (t>now) next=Math.min(next,t) }
  const unavailable=(keys:string)=>resources(keys).find(k=>occupied.has(k))
  const cart=(a:Actor)=>'C'+(a.truck.bay+1)
  const door=(a:Actor)=>'N'+(a.truck.bay+6)
  const yard=(a:Actor)=>'Y'+(a.truck.bay+1)
  const complete=(a:Actor)=>a.truck.units.every(j=>items[j].arrival>=0)
  function reserve(a:Actor,keys:string) {
    for (const k of resources(keys)) {
      ensure(!occupied.has(k),'重复占用 '+k)
      occupied.set(k,{owner:a,start:now})
    }
  }
  function release(a:Actor,keys:string) {
    for (const k of resources(keys)) {
      const lease=occupied.get(k)
      if (lease?.owner!==a) throw new Error('占用人不匹配 '+k)
      if (lease.start<now) data.holds.push([k,a.id,lease.start,now])
      occupied.delete(k)
    }
  }
  function reason(a:Actor,name:string) {
    if (a.blocked!==name) {
      if (a.blocked && a.waitingFrom<now) data.waits.push([a.id,a.step,a.waitingFrom,now,a.blocked])
      a.blocked=name
      a.waitingFrom=now
    }
    return false
  }
  function move(a:Actor,step:string) {
    reason(a,'')
    Object.assign(a,{step,since:now,until:open,note:'',locks:''})
  }
  function run(a:Actor,end:number,tools='',ref='') {
    ensure(end>=now && Number.isSafeInteger(end),'工序时长 '+a.id)
    reason(a,'')
    reserve(a,tools)
    data.ops.push([a.id,a.step,now,end,tools,a.slot,a.trip,ref])
    a.until=end
    a.locks=tools
    a.note=ref
    if (now===end) finish(a)
    return true
  }
  function take(a:Actor,keys:string,duration:number,ref='') {
    const busy=unavailable(keys)
    return busy ? reason(a,busy) : run(a,now+duration,keys,ref)
  }

  const laneX=(k:number)=>g.feeder[0]+g.feederPitch[0]*k
  const laneY=(i:number)=>g.feeder[1]-g.feederPitch[1]*i
  const beltX=(i:number)=>g.receipt[0]+g.queuePitch*i
  function lineUp(a:Actor) {
    let best=-1, depth=g.feederDepth
    lanes.forEach((lane,j)=>{
      if (lane.length<depth && stable[j]<=now) { best=j; depth=lane.length }
    })
    ensure(best>=0,'待检位不足，停止核算')
    a.lane=best
    lanes[best].push(a)
    reserve(a,'Q'+best+'.'+depth)
    track(a.incoming,[laneX(best),laneY(depth)],g.conveyor).pause(1,'SCAN_SLOT',a.id)
    stable[best]=now+1
  }
  function intake(a:Actor) {
    const k=a.lane, waiting=lanes[k], x=laneX(k), y=g.receipt[1]
    if (waiting[0]!==a) return reason(a,'LANE_FIFO')
    if (now<stable[k]) { wake(stable[k]); return reason(a,'INFEED_SETTLE') }
    if (belt.length>=g.queueLimit) return reason(a,'INLET_FULL')
    if (now<tail) { wake(tail); return reason(a,'TAIL_GAP') }
    waiting.forEach((other,i)=>{
      release(other,'Q'+k+'.'+i)
      if (i>0) {
        reserve(other,'Q'+k+'.'+(i-1))
        track(other.incoming,[x,laneY(i)],g.conveyor).go(2,[x,laneY(i-1),g.conveyor],'STEP_UP',other.id)
      }
    })
    waiting.shift()
    stable[k]=now+2
    const dest=belt.push(a)
    const line=track(a.incoming,[x,laneY(0)],g.conveyor).go(2,[x,y,g.conveyor],'INFEED',a.id)
      .xy(beltX(g.queueLimit),y,speed.belt,'MERGE',a.id)
    tail=line.time+2
    line.go(2*(g.queueLimit-dest),[beltX(dest),y,g.conveyor],'RECEIVE',a.id)
    indexed=Math.max(indexed,line.time)
    reserve(a,'I'+a.id)
    return run(a,line.time)
  }
  function inspect(a:Actor) {
    if (belt[0]!==a) return reason(a,'RECEIVING_FIFO')
    if (now<indexed) { wake(indexed); return reason(a,'BELT_INDEX') }
    if (now<freeEntry) { wake(freeEntry); return reason(a,'ENTRY_GAP') }
    if (occupied.has('DWS')) return reason(a,'DWS')
    const pos=sorted.indexOf(false)
    if (pos<0) return reason(a,'SORT_FULL')
    belt.forEach((other,i)=>track(other.incoming,[beltX(i+1),g.receipt[1]],g.conveyor)
      .go(2,[beltX(i),g.receipt[1],g.conveyor],'INDEX',other.id))
    belt.shift()
    release(a,'I'+a.id)
    tail=indexed=now+2
    a.slot=pos
    sorted[pos]=true
    reserve(a,'DWS,S'+pos)
    return run(a,now+2+sec.inspect+sec.inspectPiece*a.lot!.pieces)
  }
  function finish(a:Actor) {
    release(a,a.locks)
    const i=a.trip
    const to=(step:string)=>move(a,step)
    switch (a.step) {
      case 'REGISTER':
        if (a.lot!.order===v.hold) {
          ensure(isolated<2,'隔离位已满')
          reserve(a,'QUARANTINE'+isolated)
          track(a.incoming,[g.quarantine[0]+1800*isolated++,g.quarantine[1]],0).pause(close-now,'QUARANTINE',a.id)
          record(a,'HOLD_WHOLE_TICKET')
          return to('ISOLATED')
        }
        lineUp(a)
        return to('ADMIT')
      case 'ADMIT': return to('DWS')
      case 'WALK': personAt=post(a.note); return to(a.note)
      case 'DWS': return to(a.lot!.review?'REVIEW':'FEED')
      case 'REVIEW': record(a,'RECHECKED'); return to('FEED')
      case 'FEED': return to('CELL')
      case 'CELL':
        sorted[a.slot]=false
        release(a,'S'+a.slot)
        return to(a.lot!.full?'RELEASE':magazine===0?'SUPPLY':'ASSEMBLE')
      case 'SUPPLY':
        magazine+=sec.emptyLot
        spare-=sec.emptyLot
        data.stock.push([now,magazine,'SUPPLY',a.id,spare])
        return to('ASSEMBLE')
      case 'ASSEMBLE': return to('FILM')
      case 'FILM': return to('RELEASE')
      case 'RELEASE': return to('CART')
      case 'CART': return to('TRANSFER')
      case 'TRANSFER':
        a.arrival=now
        record(a,'STAGED')
        if (complete(a)) ready[i]=now
        return to('RETURN')
      case 'RETURN': release(a,cart(a)); return to('CYCLE_DONE')
      case 'BOOK': return to('TRAVEL_IN')
      case 'TRAVEL_IN':
        if (a.id===v.absent) { record(a,'NO_VEHICLE'); return to('NO_SHOW') }
        gates[i]=now
        record(a,'AT_GATE')
        return to('CHECKIN')
      case 'CHECKIN': return to('BACK')
      case 'BACK': release(a,yard(a)); return to('PREPARE')
      case 'PREPARE': return to('LOAD')
      case 'LOAD': {
        const u=items[a.truck.units[a.count]]
        release(u,'B'+u.id)
        record(u,'ON_TRUCK')
        a.count+=1
        return to(a.count===a.truck.units.length?'SECURE':'LOAD')
      }
      case 'SECURE':
        if (a.id===v.safety) { record(a,'SAFETY_HOLD'); return to('LOCKED') }
        record(a,'SIM_CHECK_ONLY')
        return to('EXIT')
      case 'EXIT':
        release(a,door(a))
        departed[i]=now
        record(a,'EXITED')
        return to('ROAD')
      case 'ROAD':
        arrived[i]=now
        record(a,'DESTINATION')
        return to('STOP_WAIT')
      case 'STOP_WAIT': return to('UNLOAD')
      case 'UNLOAD': return to('RECEIPT')
      case 'RECEIPT': signed[i]=now; record(a,'HANDED_OVER'); return to('DONE')
      default: throw new Error('未定义工序 '+a.step)
    }
  }

  function staff(a:Actor) {
    if (occupied.has('P1') || (moving && moving!==a)) return reason(a,'P1')
    const target=post(a.step)
    if (target!==personAt) {
      const [x,y]=g[target], leg=track('P1',g[personAt],0)
      if (g[personAt][1]!==y) leg.xy(g.walkX,g[personAt][1],speed.walk,'WALK',a.id)
        .xy(g.walkX,y,speed.walk,'WALK',a.id)
      leg.xy(x,y,speed.walk,'WALK',a.id)
      const task=a.step
      moving=a
      move(a,'WALK')
      return run(a,leg.time,'P1',task)
    }
    moving=undefined
    if (a.step==='REVIEW') return take(a,'P1,QA',sec.recheck,'RECOVERABLE')
    if (a.step==='SUPPLY') {
      if (spare<sec.emptyLot) return reason(a,'NO_EMPTY_PALLETS')
      const reserveIndex=(g.sparePallets-spare)/sec.emptyLot
      track('MAG'+reserveIndex,[[10750,14100,15600,17100][reserveIndex],18500],g.conveyor,now+sec.supply-12)
        .go(12,[g.pack[0],18500,g.conveyor],'MAG_FILL',a.id)
      return take(a,'P1,SUPPLY_RAIL',sec.supply)
    }
    const wrap=track(a.id,g.pack,g.conveyor).xy(...g.wrap,speed.feed,'ROLLER',a.id)
      .pause(sec.film,'WRAP',a.id)
    return run(a,wrap.time,'P1,FILM')
  }

  function assemble(a:Actor) {
    const u=a.lot!, duration=sec.buildBase+sec.buildPiece*u.pieces
    if (v.shutdown && now<v.shutdown[1] && now+duration>v.shutdown[0]) {
      wake(v.shutdown[1])
      return reason(a,'MAINTENANCE')
    }
    ensure(magazine>0,'无空托')
    data.stock.push([now,--magazine,'ISSUE',a.id,spare])
    const z=g.conveyor+magazine*150
    const pallet=track(a.id,[g.pack[0],18500],z).go(5,[...g.pack,z],'MAGAZINE',a.id)
      .go(3,[...g.pack,g.conveyor],'MAG_HEIGHT',a.id).pause(duration-8,'STACK',a.id)
    const grip=track('GRIP',g.feed,2650)
    for (let j=0;j<u.pieces;j++) {
      const key=a.id+'#'+j
      const [sx,sy,sz]=carton(g,u,u.pieces-1-j,true)
      const [dx,dy,dz]=carton(g,u,j,false)
      const h=u.article[2], pick=now+sec.buildBase+sec.buildPiece*j
      grip.go(pick-2-grip.time,[sx,sy,2580],'RESET',key).go(2,[sx,sy,sz+h],'ENGAGE',key)
      const piece=track(key,[sx,sy],sz,pick)
      for (const p of [grip,piece]) {
        const off=p===grip?h:0
        p.go(1,[sx,sy,2150+off],'LIFT_CASE',key)
          .go(2,[dx,dy,2150+off],'CARRY_CASE',key).go(1,[dx,dy,dz+off],'SET_CASE',key)
      }
      grip.go(1,[dx,dy,2580],'OPEN_GRIP',key)
    }
    grip.go(pallet.time-grip.time,[...g.feed,2650],'HOME_GRIP',a.id)
    return run(a,pallet.time,'ARM')
  }
  function transport(a:Actor,back:boolean) {
    const bay=a.truck.bay, name=cart(a), tools=bay===0?'TRUNK':'TRUNK,EAST_X'
    const wait=unavailable(back?tools:name+','+tools)
    if (wait) return reason(a,wait)
    const [hx,hy]=g.cartHome[bay], [mx,my]=g.main, [dx,dy]=g.handoff
    const sx=g.shuttle[bay], sy=a.lot!.slot[1], empty=speed.agvEmpty, loaded=speed.agvLoaded
    if (back) {
      const ret=track(name,[sx,sy],g.deck).xy(sx,my,empty,'EMPTY',a.id)
        .xy(mx+1600,my,empty,'EMPTY',a.id).xy(mx-1600,my,empty,'WEST_X_BACK',a.id)
        .xy(hx,my,empty,'EMPTY',a.id).xy(hx,hy,empty,'PARK',a.id)
      return run(a,ret.time,tools,name)
    }
    reserve(a,name+',B'+a.id)
    const vehicle=track(name,[hx,hy],g.deck).xy(hx,my,empty,'FETCH',a.id)
      .xy(dx,my,empty,'FETCH',a.id).xy(dx,dy,empty,'FETCH',a.id)
    const cargo=track(a.id,[dx,dy],g.deck,vehicle.time)
    for (const p of [cargo,vehicle]) {
      p.go(3,[dx,dy,g.cartLift],'AGV_PICK',name).xy(dx,my,loaded,'CARRY',name)
        .xy(mx-1600,my,loaded,'CARRY',name).xy(mx+1600,my,loaded,'WEST_X',name)
        .xy(sx,my,loaded,'CARRY',name).xy(sx,sy,loaded,'CARRY',name)
        .go(3,[sx,sy,g.deck],'AGV_DROP',name)
    }
    return run(a,cargo.time,tools,name)
  }
  function load(a:Actor,person:string) {
    const lot=items[a.truck.units[a.count]], u=lot.lot!, bay=a.truck.bay
    const [stop,y]=u.slot, [px,py]=u.place, x=g.dock[bay]
    const reach=y+g.forkReach, gap=g.insertClearance, name='F'+(bay+1)
    const crossed=bay===0 && reach+2600>g.main[1]-1500
    const keys=person+','+name+(crossed?',EAST_X':'')
    const wait=unavailable(keys)
    if (wait) return reason(a,wait)
    ensure(occupied.get('B'+lot.id)?.owner===lot,'托位无有效占用')
    const fork=track(name,[x,g.homeY],0).xy(x,reach,speed.forkEmpty,'FORK_FETCH',u.id)
      .go(3,[x,reach,g.deck-gap],'ALIGN',u.id)
    const unit=track(u.id,[stop,y],g.deck,fork.time).xy(x,y,speed.roller,'BUFFER_OUT',u.id)
    fork.pause(unit.time-fork.time,'RECEIVE',u.id).xy(x,y,speed.forkInsert,'INSERT',u.id)
      .go(1,[x,y,g.deck],'CONTACT',u.id)
    unit.pause(fork.time-unit.time,'LIFT_TABLE',u.id)
    for (const p of [unit,fork]) {
      p.go(3,[x,y,g.forkLift],'FORK_PICK',name).xy(x,g.homeY,speed.forkLoaded,'FORK_CARRY',name)
        .xy(px,g.homeY,speed.shift,'SIDE_SHIFT',name)
        .xy(px,py,speed.forkDoor,'INSIDE',name).go(4,[px,py,0],'FORK_SET',name)
    }
    fork.go(1,[px,py,-gap],'DISENGAGE',u.id).xy(px,g.homeY,speed.forkDoor,'CLEAR_DOOR',u.id)
      .xy(x,g.homeY,speed.shift,'CENTER',u.id).go(1,[x,g.homeY,0],'FORK_HOME',u.id)
    return run(a,fork.time,keys,u.id)
  }

  function start(a:Actor):boolean {
    const {truck:tr,lot:u,id,trip:i}=a, bay=tr.bay
    const person='P'+(bay+2), x=g.dock[bay], target=g.preSort[0]+g.prePitch*a.slot
    switch (a.step) {
      case 'REGISTER': return run(a,now)
      case 'ADMIT': return intake(a)
      case 'DWS': return inspect(a)
      case 'REVIEW': case 'SUPPLY': case 'FILM': return staff(a)
      case 'FEED': {
        release(a,'DWS')
        freeEntry=now+4
        const leg=track(a.incoming,g.receipt,g.conveyor).xy(2200,g.receipt[1],speed.belt,'BELT',id)
          .xy(2200,12000,speed.belt,'BELT',id).xy(target,12000,speed.belt,'BELT',id)
          .xy(target,g.preSort[1],speed.belt,'BELT',id)
        return run(a,leg.time)
      }
      case 'CELL': {
        if (occupied.has('CELL')) return reason(a,'CELL')
        reserve(a,'CELL')
        const xx=u!.full?18700:g.feed[0]
        const leg=track(a.incoming,[target,g.preSort[1]],g.conveyor).xy(target,16500,speed.feed,'SORT',id)
          .xy(xx,16500,speed.feed,'SORT',id).xy(xx,g.feed[1],speed.feed,'SORT',id)
        return run(a,leg.time,'',u!.full?'BYPASS':'LOOSE')
      }
      case 'ASSEMBLE': return assemble(a)
      case 'RELEASE': {
        if (occupied.has('PAD')) return reason(a,'PAD')
        reserve(a,'PAD')
        const leg=track(id,[u!.full?18700:g.wrap[0],g.wrap[1]],g.conveyor)
          .xy(g.handoff[0],g.wrap[1],speed.feed,'OUTFEED',id).xy(...g.handoff,speed.feed,'OUTFEED',id)
          .go(4,[...g.handoff,g.deck],'LOWER_PAD',id)
        return run(a,leg.time)
      }
      case 'CART': case 'RETURN': return transport(a,a.step==='RETURN')
      case 'TRANSFER': {
        release(a,'PAD,CELL')
        const leg=track(id,[g.shuttle[bay],u!.slot[1]],g.deck).xy(...u!.slot,speed.roller,'BUFFER_IN',id)
        return run(a,leg.time,'ROLLER'+bay,cart(a))
      }
      case 'BOOK':
        if (tr.units.some(j=>items[j].step==='ISOLATED')) {
          record(a,'PLAN_HOLD')
          move(a,'PLAN_HOLD')
          return true
        }
        return run(a,tr.confirm,'',tr.source)
      case 'TRAVEL_IN': return run(a,tr.gate+(id===v.lateTruck?v.lateBy!:0))
      case 'CHECKIN':
        if (occupied.has(yard(a))) return reason(a,yard(a))
        track(id,[x,g.inboundY],0).go(sec.gateCheck,[x,g.waitingY,0],'GATE_CHECK',id)
        reserve(a,yard(a))
        return run(a,now+sec.gateCheck)
      case 'BACK':
        if (!complete(a)) return reason(a,'AWAIT_FULL_BATCH')
        if (occupied.has(door(a))) return reason(a,door(a))
        reserve(a,door(a))
        dock[i]=now
        track(id,[x,g.waitingY],0).go(sec.back,[x,0,0],'BACK',id)
        return run(a,now+sec.back,'',door(a))
      case 'PREPARE': return take(a,person,sec.prepare,door(a))
      case 'LOAD': return load(a,person)
      case 'SECURE': return take(a,person,sec.secure,door(a))
      case 'EXIT':
        track(id,[x,0],0).go(sec.leave,[x,g.gateY,0],'EXIT',id)
        for (const j of tr.units) {
          const r=s.lots[j], [px,py]=r.place
          track(r.id,[px,py],0).go(sec.leave,[px,py+g.gateY,0],'ON_BOARD',id)
        }
        return run(a,now+sec.leave,'',door(a))
      case 'ROAD': return run(a,now+tr.drive+(id===v.delayTrip?v.extraTransit!:0))
      case 'STOP_WAIT': return run(a,Math.max(now,tr.appointment)+sec.receivingWait[i])
      case 'UNLOAD': return run(a,now+sec.unloadSetup+a.count*sec.unload)
      case 'RECEIPT': return run(a,now+sec.receipt)
      default: throw new Error('未知作业 '+a.step)
    }
  }

  // All same-time releases precede admissions. On each grant, recompute contenders.
  for (;;) {
    ensure(++serial<6000,'时钟事件过多')
    next=Infinity
    for (const a of actors) if (a.until===now) finish(a)
    if (now===close) {
      for (const a of actors) if (isLocal(a)) {
        ensure(a.until<0,'动作跨关班边界')
        reason(a,'')
      }
      for (const k of [...occupied.keys()].sort()) {
        const lease=occupied.get(k)!
        data.holds.push([k,lease.owner.id,lease.start,now])
      }
      ended=true
    }
    if (!ended) wake(close)
    let tries=0
    for (;;) {
      ensure(++tries<400,'同刻循环无法收敛')
      const queue=actors.filter(a=>a.until<0 && a.since<=now && rank.has(a.step) && !(ended&&isLocal(a)))
      if (!queue.sort(compare).some(start)) break
    }
    for (const a of actors) if (!ended || !isLocal(a)) { wake(a.since); wake(a.until) }
    if (next===Infinity) break
    now=next
  }
  ensure(ended,'时钟提前结束')
  data.ends=now
  for (const o of s.orders) {
    const i=s.trips.findIndex(t=>t.id===o.trip), t=trucks[i], d=departed[i], h=signed[i]
    const scan=o.scan-(v.carryOrder===o.id?v.carrySeconds!:0), due=t.truck.deadline
    const status=h>=0?'HANDED':o.id===v.hold?'ISOLATED':
      t.step==='LOCKED'?'SAFETY_HOLD':t.step==='NO_SHOW'?'NO_VEHICLE':'PENDING'
    data.tickets.push([o.id,i,scan,d,h,due,(d<0?close:d)-scan>s.rules.timeout,h<0?null:Math.max(0,h-due),status])
  }
  trucks.forEach((a,i)=>{
    const bill=v.billTrip===a.id
    data.trips.push([a.id,gates[i],ready[i],dock[i],departed[i],arrived[i],signed[i],a.count,a.step,
      bill?v.billFreight!-v.billQuote!:null,bill?v.billReported!:null,false])
  })
  return data
}
