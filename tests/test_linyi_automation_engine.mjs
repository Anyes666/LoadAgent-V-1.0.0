// Node 24, no server. Set LY_AUTOMATION_NATIVE to the directory containing the PLE case ledgers
// to add a byte-for-byte differential test. The simulation never reads that directory.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { simulate } from '../src/linyiAutomation/simulate.ts'

const input=JSON.parse(readFileSync(new URL('../experiments/linyi_automation/scene.json',import.meta.url),'utf8'))
const before=JSON.stringify(input)
const results=Object.fromEntries(input.cases.map(({id})=>[id,simulate(input,id)]))
const {NORMAL,SAFETY,MAINT,HOLD,TRUCK,AGE,ROAD,BILL}=results
const native=process.env.LY_AUTOMATION_NATIVE

if (native) test('same input and complete native ledgers, including row order',()=>{
  assert.deepEqual(input,JSON.parse(readFileSync(join(native,'parameters.json'),'utf8')))
  for (const [id,r] of Object.entries(results)) {
    assert.ok(readFileSync(join(native,id+'.json')).equals(Buffer.from(JSON.stringify(r))),id)
  }
})

test('each moving device resumes at the previous endpoint in all scenarios',()=>{
  assert.equal(Object.keys(results).length,9)
  for (const r of Object.values(results)) {
    const last=new Map()
    for (const p of r.legs) {
      const q=last.get(p[0])
      assert.ok(p[2]>p[1])
      if (q) {
        assert.ok(q[2]<=p[1],r.id+' '+p[0]+' overlap')
        assert.deepEqual(q.slice(6,9),p.slice(3,6),r.id+' '+p[0]+' jump')
      }
      last.set(p[0],p)
    }
    assert.ok(!r.release && r.trips.every(t=>t[11]===false))
  }
})

test('every conveyor drive has a matching load and single movement axis',()=>{
  for (const r of Object.values(results)) {
    const moves=new Set(r.legs.map(p=>JSON.stringify(p)))
    for (const [device,start,end,x,y,z,a,b,c,phase,load] of r.drives) {
      assert.equal([x!==a,y!==b,z!==c].filter(Boolean).length,1)
      assert.ok(moves.has(JSON.stringify([load,start,end,x,y,z,a,b,c,phase,device])))
      if (z!==c) {
        // TRAY_LIFT's command belongs to the parent job. Its payload is that job's empty tray.
        const owner=device==='TRAY_LIFT'?load.replace(/\/tray$/,''):load
        const action=device==='TRAY_LIFT'?'LIFT_UP':phase
        assert.ok(moves.has(JSON.stringify([device,start,end,x,y,z,a,b,c,action,owner])),r.id+' '+device+' '+load)
      }
    }
  }
})

test('carrier changes occur after proof of support and before return travel',()=>{
  const r=NORMAL
  const loose=input.lots.filter(l=>!l.full)
  assert.equal(r.couplings.filter(p=>p[6]==='VACUUM').length,loose.reduce((s,l)=>s+l.pieces,0))
  assert.equal(r.couplings.filter(p=>p[6]==='RECYCLE').length,loose.length)
  for (const u of input.lots) {
    const trip=input.trips[u.trip], n=trip.bay+1
    const rows=r.couplings.filter(p=>p[0]===u.id && p[6]!=='BOTTOM')
    assert.deepEqual(rows.map(p=>p[6]),['CART','INBOUND','OUTBOUND','LOAD','EXIT'])
    const [cart,put,pick,load,exit]=rows
    assert.deepEqual(rows.map(p=>p[1]),['C'+n,'G'+n,'G'+n,'F'+n,trip.id])
    assert.equal(cart[3],put[2])
    assert.equal(put[5],pick[4])
    assert.equal(pick[5],load[4])
    assert.ok(put[3]<=pick[2] && pick[3]<load[2] && load[3]<exit[2])
    const onTool=(tool,phase)=>r.legs.filter(p=>p[0]===tool && p[9]===phase && p[10]===u.id)
    assert.deepEqual(onTool(put[1],'G_PROVE').map(p=>p[2]),[put[2],pick[2]])
    assert.deepEqual(onTool(put[1],'G_SEATED').map(p=>p[1]),[put[3],pick[3]])
    assert.ok(onTool(cart[1],'DECK_HOME')[0][1]>=put[2])
    assert.ok(onTool(load[1],'FORK_PARK')[0][2]<=pick[2])
    assert.ok(onTool(load[1],'INSERT')[0][1]>pick[3])
    assert.equal(onTool(load[1],'FORK_PROVE')[0][2],load[2])
    assert.equal(onTool(load[1],'DEPOSIT_CHECK')[0][1],load[3])
    assert.ok(onTool(load[1],'CLEAR_DOOR')[0][2]<exit[2])
  }
})

test('safety hold keeps dock locked, inspection and quarantine remain independent',()=>{
  const stalled=input.cases.find(c=>c.id==='SAFETY').safety
  const dock='N'+(6+input.trips.find(t=>t.id===stalled).bay)
  assert.ok(SAFETY.holds.some(([k,t,,end])=>k===dock && t===stalled && end===SAFETY.cut))
  assert.ok(!SAFETY.legs.some(p=>p[10]===stalled && ['DOCK_RELEASE','TRAILER_CLOSE','EXIT'].includes(p[9])))
  const [begin,end]=input.cases.find(c=>c.id==='MAINT').shutdown
  assert.ok(!MAINT.holds.some(([k,,a,b])=>k==='ARM' && a<end && b>begin))
  const held=input.cases.find(c=>c.id==='HOLD').hold
  assert.deepEqual(HOLD.events.filter(p=>p[2]==='HOLD_WHOLE_TICKET').map(p=>p[1]),
    input.lots.filter(l=>l.order===held).map(l=>l.id))
  for (const r of [SAFETY,HOLD,TRUCK]) {
    assert.ok(r.tickets.some(t=>t[4]<0))
    assert.ok(r.tickets.every(t=>t[4]>=0 || t[7]===null))
  }
})

test('clock derives from input and does not mutate or reuse old results',()=>{
  assert.equal(JSON.stringify(input),before)
  const slow=structuredClone(input)
  slow.sec.align++
  const first=r=>r.couplings.find(p=>p[6]==='INBOUND')
  assert.ok(first(simulate(slow,'NORMAL'))[2]>first(NORMAL)[2])
  assert.deepEqual(simulate(input,'NORMAL'),NORMAL)
  assert.ok(AGE.tickets.some(t=>t[6]))
  assert.deepEqual(ROAD.trips.map(t=>t[4]),NORMAL.trips.map(t=>t[4]))
  assert.deepEqual(BILL.ops,NORMAL.ops)
  assert.deepEqual(BILL.trips[0].slice(-3),[300200,263000,false])
  assert.deepEqual(NORMAL.trips[0].slice(-3),[null,null,false])
  const v=structuredClone(input), incident=v.cases.find(c=>c.id==='AGE')
  const q=AGE.tickets.find(t=>t[0]===incident.carryOrder)
  const scan=input.orders.find(o=>o.id===q[0]).scan
  incident.carrySeconds=input.rules.timeout-(q[3]-scan)
  const over=()=>simulate(v,'AGE').tickets.find(t=>t[0]===q[0])[6]
  assert.equal(over(),false)
  incident.carrySeconds++
  assert.equal(over(),true)
})

test('invalid cargo, altered assignments and unauthorized release fail closed',()=>{
  for (const edit of [
    x=>x.lots[0].handling='FRESH_FRUIT',x=>x.lots[0].handling='GLASS_BOTTLE',
    x=>x.trips[0].units[0]=x.trips[1].units[0],x=>x.trips[0].units.pop(),
    x=>x.lots[0].trip=1,x=>x.optimization=true,x=>x.realRelease=true,
    x=>x.rules.penaltyFen=20000,x=>x.rules.split=true,x=>x.rules.crossLane=true,
  ]) {
    const altered=structuredClone(input)
    edit(altered)
    assert.throws(()=>simulate(altered,'NORMAL'))
  }
  assert.throws(()=>simulate(input,'UNKNOWN'))
})
