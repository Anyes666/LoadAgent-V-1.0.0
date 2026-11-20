import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {stripTypeScriptTypes} from 'node:module';

async function sourceModule(name){
 const source=await readFile(new URL('../src/'+name,import.meta.url),'utf8');
 const compiled=stripTypeScriptTypes(source);
 return import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'));
}
const state=await sourceModule('warehouseState.ts');
const model=JSON.parse(await readFile(new URL('./fixtures/warehouse_direct_replay.json',import.meta.url),'utf8'));
const at=s=>Date.parse('2025-07-01T'+s+'+08:00')/1000;

test('07:10:39 contains three directly staged cargo records and 17 units',()=>{
 assert.deepEqual(model.cargo.map(c=>state.cargoStatus(c,at('07:10:39'))),Array(3).fill('直发暂存'));
 const counts=state.warehouseCounts(model,at('07:10:39'));
 assert.equal(counts.stored,3);assert.equal(counts.storedUnits,17);
 assert.equal(counts.pending,0);assert.equal(counts.loading,0);assert.equal(counts.departed,0);
});
test('directly staged records have distinct visible positions within the staging area',()=>{
 const positions=model.cargo.map(c=>state.cargoPosition(c,at('07:10:39'),model));
 assert.equal(new Set(positions.map(p=>JSON.stringify(p))).size,3);
 assert.ok(positions.every(([x,y,z])=>x>=14.5&&x<=19.5&&y>=0&&z>=-19.5&&z<=5.5));
});
test('cargo and picking path share their display endpoints',()=>{
 for(const c of model.cargo){
  const task=state.taskIndex(model).cargo.get(c.id).find(t=>t.kind==='PICK');
  assert.deepEqual(state.cargoPosition(c,task.start-.001,model),task.origin);
  assert.deepEqual(state.cargoPosition(c,task.start,model),task.origin);
  assert.deepEqual(state.cargoPosition(c,(task.start+task.end)/2,model),task.origin);
  assert.deepEqual(state.cargoPosition(c,task.end,model),task.target);
 }
});
test('counts follow arrival, picking, loading and departure',()=>{
 assert.equal(state.warehouseCounts(model,model.start).pending,3);
 assert.equal(state.warehouseCounts(model,at('07:58:20')).picking,2);
 assert.equal(state.warehouseCounts(model,at('08:00:10')).loading,1);
 assert.equal(state.warehouseCounts(model,model.end).departed,1);
 assert.equal(state.warehouseCounts(model,model.end).stored,0);
});
test('an arrived vehicle without a dispatched trip stays in the yard at the close',()=>{
 const m={...model,business:{...model.business,experiment:{trips:1}},vehicles:[{id:'V1-01 · T00001'}],
  events:[{kind:'CALLED',vehicle_id:'V2-02',cycle:11,at:12},{kind:'VEHICLE_ARRIVAL',vehicle_id:'V2-02',cycle:11,at:42,eligible:['哈尔滨']},
          {kind:'VEHICLE_ARRIVAL',vehicle_id:'V1-01 · T00001',cycle:1,at:52}]};
 const display=state.withExperimentYardVisits(m);
 assert.equal(m.vehicles.length,1);
 assert.equal(display.vehicles.length,2);
 const v=display.vehicles[1];
 assert.equal(v.yardCallAt,12);assert.equal(v.dock,0);assert.equal(v.departure,undefined);
 assert.equal(state.vehicleStatus(v,100),'等待作业');
});
test('rack storage retains its frozen slot and putaway path',()=>{
 const m=structuredClone(model);const c=m.cargo[0];c.slot_id='Z001-R01-B01-L1';c.slot=[-9,1,-14];
 assert.deepEqual(state.cargoPosition(c,at('07:10:39'),m),c.slot);
});
