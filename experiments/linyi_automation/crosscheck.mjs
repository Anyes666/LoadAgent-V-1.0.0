/** Compare the browser engine to actual PLE outputs and independently counted Python results. Node 24+. */
import assert from 'node:assert/strict'
import { readFileSync,writeFileSync } from 'node:fs'
import { join,resolve } from 'node:path'
import { batch,reference,read,sha } from './build.mjs'
import { simulate } from '../../src/linyiAutomation/simulate.ts'
import { summary,waiting,manifest } from '../../src/linyiAutomation/facts.ts'
import { Playback } from '../../src/linyiAutomation/playback.ts'
import { diff,fingerprint,samples } from '../../src/linyiAutomation/columns.ts'

const [location,checks,output]=process.argv.slice(2)
if(!location||!checks) throw Error('node crosscheck.mjs <acceptance directory> <verification directory> [output.json]')
const acceptance=resolve(location)
const {shift,dir,runs,proof,building}=reference(acceptance)
const review=read(join(checks,'business.json')).results
const original=JSON.stringify(shift), repeat=batch(runs.AuditAgain)
const ledgers={},contacts={},answers=new Map(),clock=new Set([0])
const equal=assert.deepStrictEqual
const last=rows=>rows.reduce((v,r)=>Math.max(v,r[0]),0)
const endTimes=[]
const count={tickets:0,journeys:0,waits:0,ops:0,legs:0,reservations:0,events:0,stock:0,centroids:0}
for(const {id} of shift.cases) {
  const native=read(join(dir,id+'.json'))
  equal(readFileSync(join(dir,id+'.json')),readFileSync(join(repeat.dir,id+'.json')))
  const check=review[id]
  const answer=simulate(shift,id)
  assert.equal(diff(answer,native),'',id)
  equal(answer,native)
  assert.ok(readFileSync(join(dir,id+'.json')).equals(Buffer.from(JSON.stringify(answer),'utf8')),id+' byte parity')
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
  const play=new Playback(shift,answer,building.plan), at=samples[id][1], stored=play.positions(at)
  play.positions(answer.ends)
  play.positions(0)
  equal(play.positions(at),stored)
}
assert.equal(JSON.stringify(shift),original)
const times=Array.from(clock).sort((a,b)=>a-b)
equal(times.map(t=>[t,endTimes.filter(v=>v>t).length]),read(join(dir,'clock.json')))
equal(readFileSync(join(dir,'clock.json')),readFileSync(join(repeat.dir,'clock.json')))
equal(readFileSync(join(dir,'contact.json')),readFileSync(join(repeat.dir,'contact.json')))
equal(readFileSync(join(dir,'actuators.json')),readFileSync(join(repeat.dir,'actuators.json')))
for(const file of ['magazines.json','finishing.json','supports.json'])
  equal(readFileSync(join(dir,file)),readFileSync(join(repeat.dir,file)))
let maxMm=0,maxRad=0,frames=0,attachments=0,samplesRead=0,boxRead=0,travel=0
const close=(a,b,label)=>{
  assert.ok(Number.isFinite(a)&&Number.isFinite(b),label+' invalid coordinate')
  const gap=Math.abs(a-b)
  assert.ok(gap<1e-6,label+' separation '+gap+' mm')
  maxMm=Math.max(maxMm,gap)
}
const xyz=(a,b,hint)=>{
  assert.ok(a&&b&&a.length===3&&b.length===3,hint+' missing position')
  for(let j=0;j<3;j++)close(a[j],b[j],hint)
}
// Absolute time sampling, backwards as well as forwards. All positions are computed by TypeScript.
for(const key of Object.keys(runs).filter(k=>k!=='AuditAgain')){
  const run=batch(runs[key])
  assert.equal(run.log.model_sha256,proof.model)
  const id=key==='BlockedBay'?'SAFETY':'NORMAL'
  const answer=answers.get(id)
  equal(read(join(run.dir,id+'.json')),answer)
  const play=new Playback(shift,answer,building.plan)
  const held=read(join(run.dir,'contact.json')),tools=read(join(run.dir,'actuators.json'))
  const screenshots=read(join(run.dir,'frames.json')),byTime=new Map()
  function add(t,inspect) {
    if(!byTime.has(t))byTime.set(t,[])
    if(inspect)byTime.get(t).push(inspect)
  }
  for(const [t] of screenshots)add(t)
  for(const [t,k,tool,phase,a,b,offset,,l,r] of held)add(t,poses=>{
    const value=poses.get(k),carrier=poses.get(tool),hint=key+' '+k+' / '+tool+' '+t+' '+phase
    xyz(value,a,hint)
    xyz(carrier,b,hint)
    xyz(value.map((x,i)=>x-carrier[i]),offset,hint)
    if(/G[12]/.test(tool)){
      xyz(poses.get(tool+'L'),[b[0]-l,b[1],b[2]],hint)
      xyz(poses.get(tool+'R'),[b[0]+r,b[1],b[2]],hint)
    }
  })
  for(const [t,key,phase,p,rotation,gap] of tools)add(t,poses=>{
    const object=key==='SPLIT'?'XR':key,hint=key+' '+phase+' '+t
    xyz(poses.get(object),p,hint)
    const rad=Math.abs((poses.rotation.get(object)??0)-rotation)
    assert.ok(rad<1e-7,hint+' rotation')
    maxRad=Math.max(maxRad,rad)
    if(key==='FILM')close(poses.rotation.get('SPIN'),rotation,hint)
    if(key==='SPLIT')close(poses.get('XL')[0]+p[0],shift.geom.magFirst*2,hint)
    if(gap)close(poses.get(key+'R')[0]-poses.get(key+'L')[0],gap,hint)
    if(key==='LABEL'){
      const rod=poses.get('PISTON'),ram=poses.stretch.get('PISTON'),slide=poses.get('GUIDE')
      close(rod[1],slide[1]+93,hint)
      close(rod[1]+ram[1]*100,p[1]-142,hint)
    }
    if(key==='GRIP'){
      const rod=poses.get('MAST'),span=poses.stretch.get('MAST'),slide=poses.get('SLIDE')
      xyz(rod,[p[0],p[1],p[2]+221],hint)
      xyz(slide,[rod[0],rod[1],rod[2]+span[2]*100-1],hint)
    }
  })
  const shelves=read(join(run.dir,'magazines.json')),webs=read(join(run.dir,'finishing.json'))
  const ram=read(join(run.dir,'supports.json'))
  for(const [t,k,target,links] of ram)add(t,poses=>{
    const hint=key+' '+k+' at '+t
    xyz(poses.get(k),target,hint)
    for(const [id,base,span] of links) {
      if(!base){assert.equal(poses.get(id),undefined,hint);continue}
      xyz(poses.get(id),base,hint)
      close(poses.stretch.get(id)[id.endsWith('TAIL')?1:2]*100,span,hint+' '+id)
    }
  })
  for(const [t,label,xl,xr,stack] of shelves)add(t,poses=>{
    const hint=key+' '+label+' '+t
    xyz(poses.get('XL'),xl,hint);xyz(poses.get('XR'),xr,hint)
    equal([...poses.keys()].filter(k=>/^E\d+$/.test(k)),stack.map(([n])=>'E'+n),hint+' inventory')
    for(const [n,coords] of stack)xyz(poses.get('E'+n),coords,hint+' E'+n)
  })
  for(const [t,id,label,nip,angle,web,heading,length,tag,fraction] of webs)add(t,poses=>{
    const hint=key+' '+id+' '+label+' '+t
    xyz(poses.get('NIP'),nip,hint)
    close(poses.rotation.get('NIP'),angle,hint)
    if(web){
      xyz(poses.get('WEB'),web,hint)
      close(poses.rotation.get('WEB'),heading,hint)
      close(poses.stretch.get('WEB')[0]*100,length,hint)
    } else assert.ok(!poses.has('WEB'),hint+' loose web')
    if(tag){
      xyz(poses.get('tag'+id),tag,hint)
      close(poses.stretch.get('tag'+id)[0],fraction,hint)
    } else assert.ok(!poses.has('tag'+id),hint+' label too early')
  })
  for(const [t,observe] of [...byTime.entries()].sort(([a],[b])=>b-a)){
    const poses=play.positions(t)
    for(const fn of observe)fn(poses)
  }
  frames+=screenshots.length;attachments+=held.length;samplesRead+=tools.length
  contacts[key]={frames:screenshots.length,contact:held.length,actuators:tools.length,times:byTime.size,
                 supports:ram.length,magazines:shelves.length,finishing:webs.length}
  console.log(key,JSON.stringify(contacts[key]))
}
// Check every material boundary in the reference shift for jumps, including the
// moment a picked case leaves a suction cup and becomes part of the unit load.
const play=new Playback(shift,answers.get('NORMAL'),building.plan)
const stops=new Map()
for(const r of play.data.legs) {
  if(!/^S\d/.test(r[0]))continue
  for(const t of [r[1],r[2]]){
    if(!stops.has(t))stops.set(t,new Set())
    stops.get(t).add(r[0])
  }
}
for(const [t,keys] of stops){
  const left=play.positions(t-1e-6),right=play.positions(t)
  for(const k of keys){
    const prev=left.get(k),current=right.get(k)
    if(!prev||!current)continue // the inbound, empty-tray return and outbound boundary gates
    xyz(prev,current,k+' continuous transition at '+t)
    if(k.includes('#'))boxRead++
    travel++
  }
}
const result={status:'PASS',source:'SYNTHETIC_TRAINING',simulation_only:true,optimization:false,
              model:proof.model,audit:proof.audit,cases:ledgers,counts:count,clock_instants:times.length,
              checks:contacts,frame_readings:frames,attachment_pairs:attachments,actuators:samplesRead,
              continuous_transitions:travel,carton_transitions:boxRead,max_mm:maxMm,max_rad:maxRad,
              tolerance_mm:1e-6,scope:'PLE display groups vs TypeScript poses. Render matrices checked separately.'}
if(output)writeFileSync(resolve(output),JSON.stringify(result,null,2)+'\n','utf8')
console.log(JSON.stringify({count,clock:times.length,frames,attachments,samplesRead,maxMm,maxRad,checks:result.status}))
