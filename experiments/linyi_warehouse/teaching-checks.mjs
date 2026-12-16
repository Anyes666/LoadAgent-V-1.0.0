// Keep the original cross-engine assertions and WebGL matrix probes under hash.
// Node drives Bodies directly. No browser, GPU, or native rerun is implied.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { moduleFromText, replace, root, sha } from './teaching-source.mjs'

export const checks = {
  'crosscheck.mjs':'26245a58af53a179c1665075d2c774553c4d0e20b69e84d7164d440c7d3f4d7b',
  'mesh_checks.js':'9e0c044360e930a7d622f608905f4e10baa77c462db5c5c04d3b8548efe23612',
}
const read = file => JSON.parse(readFileSync(file, 'utf8'))

function frozen(name) {
  const raw = readFileSync(join(root, 'experiments/linyi_automation', name))
  assert.equal(sha(raw), checks[name], name)
  return raw.toString('utf8')
}

function between(text, start, end) {
  const a = text.indexOf(start), b = text.indexOf(end)
  assert.ok(a >= 0 && b > a && text.lastIndexOf(start) === a && text.lastIndexOf(end) === b, start)
  return text.slice(a, b)
}

export async function crosscheck(data, engine) {
  // Audit is the single source here. Keep the double TypeScript execution and every
  // PLE/TS/Python comparison. There is no AuditAgain or film experiment to compare.
  let code = between(frozen('crosscheck.mjs'), 'const ledgers=', 'if(output)writeFileSync')
  code = replace(code, "  equal(readFileSync(join(dir,id+'.json')),readFileSync(join(repeat.dir,id+'.json')))", '')
  code = replace(code, between(code, "equal(readFileSync(join(dir,'clock.json'))", 'let maxMm='), '')
  code = replace(code, "for(const key of Object.keys(runs).filter(k=>k!=='AuditAgain')){", "for(const key of ['Audit']){")
  code = replace(code, 'const run=batch(runs[key])', 'const run={dir,log}')
  // Include all nine material boundary sweeps, keeping the native pose comparison on NORMAL.
  code = replace(code, "const play=new Playback(shift,answers.get('NORMAL'),building.plan)",
    'for(const answer of answers.values()){\nconst play=new Playback(shift,answer,building.plan)')
  code = replace(code, 'const result={status:', '}\nconst result={status:')
  assert.ok(!code.includes('repeat.'))
  const wrapper = `export default async function({shift,dir,proof,building,review,log},
    {simulate,Playback,summary,waiting,manifest,diff,fingerprint,samples},assert,readFileSync,read,join){
    const original=JSON.stringify(shift)
    ${code}
    return {result,answers}
  }`
  const runner = (await moduleFromText(wrapper)).default
  const { result, answers } = await runner(data, engine, assert, readFileSync, read, join)
  const totals = {couplings:0, drives:0, half_mm_legs:0, half_mm_presses:0}
  for (const [id, answer] of answers) {
    const half = answer.legs.filter(row => row.slice(3,9).some(v => !Number.isInteger(v)))
    assert.ok(half.length && half.every(row => row[0] === 'LABEL' &&
      row.slice(3,9).every(v => Number.isSafeInteger(v * 2))), id)
    const values = {couplings:answer.couplings.length, drives:answer.drives.length,
      half_mm_legs:half.length, half_mm_presses:half.filter(row => row[9] === 'PRINT_PRESS').length}
    Object.assign(result.cases[id], values)
    for (const k in totals) totals[k] += values[k]
  }
  Object.assign(result.counts, totals)
  result.scope = 'Nine complete PLE ledgers vs two TypeScript simulations per case and independent Python accounting. Native display probes cover NORMAL only.'
  return { result, normal:answers.get('NORMAL') }
}

export function bodiesFor(engine, shift, building) {
  // Only the procedural surface textures require a DOM. Keep all geometry and
  // Float32 instance matrices, including the original mesh.inspect read-back.
  assert.equal(typeof globalThis.document, 'undefined')
  const noop = () => {}
  const context = {fillRect:noop, fillText:noop, strokeRect:noop, beginPath:noop, moveTo:noop,
    lineTo:noop, fill:noop, createRadialGradient:() => ({addColorStop:noop})}
  globalThis.document = {createElement(tag) {
    assert.equal(tag, 'canvas')
    return {getContext(type) {assert.equal(type, '2d'); return context}}
  }}
  try {
    return new engine.Bodies(new engine.Scene(), shift, building)
  } finally {
    delete globalThis.document
  }
}

export async function matrices({dir, shift, building}, engine, normal) {
  let code = frozen('mesh_checks.js')
  code = replace(code, 'async ({contacts,', 'export default async (sample,{contacts,')
  code = replace(code, between(code, '  const c=document.querySelector', '  const requests=new Map()'), '')
  code = replace(code, between(code, '    set.call(slider,t)', '    const groupsHere=new Map()'),
    '    const rows=sample(t,keys)\n')
  const params = {geometry:shift.geom, trips:shift.trips}
  for (const name of ['contacts', 'actuators', 'supports', 'magazines', 'finishing']) {
    params[name] = read(join(dir, (name === 'contacts' ? 'contact' : name) + '.json'))
    assert.ok(params[name].length > 0)
  }
  const check = (await moduleFromText(code)).default
  const play = new engine.Playback(shift, normal, building.plan)
  const bodies = bodiesFor(engine, shift, building)
  function sample(t, keys) {
    bodies.draw(play.positions(t), t, false)
    return bodies.inspect({test:key => keys.has(key)})
  }
  try {
    const report = await check(sample, params)
    delete report.elapsed_seconds
    delete report.carrier_examples
    assert.equal(report.material_device_pairs * 5, params.contacts.length)
    assert.equal(report.distinct_gantry_pallets, shift.lots.length)
    assert.equal(report.finishing, params.finishing.length)
    assert.equal(report.magazine_pallets, params.magazines.reduce((n,r) => n + r[4].length, 0))
    assert.equal(report.jack_parts, params.supports.reduce((n,r) => n + r[3].filter(d => d[1]).length, 0))
    assert.equal(Object.values(report.actuators).reduce((a,b) => a+b, 0), params.actuators.length)
    assert.ok(report.max_mm < .02 && report.max_rad < 1e-5)
    const presses = normal.legs.filter(r => r[9] === 'PRINT_PRESS')
    const half = []
    for (const row of presses) {
      const a = row[1], b = row[2], id = row[10]
      const lot = shift.lots.find(u => u.id === id)
      const [d,w,h] = lot.article
      const expected = [shift.geom.wrap[0] - (Math.floor(1000/w)-1)*w/2,
        shift.geom.wrap[1] - Math.floor(1200/d)*d/2, shift.geom.conveyor + 150 + h/2]
      const keys = new Set(['LABEL', 'tag'+id, id+'#0'])
      for (const stamp of [(a+b)/2, b, b+1]) {
        const rows = sample(stamp, keys)
        const carton = rows.find(p => p.key === id+'#0')
        const front = [carton.center[0],carton.center[1]-carton.size[1]/2,carton.center[2]]
        const centers = [front, rows.find(p => p.key === 'tag'+id).origin]
        if (stamp <= b) centers.push(rows.find(p => p.key === 'LABEL').origin)
        centers.forEach(pos => pos.forEach((v,i) => assert.ok(Math.abs(v-expected[i]) < .02, id)))
      }
      if (h % 2) half.push({lot:id, press_s:(a+b)/2, height_mm:expected[2]})
    }
    assert.equal(presses.length, shift.lots.filter(u => !u.full).length)
    assert.ok(half.length)
    return {scope:'NORMAL, Three.js CPU instanced matrices. No browser or GPU rendering.',
      ...report, first_carton_checks:presses.length*3, half_mm_labels:half}
  } finally {
    bodies.dispose()
  }
}
