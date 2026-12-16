// node --test tests/test_linyi_warehouse_teaching.mjs
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { teachingFixture } from './fixtures/linyi_public/teaching.mjs'
import { join } from 'node:path'
import { bundle, geometryVersion, reference } from '../experiments/linyi_warehouse/teaching.mjs'
import { moduleFromText, nodeEngine, replace, root, sha, sources, title } from '../experiments/linyi_warehouse/teaching-source.mjs'
import { bodiesFor } from '../experiments/linyi_warehouse/teaching-checks.mjs'

const source = sources()
const engine = await nodeEngine(source)
const {fromArchive,data}=teachingFixture()
const { shift, dir, building } = data

// Re-run the frozen six regression tests and optional PLE byte-parity test with
// the new scheduler, without writing a second source tree or setting global env.
const prior = readFileSync(join(root,'tests/test_linyi_automation_engine.mjs'), 'utf8')
assert.equal(sha(prior), 'bc572c3bb0f333aaa7155c7238cff113284b0170d83c89e84a01ab812601671f')
const originalTests = prior.slice(prior.indexOf('const before='))
const suite = await moduleFromText(`export default function(test,assert,readFileSync,join,simulate,input,native){
  ${replace(originalTests, 'const native=process.env.LY_AUTOMATION_NATIVE', '')}
}`)
suite.default(test,assert,readFileSync,join,engine.simulate,shift,dir)

test('only the approved geometry can be paired with each PLE project', () => {
  const binding = fromArchive ? data.log : {
    geometry_version:data.proof.geometry,model_sha256:data.proof.model
  }
  assert.equal(geometryVersion(binding), data.proof.geometry)
  assert.throws(() => geometryVersion({...binding,geometry_version:'unknown'}), /unknown geometry/)
  assert.throws(() => geometryVersion({...binding,model_sha256:'00'}), /model identity/)
  assert.throws(() => reference('../old'), assert.AssertionError)
  assert.throws(() => replace('x x','x','y'), /anchor count/)
})

test('feed and pack centre references remain distinct when the feeder is offset', () => {
  const g = structuredClone(shift.geom)
  g.feed[1] -= 37
  const u = {article:[451,371,261]}
  assert.deepEqual(engine.carton(g,u,0,true), [9714.5,20537.5,610])
  assert.deepEqual(engine.carton(g,u,0,false), [12314.5,20574.5,610])
  assert.deepEqual(engine.carton(g,u,3,true), [10085.5,20988.5,610])
  assert.deepEqual(engine.carton(g,u,4,false), [12314.5,20574.5,871])
})

test('odd box gauge preserves source, vacuum, deposited carton, film and print positions', () => {
  const s = structuredClone(shift), lot = s.lots[0]
  Object.assign(lot, {article:[451,371,261], pieces:4, tiers:1, envelope:[1000,1200,411]})
  const result = engine.simulate(s, 'NORMAL')
  const play = new engine.Playback(s, result, building.plan)
  const grip = result.couplings.find(row => row[0] === lot.id+'#0')
  const [, ,start,end] = grip
  const before = play.positions(start-.01), contact = play.positions(start)
  const box = lot.id+'#0'
  assert.deepEqual(before.get(box), [10085.5,21025.5,610])
  assert.deepEqual(contact.get(box), before.get(box))
  assert.deepEqual(contact.get('GRIP'), [10085.5,21025.5,871])
  assert.deepEqual(play.positions(end).get(box), [12314.5,20574.5,610])
  const press = result.legs.find(row => row[9] === 'PRINT_PRESS' && row[10] === lot.id)
  const target = [16014.5,20349,740.5]
  assert.deepEqual(press.slice(3,6), target)
  assert.deepEqual(press.slice(6,9), target)
  const bodies = bodiesFor(engine, s, building)
  try {
    for (const t of [press[1]+1,press[2]+1,press[1]+1]) {
      const positions = play.positions(t)
      assert.deepEqual(positions.get('tag'+lot.id), target)
      bodies.draw(positions, t, false)
      const part = bodies.inspect(/^S001\.1#0$/)[0]
      const front = [part.center[0],part.center[1]-part.size[1]/2,part.center[2]]
      target.forEach((v,i) => assert.ok(Math.abs(v - front[i]) < .02))
    }
    const film = result.legs.find(row => row[9] === 'FILM_UP' && row[10] === lot.id)
    const at = film[1]+12, p = play.positions(at)
    const anchor = p.get('WEB'), angle = p.rotation.get('WEB'), span = p.stretch.get('WEB')[0] * 100
    assert.ok([...anchor, angle, span].every(Number.isFinite) && span > 0)
    assert.deepEqual(p, play.positions(at))
  } finally {
    bodies.dispose()
  }
})

test('sub-millimetre centroid correction and off-grid rejection', () => {
  const s = structuredClone(shift), tr = s.trips[0], u = s.lots[0]
  Object.assign(u, {article:[451,371,261],pieces:1,gross:10,net:10,place:[s.geom.dock[tr.bay],-2000,0]})
  const plan = engine.manifest(s, {...tr,units:[0]})
  assert.deepEqual(plan.center, [-185.5,2225.5,280.5])
  u.article[1] = 371.5
  assert.throws(() => engine.simulate(s,'NORMAL'), /半毫米网格/)
})

test('offline bundle is reproducible, self-contained and carries the teaching disclaimer', async () => {
  const html = await bundle(data, source)
  assert.equal(sha(html), sha(await bundle(data, sources())))
  assert.ok(html.includes(title) && html.includes("connect-src 'none'"))
  assert.ok(html.includes('教学构造数据') && html.includes('压头标高'))
  assert.doesNotMatch(html, /<script\b[^>]*\bsrc=|<link\b[^>]*\bhref=/i)
  assert.ok(!html.includes('LY_Audit_') && !html.includes('private_output'))
})
