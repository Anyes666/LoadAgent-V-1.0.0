/** Compare the browser engine to actual PLE outputs and independently counted Python results. Node 24+. */
import assert from 'node:assert/strict'
import { readFileSync,writeFileSync } from 'node:fs'
import { join,resolve } from 'node:path'
import { batch,reference,read,sha } from './build.mjs'
import { simulate } from '../../src/linyiFoundation/simulate.ts'
import { summary,waiting,manifest } from '../../src/linyiFoundation/facts.ts'
import { Playback } from '../../src/linyiFoundation/playback.ts'
import { diff,fingerprint,samples } from '../../src/linyiFoundation/columns.ts'

const [location,output]=process.argv.slice(2)
if(!location) throw Error('node crosscheck.mjs <acceptance directory> [output.json]')
const acceptance=resolve(location)
const {shift,dir,runs,review,proof}=reference(acceptance)
const original=JSON.stringify(shift), repeat=batch(runs.AuditAgain)
const ledgers={},contacts={},answers=new Map(),clock=new Set([0])
const equal=assert.deepStrictEqual
const last=rows=>rows.reduce((v,r)=>Math.max(v,r[0]),0)
const endTimes=[]
const count={tickets:0,journeys:0,waits:0,ops:0,legs:0,reservations:0,events:0,stock:0,centroids:0}
for(const {id} of shift.cases) {
  const native=read(join(dir,id+'.json'))
  equal(readFileSync(join(dir,id+'.json')),readFileSync(join(repeat.dir,id+'.json')))
  const check=review.scenarios[id]
  const answer=simulate(shift,id)
  assert.equal(diff(answer,native),'',id)
  equal(answer,native)
  equal(answer,simulate(shift,id))
  assert.equal(await fingerprint(answer),proof.digests[id])
  const end=summary(answer)
  endTimes.push(answer.ends)
  for(const [,,start,finish] of [...answer.ops,...answer.waits]) {clock.add(start);clock.add(finish)}
  for(const [ts] of answer.events) clock.add(ts)
  equal([end.exits,end.loaded,end.sign,end.signed,end.aged,end.late,answer.ends,answer.release],
    [check.exited,check.loaded,check.handed,check.states.HANDED,check.gate_over,check.late,check.last_handoff,false])
  assert.equal(check.undetermined,answer.tickets.length-end.signed)
  equal([check.fee_fen,check.penalty_fen,check.profit_fen],[null,null,null])
  assert.equal(last(answer.events),answer.ends)
  const people=answer.holds.reduce((n,[role,,a,b])=>n+(/^P[123]$/.test(role)?b-a:0),0)
  assert.equal(people,check.people_s)
  const waits=[0,0,0]
  for(const [i,row] of answer.trips.entries()){
    const plan=manifest(shift,shift.trips[i])
    const trip=check.trips[i]
    const m=trip.manifest
    assert.equal(trip.trip,row[0])
    equal([plan.gross,plan.wood,plan.volume,plan.area,plan.volumeFraction,plan.weightFraction],
      [m.manifest_g,m.tare_and_pack_g,m.unit_mm3,m.floor_fraction,m.volume_fraction,m.weight_fraction])
    plan.center.forEach((v,k)=>assert.ok(Math.abs(v-m.centroid_from_rear_mm[k])<=.0050001))
    count.centroids++
    equal([row[9],row[10],row[11]],[trip.checks.difference_fen,trip.checks.reported_fen,false])
    equal([m.field_verified,m.securement_pass,m.axle_pass],[false,null,null])
    const w=waiting(row,answer.cut)
    equal([w.truck,w.cargo,w.together,w.open],
      [trip.vehicle_for_goods_s,trip.goods_for_vehicle_s,trip.joint_queue_s,trip.censored])
    ;[w.truck,w.cargo,w.together].forEach((part,index)=>{waits[index]+=part??0})
  }
  const totals=check.trip_wait_s
  equal(waits,[totals.vehicle_for_goods_s,totals.goods_for_vehicle_s,totals.joint_queue_s])
  const sizes={tickets:answer.tickets.length,journeys:answer.trips.length,waits:answer.waits.length,
    ops:answer.ops.length,legs:answer.legs.length,reservations:answer.holds.length,
    events:answer.events.length,stock:answer.stock.length}
  for(const [key,value] of Object.entries(sizes)) count[key]+=value
  ledgers[id]={canonical_sha256:proof.digests[id],...sizes,people_s:people,vehicle_waits_s:waits,
    final:end,unsolved:check.undetermined}
  answers.set(id,answer)
  const play=new Playback(shift,answer), at=samples[id][1], stored=play.positions(at)
  play.positions(answer.ends)
  play.positions(0)
  equal(play.positions(at),stored)
}
assert.equal(JSON.stringify(shift),original)
const times=Array.from(clock).sort((a,b)=>a-b)
equal(times.map(t=>[t,endTimes.filter(v=>v>t).length]),read(join(dir,'clock.json')))
equal(readFileSync(join(dir,'clock.json')),readFileSync(join(repeat.dir,'clock.json')))
equal(readFileSync(join(dir,'contact.json')),readFileSync(join(repeat.dir,'contact.json')))
const footage=read(join(acceptance,'AnyLogic核对表/模型与视角复核.json')).results
let gap=0,pairs=0,frames=0
for(const key of ['Audit','Simulation','PackingDetail','TransferDetail','DockDetail','BlockedBay']){
  const run=batch(runs[key])
  assert.equal(run.log.model_sha256,proof.model)
  const id=key==='BlockedBay'?'SAFETY':'NORMAL'
  const answer=answers.get(id)
  equal(read(join(run.dir,id+'.json')),answer)
  const play=new Playback(shift,answer),file=join(run.dir,'contact.json')
  assert.equal(sha(readFileSync(file)),run.log.outputs[run.log.native+'/contact.json'])
  const raw=read(file),n=read(join(run.dir,'frames.json')).length
  assert.equal(n,footage[key].frames)
  assert.equal(raw.length,footage[key].contacts)
  assert.ok(raw.length>0)
  let error=0
  const phases={}
  for(const [at,name,machine,step,matter,carrier] of raw) {
    phases[step]=(phases[step]??0)+1
    const actual=play.positions(at)
    for(const [actor,coords] of [[name,matter],[machine,carrier]]) {
      const where=actual.get(actor)
      assert.ok(where&&where.length===3,key+' '+at+' '+actor)
      error=Math.max(error,...where.map((v,i)=>Math.abs(v-coords[i])))
    }
  }
  assert.ok(error<=1e-6,key+' mismatch '+error+' mm')
  contacts[key]={run:runs[key],id,observation:key==='Audit'?'RECONSTRUCTED':'LIVE',
    frames:n,pairs:raw.length,phases,max_mm:error}
  pairs+=raw.length
  frames+=n
  gap=Math.max(gap,error)
}
const result={status:'PASS',model:proof.model,config:proof.fingerprint,audit:runs.Audit,
  repeat:runs.AuditAgain,canonical:'JSON.stringify(JSON.parse(native file)) UTF-8',
  checks:['entire event record','independent waiting, clock and count checks','fixed manifests and centroids',
    'deterministic repeat','reverse playback','carrier and material coordinates at PLE samples'],
  cases:ledgers,counts:count,clock_instants:times.length,contacts,frames,pairs,
  individual_positions:pairs*2,absolute_tolerance_mm:1e-6,max_mm:gap,
  scope:'SYNTHETIC_TRAINING_ONLY',release:false,optimization:false}
if(output)writeFileSync(resolve(output),JSON.stringify(result,null,2)+'\n','utf8')
console.log(JSON.stringify({count,clock:times.length,frames,pairs,max_mm:gap,checks:result.status}))
