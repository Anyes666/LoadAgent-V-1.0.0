import test from 'node:test'
import assert from 'node:assert/strict'
import {atSecond,camera,cab,dock,road} from '../src/linyiOperations/rig/geometry.ts'

const bottom = {id:'A.1',carrier:'PALLET',mm:[1200,1000,1100],pos:[8250,725,0],
  pieces:6,grossG:500000,loadStart:10,loadEnd:52}
const upper = {...bottom,id:'A.2',pos:[8250,725,1350],frame:'BEAM',
  frameStart:54,frameEnd:174,loadStart:190,loadEnd:232}
const bag = {...bottom,id:'B.1',carrier:'BAG',mm:[1700,1550,1440],pos:[6400,450,0],
  frame:'PARTITION',frameStart:235,frameEnd:310,loadStart:335,loadEnd:377}
const items=[bottom,upper,bag]
const show=t=>atSecond(2450,items,t)
const phases=t=>show(t).map(u=>[u.fitting,u.cargo])

test('Left-closed operation windows, position/present gaps and reverse seek',()=>{
  const hidden=['hidden','hidden']
  assert.deepEqual(phases(9),[hidden,hidden,hidden])
  assert.deepEqual(phases(10)[0],['hidden','target'])
  assert.deepEqual(phases(52),[['hidden','placed'],hidden,hidden])
  assert.deepEqual(phases(54)[1],['target','hidden'])
  assert.deepEqual(phases(173.999)[1],['target','hidden'])
  assert.deepEqual(phases(174)[1],['placed','hidden'])
  assert.deepEqual(phases(190)[1],['placed','target'])
  assert.deepEqual(phases(232)[1],['placed','placed'])
  assert.deepEqual(phases(235)[2],['target','hidden'])
  assert.deepEqual(phases(310)[2],['placed','hidden'])
  assert.deepEqual(phases(335)[2],['placed','target'])
  assert.deepEqual(phases(377)[2],['placed','placed'])
  assert.deepEqual(phases(9),[hidden,hidden,hidden])
  assert.deepEqual(atSecond(2450,[],0),[])
})

test('Beam and partition envelopes in mm, half-mm centre and both 50 mm gaps',()=>{
  const [,high,after]=show(377)
  assert.deepEqual(high.frame,{pos:[8250,725,1250],mm:[1200,1000,100]})
  assert.equal(high.frame.pos[2]+high.frame.mm[2],high.unit.pos[2])
  assert.deepEqual(after.frame,{pos:[8150,525,0],mm:[50,1400,1600]})
  assert.equal(after.frame.pos[0]-after.unit.pos[0]-after.unit.mm[0],50)
  assert.equal(high.unit.pos[0]-after.frame.pos[0]-after.frame.mm[0],50)
  assert.equal(atSecond(2451,items,377)[2].frame.pos[1],525.5)
})

test('No floating upper load when support or timestamps are missing',()=>{
  for (const altered of [
    [upper],[bottom,{...upper,frameEnd:undefined}],[bottom,{...upper,frame:undefined}],
    [bottom,{...upper,pos:[8251,725,1350]}],[bottom,{...upper,pos:[8250,725,1351]}],
    [{...bottom,mm:[1200,1000,1101]},upper],[{...bottom,loadEnd:999},upper],
  ]) assert.equal(atSecond(2450,altered,377).at(-1).cargo,'hidden')
})

test('Orthographic camera fits all vehicle sizes, dock and cab in each view',()=>{
  for (const view of ['space','side','top']) {
    for (const l of [6800,9600,13750,17500]) {
      const w=2450,h=3000
      const {viewBox,point,plane}=camera(l,w,h,view)
      const [left,top,width,height]=viewBox.split(' ').map(Number)
      for (const x of [-dock,l+cab]) for (const y of [-160,w+250]) for(const z of [road,h]) {
        const [a,b]=point(x,y,z)
        assert.ok(a>=left && b>=top && a<=left+width && b<=top+height)
        for (const face of ['front','end','top']) {
          const [a,b,c,d,e,f]=plane(x,y,z,face).slice(7,-1).split(' ').map(Number)
          const projected=[a*70+c*130+e,b*70+d*130+f]
          const expected=face==='top' ? point(x+70,y-130,z)
            : face==='end' ? point(x,y-70,z-130) : point(x+70,y,z-130)
          projected.forEach((v,i)=>assert.ok(Math.abs(v-expected[i])<1e-8))
        }
      }
      if (view==='top') assert.deepEqual(point(525,740,0),point(525,740,1350))
      if (view==='side') assert.deepEqual(point(525,0,1350),point(525,740,1350))
    }
  }
})
