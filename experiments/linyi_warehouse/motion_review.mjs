// Node 24. All ledgers remain in the private tree. Only totals are written by this audit.
import {readFileSync,writeFileSync} from 'node:fs'
import {createHash} from 'node:crypto'
import {register} from 'node:module'
import assert from 'node:assert/strict'
import {Box3,Matrix4,InstancedMesh} from 'three'
register('../../tests/ts_resolver.mjs',import.meta.url)
const {index}=await import('../../src/linyiWarehouse/types.ts')
const {Playback}=await import('../../src/linyiAutomation/playback.ts')
const {withFeeder}=await import('../../src/linyiWarehouse/gauge/feeder.ts')
const {layout,pose,runnerPads}=await import('../../src/linyiWarehouse/fixture/motion.ts')
const {prepare,at,handoffs}=await import('../../src/linyiWarehouse/loading/plan.ts')
const {loadingModel,disposeModel}=await import('../../src/linyiWarehouse/loading/model.ts')
const [input,output]=process.argv.slice(2)
const bytes=readFileSync(input)
const data=JSON.parse(bytes)
const eps=1e-8
const total={node:process.version,source:createHash('sha256').update(bytes).digest('hex'),
  fixtures:0,articles:0,fixtureFrames:0,stages:0,positions:0,portFrames:0,heldFrames:0,
  engagements:0,renderChecks:0,placedObjects:0,worstMatrixDeviationMm:0,boxProbes:0,
  scenarios:{},negativeChecks:0,issues:0,lastOfStack:0,refills:0,refillFrames:0,
  limits:'Sampled kinematics and transformed bounding boxes. Not a physical, structural or operational safety check.'}
function near(a,b,e=eps){assert.ok(Number.isFinite(a)&&Number.isFinite(b)&&Math.abs(a-b)<=e,'axis mismatch')}
function same(a,b,e=eps){for (const axis of ['x','y','z'])near(a[axis],b[axis],e)}
function fixture(u,spec){
  total.fixtures++
  total.articles+=u.pieces
  const p=layout(u,spec)
  const steps=['FORM_SETUP','FORM_PICK','FORM_FIX','FORM_TRANSFER']
  const compare=(a,b)=>{
    for(const k of ['tool','trolley','carrier'])same(a[k],b[k],.000001)
    for(let i=0;i<u.pieces;i++)same(a.articles[i].point,b.articles[i].point,.000001)
  }
  for(let j=1;j<steps.length;j++)compare(pose(p,steps[j-1],1),pose(p,steps[j],0))
  for(let i=0;i<u.pieces;i++){
    for(const cut of [.12,.19,.34,.58,.73,.8,.9,1]){
      const x=(i+cut)/u.pieces
      compare(pose(p,'FORM_PICK',x-1e-9),pose(p,'FORM_PICK',x+1e-9))
    }
    assert.equal(pose(p,'FORM_PICK',(i+.44)/u.pieces).articles[i].support,'shoes')
  }
  for(const step of steps){
    total.stages++
    const n=step==='FORM_PICK'?u.pieces*200:200
    for(let j=0;j<=n;j++){
      total.fixtureFrames++
      const q=pose(p,step,j/n)
      if(q.support==='forks'){
        near(q.trolley.y,q.carrier.y+p.slot)
        near(q.trolley.z,q.carrier.z)
        near(q.fixed,1)
      }else{
        near(q.carrier.y,p.rest)
        near(q.carrier.z,q.support==='receiver'?p.move:0)
      }
      for(let i=0;i<u.pieces;i++){
        const {point:a,support}=q.articles[i]
        const {to,from}=p.stations[i]
        if(support==='feed')same(a,from)
        else if(support==='shoes'){
          same(a,q.tool)
          near(q.closed,1)
          if(Math.hypot(a.x-from.x,a.z-from.z)>eps&&Math.hypot(a.x-to.x,a.z-to.z)>eps){
            assert.ok(a.y-p.shoe>=p.rest+p.height)
          }
        }else{
          assert.equal(support,'deck')
          same(a,{x:to.x,y:q.carrier.y+p.base,z:to.z+q.carrier.z})
          assert.ok(Math.abs(to.x)+p.l/2<=p.length/2-spec.edge_mm/1000+eps)
          assert.ok(Math.abs(to.z)+p.w/2<=p.width/2-spec.edge_mm/1000+eps)
        }
        for(let k=0;k<i;k++){
          const b=q.articles[k].point
          assert.ok(Math.abs(a.x-b.x)>=p.l-eps || Math.abs(a.z-b.z)>=p.w-eps ||
            Math.abs(a.y-b.y)>=p.h+p.shoe-eps)
        }
      }
    }
  }
  const end=pose(p,steps[3],1)
  assert.ok(end.articles.every(x=>x.support==='deck'))
  assert.equal(end.support,'receiver')
  near(end.trolley.z,p.idleZ)
  near(end.trolley.y,p.rest+p.slot-.055)
  // The channels are open in both directions. Side forks are centred on ±0.22 L
  // with width 0.086 L, longitudinal skates on ±0.26 W, tyres included.
  assert.ok(.22+.043<.44-.091/2&&.22-.043>.091/2)
  assert.ok(p.slot-.025-.042>0 && p.slot-.023-.025-.038>0)
  for(const sign of [-1,1]){
    const z=sign*.26
    for(const [a,b] of runnerPads)assert.ok(z+.076<a||z-.076>b)
  }
}
function envelope(node){
  node.updateWorldMatrix(true,true)
  const box=new Box3()
  node.traverseVisible(m=>{
    if(!(m instanceof InstancedMesh))return
    m.geometry.computeBoundingBox()
    const t=new Matrix4()
    for(let i=0;i<m.count;i++){
      m.getMatrixAt(i,t)
      box.union(m.geometry.boundingBox.clone().applyMatrix4(t.premultiply(m.matrixWorld)))
    }
  })
  return box
}
function verifyBox(b,point,unit){
  const [l,w,h]=unit.mm.map(x=>x/1000)
  const gaps=[b.min.x-point.x+l*.5,b.max.x-point.x-l*.5,b.min.z-point.z+w*.5,
              b.max.z-point.z-w*.5,b.min.y-point.y,b.max.y-point.y-h]
  const err=Math.max(...gaps.map(Math.abs))*1000
  total.worstMatrixDeviationMm=Math.max(total.worstMatrixDeviationMm,err)
  assert.ok(err<.001,'rendered unit envelope exceeds 0.001 mm deviation')
  total.boxProbes++
}
function screen(plan,doRender){
  const {load:l,seq,group,start,end,standard:r,stock,landing,clocks}=plan
  const p=l.rig
  const [,b,c]=clocks
  const id=l.unit.id
  const phases=handoffs(plan)
  const owner=['暂存架',p?'横向移载叉':'龙门侧叉','交接面',p?'同步升降滑靴':'装车机货叉','车厢底板']
  assert.deepEqual(phases.map(q=>q.owner),owner)
  same(at(plan,start).point,stock)
  same(at(plan,end).point,l.at)
  const checkpoints=new Set([start,end,...clocks.flatMap(o=>o.slice(2,5)),...phases.flatMap(o=>[o.centre,o.entry])])
  if(r){
    for(const leg of r.load)for(const t of [leg[1],leg[2]])checkpoints.add(c[3]+t)
    assert.equal(r.load.find(x=>x[0]===r.name&&x[9]==='FORK_PICK')[1],12)
    near(phases[1].entry,b[3]+12)
    near(phases[2].entry,b[3]+24)
  }
  for(const t of checkpoints) {
    const left=at(plan,t-1e-7),right=at(plan,t+1e-7)
    for(const k of ['point','head','fork','side','skates'])same(left[k],right[k],2e-6)
    near(left.jaw,right.jaw,2e-6)
  }
  for(let t=start;t<end;t+=.25)checkpoints.add(t)
  for(const t of checkpoints){
    const q=at(plan,t),o=q.point
    total.portFrames++
    const k=owner.indexOf(q.owner)
    assert.ok(k!==-1)
    if(k===0)same(o,stock)
    if(k===1){
      if(p){near(q.side.y,o.y+p.slot);near(q.side.x,o.x);near(q.side.z,o.z)}
      else{same(o,q.head);near(q.jaw,.555)}
    }
    if(k===2)same(o,{x:landing,y:0,z:0})
    if(k===3){
      if(p){near(q.skates.y,o.y+p.slot);near(q.skates.x,o.x);near(q.skates.z,o.z)}
      else same(o,q.fork)
    }
    if(k===4)same(o,l.at)
    if(t<b[3]&&t>=b[2]){
      total.heldFrames++
      same(o,stock)
    }
    if(p){
      assert.ok(q.side.y>=.042-eps&&q.skates.y>=.063-eps)
      if(t>=c[3])assert.ok(q.side.z+p.width/2<-p.width/2)
    }
    const front=o.x+l.unit.mm[0]/2000
    if(front>0){
      // Direct translation, level floor, nominal door. The 68 mm is a teaching
      // component intrusion. No tolerance is used to enlarge the door or truck.
      near(o.z,0)
      assert.ok(o.y>=-eps&&o.y+l.unit.mm[2]/1000<=2.9&&l.unit.mm[1]<=2400)
      assert.ok(front<=9.6-.068+eps)
      for(const prior of group.slice(0,seq)){
        assert.ok(prior.at.x-prior.unit.mm[0]/2000-front>=.05-eps)
      }
    }
  }
  total.engagements+=4
  if(doRender){
    const m=loadingModel(data.building.templates,plan)
    for(const timestamp of [...phases.map(x=>x.centre),end]){
      const q=at(plan,timestamp)
      m.update(q)
      for(let i=0;i<=seq;i++){
        const point=i===seq?q.point:group[i].at
        same(m.cargos[i].position,point)
        verifyBox(envelope(m.cargos[i]),point,group[i].unit)
        total.placedObjects+=Number(i!==seq)
      }
    }
    if(p){
      const node=m.root.getObjectByName('skates')
      const t=phases[3].centre
      m.update(at(plan,t))
      const box=envelope(node)
      near(box.max.y,at(plan,t).point.y+p.slot,.000001)
      assert.ok(box.max.x<=at(plan,t).point.x+p.length/2)
    }
    disposeModel(m.root)
    total.renderChecks++
  }
  return id
}
function magazine(ix){
  const duty=ix.run.ops.filter(z=>z[1]==='ISSUE').sort((a,b)=>a[3]-b[3])
  const g=data.scene.geom
  const n=ix.data.model.params.magazineN
  for(const [i,o] of duty.entries()){
    const u=ix.units.get(o[0])
    const trace=data.traces[u.gauge-1]
    const lot=trace.sample.lot
    const source=new Playback({...data.scene,lots:[lot],trips:[trace.sample.trip]},trace,data.building.plan)
    const sim=withFeeder(source,data.building,data.feeder,i)
    const issue=sim.instant(lot.id,'ISSUE')
    const count=n-i%n
    const fill=ix.ops.get(o[0]).find(x=>x[1]==='SUPPLY')
    assert.equal(Boolean(fill),i>0&&count===n)
    assert.equal(o[4]-o[3],sim.instant(lot.id,'ISSUE',true)-issue)
    const nEmpty=t=>Array.from(sim.positions(t).keys()).filter(k=>/^E\d+$/.test(k)).length
    assert.equal(nEmpty(issue-.01),count)
    assert.equal(nEmpty(issue+.01),count-1)
    assert.equal(nEmpty(issue+21),count-1)
    assert.deepEqual(sim.positions(issue-.01).get('E0'),sim.positions(issue).get(lot.id))
    for(let j=1;j<count;j++)
      assert.deepEqual(sim.positions(issue+21).get('E'+j),[g.magFirst,g.magY,g.conveyor+150*(j-1)])
    for(const id of [lot.id,lot.id+'/tray','GRIP','LABEL']){
      for(const leg of source.tracks.get(id)??[]){
        const mid=(leg[1]+leg[2])/2
        const t=mid+(fill&&leg[1]>=source.instant(lot.id,'ISSUE')?14:0)
        const p=source.at(id,mid)
        sim.at(id,t).forEach((v,j)=>near(v,p[j]))
      }
    }
    if(fill){
      total.refills++
      const start=sim.instant(lot.id,'SUPPLY')
      assert.equal(issue-start,fill[4]-fill[3])
      assert.deepEqual(sim.positions(start).get('E0'),[g.magFirst+g.magPitch,g.magY,g.conveyor])
      for(let j=0;j<140;j++){
        const t=start+j/10
        const frame=sim.positions(t)
        const base=frame.get('E0')
        for(let k=0;k<n;k++)assert.deepEqual(frame.get('E'+k),[base[0],g.magY,g.conveyor+150*k])
        if(3<=j/10&&j/10<11){
          assert.ok(frame.drives.some(d=>d[9]==='MAG_ADVANCE'))
          assert.ok(frame.get('XL')[2]>g.conveyor+n*150)
        }
        total.refillFrames++
      }
    }
    if(count===1){
      total.lastOfStack++
      assert.equal(sim.leg('SPLIT',issue+5)[9],'SPLIT_LAST')
    }
    total.issues++
  }
}
for(const s of data.model.scenarios){
  const ix=index(data,s)
  magazine(ix)
  const seen=new Set()
  for(const truck of ix.run.trips){
    for(const id of truck.units){
      const plan=prepare(ix,truck,id)
      if(s.id==='BASE'&&plan.load.rig)fixture(plan.load.unit,data.specs.carriers[plan.load.unit.carrier])
      assert.ok(!seen.has(id))
      seen.add(screen(plan,s.id==='BASE'))
    }
  }
  assert.equal(seen.size,ix.a.summary.handledUnits)
  total.scenarios[s.id]={units:seen.size,trips:ix.run.trips.length}
  total.positions+=seen.size
  const first=ix.run.trips.find(x=>x.carrier==='PALLET')
  assert.throws(()=>prepare(ix,first,'invalid'))
  assert.throws(()=>prepare(ix,{...first,placements:first.placements.map(([k,x,y,z])=>[k,x,y+1,z])},first.units[0]))
  assert.throws(()=>prepare(ix,{...first,placements:first.placements.map(([k,x,y,z])=>[k,x-1,y,z])},first.units[0]))
  total.negativeChecks+=3
}
assert.deepEqual([total.fixtures,total.articles,total.renderChecks],[321,504,454])
writeFileSync(output,JSON.stringify(total,null,2)+'\n',{flag:'wx'})
console.log(JSON.stringify(total))
