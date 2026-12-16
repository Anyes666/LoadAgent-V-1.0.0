// Execute exactly the offline calculation and drawing adapters on every private vehicle, without a browser.
import assert from 'node:assert/strict'
import {readFileSync,writeFileSync} from 'node:fs'
import {resolve,join,dirname,sep} from 'node:path'
import {fileURLToPath} from 'node:url'
import {build} from 'vite'
const root=resolve(dirname(fileURLToPath(import.meta.url)),'../..')
const base=resolve(root,'../企业数据/LoadAgent_临沂承运与结算_DEV')
const [review,diag,target]=process.argv.slice(2)
assert.ok([review,diag,target].every(s=>resolve(s).startsWith(base+sep)))
const read=(d,f)=>JSON.parse(readFileSync(join(d,f),'utf-8'))
async function moduleFor(id){
 const built=await build({root,configFile:false,publicDir:false,logLevel:'warn',build:{write:false,
   sourcemap:false,target:'es2022',minify:false,lib:{entry:join(root,'src/linyiService',id),formats:['es']}}})
 const [file]=[built].flat()[0].output
 assert.equal(file.type,'chunk')
 assert.equal(file.imports.length+file.dynamicImports.length,0)
 return await import('data:text/javascript;base64,'+Buffer.from(file.code).toString('base64'))
}
const {checkStudy,evaluate,purchase,basisName,tally,priceValue}=await moduleFor('settle.ts')
const {schedule,loadingAt,handoff,vehicle}=await moduleFor('rig/loading.ts')
const study=read(review,'study.json')
checkStudy(study)
assert.deepEqual(study.vehicle.mm,[vehicle.length,vehicle.width,vehicle.height])
assert.deepEqual(study.vehicle.door_mm,[vehicle.doorWidth,vehicle.doorHeight])
assert.equal(priceValue('2036.91'),203691)
for(const text of ['NaN','2e-1','0.001','-1','3.','Infinity','1,222',''])assert.equal(priceValue(text),null)
const result={trips:0,units:0,conditions:0,charges:0,positions:0,arms:0,orders:0,shipped:0,transferred:0,
  cycles:0,looseColumns:0,looseBoxes:0,upperBoxes:0,toteColumns:0,checkedSteps:0,rejectedColumnReplay:false}

function checkMotion(item,c) {
 const {unit}=item, loose=unit.carrier==='LOOSE'
 const z=loose ? 20+c.index*unit.articleMm[2] : 0
 const height=loose ? unit.articleMm[2] : unit.mm[2]
 assert.equal(c.baseMm,z)
 assert.ok(z+height+unit.liftMm<=Math.min(vehicle.height,vehicle.doorHeight))
 const at=(op,fraction)=>{
   result.positions++
   return handoff(item,c,op[3]+fraction*(op[4]-op[3]))
 }
 const start=at(c.position,0),support=at(c.present,.56),contact=at(c.present,1)
 const travel=at(c.load,.3),lower=at(c.load,.56),release=at(c.load,.72),back=at(c.load,.88),stop=at(c.load,1)
 assert.equal(start.stage,'叉具对位')
 assert.equal(start.cargoX,support.cargoX)
 assert.equal(start.lift,0)
 assert.ok(Math.abs(support.lift)<1e-8 && Math.abs(support.forkX-contact.forkX)<1e-8)
 assert.equal(contact.bottomMm,z+unit.liftMm)
 assert.equal(travel.stage,'纵向直进')
 assert.ok(contact.lift>0&&travel.lift===contact.lift&&travel.cargoX>contact.cargoX)
 for(const frame of [contact,travel,lower]){
   assert.equal(frame.forkLift,frame.lift)
   assert.ok(Math.abs(frame.forkX-contact.forkX-(frame.cargoX-contact.cargoX))<1e-8)
   assert.ok(103-frame.lift-frame.height>32)
 }
 assert.equal(lower.stage,'垂直落放')
 assert.ok(lower.cargoX>travel.cargoX && lower.bottomMm>z && lower.bottomMm<contact.bottomMm)
 assert.equal(release.stage,'叉具抽离')
 assert.equal(back.stage,'空载回位')
 for(const frame of [release,back,stop]){
   assert.equal(frame.bottomMm,z)
   assert.equal(frame.lift,c.index*frame.height)
   assert.equal(frame.cargoX,lower.cargoX)
 }
 assert.ok(release.forkX<lower.forkX && back.forkX<release.forkX && stop.forkX<back.forkX)
 assert.equal(release.forkLift,release.lift)
 assert.ok(Math.abs(stop.forkLift)<1e-8 && Math.abs(start.forkX-stop.forkX)<1e-8)
 if(c.index)assert.ok(back.forkLift<release.forkLift && back.forkLift>0)
 if(loose)assert.ok(start.dockHeight===8 && travel.dockHeight===0)
}

function checkTrip(arm,v,rows) {
 const timeline=schedule(arm,v)
 assert.ok(timeline,'unmatched loading sequence')
 const {items,secure,exit}=timeline
 assert.equal(items.length,v.placements.length)
 const before=['BOOK','INBOUND','CHECKIN','BACK','PREPARE']
 if(v.mixed)before.push('ACCEPT')
 assert.deepEqual(rows.slice(0,before.length).map(r=>r[1]),before)
 assert.equal(rows[0][2],v.call)
 assert.equal(rows[1][4],v.arrive)
 assert.equal(rows[2][4],v.check)
 assert.equal(rows[3][3],v.back)
 let j=before.length
 function step(op,name) {
   assert.ok(op===rows[j] && op[1]===name)
   assert.equal(op[2],rows[j-1][4])
   assert.ok(op[2]<=op[3] && op[3]<op[4])
   assert.equal(op[5][0],v.bay)
   if(op[2]<op[3])assert.ok(!loadingAt(timeline,op[2]).active)
   assert.ok(loadingAt(timeline,op[3]).active===op && loadingAt(timeline,op[4]-.5).active===op)
   assert.ok(loadingAt(timeline,op[4]).active!==op)
   j++
   result.checkedSteps++
 }
 const released=new Map()
 for(const [index,item] of items.entries()){
   result.units++
   const {unit,cycles,order}=item
   assert.equal(index,item.index)
   assert.ok(unit.id===v.units[index] && item.order.trip===v.id)
   const loose=unit.carrier==='LOOSE', count=loose ? unit.pieces : 1
   if(unit.carrier==='TOTE')result.toteColumns++
   if(loose){
     result.looseColumns++
     result.looseBoxes+=count
     result.upperBoxes+=count-1
     assert.deepEqual(unit.mm,unit.articleMm.map((s,i)=>s*(i===2?count:1)+40))
   }
   assert.equal(cycles.length,count)
   assert.equal(item.start,cycles[0].position[3])
   assert.equal(item.end,cycles.at(-1).load[4])
   const travel=3*Math.floor((2*v.placements[index][1]+unit.mm[0]+1999)/2000)
   const prefix=order.kind==='FORM'?'FORM_':''
   for(const [k,c] of cycles.entries()){
     result.cycles++
     assert.equal(c.index,k)
     const {position,present,load}=c
     step(position,'POSITION');step(present,'PRESENT');step(load,'LOAD')
     assert.equal(position[4]-position[3],loose?8:unit.times.POSITION)
     assert.equal(present[4]-present[3],loose?26:unit.times[prefix+'PRESENT'])
     assert.equal(load[3],present[4])
     assert.equal(load[4]-load[3],(loose?64:unit.times[prefix+'LOAD'])+travel)
     assert.ok(position[5][1].startsWith('FORK.') && position[5][1]===present[5][1] && position[5][1]===load[5][1])
     if(loose)assert.ok(present[5][2].startsWith('DOLLY.'))
     released.set(order,present[4])
     for(const t of [position[2],position[3],present[3],load[3],load[4]-.5]){
       const state=loadingAt(timeline,t)
       assert.ok(state.count===index && state.partial===k && state.next===item && state.cycle===c)
     }
     const after=loadingAt(timeline,load[4])
     assert.equal(after.count,k+1===count ? index+1 : index)
     assert.equal(after.partial,(k+1)%count)
     checkMotion(item,c)
   }
   if(count>1&&!result.rejectedColumnReplay){
     // Collapse one column to the old single visit, preserving a continuous
     // queue, the former duration and the adjusted exit in this negative case.
     const first=cycles[0].load, end=first[3]+40+24*count+travel
     const shift=end-item.end
     const old=[...rows.slice(0,rows.indexOf(first)),[...first.slice(0,4),end,first[5]],
       ...rows.slice(j).map(([id,name,q,s,e,r])=>[id,name,q+shift,s+shift,e+shift,r])]
     assert.ok(schedule({...arm,ops:old},{...v,exit:v.exit+shift})===null)
     result.rejectedColumnReplay=true
   }
 }
 assert.equal(released.size,v.orders.length)
 for(const [bill,t] of released)assert.equal(t,bill.floorOut)
 step(secure,'SECURE');step(exit,'EXIT')
 assert.equal(j,rows.length)
 assert.equal(exit[4],v.exit)
 assert.equal(loadingAt(timeline,secure[2]).count,items.length)
 assert.ok(!loadingAt(timeline,v.exit).active)
}

for(const a of Object.values(study.arms)){
 result.arms++
 const tests=read(review,a.id+'.json').quotes
 const buyer=read(diag,a.id+'.json')
 const shipped=new Set(a.trips.flatMap(v=>v.orders))
 const transferred=a.orders.filter(o=>o.handed!=null)
 assert.equal(shipped.size,a.summary.shipped)
 assert.equal(transferred.length,a.summary.transferred)
 assert.equal(shipped.size+transferred.length,Object.keys(study.items).length)
 assert.ok(a.orders.every(o=>Object.hasOwn(study.items,o.id) && shipped.has(o.id)===(o.handed==null)))
 result.orders+=a.orders.length
 result.shipped+=shipped.size
 result.transferred+=transferred.length
 const vehicleOps=new Map(a.trips.map(v=>[v.id,[]]))
 assert.equal(vehicleOps.size,a.trips.length)
 for(const op of a.ops){
   if(['POSITION','PRESENT','LOAD','SECURE','EXIT'].includes(op[1]))assert.ok(vehicleOps.has(op[0]))
   vehicleOps.get(op[0])?.push(op)
 }
 for(const v of a.trips){
   result.trips++
   checkTrip(a,v,vehicleOps.get(v.id))
   for(const mode of ['netFreightFen','freightFen'])for(const [k,price] of Object.entries(study.quotes)){
     for(const owner of ['A','B']){
       const q=evaluate(v,{price,mode,owner}),b=tests[mode][owner][k][v.id]
       for(const [actual,want] of [[q.owner,b.owner],[q.feasible,b.feasible],[q.maxPrice,b.maxCFen],
          [q.combined,b.combinedFen],[q.shortfall,b.additionalFen],
          [q.feasible?q.start:null,b.pMinFen],[q.feasible?q.cap:null,b.pMaxFen]])assert.equal(actual,want)
       result.conditions++
     }
     const payments=purchase(v,{price,mode,owner:'A'},study.vehicle)
     const cells=buyer[v.id].cases[mode][k]
     for(const basis of Object.keys(basisName)){
       assert.equal(payments[basis],cells.bases[basis].chargeFen)
       result.charges++
     }
   }
 }
 for(const [mode,data] of Object.entries(tests))for(const [owner,cases] of Object.entries(data))for(const [level,entries] of Object.entries(cases)){
    const x=tally(a,{owner,mode,price:study.quotes[level]})
    const kept=a.trips.filter(t=>entries[t.id].feasible&&t.timeS&&t.projection.centered)
    assert.equal(x.jointBills,kept.reduce((n,t)=>n+t.orders.length,0))
    assert.equal(x.joint.length,kept.length)
    assert.equal(x.total,Object.values(entries).reduce((s,t)=>s+t.combinedFen,0)-a.summary.unshippedS)
 }
}
const arms=Object.values(study.arms)
assert.equal(result.trips,arms.reduce((n,a)=>n+a.summary.trips,0))
assert.equal(result.units,arms.reduce((n,a)=>n+Object.keys(a.units).length,0))
assert.equal(result.orders,result.arms*Object.keys(study.items).length)
assert.equal(result.cycles,result.units+result.upperBoxes)
assert.equal(result.checkedSteps,3*result.cycles+2*result.trips)
assert.ok(result.rejectedColumnReplay && result.upperBoxes>0 && result.toteColumns>0)
assert.equal(result.conditions,result.trips*4*Object.keys(study.quotes).length)
study.arms.CHECK.trips[0].placements[0][0]='damaged'
assert.throws(()=>checkStudy(study))
result.rejectedInvalidMapping=true
writeFileSync(target,JSON.stringify(result,null,2),{flag:'wx'})
console.log(JSON.stringify(result))
