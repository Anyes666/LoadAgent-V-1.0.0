// One offline file. No application service, remote modules, local storage or API calls.
import assert from 'node:assert/strict'
import {readFileSync,writeFileSync,mkdirSync} from 'node:fs'
import {dirname,resolve,join,sep} from 'node:path'
import {fileURLToPath} from 'node:url'
import {gzipSync,gunzipSync} from 'node:zlib'
import {createHash} from 'node:crypto'
import {build,version} from 'vite'

const [filename,folder]=process.argv.slice(2)
assert.ok(filename&&folder)
const root=resolve(dirname(fileURLToPath(import.meta.url)),'../..')
const controlled=resolve(root,'../企业数据/LoadAgent_临沂运输经营模式_DEV')
const within=(path)=>resolve(path).startsWith(controlled+sep)
assert.ok(within(filename)&&within(folder),'controlled storage only')
const raw=readFileSync(filename)
const d=JSON.parse(raw)
assert.equal(Object.keys(d.arms).length,32)
assert.equal(d.revision,2)
const contractArms=Object.values(d.arms).filter(a=>a.scope)
assert.equal(contractArms.length,8)
for(const a of contractArms){
  assert.ok(['C4E','C4I'].includes(a.c.id))
  assert.equal(Object.keys(a.scope.groups).length,12)
  assert.equal(a.scope.groups.STOP_CLASS_SIZE.denied,a.rights.combinedShort)
}
assert.equal(d.release,false)
const sha=b=>createHash('sha256').update(b).digest('hex')
const payload=gzipSync(raw,{level:6,mtime:0})
assert.deepEqual(gunzipSync(payload),raw)
const product=await build({root,configFile:false,publicDir:false,logLevel:'warn',
  define:{'process.env.NODE_ENV':'"production"'},build:{write:false,cssCodeSplit:false,minify:true,
    sourcemap:false,target:'es2022',lib:{entry:join(root,'src/linyiModes/main.tsx'),name:'LinyiModes',formats:['iife']}}})
const files=[product].flat().flatMap(r=>r.output)
assert.equal(files.length,2)
const code=files.find(x=>x.type==='chunk')
assert.equal(code.imports.length+code.dynamicImports.length,0)
const css=files.find(x=>x.fileName.endsWith('.css')).source
const script=code.code.replace(/<\/script/ig,'<\\/script')
const licenses=['react','react-dom','scheduler'].map(x=>x+'\n'+readFileSync(join(root,'node_modules',x,'LICENSE'),'utf8')).join('\n\n')
const html=['<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8">',
  '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light">',
  '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data: blob:; font-src data:; connect-src \'none\'; object-src \'none\'; base-uri \'none\'; form-action \'none\'">',
  '<link rel="icon" href="data:,"><title>临沂运输经营模式 · LoadAgent</title><style>',css,'</style></head><body>',
  '<div id="root"><main class="boot"><h1>临沂运输经营模式</h1><p>正在校验本地仿真账本…</p><noscript>此回放需要启用 JavaScript。</noscript></main></div>',
  '<script id="bundle" type="application/octet-stream" data-sha="'+sha(raw)+'">'+payload.toString('base64')+'</script>',
  '<script>',script,'</script><!-- Third-party licenses\n'+licenses.replaceAll('--','- -')+'\n--></body></html>'].join('')
const out=resolve(folder)
mkdirSync(out,{recursive:true})
const file=join(out,'临沂运输经营模式.html')
writeFileSync(file,html,{flag:'wx'})
const saved=readFileSync(file,'utf8')
assert.equal(sha(saved),sha(html))
const src=saved.match(/data-sha="([0-9a-f]{64})">([A-Za-z0-9+/=]+)<\/script>/)
assert.equal(src[1],sha(gunzipSync(Buffer.from(src[2],'base64'))))
const report={sha256:sha(html),payload:sha(raw),js:sha(script),css:sha(css),version:d.version,revision:d.revision,bytes:Buffer.byteLength(html),
              node:process.version,vite:version,production:false,release:false,optimization:false,scenarios:Object.keys(d.arms)}
writeFileSync(join(out,'build.json'),JSON.stringify(report,null,2),{flag:'wx'})
console.log('Local file',report.bytes,'bytes',report.sha256)
