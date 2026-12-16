// Frozen teaching UI, one overlay for the offline IIFE and the Node differential checks.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync, readdirSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build, normalizePath } from 'vite'

export const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
export const sha = value => createHash('sha256').update(value).digest('hex')
export const title = '设备联调 · 教学班次 · 半毫米坐标'
const ui = 'src/linyiAutomation/'
const frozen = '3273a7cc14f625e7b38de5bfd50e464b6000296a7e21e4c5312723db12099fa2'

export function replace(text, old, next, count = 1) {
  assert.equal(text.split(old).length - 1, count, 'anchor count: ' + old)
  return text.replaceAll(old, () => next)
}

export function correct(name, code) {
  // Floor remains essential for integer capacity, tier and row indices.
  const half = (expr, n = 1) => { code = replace(code, 'Math.floor(' + expr + '/2)', '(' + expr + '/2)', n) }
  if (name === 'simulate.ts') {
    half('(cols-1)*w')
    half('(rows-1)*d')
    half('u.article[0]')
    half('u.article[2]')
    code = replace(code, 'g.pack[1]+(Math.floor(j/cols)', '(source ? g.feed : g.pack)[1]+(Math.floor(j/cols)')
    code = replace(code, 'this.p = dest', `ensure([...this.p,...dest].every(v=>Number.isSafeInteger(2*v)), '轨迹偏离半毫米网格 '+this.key)
    this.p = dest`)
  }
  if (name === 'playback.ts') {
    half('w*(nx-1)')
    half('d*(ny-1)')
    half('(cols-1)*w', 2)
    half('(rows-1)*d', 2)
    half('u.article[2]')
  }
  if (name === 'facts.ts') {
    half('(nx-1)*w')
    half('(ny-1)*d')
  }
  if (name === 'Records.tsx') {
    for (const i of [0, 1, 2]) code = replace(code, 'plan.center[' + i + '].toFixed(0)', 'plan.center[' + i + '].toFixed(2)')
    code = replace(code, '同一构造输入，由', title + '。同一构造输入，由')
    code = replace(code, '<span>工程</span><code>{proof.model}</code>',
      '<span>机构版本</span><code>{proof.geometry}</code><span>工程</span><code>{proof.model}</code>')
  }
  if (name === 'types.ts') {
    code = replace(code, 'export type Proof = {', 'export type Proof = {geometry: string; ')
  }
  if (name === 'MotionPanel.tsx') {
    code = replace(code, "Math.round(n)+' mm'", "Number(n.toFixed(1))+' mm'")
    code = replace(code, "['压头行程',", "['压头标高',mm(head?.[2]??740)],['压头行程',")
  }
  if (name === 'Scene.tsx') {
    code = replace(code, '<h1>临沂自动化仓</h1><span>动态仓配仿真</span>',
      '<h1>设备联调</h1><span>教学班次 · 半毫米坐标</span>')
  }
  if (name === 'main.tsx') {
    code = replace(code, '固定车单 · 整票同车 · 模拟结果不作实车放行依据', '教学构造数据 · 固定车单 · 整票同车 · 模拟结果不作实车放行依据')
    code = replace(code, "saveFile('临沂仓配_", "saveFile('临沂教学联调_")
  }
  if (name === 'style.css') {
    code += `
@media(max-width:1080px){.heading span{display:flex;font-size:11px;padding:3px 5px}}
@media(min-width:881px) and (max-width:1080px){.heading{flex-direction:column;align-items:flex-start;gap:1px}.heading span{padding:0;background:none;border:none}}
.motion-values dl:has(>div:nth-child(4)){grid-template-columns:1fr 1fr}
`
  }
  return code
}

export function sources() {
  const names = [...readdirSync(join(root, ui)).map(n => ui + n), 'src/centre3d/contactShadow.ts'].sort()
  const files = new Map(names.map(n => [n, readFileSync(join(root, n))]))
  const before = Object.fromEntries(Array.from(files, ([n, bytes]) => [n, sha(bytes)]))
  assert.equal(sha(JSON.stringify(before)), frozen, 'frozen React/Three source changed')
  const code = new Map(), after = {}
  for (const [name, bytes] of files) {
    const source = correct(name.slice(ui.length), bytes.toString('utf8'))
    code.set(normalizePath(join(root, name)), source)
    after[name] = sha(source)
  }
  return { code, before, after }
}

export function options(source) {
  return {
    root, configFile:false, publicDir:false, envDir:false, logLevel:'error', mode:'production',
    plugins:[{
      name:'linyi-teaching-precision', enforce:'pre',
      load(id) { return source.code.get(normalizePath(id)) ?? null },
    }],
  }
}

export const moduleFromText = code => import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'))

export async function nodeEngine(source = sources()) {
  const config = options(source)
  const entry = normalizePath(join(root, 'teaching-engine.virtual.mjs'))
  config.plugins.push({
    name:'linyi-teaching-node',
    resolveId(id) { if (normalizePath(id) === entry) return '\0' + entry },
    load(id) {
      if (id === '\0' + entry) return `
        export {Scene} from 'three'
        export {Bodies} from '/src/linyiAutomation/models.ts'
        export {simulate,carton} from '/src/linyiAutomation/simulate.ts'
        export {Playback} from '/src/linyiAutomation/playback.ts'
        export {summary,waiting,manifest} from '/src/linyiAutomation/facts.ts'
        export {diff,fingerprint,samples} from '/src/linyiAutomation/columns.ts'
      `
    },
  })
  const built = await build({ ...config, build:{
    write:false, target:'es2022', minify:false, sourcemap:false, lib:{ entry, formats:['es'] },
  } })
  const output = [built].flat().flatMap(r => r.output)
  assert.equal(output.length, 1)
  assert.equal(output[0].imports.length + output[0].dynamicImports.length, 0)
  return moduleFromText(output[0].code)
}
