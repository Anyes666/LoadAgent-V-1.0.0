// Controlled record playback. No network, development server, runtime database or optimizer.
import { readFileSync,writeFileSync,mkdirSync } from 'node:fs'
import {resolve, join} from 'node:path'
import {gzipSync,gunzipSync} from 'node:zlib'
import assert from 'node:assert/strict'
import {build,version} from 'vite'
import {sources,options,root,sha} from './teaching-source.mjs'
const [data,output]=process.argv.slice(2)
assert.ok(data && output)
const input=readFileSync(data)
const obj=JSON.parse(input)
assert.equal(obj.traces.length,37)
assert.equal(obj.model.tickets.length,1399)
assert.equal(obj.model.scenarios.length,6)
const compressed=gzipSync(input,{level:8,mtime:0})
assert.deepEqual(gunzipSync(compressed),input)
const b64=compressed.toString('base64')
const src=sources()
const config=options(src)
const built=await build({...config,define:{'process.env.NODE_ENV':'"production"'},
  build:{write:false,cssCodeSplit:false,minify:true,sourcemap:false,target:'es2022',lib:{
   entry:join(root,'src/linyiWarehouse/main.tsx'),name:'LinyiWarehouse',formats:['iife']}}})
const files=[built].flat().flatMap(r=>r.output)
const chunks=files.filter(r=>r.type==='chunk')
const styles=files.filter(r=>r.fileName.endsWith('.css'))
assert.equal(files.length,2)
assert.equal(chunks.length,1)
assert.equal(styles.length,1)
assert.equal(chunks[0].imports.length+chunks[0].dynamicImports.length,0)
const script=chunks[0].code.replace(/<\/script/ig,'<\\/script')
const licenses=['react','react-dom','scheduler','three'].map(n=>n+'\n'+
    readFileSync(join(root,'node_modules',n,'LICENSE'),'utf8')).join('\n\n')
const html=['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
  '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light">',
  '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data: blob:; font-src data:; connect-src \'none\'; object-src \'none\'; base-uri \'none\'; form-action \'none\'">',
  '<title>临沂整仓仿真 · LoadAgent</title><style>',styles[0].source,'</style></head><body>',
  '<div id="root"><div style="margin:12vh auto;text-align:center;color:#31645e;font:16px Microsoft YaHei">正在校验本地仿真记录…</div></div>',
  '<script type="application/octet-stream" id="bundle" data-sha="'+sha(input)+'">'+b64+'</script>',
  '<script>',script,'</script><!-- Third-party licenses\n'+licenses.replaceAll('--','- -')+'\n--></body></html>'].join('')
const dir=resolve(output); mkdirSync(dir,{recursive:true})
const file=join(dir,'临沂整仓仿真.html')
writeFileSync(file,html,{flag:'wx'})
const text=readFileSync(file,'utf8')
assert.equal(sha(html),sha(text))
const image=Buffer.from(text.match(/id="bundle" data-sha="[0-9a-f]{64}">([A-Za-z0-9+/=]+)<\/script>/)[1],'base64')
assert.equal(sha(gunzipSync(image)),sha(input))
const summary={sha256:sha(html),content_sha256:sha(input),bytes:Buffer.byteLength(html),js_sha256:sha(script),
  style_sha256:sha(styles[0].source),frozen_source_sha256:src.before,transformed_sha256:src.after,
  node:process.version,vite:version,inline_css:true,local_records:true,native_ledger_readback:true}
writeFileSync(join(dir,'build.json'),JSON.stringify(summary,null,2),{flag:'wx'})
console.log('offline HTML',summary.bytes,'bytes',summary.sha256)
