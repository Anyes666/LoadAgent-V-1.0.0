import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fixtures, rebuild } from '../experiments/linyi_demo/build.mjs'
import { bodiesFor } from '../experiments/linyi_warehouse/teaching-checks.mjs'
import { nodeEngine, sha } from '../experiments/linyi_warehouse/teaching-source.mjs'

test('the released PLE project embeds the same synthetic scene as the browser', () => {
  const {shift, proof} = fixtures()
  const project = readFileSync(new URL('../experiments/linyi_demo/anylogic/LinyiAutomatedHub.alp', import.meta.url))
  assert.equal(sha(project), '40a340ddf85e27d7a4826be8465eda2921173f4d78357fd48dabdeefa00b67f2')
  assert.notEqual(sha(project), proof.model)
  assert.notEqual(proof.fingerprint, proof.auditInput)
  assert.ok(project.includes('String payload=' + JSON.stringify(JSON.stringify(shift)) + ';'))
  const stops = shift.network.flatMap(line => line.candidate_stops)
  assert.equal(stops.find(s => s.id === 'L06-P02').label, '东胜二站')
  assert.ok(shift.orders.every(o => /^S\d{3}$/.test(o.id) && o.freightFen === null))
  assert.ok(shift.trips.every(t => /^V\d{2}$/.test(t.vehicle) && t.quoteFen === null && t.reportedFen === null))
})

test('the offline page distinguishes released input from archived PLE evidence', async () => {
  const {html, report} = await rebuild()
  const {proof} = fixtures()
  assert.equal(report.native_runs, 0)
  assert.equal(report.browser_checked, false)
  assert.equal(report.enterprise_runs, 0)
  assert.equal(report.html.sha256, sha(html))
  // Verify the actual download, independently of a successful in-memory build.
  const download = readFileSync(new URL('../experiments/linyi_demo/offline/设备交接三维联调.html', import.meta.url))
  assert.equal(sha(download), 'e8c6f2f4c0ff252a325449111c248f8c630eb9eec1eea6480ba00a2a9a11c4fc')
  if (report.node === 'v24.18.0' && report.vite === '8.2.0' && process.platform === 'win32') {
    assert.equal(report.html.sha256, sha(download))
  }
  assert.match(html, /connect-src 'none'/)
  assert.doesNotMatch(html, /<script\b[^>]*\bsrc=|<link\b[^>]*\bhref=/i)
  for (const value of [proof.fingerprint, proof.auditInput, proof.model, '历史工程', '本版输入', '东胜二站']) {
    assert.ok(html.includes(value), value)
  }
  assert.deepEqual(Object.keys(report.cases), Object.keys(proof.digests))
  for (const [id, row] of Object.entries(report.cases)) {
    assert.equal(row.sha256, proof.digests[id], id)
    assert.ok(html.includes(row.sha256))
  }
  assert.equal(Object.values(report.cases).reduce((n, row) => n + row.legs, 0), 93564)
  assert.equal(report.cases.NORMAL.signed, 40)
  assert.equal(report.cases.SAFETY.signed, 24)
})

test('the CPU matrices preserve half-millimetre label contact across all nine scenarios', async () => {
  const {shift, building} = fixtures()
  const engine = await nodeEngine()
  assert.throws(() => engine.simulate({...shift, realRelease:true}, 'NORMAL'), /只允许教学构造班次/)
  const bodies = bodiesFor(engine, shift, building)
  let count = 0
  try {
    for (const {id} of shift.cases) {
      const answer = engine.simulate(shift, id)
      const play = new engine.Playback(shift, answer, building.plan)
      const presses = answer.legs.filter(r => r[9] === 'PRINT_PRESS' && !Number.isInteger(r[8]))
      assert.ok(presses.length > 0, id)
      for (const row of presses) {
        const time = (row[1] + row[2]) / 2
        const cartonKey = row[10] + '#0'
        bodies.draw(play.positions(time), time, false)
        const parts = bodies.inspect({test:key => key === 'LABEL' || key === cartonKey})
        const head = parts.find(p => p.key === 'LABEL')
        const carton = parts.find(p => p.key === cartonKey)
        const [x, y, z] = carton.center
        const face = [x, y - carton.size[1] / 2, z]
        for (const pos of [head.origin, face]) {
          pos.forEach((v, i) => assert.ok(Math.abs(v - row[6+i]) < 0.02, id + ' ' + cartonKey))
        }
        count++
      }
    }
    assert.equal(count, 71)
  } finally {
    bodies.dispose()
  }
})
