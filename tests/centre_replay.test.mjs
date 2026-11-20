import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {loadTS} from './asset_loader.mjs';
const {replayFrame,replayLayout}=await import(await loadTS(new URL('../src/centre3d/replay.ts',import.meta.url)));
const {WarehouseWorld}=await import(await loadTS(new URL('../src/centre3d/world.ts',import.meta.url)));
const model=JSON.parse(await readFile(new URL('fixtures/warehouse_direct_replay.json',import.meta.url),'utf8'));
// The historical fixture contains timing only. Add explicit controlled Placement for spatial checks.
for(const c of model.cargo){c.loads=Array.from({length:c.quantity},(_,i)=>({cargo_id:c.id,physical_id:c.id+'-P'+i,start:c.load_start+i*(c.loaded_at-c.load_start)/c.quantity,end:c.load_start+(i+1)*(c.loaded_at-c.load_start)/c.quantity,load_seq:i+1,placement_ref:'controlled-fixture',placement:{x:Math.floor(i/4)*50,y:i%2*50,z:Math.floor(i%4/2)*40,dim_x:45,dim_y:45,dim_z:35}}))}
for(const v of model.vehicles)v.loads=model.cargo.filter(c=>c.vehicle_id===v.id).flatMap(c=>c.loads);
test('business architecture starts without the 300 sample units and sample vehicles',()=>{const w=new WarehouseWorld(true);assert.equal(w.entities.size,0);assert.equal(w.truckAssets.size,0);w.dispose();assert.equal(w.pool.stats().resources,0)});
test('every replay boundary conserves units with exactly one representation per physical piece',()=>{
 const before=JSON.stringify(model),layout=replayLayout(model);
 for(const t of [...model.events.map(e=>e.at),...model.cargo.flatMap(c=>(c.loads||[]).flatMap(l=>[l.start-.001,l.start,(l.start+l.end)/2,l.end]))]){
  const f=replayFrame(model,t,0,layout),ids=f.pieces.map(p=>p.id);assert.equal(new Set(ids).size,ids.length);
  const expected=model.cargo.filter(c=>t>=c.arrival&&!(model.vehicles.find(v=>v.id===c.vehicle_id)?.departure+18<=t)).reduce((s,c)=>s+c.quantity,0);
  assert.equal(f.pieces.reduce((s,p)=>s+p.quantity,0),expected,`unit conservation at ${t}`);
 }
 assert.equal(JSON.stringify(model),before);
});
test('seek backward restores the exact same cargo, vehicle and forklift poses',()=>{const t=model.start+60,first=replayFrame(model,t,0);replayFrame(model,model.end,0);assert.deepEqual(replayFrame(model,t,0),first);assert.equal(replayFrame(model,model.start,0).pieces.length,0)});
test('completed pieces keep Placement dimensions and vehicle-local coordinates',()=>{
 const c=model.cargo[0],l=c.loads[0],f=replayFrame(model,l.end,0),piece=f.pieces.find(p=>p.id===l.physical_id);assert.ok(piece.local);assert.equal(piece.vehicleId,c.vehicle_id);assert.deepEqual(piece.size,[l.placement.dim_y/100,l.placement.dim_z/100,l.placement.dim_x/100]);
});
test('vehicle geometry and outbound handoff retain the saved dock assignment',()=>{const m=structuredClone(model);m.vehicles[0].dock=2;const layout=replayLayout(m),f=replayFrame(m,m.vehicles[0].loaded_at,0,layout);assert.equal(f.vehicles[0].position[2],-12);assert.equal(layout.outbound(m.cargo[0])[2],-12)});
