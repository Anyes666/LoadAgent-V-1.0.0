import type { Geometry, Leg, Lot, Pos, Result, ScenarioCode, Shift, Trip, Variation, XY } from './types'

/** Offline discrete events. The engine accepts a scenario selector, never a planned timeline. */
const priority = [
  'UNLOAD', 'RECEIPT', 'STOP_WAIT', 'ROAD', 'EXIT', 'SECURE', 'LOAD', 'PRESENT', 'POSITION', 'PREPARE', 'BACK', 'CHECKIN',
  'RETURN', 'TRANSFER', 'CART', 'RELEASE', 'FILM', 'RECYCLE', 'ASSEMBLE', 'ISSUE', 'SUPPLY', 'CELL', 'FEED', 'REVIEW',
  'DWS', 'ADMIT', 'REGISTER', 'TRAVEL_IN', 'BOOK',
]
const rank = new Map(priority.map((k, i) => [k, i]))
const close = 8 * 3600
const open = -1
const zeros = (length: number) => Array<number>(length).fill(open)
const ensure = (ok: unknown, msg: string) => { if (!ok) throw new Error(msg) }
const resources = (keys: string) => keys ? keys.split(',') : []
type Actor = {
  id: string; trip: number; truck: Trip; lot?: Lot; incoming: string
  step: string; since: number; until: number; blocked: string; waitingFrom: number
  slot: number; lane: number; arrival: number; count: number; locks: string; payloadAt: number
}
function create(shift: Shift, i: number, lot?: Lot): Actor {
  const truck = shift.trips[i], id = lot?.id ?? truck.id, since = lot?.at ?? truck.call
  return {id, trip: i, truck, lot, incoming: lot && !lot.full ? id+'/tray' : id,
    step: lot ? 'REGISTER' : 'BOOK', since, until: open, blocked: '', waitingFrom: since,
    slot: open, lane: open, arrival: open, count: 0, locks: '', payloadAt: open}
}
const isLocal = (a: Actor) => !['ROAD','STOP_WAIT','UNLOAD','RECEIPT'].includes(a.step)
function compare(a: Actor, b: Actor) {
  return rank.get(a.step)!-rank.get(b.step)! || a.since-b.since || (a.id<b.id ? -1 : a.id>b.id ? 1 : 0)
}

// Each straight segment accelerates and brakes for 15% of its duration.
const seconds = (mm: number, speed: number) => Math.ceil(Math.abs(mm) * 100 / (85 * speed))
const popRows = new Set([68500, 12000, 16500, 18500, 20800])

class Track {
  log: Leg[]
  key: string
  time: number
  p: Pos
  motor?: { drives: Leg[]; face: number }
  constructor(log: Leg[], key: string, at: number, xy: XY, z: number) {
    this.log = log
    this.key = key
    this.time = at
    this.p = [...xy,z]
  }
  // The lift gets an empty approach and reset of its own, outside the load-bearing interval.
  private actuator(y: number, at: number, dt: number, start: number, end: number, phase: string) {
    const x = this.p[0]
    this.log.push(['L'+x+'.'+y,at,at+dt,x,y,start,x,y,end,phase,this.key])
  }
  go(seconds: number, dest: Pos, phase: string, ref: string) {
    ensure(Number.isSafeInteger(seconds) && seconds>=0 && (seconds || dest.every((v,i)=>v===this.p[i])), '非法轨迹 '+this.key)
    if (seconds && this.motor && dest.some((v,i)=>v!==this.p[i])) {
      const [x,y,z]=this.p, [xx,yy,zz]=dest, {face,drives}=this.motor
      ensure(Number(x!==xx)+Number(y!==yy)+Number(z!==zz)===1,'输送段不可跨轴 '+this.key)
      ref=x!==xx?'X'+y+'.'+z:y!==yy?'Y'+x+'.'+z:phase.startsWith('RETURN_LIFT')?'TRAY_LIFT':
        phase.startsWith('PAD_')?'PAD':'L'+x+'.'+y
      const clearance=Math.min(seconds,6)
      if (y!==yy && popRows.has(yy)) this.actuator(yy,this.time+seconds-clearance,1,face,z,'TABLE_PRIME')
      if (y!==yy && popRows.has(y)) this.actuator(y,this.time+clearance,1,z,face,'TABLE_RESET')
      if (phase==='CHAIN_UP' || phase==='CHAIN_DOWN') this.actuator(y,this.time,seconds,z,zz,phase)
      drives.push([ref,this.time,this.time+seconds,...this.p,...dest,phase,this.key])
    }
    if (seconds) this.log.push([this.key,this.time,this.time+seconds,...this.p,...dest,phase,ref])
    this.p = dest
    this.time += seconds
    return this
  }
  pause(dt: number, phase: string, ref: string) { return this.go(dt,this.p,phase,ref) }
  xy(x: number, y: number, speed: number, phase: string, ref: string) {
    const [a,b,h] = this.p
    ensure(x===a || y===b, '非直行通道 '+this.key)
    return this.go(seconds(Math.abs(x-a)+Math.abs(y-b),speed),[x,y,h],phase,ref)
  }
}

export function carton(g: Geometry, u: Lot, j: number, source: boolean): Pos {
  const [d,w,h] = u.article, cols = Math.floor(1000/w), rows = Math.floor(1200/d)
  return [(source ? g.feed : g.pack)[0]+(j%cols)*w-Math.floor((cols-1)*w/2),
    g.pack[1]+(Math.floor(j/cols)%rows)*d-Math.floor((rows-1)*d/2),
    g.conveyor+150+Math.floor(j/(cols*rows))*h]
}

export function simulate(s: Shift, code: ScenarioCode): Result {
  ensure(s.version==='LY-AUTO-2.0' && s.machinery.simulation_only && s.rules.simulatedCheckOnly &&
    s.source==='SYNTHETIC_TRAINING' && !s.production && !s.realRelease && !s.optimization &&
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
  const assignments=s.trips.flatMap(t=>t.units)
  ensure(assignments.length===items.length && new Set(assignments).size===items.length &&
    s.trips.every((t,i)=>t.units.every(j=>Number.isInteger(j) && s.lots[j]?.trip===i)), '车单与托批不对应')
  ensure(orders.size===s.orders.length && new Set(s.lots.map(l=>l.order)).size===orders.size &&
    s.lots.every(l=>l.handling==='DRY_BOX_SIM' && !l.physicalVerified &&
    s.trips[l.trip].id===orders.get(l.order)?.trip && s.trips[l.trip].stop===orders.get(l.order)?.stop), '准入或同车约束失败')
  const gates=zeros(n), ready=zeros(n), dock=zeros(n), departed=zeros(n), arrived=zeros(n), signed=zeros(n)
  const occupied=new Map<string,{owner:Actor; start:number}>()
  const sorted=Array<boolean>(g.sortLimit).fill(false)
  const lanes=Array.from({length:g.feederLanes},()=>[] as Actor[])
  const stable=lanes.map(()=>0), belt: Actor[]=[]
  let now=0, next=Infinity, ended=false, serial=0, isolated=0
  let freeEntry=0, indexed=0, tail=0, magazine=sec.emptyLot, spare=g.sparePallets
  const bridgeY=g.dock.map(()=>g.portalY)
  const mouth=-g.truckGap
  let issues=0
  const data: Result={id:code,drives:[],couplings:[],ops:[],legs:[],holds:[],waits:[],events:[],
    stock:[[0,magazine,'OPEN','',spare]],tickets:[],trips:[],ends:0,cut:close,release:false}
  const track=(key:string,xy:XY,z:number,t=now)=>new Track(data.legs,key,t,xy,z)
  function conveyor(key:string,xy:XY,z:number) {
    const path=track(key,xy,z)
    path.motor={drives:data.drives,face:g.conveyor}
    return path
  }
  function level(p:Track,z:number) {
    const [x,y,h]=p.p
    if (z!==h) p.go(sec.chainLift,[x,y,z],z>h?'CHAIN_UP':'CHAIN_DOWN','')
  }
  function couple(load:string,device:string,start:number,end:number,source:string,dest:string,why:string) {
    ensure(start>=0 && end>start,'承托时间错误 '+load)
    data.couplings.push([load,device,start,end,source,dest,why])
  }
  const record=(a:Actor,event:string)=>data.events.push([now,a.id,event,a.trip])
  const wake=(t:number)=>{ if (t>now) next=Math.min(next,t) }
  const unavailable=(keys:string)=>resources(keys).find(k=>occupied.has(k))
  const cart=(a:Actor)=>'C'+(a.truck.bay+1)
  const door=(a:Actor)=>'N'+(a.truck.bay+6)
  const yard=(a:Actor)=>'Y'+(a.truck.bay+1)
  const gantry=(a:Actor)=>'G'+(a.truck.bay+1)
  const station=(a:Actor)=>'LAND'+(a.truck.bay+1)
  const hoist=(a:Actor)=>'F'+(a.truck.bay+1)
  const forkZone=(t:Actor,u:Actor)=>hoist(t)+(t.truck.bay===0 && u.lot!.slot[1]+g.forkReach+2600>g.main[1]-1500?',EAST_X':'')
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
    Object.assign(a,{step,since:now,until:open,locks:''})
  }
  function run(a:Actor,end:number,tools='',ref='') {
    ensure(end>=now && Number.isSafeInteger(end),'工序时长 '+a.id)
    reason(a,'')
    reserve(a,tools)
    data.ops.push([a.id,a.step,now,end,tools,a.slot,a.trip,ref])
    a.until=end
    a.locks=tools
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
    track(a.incoming,[laneX(best),laneY(depth)],g.chain).pause(1,'SCAN_SLOT',a.id)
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
        conveyor(other.incoming,[x,laneY(i)],g.chain).go(3,[x,laneY(i-1),g.chain],'STEP_UP',other.id)
      }
    })
    waiting.shift()
    stable[k]=now+3
    const dest=belt.push(a)
    const line=conveyor(a.incoming,[x,laneY(0)],g.chain).go(3,[x,y,g.chain],'INFEED',a.id)
      .go(sec.chainLift,[x,y,g.conveyor],'CHAIN_DOWN',a.id)
      .xy(beltX(g.queueLimit),y,speed.belt,'MERGE',a.id)
    tail=line.time+3
    line.go(3*(g.queueLimit-dest),[beltX(dest),y,g.conveyor],'RECEIVE',a.id)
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
    belt.forEach((other,i)=>conveyor(other.incoming,[beltX(i+1),g.receipt[1]],g.conveyor)
      .go(3,[beltX(i),g.receipt[1],g.conveyor],'INDEX',other.id))
    belt.shift()
    release(a,'I'+a.id)
    tail=indexed=now+3
    a.slot=pos
    sorted[pos]=true
    reserve(a,'DWS,S'+pos)
    return run(a,now+3+sec.inspect+sec.inspectPiece*a.lot!.pieces)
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
      case 'DWS': return to(a.lot!.review?'REVIEW':'FEED')
      case 'REVIEW': record(a,'RECHECKED'); return to('FEED')
      case 'FEED': return to('CELL')
      case 'CELL':
        sorted[a.slot]=false
        release(a,'S'+a.slot)
        return to(a.lot!.full?'RELEASE':magazine===0?'SUPPLY':'ISSUE')
      case 'SUPPLY':
        magazine+=sec.emptyLot
        spare-=sec.emptyLot
        data.stock.push([now,magazine,'SUPPLY',a.id,spare])
        return to('ISSUE')
      case 'ISSUE': return to('ASSEMBLE')
      case 'ASSEMBLE': return to('RECYCLE')
      case 'RECYCLE': record(a,'TRAY_RETURNED'); return to('FILM')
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
      case 'PREPARE': record(a,'BRIDGE_READY'); return to('POSITION')
      case 'POSITION': record(a,'FORK_BEHIND'); return to('PRESENT')
      case 'PRESENT': record(a,'PICK_FACE_READY'); return to('LOAD')
      case 'LOAD': {
        const u=items[a.truck.units[a.count]]
        release(a,station(a)+','+forkZone(a,u))
        release(u,'B'+u.id)
        record(u,'ON_TRUCK')
        a.count+=1
        return to(a.count===a.truck.units.length?'SECURE':'POSITION')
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

  function feed(a:Actor) {
    release(a,'DWS')
    freeEntry=now+4
    const target=g.preSort[0]+g.prePitch*a.slot
    const p=conveyor(a.incoming,g.receipt,g.conveyor)
      .xy(2200,g.receipt[1],speed.belt,'BELT',a.id)
    level(p,g.chain)
    p.xy(2200,12000,speed.belt,'CHAIN',a.id)
    level(p,g.conveyor)
    p.xy(target,12000,speed.belt,'BELT',a.id)
    level(p,g.chain)
    p.xy(target,g.preSort[1],speed.belt,'CHAIN',a.id)
    return run(a,p.time)
  }
  function sort(a:Actor) {
    if (occupied.has('CELL')) return reason(a,'CELL')
    reserve(a,'CELL')
    const target=g.preSort[0]+g.prePitch*a.slot, x=a.lot!.full?g.bypass:g.feed[0]
    const p=conveyor(a.incoming,[target,g.preSort[1]],g.chain)
      .xy(target,16500,speed.feed,'SORT',a.id)
    level(p,g.conveyor)
    p.xy(x,16500,speed.feed,'SORT',a.id)
    level(p,g.chain)
    p.xy(x,g.feed[1],speed.feed,'SORT',a.id)
    level(p,g.conveyor)
    return run(a,p.time,'',a.lot!.full?'BYPASS':'LOOSE')
  }

  function supply(a:Actor) {
    ensure(magazine===0 && spare>=sec.emptyLot,'供盘垛不足')
    const y=g.magY, z=g.conveyor, gap=g.jawOut, rest=z+150-g.pocket, up=z+150*sec.emptyLot+160
    track('SPLIT',[gap,y],rest).go(3,[gap,y,up],'SPLIT_CLEAR',a.id)
      .pause(sec.supply-6,'SPLIT_OVERHEAD',a.id).go(3,[gap,y,rest],'SPLIT_RETURN',a.id)
    for (let i=1;i<=Math.floor(spare/sec.emptyLot);i++) {
      const x=g.magFirst+i*g.magPitch, key='MAG'+(Math.floor(issues/sec.emptyLot)+i-1)
      conveyor(key,[x,y],z).pause(3,'MAG_CHECK','FEEDER')
        .go(sec.supply-6,[x-g.magPitch,y,z],'MAG_ADVANCE','').pause(3,'MAG_STOP','FEEDER')
    }
    return run(a,now+sec.supply,'SUPPLY_RAIL','AUTO_REPLENISH')
  }

  function issue(a:Actor) {
    ensure(magazine>0,'无空托')
    const {magFirst:x,magY:y,conveyor:z,pocket:gap,jawIn:lo,jawOut:hi}=g
    const retained=magazine-1, rest=z+150-gap
    const fingers=track('SPLIT',[hi,y],rest)
    if (retained>0) {
      fingers.go(2,[lo,y,rest],'SPLIT_IN',a.id).go(1,[lo,y,z+150],'SPLIT_CONTACT',a.id)
        .go(2,[lo,y,z+230],'SPLIT_LIFT',a.id).pause(9,'SPLIT_RETAIN',a.id)
        .go(3,[lo,y,z],'SPLIT_LOWER',a.id).go(1,[lo,y,z-gap],'SPLIT_RELEASE',a.id)
        .go(2,[hi,y,z-gap],'SPLIT_OUT',a.id).go(1,[hi,y,rest],'SPLIT_RESET',a.id)
    } else fingers.pause(21,'SPLIT_LAST',a.id)
    const serial=issues++
    for (let q=1;q<=retained;q++) {
      const h=z+150*q
      track('E'+(serial+q),[x,y],h,now+3)
        .go(2,[x,y,h+80],'STACK_LIFT','SPLIT').pause(9,'STACK_HELD','SPLIT')
        .go(3,[x,y,h-150],'STACK_LOWER','SPLIT')
    }
    magazine=retained
    data.stock.push([now,magazine,'ISSUE',a.id,spare])
    const bottom=conveyor(a.id,[x,y],z).pause(5,'MAG_HOLD','MAGAZINE')
    level(bottom,g.chain)
    bottom.go(6,[x,g.pack[1],g.chain],'MAG_FEED','').go(2,[x,g.pack[1],z],'CHAIN_DOWN','')
      .pause(6,'MAG_LOCATE','NEST')
    couple(a.id,'L'+x+'.'+y,now+5,now+7,'EMPTY'+serial,'NEST','BOTTOM')
    return run(a,now+sec.buildBase,'FEEDER','BOTTOM')
  }
  function assemble(a:Actor) {
    const u=a.lot!, duration=sec.buildPiece*u.pieces+sec.armHome
    if (v.shutdown && now<v.shutdown[1] && now+duration>v.shutdown[0]) {
      wake(v.shutdown[1])
      return reason(a,'MAINTENANCE')
    }
    track(a.id,g.pack,g.conveyor).pause(duration,'STACK','NEST')
    const grip=track('GRIP',g.feed,2640)
    for (let j=0;j<u.pieces;j++) {
      const key=a.id+'#'+j
      const [sx,sy,sz]=carton(g,u,u.pieces-1-j,true)
      const [dx,dy,dz]=carton(g,u,j,false)
      const h=u.article[2], pick=now+6+sec.buildPiece*j
      grip.go(pick-2-grip.time,[sx,sy,2640],'RESET',key).go(2,[sx,sy,sz+h],'ENGAGE',key)
      const piece=track(key,[sx,sy],sz,pick)
      for (const p of [grip,piece]) {
        const off=p===grip?h:0
        p.go(2,[sx,sy,2180+off],'LIFT_CASE',key)
          .go(3,[dx,dy,2180+off],'CARRY_CASE',key).go(2,[dx,dy,dz+off],'SET_CASE',key)
      }
      couple(key,'GRIP',pick,piece.time,a.incoming,a.id,'VACUUM')
      grip.go(2,[dx,dy,2640],'OPEN_GRIP',key)
    }
    grip.go(now+duration-grip.time,[...g.feed,2640],'HOME_GRIP',a.id)
    return run(a,grip.time,'ARM')
  }
  function recycle(a:Actor) {
    const [x,y]=g.returns, z=g.conveyor
    const tray=conveyor(a.incoming,[g.feed[0],y],z).xy(x,y,speed.feed,'TRAY_OUT',a.id)
    const start=tray.time
    tray.go(7,[x,y,g.overpass],'RETURN_LIFT_UP','').xy(-1400,y,speed.feed,'TRAY_BRIDGE',a.id)
    const lift=track('TRAY_LIFT',[x,y],z,start).go(7,[x,y,g.overpass],'LIFT_UP',a.id)
      .pause(tray.time-start-7,'LIFT_WAIT',a.id).go(7,[x,y,z],'LIFT_HOME',a.id)
    couple(a.incoming,'TRAY_LIFT',start,start+7,'RETURN_ROLLERS','OVERPASS','RECYCLE')
    return run(a,lift.time,'TRAY_LIFT,RETURN_LINE','EMPTY_TRAY')
  }
  function film(a:Actor) {
    const u=a.lot!, p=conveyor(a.id,g.pack,g.conveyor).xy(...g.wrap,speed.feed,'ROLLER',a.id)
    const start=p.time, z=p.p[2]+236, top=p.p[2]+u.envelope[2]-117, base=(issues-1)*6000
    if(top<z||top-z>3*234)throw Error('货高超出六圈缠膜行程 '+a.id)
    // Ring angle is in thousandths of a turn. Keep it continuous across successive jobs.
    track('FILM',[base,0],z,start).go(26,[base+3000,0,top],'FILM_UP',a.id)
      .go(26,[base+6000,0,z],'FILM_DOWN',a.id).go(2,[base+6000,0,z],'CUT_FILM',a.id)
      .pause(6,'RING_STOP',a.id)
    const [cx,cy,cz]=carton(g,u,0,false)
    const tx=cx+g.wrap[0]-g.pack[0], ty=cy-Math.floor(u.article[0]/2)
    const tz=cz+Math.floor(u.article[2]/2), homeY=g.wrap[1]-1180
    track('LABEL',[g.wrap[0],homeY],740,start+52).go(1,[tx,homeY,tz],'LABEL_INDEX',a.id)
      .go(2,[tx,ty,tz],'LABEL_APPROACH',a.id).pause(2,'PRINT_PRESS',a.id)
      .go(2,[tx,homeY,tz],'LABEL_RETRACT',a.id).go(1,[g.wrap[0],homeY,740],'LABEL_HOME',a.id)
    p.pause(sec.film,'WRAP','FILM')
    return run(a,p.time,'FILM,LABEL','RING')
  }
  function dispatchPad(a:Actor) {
    if (occupied.has('PAD')) return reason(a,'PAD')
    reserve(a,'PAD')
    const [x,y]=g.handoff
    const p=conveyor(a.id,[a.lot!.full?x:g.wrap[0],g.wrap[1]],g.conveyor)
    if (!a.lot!.full) p.xy(x,g.wrap[1],speed.feed,'OUTFEED',a.id)
    level(p,g.chain)
    p.xy(x,y,speed.feed,'PAD_IN',a.id).pause(2,'PAD_STOP','PAD')
    track('PAD',[x,y],g.chain,p.time).go(sec.padCycle,[x,y,g.deck],'PAD_LOWER',a.id)
    p.go(sec.padCycle,[x,y,g.deck],'PAD_LOWER','PAD')
    return run(a,p.time)
  }

  function transport(a:Actor,back:boolean) {
    const bay=a.truck.bay, name=cart(a), tools=bay===0?'TRUNK':'TRUNK,EAST_X'
    const wait=unavailable(back?tools:name+','+tools)
    if (wait) return reason(a,wait)
    const [hx,hy]=g.cartHome[bay], [mx,my]=g.main, [dx,dy]=g.handoff
    const sx=g.shuttle[bay], sy=a.lot!.slot[1], empty=speed.agvEmpty, loaded=speed.agvLoaded
    if (back) {
      const ret=track(name,[sx,sy],g.cartLow).xy(sx,my,empty,'EMPTY',a.id)
        .xy(mx+1600,my,empty,'EMPTY',a.id).xy(mx-1600,my,empty,'WEST_X_BACK',a.id)
        .xy(hx,my,empty,'EMPTY',a.id).xy(hx,hy,empty,'PARK',a.id)
      return run(a,ret.time,tools,name)
    }
    reserve(a,name+',B'+a.id)
    const vehicle=track(name,[hx,hy],g.cartLow).xy(hx,my,empty,'FETCH',a.id)
      .xy(dx,my,empty,'FETCH',a.id).xy(dx,dy,empty,'FETCH',a.id)
      .pause(sec.align,'CART_DOCK',a.id).go(2,[dx,dy,g.deck],'CART_TOUCH',a.id)
    a.payloadAt=vehicle.time
    const cargo=track(a.id,[dx,dy],g.deck,a.payloadAt)
    let reset=-1
    for (const p of [vehicle,cargo]) {
      const ref=p===vehicle?a.id:name
      p.go(3,[dx,dy,g.cartLift],'AGV_PICK',ref).xy(dx,my,loaded,'CARRY',ref)
      reset=p.time
      p.xy(mx-1600,my,loaded,'CARRY',ref).xy(mx+1600,my,loaded,'WEST_X',ref)
        .xy(sx,my,loaded,'CARRY',ref).xy(sx,sy,loaded,'CARRY',ref)
        .pause(sec.brake,'CART_BRAKE',ref)
    }
    track('PAD',g.handoff,g.deck,reset).go(sec.padCycle,[dx,dy,g.chain],'PAD_RESET',a.id)
    return run(a,vehicle.time,tools,name)
  }

  function bridge(a:Actor,outbound:boolean) {
    const c=a.truck.bay, [x,y]=a.lot!.slot
    const from=outbound?x:g.shuttle[c], to=outbound?g.dock[c]:x
    const src=outbound?g.seat:g.cartLift, dst=outbound?0:g.seat, gap=g.pocket
    const tool=gantry(a), key=a.id
    const head=track(tool,[x,bridgeY[c]],g.cranePark)
      .xy(x,y,speed.bridge,'G_SEEK',key).xy(from,y,speed.craneEmpty,'G_TRAVERSE',key)
      .pause(sec.align,'G_ALIGN',key)
      .go(seconds(g.cranePark-src+gap,speed.craneLift),[from,y,src-gap],'G_DOWN',key)
    // J is a grip control. Its first component is half the jaw separation.
    const jaws=track(tool+'.J',[g.jawOut,0],0,head.time).go(sec.grasp,[g.jawIn,0,0],'G_CLOSE',key)
    head.pause(sec.grasp,'G_CLOSE',key).go(1,[from,y,src],'G_TOUCH',key)
      .pause(sec.stabilize,'G_PROVE',key)
    const pickup=head.time
    if (!outbound) {
      couple(key,cart(a),a.payloadAt,pickup,'PAD',tool,'CART')
      track(cart(a),[from,y],src,pickup+3).go(3,[from,y,g.cartLow],'DECK_HOME',key)
    }
    const load=track(key,[from,y],src,pickup)
    for (const p of [head,load]) {
      const ref=p===head?key:tool
      p.go(3,[from,y,g.craneCarry],'G_HOIST',ref).xy(to,y,speed.craneLoad,'G_CROSS',ref)
        .go(4,[to,y,dst],'G_SET',ref)
    }
    couple(key,tool,pickup,load.time,outbound?'B'+key:cart(a),outbound?station(a):'B'+key,
      outbound?'OUTBOUND':'INBOUND')
    head.pause(sec.armClear,'G_SEATED',key).go(1,[to,y,dst-gap],'G_UNWEIGHT',key)
    jaws.pause(head.time-jaws.time,'G_LOCKED',key).go(sec.openClaws,[g.jawOut,0,0],'G_OPEN',key)
    head.pause(sec.openClaws,'G_OPEN',key)
      .go(seconds(g.cranePark-dst+gap,speed.craneLift),[to,y,g.cranePark],'G_RAISE',key)
      .xy(x,y,speed.craneEmpty,'G_PARK',key)
    bridgeY[c]=y
    return head.time
  }

  function load(a:Actor) {
    const unit=items[a.truck.units[a.count]], u=unit.lot!, x=g.dock[a.truck.bay], y=u.slot[1]
    const px=u.place[0], py=u.place[1]+mouth
    const reach=y+g.forkReach, gap=g.insertClearance, name=hoist(a)
    ensure(occupied.get(name)?.owner===a,'叉车未就位')
    ensure(occupied.get('B'+u.id)?.owner===unit,'托位无有效占用')
    const fork=track(name,[x,reach],0).go(2,[x,reach,-gap],'ALIGN',u.id)
      .pause(2,'PALLET_SCAN',u.id).xy(x,y,speed.forkInsert,'INSERT',u.id)
      .go(1,[x,y,0],'CONTACT',u.id).pause(2,'FORK_PROVE',u.id)
    const pickup=fork.time
    const box=track(u.id,[x,y],0,pickup)
    for (const p of [fork,box]) {
      const ref=p===fork?u.id:name
      p.go(3,[x,y,g.forkLift],'FORK_PICK',ref).xy(x,g.homeY,speed.forkLoaded,'FORK_CARRY',ref)
        .xy(px,g.homeY,speed.shift,'SIDE_SHIFT',ref)
        .xy(px,py,speed.forkDoor,'INSIDE',ref).go(4,[px,py,0],'FORK_SET',ref)
    }
    couple(u.id,name,pickup,box.time,station(unit),a.id,'LOAD')
    fork.pause(1,'DEPOSIT_CHECK',u.id).go(1,[px,py,-gap],'DISENGAGE',u.id)
      .xy(px,g.homeY,speed.forkDoor,'CLEAR_DOOR',u.id)
      .xy(x,g.homeY,speed.shift,'CENTER',u.id).go(1,[x,g.homeY,0],'FORK_HOME',u.id)
    return run(a,fork.time,'',u.id)
  }

  function dockCheck(a:Actor,leaving:boolean) {
    const tr=a.truck, x=g.dock[tr.bay], id=a.id, key=door(a), auto='DOCK'+(tr.bay+1)
    const end=now+(leaving?sec.secure:sec.prepare), h=tr.door[1], front=mouth-tr.box[0]
    if (!leaving) {
      track(key+'.LOCK',[x,-650],-1050,now+6).go(5,[x,-650,-520],'DOCK_CLAMP',id)
      track(key+'.DOOR',[x,0],0,now+20).go(10,[x,0,3250],'SHUTTER_OPEN',id)
      track(id+'.ROLL',[0,0],0,now+12).go(16,[0,0,h],'TRAILER_OPEN',id)
      track(key+'.LIP',[x,0],0,now+35).go(8,[x,mouth,0],'BRIDGE_DEPLOY',id)
      track(key+'.SCAN',[x,300],2820,now+47).go(sec.dockScan,[x,front,2820],'PROFILE',id)
    } else {
      if (occupied.has('P1')) return reason(a,'P1')
      track(key+'.SCAN',[x,front],2820,now+10).go(sec.dockScan,[x,300,2820],'VERIFY',id)
      if (id!==v.safety) {
        track(id+'.ROLL',[0,0],h,end-50).go(16,[0,0,0],'TRAILER_CLOSE',id)
        track(key+'.LIP',[x,mouth],0,end-30).go(8,[x,0,0],'BRIDGE_CLOSE',id)
        track(key+'.DOOR',[x,0],3250,end-20).go(10,[x,0,0],'SHUTTER_CLOSE',id)
        track(key+'.LOCK',[x,-650],-520,end-8).go(5,[x,-650,-1050],'DOCK_RELEASE',id)
      }
    }
    return run(a,end,leaving?'P1,'+auto:auto,key)
  }

  function start(a:Actor):boolean {
    const {truck:tr,id,trip:i}=a, x=g.dock[tr.bay]
    switch (a.step) {
      case 'REGISTER': return run(a,now)
      case 'ADMIT': return intake(a)
      case 'DWS': return inspect(a)
      case 'REVIEW': return take(a,'P1,QA',sec.recheck,'REMOTE')
      case 'SUPPLY': return supply(a)
      case 'ISSUE': return issue(a)
      case 'RECYCLE': return recycle(a)
      case 'FILM': return film(a)
      case 'FEED': return feed(a)
      case 'CELL': return sort(a)
      case 'ASSEMBLE': return assemble(a)
      case 'RELEASE': return dispatchPad(a)
      case 'CART': case 'RETURN': return transport(a,a.step==='RETURN')
      case 'TRANSFER': {
        if (occupied.has(gantry(a))) return reason(a,gantry(a))
        release(a,'PAD,CELL')
        return run(a,bridge(a,false),gantry(a),cart(a))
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
        track(id,[x,g.waitingY],0).go(sec.back,[x,mouth,0],'BACK',id)
        return run(a,now+sec.back,'',door(a))
      case 'PREPARE': return dockCheck(a,false)
      case 'POSITION': {
        // Empty forklift crosses the landing before the gantry sets the load down.
        const u=items[tr.units[a.count]], tools=station(a)+','+forkZone(a,u)
        const busy=unavailable(tools)
        if (busy) return reason(a,busy)
        reserve(a,tools)
        const y=u.lot!.slot[1]+g.forkReach
        const fork=track(hoist(a),[x,g.homeY],0).xy(x,y,speed.forkEmpty,'FORK_FETCH',u.id)
          .pause(sec.brake,'FORK_PARK',u.id)
        return run(a,fork.time,'',u.id)
      }
      case 'PRESENT': {
        const u=items[tr.units[a.count]]
        if (occupied.has(gantry(a))) return reason(a,gantry(a))
        ensure(occupied.get('B'+u.id)?.owner===u,'缺少在库托位')
        ensure(occupied.get(station(a))?.owner===a,'落托区未预约')
        return run(a,bridge(u,true),gantry(a),u.id)
      }
      case 'LOAD': return load(a)
      case 'SECURE': return dockCheck(a,true)
      case 'EXIT':
        track(id,[x,mouth],0).go(sec.leave,[x,g.gateY,0],'EXIT',id)
        for (const j of tr.units) {
          const r=s.lots[j], [px,py]=r.place
          track(r.id,[px,py+mouth],0).go(sec.leave,[px,py+g.gateY,0],'ON_BOARD',id)
          couple(r.id,id,now,now+sec.leave,door(a),'ROAD','EXIT')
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
