// Node 24 + the workspace's Python. The input is one sealed, synthetic PLE Audit.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build, version } from 'vite'
import { nodeEngine, options, root, sha, sources, title } from './teaching-source.mjs'
import { checks, crosscheck, matrices } from './teaching-checks.mjs'

const file = '设备交接三维联调.html'
const config = 'd1e0ed9c0ac97f913b73453c177e6328a71eca8946452dfea90d38429e37e22f'
const models = {
  ORIGINAL:'5efeadff0948d2abf4c9967d669f5bfb1daf540c082febdf1237a4dc5b30ca01',
  RECESSED_PRINT_CAP_V1:'a60c7faa415f90397af9e59b6270edf55b3008535b98c91b98ec4152ab56732f',
}
const detail = {
  ORIGINAL:'c116cc85bf3d45286b58174891ce3a5cfd522be459cc8e48ad8d95fcd48b40a3',
  RECESSED_PRINT_CAP_V1:'ce97d3a3e58f9556c85cb001f089b0f9574318ddf3d5762edde8f4a01a207892',
}
const bytes = path => readFileSync(join(root, path))
const read = path => JSON.parse(readFileSync(path, 'utf8'))
const reviewScript = `
import json, sys
from pathlib import Path
from experiments.linyi_automation import building, ledger_review
if sys.argv[2] != 'ORIGINAL':
    from experiments.linyi_warehouse import clearance as building
    if building.GEOMETRY != sys.argv[2]:
        raise ValueError('inconsistent print pedestal generation')
def read(name):
    return json.loads((Path(sys.argv[1])/(name+'.json')).read_text(encoding='utf-8'))
s = read('parameters')
records = {v['id']:read(v['id']) for v in s['cases']}
results = {key:ledger_review.review(s, record) for key,record in records.items()}
print(json.dumps(dict(review=results, accounting=ledger_review.cases_match(records,results), low=building.assets(s),
                      building=building.assets(s, True), python=sys.version.split()[0]),separators=(',',':')))
`

export function geometryVersion(log) {
  const version = log.geometry_version === undefined ? 'ORIGINAL' : log.geometry_version
  assert.ok(Object.hasOwn(models,version), 'unknown geometry')
  assert.equal(log.model_sha256, models[version], 'model identity disagrees with geometry')
  return version
}

export function reference(run) {
  assert.match(run, /^RUN_\d{8}_\d{6}_audit(?:_\d+)?$/)
  const out = join(root, 'artifacts/linyi_warehouse', run)
  const record = join(out, 'manifest.json'), log = read(record)
  assert.deepEqual([log.run_id,log.status,log.stage,log.mode,log.scenario,log.exit_code],
    [run,'SUCCESS','sealed','audit','Audit',0])
  assert.deepEqual([log.authority,log.production,log.optimization,log.dispatch_authorized],
    ['SIMULATION_ONLY',false,false,false])
  assert.match(log.native, /^LY_Audit_\d+$/)
  const dir = join(out, log.native)
  function checked(key) {
    const raw = readFileSync(join(out,key))
    assert.equal(sha(raw), log.outputs[key], key)
    return raw
  }
  const geometry = geometryVersion(log)
  const model = models[geometry]
  const files = ['precision.py','PrecisionTrace.java.txt']
  if (geometry !== 'ORIGINAL') files.push('clearance.py')
  for (const name of files.map(n => 'experiments/linyi_warehouse/'+n)
    .concat(['building.py','machines.py','hall.py','fixture.py','scene.json','Facility.java.txt',
      'View.java.txt','Experiment.java.txt','ledger_review.py','accounting.py'].map(n => 'experiments/linyi_automation/'+n),
      ['experiments/linyi_foundation/fixture.py'])) {
    assert.equal(sha(bytes(name)), log.source_hashes[name], name)
    assert.equal(sha(checked('source/'+name)), log.source_hashes[name], name)
  }
  assert.equal(sha(checked('LinyiAutomatedHub.alp')), model)
  assert.equal(log.config_hash, config)
  const raw = bytes('experiments/linyi_automation/scene.json')
  assert.equal(sha(raw), config)
  const shift = JSON.parse(raw)
  assert.deepEqual([shift.source, shift.production, shift.optimization, shift.realRelease, shift.cases.length],
    ['SYNTHETIC_TRAINING',false,false,false,9])
  const native = name => checked(log.native+'/'+name)
  assert.deepEqual(JSON.parse(native('parameters.json')), shift)
  assert.equal(native('complete.txt').toString().split(/\r?\n/)[0], 'cases=9')
  assert.deepEqual(native('engine.txt').toString().split(/\r?\n/).slice(0,3),
    ['com.anylogic.engine.Engine','Audit','linyi_automated_hub.Main'])
  for (const n of ['clock','actuators','supports','magazines','finishing','frames']) native(n+'.json')
  const samples = JSON.parse(native('contact.json')).length
  assert.ok(samples > 0)
  const digests = {}
  for (const {id} of shift.cases) {
    const ledger = JSON.parse(native(id+'.json'))
    assert.equal(ledger.id, id)
    digests[id] = sha(JSON.stringify(ledger))
  }
  const proof = {fingerprint:config, model, audit:run, geometry, digests, samples}
  const python = JSON.parse(execFileSync(process.env.PYTHON ?? 'python',
    ['-B','-X','utf8','-c',reviewScript,dir,geometry], {cwd:root,encoding:'utf8',maxBuffer:16*1024*1024}))
  assert.deepEqual(python.low, JSON.parse(checked('building.json')))
  assert.deepEqual(python.building.plan, python.low.plan)
  assert.equal(sha(JSON.stringify(python.building)), detail[geometry], 'high-detail teaching assets')
  if (geometry !== 'ORIGINAL') {
    for (const plant of [python.low.plant, python.building.plant]) {
      const caps = plant.filter(row => row[0] === 16200 && row[2] === 998 && row[3] === 1164)
      assert.deepEqual(caps.map(row => row.slice(0,6)), [[16200,19192,998,1164,135,27]])
    }
  }
  return {shift,dir,proof,log,manifest_sha256:sha(readFileSync(record)),...python}
}

export async function bundle({shift, building, proof}, source) {
  const config = options(source)
  const result = await build({...config, define:{
    'process.env.NODE_ENV':'"production"', __LY_INPUT__:JSON.stringify(shift),
    __LY_GEOMETRY__:JSON.stringify(building), __LY_PROOF__:JSON.stringify(proof),
  }, build:{write:false,cssCodeSplit:false,sourcemap:false,minify:true,target:'es2022',
    lib:{entry:join(root,'src/linyiAutomation/main.tsx'), name:'LinyiTeaching', formats:['iife']}}})
  const files = [result].flat().flatMap(r => r.output)
  assert.equal(files.length, 2)
  const js = files.find(f => f.type === 'chunk'), css = files.find(f => f.fileName.endsWith('.css'))
  assert.ok(css && js && !js.imports.length && !js.dynamicImports.length)
  const licenses = ['react','react-dom','scheduler','three'].map(name =>
    name+'\n'+bytes('node_modules/'+name+'/LICENSE').toString()).join('\n\n')
  const html = [
    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width,initial-scale=1">',
    '<meta name="color-scheme" content="light"><title>'+title+' · LoadAgent</title>',
    `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'">`,
    '<style>',css.source,'</style></head><body><div id="root"></div>',
    '<noscript>请在浏览器中启用 JavaScript 以运行教学仿真。</noscript>',
    '<script>',js.code.replace(/<\/script/gi,'<\\/script'),'</script>',
    '<!-- Third-party notices\n'+licenses.replaceAll('--','- -')+'\n--></body></html>',
  ].join('\n')
  for (const digest of Object.values(proof.digests)) assert.ok(js.code.includes(digest))
  return html
}

export async function runTeaching(run, destination) {
  const out = resolve(destination), output = join(out, file), report = join(out, 'teaching-checks.json')
  assert.ok(!existsSync(output) && !existsSync(report), 'use a fresh teaching output directory')
  const source = sources(), data = reference(run)
  const engine = await nodeEngine(source)
  const { result, normal } = await crosscheck(data, engine)
  console.log('PLE × TypeScript', JSON.stringify(result.counts))
  const mesh = await matrices(data, engine, normal)
  const html = await bundle(data, source)
  const scripts = ['teaching.mjs','teaching-source.mjs','teaching-checks.mjs']
  const metadata = {...result, geometry_version:data.proof.geometry, matrices:mesh, native_runs:1, native_repeat_checked:false,
    browser_checked:false, enterprise_runs:0, accounting:data.accounting, manifest_sha256:data.manifest_sha256,
    input_sha256:config, building_sha256:sha(JSON.stringify(data.building)), ui_source_sha256:source.before,
    ui_transformed_sha256:source.after, verification_sha256:checks,
    build_sha256:Object.fromEntries(scripts.map(n => [n, sha(bytes('experiments/linyi_warehouse/'+n))])),
    environment:{node:process.version,vite:version,python:data.python,lock_sha256:sha(bytes('package-lock.json'))},
    html:{file,sha256:sha(html),bytes:Buffer.byteLength(html)}}
  mkdirSync(out, {recursive:true})
  writeFileSync(output, html, {flag:'wx'})
  assert.equal(sha(readFileSync(output)), metadata.html.sha256)
  writeFileSync(report, JSON.stringify(metadata,null,2)+'\n', {flag:'wx'})
  assert.deepEqual(read(report), metadata)
  return metadata.html
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [run, destination] = process.argv.slice(2)
  if (!run || !destination) throw Error('node experiments/linyi_warehouse/teaching.mjs RUN_YYYYMMDD_HHMMSS_audit <out>')
  try {
    console.log(JSON.stringify(await runTeaching(run, destination)))
  } catch (error) {
    console.error(String(error.stack).replace(/data:text\/javascript;base64,[\w+/=]+/g,'<teaching-module>').slice(0,3000))
    process.exitCode = 1
  }
}
