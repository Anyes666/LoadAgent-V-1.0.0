// Built-in test runner only. These tests never need AnyLogic or the production store.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { simulate } from '../src/linyiFoundation/simulate.ts'
import { Playback } from '../src/linyiFoundation/playback.ts'
import { clock,duration,live,waiting,summary,manifest,money,deviceStatus } from '../src/linyiFoundation/facts.ts'
import { diff,fingerprint,samples } from '../src/linyiFoundation/columns.ts'

const s=JSON.parse(readFileSync(new URL('../experiments/linyi_foundation/scene.json',import.meta.url),'utf8'))
const results=Object.fromEntries(s.cases.map(({id})=>[id,simulate(s,id)]))
const {NORMAL,MAINT,HOLD,SAFETY,AGE,ARRIVE,TRUCK,ROAD,BILL}=results
const equal=assert.deepStrictEqual
test('no future quantities at clock zero, individual cross-day clocks',()=>{
  equal(summary(NORMAL,0),{active:0,checked:0,staged:0,loaded:0,exits:0,sign:0,signed:0,late:0,aged:0,warnings:0})
  const at=summary(NORMAL,2150)
  equal([at.active,at.staged,at.loaded,at.exits],[40,7,0,0])
  equal([clock(-172776),clock(0),clock(57600),clock(216432)],['-2天 08:00:24','08:00:00','+1天 00:00:00','+2天 20:07:12'])
  equal([duration(0),duration(null),duration(-1),duration(3620)],['0秒','—','—','1时20秒'])
})
test('warehouse scan, not order creation or destination. Strictly over 48 hours',()=>{
  equal(AGE.tickets[0][2],-172776)
  equal([0,23,24,25,2875,216432].map(t=>summary(AGE,t).aged),[0,0,0,1,1,1])
  equal([summary(AGE).late,summary(ROAD).aged,summary(ROAD).late],[0,0,5])
  const ageBeforeDeparture=structuredClone(s)
  const incident=ageBeforeDeparture.cases.find(c=>c.id==='AGE')
  incident.carrySeconds=s.rules.timeout-(AGE.trips[0][4]-s.orders[0].scan)
  equal(simulate(ageBeforeDeparture,'AGE').tickets[0][6],false)
  incident.carrySeconds++
  equal(simulate(ageBeforeDeparture,'AGE').tickets[0][6],true)
  equal(ROAD.tickets[0][7],18415)
  equal(summary(ROAD,194814).late,0)
  equal(summary(ROAD,194815).late,5)
  equal(ROAD.trips[0][4],NORMAL.trips[0][4])
})
test('vehicle waiting is distinct from freight waiting and joint queuing',()=>{
  const a=NORMAL.trips[0],b=ARRIVE.trips[0],w=(r,t)=>waiting(r,t)
  equal(w(a,0),{truck:null,cargo:null,together:null,open:true})
  equal(w(a,1087),{truck:0,cargo:null,together:null,open:true})
  equal(w(a,1972),{truck:885,cargo:null,together:null,open:true})
  equal(w(a,1973),{truck:886,cargo:0,together:0,open:false})
  equal(w(b,4086),{truck:null,cargo:2113,together:null,open:true})
  equal(w(b,4087),{truck:0,cargo:2114,together:0,open:true})
  equal(w(b,13942),{truck:0,cargo:2114,together:9855,open:false})
  equal(w(TRUCK.trips[2],TRUCK.ends),{truck:null,cargo:23892,together:null,open:true})
  equal(w(SAFETY.trips[5],SAFETY.ends),{truck:8556,cargo:0,together:17495,open:true})
})
test('all units of one ticket stay together, unresolved never become on-time',()=>{
  equal(HOLD.events.filter(e=>e[2]==='HOLD_WHOLE_TICKET').map(e=>e[1]),['S003.1','S003.2'])
  assert.ok(!HOLD.ops.some(o=>o[0].startsWith('S003.')&&o[1]==='DWS'))
  for(const [r,n] of [[HOLD,5],[TRUCK,6],[SAFETY,16]]) {
    equal(r.tickets.filter(q=>q[4]<0&&q[7]===null).length,n)
    equal(summary(r).signed,40-n)
  }
  equal(live(new Playback(s,SAFETY),'T04',SAFETY.ends),'复核留车')
  equal(live(new Playback(s,SAFETY),'T06',SAFETY.ends),'待处理')
  equal(live(new Playback(s,TRUCK),'T03',TRUCK.ends),'车辆未到')
  equal(live(new Playback(s,HOLD),'T01',HOLD.ends),'车单暂停')
  assert.ok(!SAFETY.ops.some(o=>o[0]==='T04'&&o[1]==='EXIT'))
  assert.ok(SAFETY.holds.some(h=>h[0]==='N7'&&h[1]==='T04'&&h[3]===28800))
})
test('known nominal load and packaging, prices left unknown',()=>{
  const first=manifest(s,s.trips[0])
  equal([first.gross,first.volume,first.wood],[694799,4860000000,162000])
  assert.ok(first.volumeFraction<first.area)
  assert.ok(first.items.every(l=>l.envelope[2]===l.article[2]*l.tiers+150))
  equal(NORMAL.trips[0].slice(-3),[null,null,false])
  equal(BILL.trips[0].slice(-3),[300200,263000,false])
  equal([money(0),money(null)],['0 元','待核'])
  equal([BILL.trips[0][9],BILL.trips[0][10]].map(n=>n>=s.rules.marginFen),[true,false])
  equal(BILL.ops,NORMAL.ops)
  assert.ok(Object.values(results).every(x=>!x.release))
})
test('maintenance and device states follow the same clock',()=>{
  const p=new Playback(s,MAINT)
  equal(deviceStatus(p,'GRIP',900),'检修中')
  equal(deviceStatus(p,'GRIP',1799),'检修中')
  assert.notEqual(deviceStatus(p,'GRIP',1800),'检修中')
  assert.ok(!MAINT.holds.some(h=>h[0]==='ARM'&&h[2]<1800&&h[3]>900))
  equal(deviceStatus(p,'GRIP',28800),'已关班')
  assert.ok(MAINT.trips[0][4]>NORMAL.trips[0][4])
})
test('poses are stable across seek, unload and reverse operation',()=>{
  const p=new Playback(s,NORMAL)
  const before=p.positions(2150)
  assert.ok(!p.positions(2875).has('T01') && !p.positions(2875).has('S001.1'))
  assert.ok(!p.positions(23).has('S001.1/tray'))
  const after=p.positions(2150)
  equal(before,after)
  equal(before.get('S001.1'),[57950,-975,300])
  assert.ok(before.has('F1')&&before.has('T01')&&before.has('S001.1#0'))
  for(const [key,record] of Object.entries(results)){
    const pb=new Playback(s,record),[selected,t]=samples[key]
    assert.ok(pb.positions(t).size>0 && t>=0 && t<=record.ends && selected)
    equal(summary(record,record.cut).exits,summary(record).exits)
    equal(summary(record,record.cut).signed,0)
  }
})
test('unsafe input, a change of scope and unauthorized release are rejected',()=>{
  for(const edit of [
    x=>x.lots[0].handling='FRESH_FRUIT', x=>x.lots[1].handling='GLASS_BOTTLE',
    x=>x.lots[0].handling='UNKNOWN', x=>x.lots[0].physicalVerified=true,
    x=>x.lots[1].trip=1, x=>x.orders[0].stop='unknown', x=>x.rules.split=true,
    x=>x.rules.manualOverride=true,x=>x.optimization=true,x=>x.source='PRODUCTION',
    x=>x.realRelease=true,x=>x.rules.penaltyFen=20000,x=>x.rules.timeout=3600,
    x=>x.rules.marginFen=0,x=>x.rules.crossLane=true,x=>x.production=true,
  ]){
    const unsafe=structuredClone(s)
    edit(unsafe)
    assert.throws(()=>simulate(unsafe,'NORMAL'))
  }
  assert.throws(()=>simulate(s,'UNKNOWN'))
})
test('record comparison rejects structural and monetary changes and tolerates object key order',async()=>{
  equal(diff(NORMAL,JSON.parse(JSON.stringify(NORMAL))),'')
  equal(diff({a:[],b:1},{b:1,a:[]}), '')
  assert.match(diff([2],[2,3]),/行数/)
  assert.match(diff({a:true},{b:true}),/字段缺失/)
  assert.match(diff({a:null},{a:false}),/值不同/)
  const altered=structuredClone(NORMAL)
  altered.trips[0][9]=0
  assert.match(diff(NORMAL,altered),/trips\[0\]\[9\]/)
  assert.notEqual(await fingerprint(altered),await fingerprint(NORMAL))
  assert.match(diff(NORMAL,ROAD),/^记录\.id /)
  assert.match(diff(NORMAL,{...ROAD,id:'NORMAL'}),/^记录\.ops/)
})
