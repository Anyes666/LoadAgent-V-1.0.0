// Node 24. LY_GAUGE_TRACES may name a gzip of synthetic single-unit probes.
// The packaged four-case relay trace uses test cartons only. Cohort probes stay external.
import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { gunzipSync } from 'node:zlib'
import { build } from 'vite'
import { teachingFixture } from './fixtures/linyi_public/teaching.mjs'
import { bodiesFor } from '../experiments/linyi_warehouse/teaching-checks.mjs'
import { root, nodeEngine, options, sources, moduleFromText } from '../experiments/linyi_warehouse/teaching-source.mjs'

const source = sources()
const engine = await nodeEngine(source)
const {data} = teachingFixture()
const {shift, building} = data
const local = join(root,'tests/fixtures/linyi_warehouse/synthetic_gauges.jsonl.gz')
const traces = path => gunzipSync(readFileSync(path)).toString().trim().split('\n').map(line => JSON.parse(line))
const [first, second, incomplete, narrow] = traces(local)
const probes = process.env.LY_GAUGE_TRACES ? traces(process.env.LY_GAUGE_TRACES) : [first, second]

async function compile(name) {
  const entry = join(root,'src/linyiWarehouse/gauge', name)
  const built = await build({...options(source), build:{
    write:false, target:'es2022', minify:false, lib:{entry,formats:['es']},
  }})
  const files = [built].flat().flatMap(b => b.output)
  assert.equal(files.length,1)
  assert.equal(files[0].imports.length + files[0].dynamicImports.length,0)
  return files[0]
}
const {prepareGauge,gaugeFrame} = await moduleFromText((await compile('replay.ts')).code)
const load = trace => prepareGauge(shift, building, trace)

test('Gauge export builds with the same half-mm Vite overlay as the teaching view', async () => {
  const output = await compile('Gauge.tsx')
  assert.deepEqual(output.exports, ['Gauge'])
  assert.ok(output.code.includes('readComponents'))
})

test('incomplete, unsupported, mismatched, and discontinuous gauges fail closed', () => {
  assert.throws(() => load(incomplete), /未完成/)
  assert.throws(() => load(narrow), /吸盘超出/)
  assert.throws(() => prepareGauge(shift,{...building,plant:[]},first), /盖板/)
  for (const change of [
    t => t.release = true,
    t => t.sample.trip.box[0] = 9600,
    t => t.legs.find(r => r[9] === 'G_HOIST')[6] += .5,
    t => t.couplings.splice(1,1),
    t => t.couplings.find(c => c[6] === 'LOAD')[1] = 'F2',
    t => t.sample.lot.place[0] += .5,
  ]) {
    const altered = structuredClone(first)
    change(altered)
    assert.throws(() => load(altered))
  }
})

test('both bays preserve shot selection, all visible cargo poses and rewind', () => {
  const expected = {ASSEMBLE:'packing',ISSUE:'feed',TRANSFER:'bridge',LOAD:'inside',EXIT:'outbound'}
  for (const trace of probes) {
    const sim = load(trace)
    assert.equal(sim.shift.lots.length,1)
    assert.equal(sim.shift.trips.length,1)
    for (const [,stage,a,b] of trace.ops) {
      if (stage in expected) assert.equal(gaugeFrame(sim,(a+b)/2).mode.key, expected[stage])
    }
    const seen = new Set()
    for (const row of trace.legs) {
      const stamp = (row[1]+row[2])/2
      const frame = gaugeFrame(sim,stamp)
      const poses = sim.positions(stamp)
      assert.ok(poses.has('S001.1') || poses.has('S001.1/tray'))
      assert.equal([...poses.keys()].filter(k=>k.includes('#')).length, trace.sample.lot.pieces)
      if (frame.trackKey) assert.ok(poses.has(frame.trackKey))
      seen.add(frame.mode.key)
    }
    for (const name of ['print','packing','feed','wrapper','handoff','follow','tines','bridge',
      'landing','inside','outbound','dock','cycle','measure']) assert.ok(seen.has(name),name)
    const step = trace.legs.find(r => r[9] === 'PRINT_PRESS')
    const t = step[1] + .347, prior = sim.positions(t)
    sim.positions(trace.ends)
    sim.positions(0)
    assert.deepEqual(sim.positions(t), prior)
    assert.equal(gaugeFrame(sim,trace.ends).mode.key,'gate')
  }
})

test('matrix readback at native engagement, travel, print and release times', t => {
  let frames = 0, maxMm = 0, cartons = 0, labels = 0
  const close = (v, target) => {
    const gap = Math.abs(v-target)
    assert.ok(gap < .02, 'support or placement differs from native path')
    maxMm = Math.max(maxMm,gap)
  }
  const xyz = (a,b) => b.forEach((v,i) => close(a[i],v))
  for (const trace of probes) {
    const sim = load(trace)
    const bodies = bodiesFor(engine,sim.shift,building)
    const lot = sim.shift.lots[0]
    function read(time, keys) {
      frames++
      const frame = gaugeFrame(sim,time)
      bodies.draw(sim.positions(time), time, frame.section)
      return bodies.inspect({test:name=>keys.includes(name)})
    }
    try {
      for (const [actor,tool,a,b,,,kind] of trace.couplings) {
        if (kind === 'VACUUM') cartons++
        for (const stamp of [a, a+.23*(b-a), (a+b)/2, b-.001]) {
          const parts = read(stamp,[actor,tool])
          const load = parts.find(p => p.key === actor), device = parts.find(p => p.key === tool)
          xyz(load.origin,sim.at(actor,stamp))
          xyz(device.origin,sim.at(tool,stamp))
          if (kind === 'VACUUM') {
            const pads = parts.filter(p => p.key === tool && Math.abs(p.size[2]-16) < .02 && Math.abs(p.size[0]-59) < .02)
            assert.equal(pads.length,4)
            for (const pad of pads) {
              close(pad.center[2]-pad.size[2]/2,load.center[2]+load.size[2]/2)
              for (const i of [0,1]) assert.ok(Math.abs(pad.center[i]-load.center[i])+pad.size[i]/2<=load.size[i]/2+.02)
            }
          }
        }
      }
      const press = trace.legs.find(r => r[9] === 'PRINT_PRESS')
      for (const time of [press[1]+1,press[2]+1]) {
        const parts = read(time,[lot.id+'#0','tag'+lot.id])
        const firstBox = parts.find(p => p.key === lot.id+'#0')
        const tag = parts.find(p => p.key === 'tag'+lot.id)
        xyz(tag.origin,press.slice(3,6))
        xyz(tag.origin,[firstBox.center[0],firstBox.center[1]-firstBox.size[1]/2,firstBox.center[2]])
        labels++
      }
    } finally {
      bodies.dispose()
    }
  }
  t.diagnostic(JSON.stringify({probes:probes.length,frames,cartons,labels,maxMm}))
})
