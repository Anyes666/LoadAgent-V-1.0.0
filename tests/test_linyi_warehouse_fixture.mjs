// Node 24. Synthetic grids only, without a browser, source tickets or an active service.
import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {register} from 'node:module'
import {Box3, Group, InstancedMesh, Matrix4, Vector3} from 'three'
import {layout,pose} from '../src/linyiWarehouse/fixture/motion.ts'

register('./ts_resolver.mjs',import.meta.url)
const {Parts} = await import('../src/linyiWarehouse/fixture/parts.ts')
const {article,spreader} = await import('../src/linyiWarehouse/fixture/articles.ts')
const {platform} = await import('../src/linyiWarehouse/fixture/deck.ts')
const {workcell} = await import('../src/linyiWarehouse/fixture/workcell.ts')
const {framing} = await import('../src/linyiWarehouse/fixture/viewport.ts')
const {carriers} = JSON.parse(readFileSync(new URL('../experiments/linyi_warehouse/carriers.json',import.meta.url),'utf8'))
const cases = [
  ['BAG',[280,196,130],7,4], // deliberately incomplete last row
  ['DRUM',[625,625,965],4,2], // edge clearance exactly used
  ['LONG',[2700,150,150],6,3],
  ['PANEL',[2400,1200,120],1,1],
  ['COIL',[750,300,750],1,1],
  ['ODD',[1100,800,1000],1,1],
]
const stages = ['FORM_SETUP','FORM_PICK','FORM_FIX','FORM_TRANSFER']
function sample([carrier,articleMm,pieces,gridCols]) {
  const spec = carriers[carrier]
  const [l,w,h] = articleMm
  const [L,W,H] = spec.deck_mm
  const g = spec.gap_mm
  const gridPitchMm = [l+g,w+g]
  const gridOriginMm = [Math.floor((L-Math.ceil(pieces/gridCols)*(l+g)+g)/2),
    Math.floor((W-gridCols*(w+g)+g)/2)]
  const {setup,transfer,per_piece} = spec.seconds
  const unit = {
    id:'SYNTHETIC.'+carrier,carrier,pieces,articleMm,mm:[L,W,H+h+spec.cap_mm],
    gridCols,gridOriginMm,gridPitchMm,grossG:spec.tare_g+pieces*10000,
    times:{FORM_SETUP:Math.floor(2*setup/3),FORM_PICK:per_piece*pieces,
      FORM_FIX:setup-Math.floor(2*setup/3),FORM_TRANSFER:transfer},
  }
  return {unit,p:layout(unit,spec),spec}
}
function near(a,b,eps=1e-8) {
  assert.ok(Math.abs(a-b)<eps, a+' differs from '+b)
}
function same(a,b,eps) {
  for (const axis of ['x','y','z']) near(a[axis],b[axis],eps)
}
function continuous(a,b) {
  same(a.tool,b.tool)
  same(a.trolley,b.trolley)
  same(a.carrier,b.carrier)
  near(a.closed,b.closed)
  near(a.fixed,b.fixed)
  near(a.locator,b.locator)
  a.articles.forEach(({point},i) => same(point,b.articles[i].point))
}
// Compute exact per-instance transformed bounds, not a bounding sphere of the
// batched mesh. This tests the actual Three.js construction and local axes.
function instances(node,filter = () => true) {
  node.updateWorldMatrix(true,true)
  const boxes = []
  node.traverseVisible(mesh => {
    if (!(mesh instanceof InstancedMesh) || !filter(mesh)) return
    mesh.geometry.computeBoundingBox()
    for (let i=0; i<mesh.count; i++) {
      const m = new Matrix4()
      mesh.getMatrixAt(i,m)
      m.premultiply(mesh.matrixWorld)
      if (mesh.geometry.type === 'CylinderGeometry') {
        // A wheel's rotated bounding cube dips through the track even when
        // every tyre vertex is clear. Measure transformed vertices directly.
        const box = new Box3(), v = new Vector3(), vertices = mesh.geometry.attributes.position
        for (let j=0;j<vertices.count;j++) box.expandByPoint(v.fromBufferAttribute(vertices,j).applyMatrix4(m))
        boxes.push(box)
      } else boxes.push(mesh.geometry.boundingBox.clone().applyMatrix4(m))
    }
  })
  return boxes
}
function bounds(node,filter) {
  return instances(node,filter).reduce((box,v)=>box.union(v),new Box3())
}
function overlaps(a,b,axes=['x','y','z']) {
  return axes.every(k => Math.min(a.max[k],b.max[k])-Math.max(a.min[k],b.min[k])>1e-6)
}

for (const fixture of cases) {
  const {unit,p,spec} = sample(fixture)
  test(p.kind+' · mm, row order, rendered article, underside and finished fixture bounds',() => {
    const parts = new Parts(), root = new Group()
    const item = article(parts,root,p,0)
    const {node,jaws} = spreader(parts,root,p)
    const target = platform(parts,root,p,false)
    parts.bake()
    target.tighten(1)
    const box = bounds(item,mesh => mesh.parent === item)
    const dimensions = [box.max.x-box.min.x,box.max.z-box.min.z,box.max.y-box.min.y]
    dimensions.forEach((v,i) => near(v*1000,unit.articleMm[i],.001))
    near(box.min.y,0,1e-6)
    near(bounds(item).min.y,-p.shoe,1e-6)
    near(bounds(node).min.y,p.latch/2,1e-6)
    for (const jaw of jaws) near(bounds(jaw).min.y,p.latch/2,1e-6)
    const finished = bounds(target.base)
    near(finished.max.x-finished.min.x,p.length,1e-6)
    near(finished.max.z-finished.min.z,p.width,1e-6)
    near(finished.min.y,p.rest,1e-6)
    near(finished.max.y,p.rest+p.height,1e-6)
    const base = instances(target.base,mesh=>mesh.parent===target.base)
    const skin = base.find(box=>Math.abs(box.max.y-(p.deck-p.shoe))<1e-6)
    assert.ok(skin)
    p.stations.forEach(({from,to},i) => {
      near((to.x+(p.length-p.l)/2)*1000,unit.gridOriginMm[0]+Math.floor(i/unit.gridCols)*unit.gridPitchMm[0])
      near((to.z+(p.width-p.w)/2)*1000,unit.gridOriginMm[1]+i%unit.gridCols*unit.gridPitchMm[1])
      near(from.x-to.x,p.sourceX)
      near(from.z-to.z,p.sourceZ)
      near(to.y,p.rest+spec.deck_mm[2]/1000)
      item.position.copy(to)
      const shoes = bounds(item.getObjectByName('shoes'))
      near(shoes.min.y,skin.max.y,1e-6)
      for (const k of ['x','z']) {
        assert.ok(shoes.min[k]>skin.min[k] && shoes.max[k]<skin.max[k])
      }
    })
    // The open hooks clear both their own lips and an adjacent package's lugs.
    assert.ok(p.open > p.lug)
    assert.ok(2*p.lug+p.open+p.jaw < spec.gap_mm/1000)
    const fence = p.kind === 'BAG' ? .026 : p.kind === 'DRUM' ? .015 : 0
    assert.ok(p.lug+p.open+p.jaw+fence < spec.edge_mm/1000)
  })

  test(p.kind+' · seek, per-piece handoff and uninterrupted support at all stages',() => {
    const model = workcell(p)
    for (let i=1; i<stages.length; i++) continuous(pose(p,stages[i-1],1),pose(p,stages[i],0))
    for (let i=1; i<unit.pieces; i++) {
      continuous(pose(p,'FORM_PICK',(i-1e-8)/unit.pieces),pose(p,'FORM_PICK',(i+1e-8)/unit.pieces))
    }
    for (let i=0; i<unit.pieces; i++) {
      const mid = pose(p,'FORM_PICK',(i+.46)/unit.pieces)
      assert.equal(mid.index,i)
      assert.equal(mid.articles[i].support,'shoes')
      assert.equal(mid.articles.filter(a=>a.support==='deck').length,i)
      for (const t of [.12,.19,.34,.58,.73,.8,.9]) {
        continuous(pose(p,'FORM_PICK',(i+t-1e-8)/unit.pieces),pose(p,'FORM_PICK',(i+t+1e-8)/unit.pieces))
      }
    }
    for (const stage of stages) {
      const count = stage === 'FORM_PICK' ? unit.pieces*200 : 200
      for (let k=0; k<=count; k++) {
        const q = pose(p,stage,k/count)
        if (k%50===0) {
          model.update(q)
          assert.ok(Number.isFinite(bounds(model.root).max.y))
        }
        assert.ok(q.trolley.y <= q.carrier.y+p.slot+1e-9)
        if (q.support === 'forks') {
          near(q.trolley.y,q.carrier.y+p.slot)
          near(q.trolley.z,q.carrier.z)
          near(q.locator,0)
          near(q.fixed,1)
        } else {
          near(q.carrier.y,p.rest)
          near(q.carrier.z,q.support === 'receiver' ? p.move : 0)
        }
        for (const [i,a] of q.articles.entries()) {
          const {from,to} = p.stations[i]
          if (a.support === 'feed') same(a.point,from)
          else if (a.support === 'deck') same(a.point,{x:to.x,y:q.carrier.y+p.base,z:to.z+q.carrier.z})
          else {
            same(a.point,q.tool)
            near(q.closed,1)
            if (Math.hypot(a.point.x-from.x,a.point.z-from.z)>1e-9 &&
                Math.hypot(a.point.x-to.x,a.point.z-to.z)>1e-9) {
              assert.ok(a.point.y-p.shoe>p.rest+p.height)
            }
          }
          for (const b of q.articles.slice(i+1)) {
            assert.ok(Math.abs(a.point.x-b.point.x)>=p.l-1e-9 ||
              Math.abs(a.point.z-b.point.z)>=p.w-1e-9 ||
              Math.abs(a.point.y-b.point.y)>=p.h+p.shoe-1e-9)
          }
        }
      }
    }
    const end = pose(p,'FORM_TRANSFER',1)
    assert.ok(end.carrier.z>p.width)
    assert.ok(end.articles.every(a=>a.support==='deck'))
    assert.deepEqual(pose(p,'FORM_TRANSFER',2),end)
    assert.deepEqual(pose(p,'FORM_PICK',NaN),pose(p,'FORM_PICK',0))
  })

  test(p.kind+' · receiver pads, longitudinal channels, fork clearance and return',() => {
    const model = workcell(p)
    const find = name => model.root.getObjectByName(name)
    const carrier = find('carrier'), cart = find('shuttle'), forks = find('forks')
    const at = t => pose(p,'FORM_TRANSFER',t)
    for (const t of [.15,.21,.23,.32,.62,.72,.76,.82,.98]) continuous(at(t-1e-8),at(t+1e-8))
    const end = at(1)
    same(end.trolley,at(0).trolley)
    same(end.carrier,{x:0,y:p.rest,z:p.move})
    assert.equal(at(.71).support,'forks')
    assert.equal(at(.72).support,'receiver')
    assert.ok(at(.61).carrier.z-at(.60).carrier.z > at(.62).carrier.z-at(.61).carrier.z)
    model.update(end)
    const stands = instances(find('receiver'))
    const pads = stands.filter(b=>Math.abs(b.max.y-p.rest)<1e-6)
    const floor = instances(carrier,m=>m.parent===carrier)
    const runners = floor.filter(b=>Math.abs(b.min.y-p.rest)<1e-6)
    assert.equal(pads.length,6)
    assert.equal(runners.length,9)
    for (const b of pads) {
      assert.ok(runners.some(r=>overlaps(r,b,['x','z']) && Math.abs(r.min.y-b.max.y)<1e-6))
    }
    for (const sign of [-1,1]) {
      const mid = p.move+sign*.26*p.width
      const channel = new Box3(new Vector3(-p.length,p.rest,mid-.095*p.width),
        new Vector3(p.length,p.rest+p.slot,mid+.095*p.width))
      assert.ok([...floor,...stands].every(b=>!overlaps(channel,b)))
    }
    const parked = bounds(cart)
    assert.ok(parked.min.z>p.width/2 && parked.max.z<p.move-p.width/2)
    const frameParts = instances(cart,m=>m.parent===cart && m.geometry.type==='BoxGeometry')
    const standsAtOrigin = model.root.getObjectsByProperty('name','assembly-stand').flatMap(s=>instances(s))
    for (let i=0;i<=100;i++) {
      const t=i/100, q=at(t)
      model.update(q)
      const moving = instances(forks)
      const underside = instances(carrier,m=>m.parent===carrier)
      const machine = instances(cart)
      for (const b of machine) {
        assert.ok(!underside.some(r=>overlaps(b,r)))
        assert.ok(!stands.some(r=>overlaps(b,r)) && !standsAtOrigin.some(r=>overlaps(b,r)))
      }
      if (i===100) {
        const tyres = machine.filter(b=>b.min.y<.011)
        assert.equal(tyres.length,4)
        for (const tyre of tyres) {
          assert.ok(tyre.min.y>=.01-1e-6)
          assert.ok(!frameParts.some(r=>overlaps(tyre,r)))
        }
      }
      if (q.support==='forks') {
        const top = moving.filter(b=>Math.abs(b.max.y-q.trolley.y)<1e-6)
        assert.equal(top.length,p.forkXs.length)
        for (const b of top) {
          assert.ok(underside.some(r=>overlaps(b,r,['x','z']) && Math.abs(r.min.y-b.max.y)<1e-6))
        }
      }
      if (t>=.82) {
        same(q.carrier,end.carrier)
        near(q.trolley.y,p.rest+p.slot-.055)
        assert.ok(q.trolley.z<=p.move && q.trolley.z>=p.idleZ)
      }
      const frame = framing(p,q)
      for (const b of [bounds(cart),bounds(carrier)]) {
        for (const k of ['x','y','z']) {
          assert.ok(b.min[k]>=frame[k]-frame.size[k]/2-1e-6,'min '+k+'='+b.min[k]+' @ '+t)
          assert.ok(b.max[k]<=frame[k]+frame.size[k]/2+1e-6,'max '+k+'='+b.max[k]+' @ '+t)
        }
      }
    }
  })
}
