import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {stripTypeScriptTypes} from 'node:module';
const source=stripTypeScriptTypes(await readFile(new URL('../src/warehouseApi.ts',import.meta.url),'utf8')).replace("'./runManagement'",JSON.stringify(new URL('../src/runManagement.ts',import.meta.url).href));
const {warehouseApi}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));

test('empty proxy 502 reports service failure with HTTP status',async t=>{
 t.mock.method(globalThis,'fetch',async()=>new Response('',{status:502}));
 await assert.rejects(warehouseApi('progress',{key:'R',at:1}),/仓储服务暂时不可用（HTTP 502）/);
});
test('HTML error response is not parsed as JSON or shown as markup',async t=>{
 t.mock.method(globalThis,'fetch',async()=>new Response('<html>bad gateway</html>',{status:503}));
 await assert.rejects(warehouseApi('context'),/HTTP 503/);
});
test('empty and truncated successful responses report invalid service data',async t=>{
 const fetch=t.mock.method(globalThis,'fetch',async()=>new Response(''));
 await assert.rejects(warehouseApi('result'),/返回空响应/);
 fetch.mock.mockImplementation(async()=>new Response('{"saved":'));
 await assert.rejects(warehouseApi('progress',{key:'R',at:1}),/返回无效JSON/);
});
test('backend validation message remains readable',async t=>{
 t.mock.method(globalThis,'fetch',async()=>Response.json({error:'时间超出Run范围'},{status:400}));
 await assert.rejects(warehouseApi('progress',{key:'R',at:-1}),/时间超出Run范围/);
});
test('network failure reports connection error',async t=>{
 t.mock.method(globalThis,'fetch',async()=>{throw new TypeError('Failed to fetch')});
 await assert.rejects(warehouseApi('context'),/无法连接仓储服务/);
});
test('successful progress save, null replay and keepalive remain supported',async t=>{
 const fetch=t.mock.method(globalThis,'fetch',async(url,init)=>{
  assert.equal(url,'/api/warehouse/progress');assert.equal(init.method,'POST');assert.equal(init.keepalive,true);
  assert.deepEqual(JSON.parse(init.body),{key:'R',at:12});return Response.json({saved:true});
 });
 assert.deepEqual(await warehouseApi('progress',{key:'R',at:12},{keepalive:true}),{saved:true});
 fetch.mock.mockImplementation(async()=>Response.json(null));assert.equal(await warehouseApi('result'),null);
});
