import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { normalizePath, version } from 'vite'
import { nodeEngine, replace, root, sha, sources } from '../linyi_warehouse/teaching-source.mjs'
import { bundle, geometryVersion } from '../linyi_warehouse/teaching.mjs'

const input = 'a4fe67ee77e5a1f2842a07c3ae72099ec4eb9dc1cda55b3b39563b0509593f49'
const geometry = 'ce97d3a3e58f9556c85cb001f089b0f9574318ddf3d5762edde8f4a01a207892'
const reference = '957484724d2ea3401429c9d2b83422359d5cf947d1a518dfee2447c1923df256'
const file = '设备交接三维联调.html'

function checked(path, expected) {
  const raw = readFileSync(new URL(path, import.meta.url))
  assert.equal(sha(raw), expected, path + ' SHA-256')
  return JSON.parse(raw)
}

export function fixtures() {
  const shift = checked('../linyi_automation/scene.json', input)
  const building = checked('./geometry.json', geometry)
  const audit = checked('./audit.json', reference)
  geometryVersion({ geometry_version:audit.geometry, model_sha256:audit.model })
  assert.deepEqual([shift.source, shift.production, shift.realRelease, shift.optimization, shift.cases.length],
    ['SYNTHETIC_TRAINING', false, false, false, 9])
  assert.deepEqual(shift.cases.map(c => c.id), Object.keys(audit.digests))
  assert.ok(shift.trips.every(t => t.stop !== 'L06-P02'))
  return {shift, building, proof:{...audit, auditInput:audit.fingerprint, fingerprint:input}}
}

// Keep the historical engine unchanged. Label the earlier PLE evidence separately
// from the input distributed here, which renames one unused candidate stop.
function demoSources() {
  const source = sources()
  function patch(file, from, to) {
    const name = 'src/linyiAutomation/' + file
    const path = normalizePath(join(root, name))
    const code = replace(source.code.get(path), from, to)
    source.code.set(path, code)
    source.after[name] = sha(code)
  }
  patch('types.ts', 'export type Proof = {', 'export type Proof = {auditInput: string; ')
  patch('main.tsx', '账本与 AnyLogic 一致', '与历史账本一致')
  patch('main.tsx', '查看与 AnyLogic 的核对记录', '查看与历史 AnyLogic 账本的核对记录')
  patch('Records.tsx', '同一构造输入，由 AnyLogic 与浏览器各自计算。这里检查内部一致性。',
    '本版更名了一个未启用的候选站点。浏览器重算结果与历史 AnyLogic 账本逐项核对摘要。')
  patch('Records.tsx', 'AnyLogic 对照摘要', '历史 AnyLogic 摘要')
  patch('Records.tsx', '常规班次从原生三维图元回读', '历史常规班次从原生三维图元回读')
  patch('Records.tsx', '本地个人学习版 8.9.10', '历史核验 · AnyLogic 个人学习版 8.9.10')
  patch('Records.tsx', '<span>工程</span>', '<span>历史工程</span>')
  patch('Records.tsx', '<span>构造输入</span>',
    '<span>历史输入</span><code>{proof.auditInput}</code><span>本版输入</span>')
  return source
}

export async function rebuild() {
  const data = fixtures()
  const {shift, proof} = data
  const source = demoSources()
  const engine = await nodeEngine(source)
  const cases = {}
  for (const {id} of shift.cases) {
    const answer = engine.simulate(shift, id)
    assert.equal(answer.release, false)
    const digest = await engine.fingerprint(answer)
    assert.equal(digest, proof.digests[id], id + ' ledger SHA-256')
    cases[id] = {sha256:digest, legs:answer.legs.length, signed:engine.summary(answer).signed}
  }
  const html = await bundle(data, source)
  const report = {
    source:shift.source, input_sha256:input, building_sha256:geometry, geometry:proof.geometry,
    audit:{id:proof.audit, input_sha256:proof.auditInput, model_sha256:proof.model},
    native_runs:0, browser_checked:false, enterprise_runs:0, cases,
    node:process.version, vite:version, ui_sha256:sha(JSON.stringify(source.after)),
    html:{file, sha256:sha(html), bytes:Buffer.byteLength(html)},
  }
  return {html, report}
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const {html, report} = await rebuild()
  const parent = join(root, 'exports/linyi_demo')
  mkdirSync(parent, {recursive:true})
  const dir = mkdtempSync(join(parent, 'build-'))
  const output = join(dir, file)
  writeFileSync(output, html, {flag:'wx'})
  assert.equal(sha(readFileSync(output)), report.html.sha256)
  writeFileSync(join(dir, 'checks.json'), JSON.stringify(report, null, 2) + '\n', {flag:'wx'})
  console.log(output)
  console.log('9/9 情景与历史账本摘要一致。HTML SHA-256', report.html.sha256)
}
