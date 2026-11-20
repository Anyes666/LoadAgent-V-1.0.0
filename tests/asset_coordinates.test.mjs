import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {stripTypeScriptTypes} from 'node:module';
const data=source=>'data:text/javascript;base64,'+Buffer.from(source).toString('base64');
const contract=data(stripTypeScriptTypes(await fs.readFile(new URL('../src/assets3d/contract.ts',import.meta.url),'utf8')));
const code=stripTypeScriptTypes(await fs.readFile(new URL('../src/assets3d/coordinates.ts',import.meta.url),'utf8')).replace("'./contract'",JSON.stringify(contract));
const {placementToCargoPose,localToWorldXZ}=await import(data(code));
const v={innerLength:6,innerWidth:2.4,innerHeight:2.5};
test('cm minimum corner maps to metre bottom centre with local length +Z',()=>{
 const r=placementToCargoPose({x:100,y:20,z:30,dim_x:80,dim_y:40,dim_z:50},v);assert.ok(Math.abs(r.position[0]+.8)<1e-12);assert.deepEqual(r.position.slice(1),[.3,1.4]);assert.deepEqual(r.size,[.4,.5,.8]);
});
test('orientation codes do not re-swap final dimensions',()=>{
 for(let orientation=0;orientation<6;orientation++)assert.deepEqual(placementToCargoPose({x:0,y:0,z:0,dim_x:100,dim_y:50,dim_z:20,orientation},v).size,[.5,.2,1]);
});
test('all corners fit and exact wall contact remains valid',()=>{
 assert.deepEqual(placementToCargoPose({x:500,y:190,z:230,dim_x:100,dim_y:50,dim_z:20},v).position,[.95,2.3,5.5]);
 for(const p of [{x:-1,y:0,z:0,dim_x:1,dim_y:1,dim_z:1},{x:600,y:0,z:0,dim_x:1,dim_y:1,dim_z:1},{x:0,y:0,z:0,dim_x:NaN,dim_y:1,dim_z:1},{x:0,y:0,z:0,dim_x:1,dim_y:0,dim_z:1}])assert.throws(()=>placementToCargoPose(p,v));
});
test('world transform is applied once including floor height and quarter turn',()=>{
 const [x,y,z]=localToWorldXZ([-.8,.3,1.4],[10,1.2,20],Math.PI/2);assert.ok(Math.abs(x-11.4)<1e-9);assert.equal(y,1.5);assert.equal(z,20.8);
});
