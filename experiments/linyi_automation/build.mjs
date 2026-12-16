// Offline research entry. No app router, runtime database, network, or native output in the scheduler.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'
import { build } from 'vite'
import { execFileSync } from 'node:child_process'

const here=dirname(fileURLToPath(import.meta.url))
export const root=resolve(here,'../..')
export const read=path=>JSON.parse(readFileSync(path,'utf8').replace(/^\uFEFF/,''))
export const sha=data=>createHash('sha256').update(data).digest('hex')
export function batch(name) {
  assert.match(name,/^RUN_\d{8}_\d{6}_[a-z]+$/)
  const out=join(root,'artifacts/linyi_automation',name)
  const log=read(join(out,'manifest.json'))
  assert.equal(log.status,'SUCCESS')
  assert.equal(log.run_id,name)
  return {out,log,dir:join(out,log.native)}
}

export function reference(acceptance) {
  const runs=read(join(acceptance,'原生运行选择.json'))
  const {out,log,dir}=batch(runs.Audit)
  const repeat=batch(runs.AuditAgain)
  assert.equal(log.model_sha256,repeat.log.model_sha256)
  assert.equal(sha(readFileSync(join(dir,'contact.json'))),log.outputs[log.native+'/contact.json'])
  const samples=read(join(dir,'contact.json')).length
  assert.ok(samples>0)
  const shift=read(join(here,'scene.json'))
  assert.equal(sha(readFileSync(join(here,'scene.json'))),log.config_hash)
  assert.equal(sha(readFileSync(join(out,'LinyiAutomatedHub.alp'))),log.model_sha256)
  assert.deepEqual(shift,read(join(dir,'parameters.json')))
  for(const name of ['building.py','machines.py','hall.py','fixture.py','Facility.java.txt','View.java.txt','Experiment.java.txt']){
    assert.equal(sha(readFileSync(join(here,name))),log.source_hashes['experiments/linyi_automation/'+name],name+' no longer matches native run')
  }
  assert.equal(sha(readFileSync(join(out,'building.json'))),log.outputs['building.json'])
  assert.equal(shift.optimization,false)
  assert.equal(shift.production,false)
  const building=JSON.parse(execFileSync(process.env.PYTHON??'python',['-B','-X','utf8','-c',
    'from experiments.linyi_automation.building import assets; from experiments.linyi_automation.fixture import HERE,read; import json; print(json.dumps(assets(read(HERE/"scene.json"),True),separators=(",",":")))'],
    {cwd:root,encoding:'utf8',maxBuffer:16*1024*1024}))
  assert.deepEqual(building.plan,read(join(out,'building.json')).plan)
  const digests={}
  for(const {id} of shift.cases) {
    assert.equal(sha(readFileSync(join(dir,id+'.json'))),log.outputs[log.native+'/'+id+'.json'])
    assert.equal(sha(readFileSync(join(repeat.dir,id+'.json'))),log.outputs[log.native+'/'+id+'.json'])
    const parsed=read(join(dir,id+'.json'))
    assert.equal(parsed.id,id)
    digests[id]=sha(JSON.stringify(parsed))
  }
  const proof={fingerprint:log.config_hash,model:log.model_sha256,audit:log.run_id,digests,samples}
  return {shift,building,proof,dir,runs}
}

export async function bundle(acceptance,output) {
  const {shift,building,proof}=reference(acceptance)
  const result=await build({
    root,configFile:false,publicDir:false,logLevel:'warn',mode:'production',envDir:false,
    define:{'process.env.NODE_ENV':'"production"',__LY_INPUT__:JSON.stringify(shift),
      __LY_GEOMETRY__:JSON.stringify(building),__LY_PROOF__:JSON.stringify(proof)},
    build:{write:false,cssCodeSplit:false,sourcemap:false,minify:true,target:'es2022',
      lib:{entry:join(root,'src/linyiAutomation/main.tsx'),name:'LinyiAutomatedHub',formats:['iife']}},
  })
  const files=(Array.isArray(result)?result:[result]).flatMap(r=>r.output)
  const js=files.filter(f=>f.type==='chunk'),css=files.filter(f=>f.fileName.endsWith('.css'))
  assert.equal(files.length,2,files.map(f=>f.fileName).join(','))
  assert.equal(js.length,1)
  assert.equal(css.length,1)
  assert.equal(js[0].imports.length+js[0].dynamicImports.length,0)
  const licenses=['react','react-dom','scheduler','three'].map(name=>
    name+'\n'+readFileSync(join(root,'node_modules',name,'LICENSE'),'utf8')).join('\n\n')
  const html=[
    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width,initial-scale=1">',
    '<meta name="color-scheme" content="light"><title>临沂自动化仓 · LoadAgent</title>',
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; img-src data: blob:; connect-src \'none\'">',
    '<style>',css[0].source,'</style></head><body><div id="root"></div>',
    '<noscript>请在浏览器中启用 JavaScript 以运行仿真。</noscript>',
    '<script>',js[0].code.replace(/<\/script/gi,'<\\/script'),'</script>',
    '<!-- Third-party notices\n'+licenses.replace(/--/g,'- -')+'\n--></body></html>',
  ].join('\n')
  mkdirSync(dirname(output),{recursive:true})
  writeFileSync(output,html,'utf8')
  return {audit:proof.audit,sha256:sha(html),bytes:Buffer.byteLength(html)}
}

if (process.argv[1] && resolve(process.argv[1])===fileURLToPath(import.meta.url)) {
  const [acceptance,file]=process.argv.slice(2)
  if(!acceptance||!file||!file.endsWith('.html')) throw Error('node build.mjs <acceptance directory> <preview.html>')
  console.log(JSON.stringify(await bundle(resolve(acceptance),resolve(file))))
}
