import test from 'node:test';import assert from 'node:assert/strict';import * as T from 'three';
import {loadTS} from './asset_loader.mjs';
const {DemoWorld,DEFAULT_DEMO}=await import(await loadTS(new URL('../src/assets3d/demoWorld.ts',import.meta.url)));
test('30/300/1000 DEMO units use instancing; rebuilt scenes release all resources',()=>{
 const world=new DemoWorld();let baselineBatches;
 for(const count of [30,300,1000,30]){
  world.update({...DEFAULT_DEMO,count},0);assert.equal(world.inspect().unitCount,count);assert.equal(world.inspect().recordCount,Math.ceil(count/2));
  let instances=0,batches=0;world.root.traverse(o=>{if(o instanceof T.InstancedMesh){batches++;instances+=o.count}});baselineBatches??=batches;assert.equal(batches,baselineBatches);assert.ok(batches<=18);assert.ok(instances>=count-1);
 }
 world.dispose();assert.equal(world.pool.stats().resources,0);assert.equal(world.pool.stats().references,0);
});
test('DEMO pallet follows fork load anchor and releases without changing world position',()=>{
 const world=new DemoWorld(),state={...DEFAULT_DEMO,action:'Carry',lift:.5265,extension:.6};
 world.update(state,0);const pallet=world.root.getObjectByName('DEMO-PALLET-01');const mounted=pallet.getWorldPosition(new T.Vector3());assert.ok(Math.abs(mounted.y-.5)<1e-9);
 world.update({...state,drive:2},1);const moved=pallet.getWorldPosition(new T.Vector3());assert.ok(Math.abs(moved.z-mounted.z-2)<1e-9);
 world.update({...state,drive:2,lift:.0265,action:'Lower'},2);const before=pallet.getWorldPosition(new T.Vector3());
 world.update({...state,drive:2,lift:.0265,action:'Release'},3);const after=pallet.getWorldPosition(new T.Vector3());assert.ok(before.distanceTo(after)<1e-9);world.dispose();
});
test('DEMO dock target and truck floor coincide and ground contact remains zero',()=>{
 const world=new DemoWorld();for(const floorHeight of [1,1.2,1.35]){world.update({...DEFAULT_DEMO,floorHeight,dockLift:floorHeight-1.2,lipAngle:0},0);assert.ok(world.inspect().dockError<1e-8);assert.ok(Math.abs(world.inspect().wheelGround)<1e-8)}world.dispose();
});

// A complete insertion and take-up must retain horizontal pallet alignment.
test('DEMO insertion takes up the pallet in place and parked lip folds below the deck',()=>{
 const world=new DemoWorld();world.update({...DEFAULT_DEMO,action:'ForkInsert',extension:.6},0);
 const pallet=world.root.getObjectByName('DEMO-PALLET-01');const before=pallet.getWorldPosition(new T.Vector3());
 assert.ok(world.inspect().lipHeight<1.2);
 world.update({...DEFAULT_DEMO,action:'Lift',extension:.6,lift:.0265},1);const after=pallet.getWorldPosition(new T.Vector3());
 assert.ok(before.distanceTo(after)<1e-8);world.dispose();
});

test('DEMO steering and mast tilt keep the load attached until release',()=>{
 const world=new DemoWorld();const state={...DEFAULT_DEMO,action:'Carry',lift:.5265,extension:.6};world.update(state,0);
 const pallet=world.root.getObjectByName('DEMO-PALLET-01'),parent=pallet.parent;
 world.update({...state,action:'Steering',steering:.4},1);assert.equal(pallet.parent,parent);
 world.update({...state,action:'Tilt',tilt:-.1},2);assert.equal(pallet.parent,parent);assert.equal(parent.name,'loadMount');world.dispose();
});

test('instance ray picking keeps physical IDs separate from record IDs',()=>{
 const world=new DemoWorld();world.update(DEFAULT_DEMO,0);
 const ray=new T.Raycaster(new T.Vector3(-14+.92,5,5),new T.Vector3(0,-1,0));
 assert.equal(world.pick(ray),'DEMO-HU-0002');assert.ok(world.label('DEMO-HU-0002').includes('DEMO-REC-0001'));
 world.update({...DEFAULT_DEMO,selected:'DEMO-HU-0002'},0);assert.ok(world.root.children.some(o=>o instanceof T.Box3Helper&&o.visible));world.dispose();
});
