import {readFileSync,writeFileSync} from 'node:fs'
import {join} from 'node:path'
import {build} from 'vite'
import {sources,options,root} from './teaching-source.mjs'
const [input,out]=process.argv.slice(2)
const plans=readFileSync(input,'utf8').replaceAll('<','\\u003c')
const src=sources()
const built=await build({...options(src),define:{'process.env.NODE_ENV':'"production"'},
  build:{write:false,cssCodeSplit:false,minify:true,sourcemap:false,target:'es2022',
    lib:{entry:join(root,'experiments/linyi_warehouse/plate-entry.js'),name:'ResearchFigure',formats:['iife']},
    rolldownOptions:{output:{codeSplitting:false}}}})
const code=built[0].output.find(o=>o.type==='chunk').code
writeFileSync(out,'<!doctype html><html lang="zh"><meta charset="utf-8"><title>合成图版取景器</title>'+
  '<style>html,body,canvas{margin:0;padding:0;width:100%;height:100%;display:block}</style>'+
  '<canvas></canvas><script type="application/json" id="plans">'+plans+'</script><script>'+
  code.replaceAll('</script','<\\/script')+'</script></html>',{flag:'wx'})
