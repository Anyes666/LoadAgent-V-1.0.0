import test from 'node:test';import assert from 'node:assert/strict';import * as T from 'three';
import {loadTS} from './asset_loader.mjs';
const factory=await import(await loadTS(new URL('../src/assets3d/factory.ts',import.meta.url)));
const {AssetPool}=await import(await loadTS(new URL('../src/assets3d/resources.ts',import.meta.url)));
const {placementToCargoPose}=await import(await loadTS(new URL('../src/assets3d/coordinates.ts',import.meta.url)));
const point=(a,key)=>{a.root.updateMatrixWorld(true);return a.getAnchors()[key].getWorldPosition(new T.Vector3())};
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-8,`${a} != ${b}`);
test('three truck dimensions preserve actual inner box and wheel contact',()=>{
 for(const L of [4.2,6,9.6]){
  const truck=factory.createTruck({vehicleId:'DEMO-V',innerLength:L,innerWidth:2.4,innerHeight:2.5,floorHeight:1.2,maxPayloadKg:null,maxVolumeM3:null});
  near(point(truck,'wheelContact').y,0);near(point(truck,'floorRear').y,1.2);near(point(truck,'floorFront').z,L);
  truck.update({doorOpen:1},0);near(truck.root.getObjectByName('door-hinge').rotation.y,1.85);truck.dispose();truck.dispose();
 }
});
test('forklift rear steering and load anchor follow lift and tilt',()=>{
 const a=factory.createForklift('DEMO-FL');a.update({steering:.4,liftHeight:1,mastTilt:0},1);
 near(a.getAnchors().rearSteer.rotation.y,.4);near(point(a,'loadMount').y,.9735);near(point(a,'loadMount').z,2.12);
 a.update({liftHeight:1,mastTilt:-.1},2);assert.ok(Math.abs(point(a,'loadMount').z-2.12)>.01);
 a.update({},0);near(a.getAnchors().rearSteer.rotation.y,0);a.dispose();
});
test('pallet clear channels fit the fork cross section',()=>{
 const a=factory.createPallet({assetId:'DEMO-P',width:1.2,length:1,height:.15});near(point(a,'supportTop').y,.15);
 near(point(a,'forkEntryLeft').x,-.252);const bounds=new T.Box3().setFromObject(a.root);near(bounds.min.y,0);near(bounds.max.y,.15);a.dispose();
});
test('carton bottom and dimensions stay exact; record and unit remain separate',()=>{
 const a=factory.createCarton({assetId:'DEMO-C',recordId:'DEMO-REC-1',physicalId:'DEMO-HU-1',width:.4,length:.6,height:.3});
 const mesh=a.root.getObjectByName('corrugated-box');mesh.geometry.computeBoundingBox();near(mesh.position.y+mesh.geometry.boundingBox.min.y,0);near(point(a,'top').y,.3);assert.equal(a.root.userData.recordId,'DEMO-REC-1');a.dispose();
});
test('dock lip meets several truck floors without moving the warehouse hinge',()=>{
 for(const floor of [1,1.2,1.35]){
  const a=factory.createDock({assetId:'DEMO-D',platformHeight:1.2,vehicleFloorHeight:floor,deckWidth:2.4,deckLength:2,lipLength:.5,maxLift:.35});
  a.update({dockLift:floor-1.2,lipAngle:0},0);near(point(a,'lipTip').y,floor);near(point(a,'hinge').y,1.2);a.update({},0);near(point(a,'lipTip').y,1.2);a.dispose();
 }
});
test('rack parametric shelf anchors and stable ground',()=>{
 const a=factory.createRack({assetId:'DEMO-R',width:3,depth:1,height:3,levels:4});near(point(a,'ground').y,0);assert.equal(Object.keys(a.getAnchors()).length,5);near(point(a,'shelf-3').y,2.908);a.dispose();
});
test('shared resources survive one owner disposal and empty after all owners',()=>{
 const pool=new AssetPool();const cfg={assetId:'DEMO-C',recordId:'DEMO-REC',physicalId:'DEMO-HU',width:.4,length:.6,height:.3};
 const a=factory.createCarton(cfg,pool),b=factory.createCarton({...cfg,assetId:'DEMO-C2'},pool);const initial=pool.stats();a.dispose();assert.ok(pool.stats().resources>0);assert.ok(pool.stats().references<initial.references);b.update({},1);b.dispose();assert.equal(pool.stats().resources,0);assert.equal(pool.stats().references,0);
 for(let i=0;i<10;i++)factory.createForklift('DEMO-FL',pool).dispose();assert.equal(pool.stats().resources,0);
});

test('converted placements sit on the actual truck floor after one world transform',()=>{
 for(const L of [4.2,6,9.6]){
  const truck=factory.createTruck({vehicleId:'DEMO-V',innerLength:L,innerWidth:2.4,innerHeight:2.5,floorHeight:1.35,maxPayloadKg:null,maxVolumeM3:null});
  truck.root.position.set(7,1.35,-4);truck.root.rotation.y=Math.PI/2;
  const pose=placementToCargoPose({x:0,y:0,z:0,dim_x:60,dim_y:40,dim_z:30,orientation:5},{innerLength:L,innerWidth:2.4,innerHeight:2.5});
  const carton=factory.createCarton({assetId:'DEMO-P',recordId:'DEMO-R',physicalId:'DEMO-H',width:pose.size[0],height:pose.size[1],length:pose.size[2]});
  carton.root.position.set(...pose.position);truck.root.add(carton.root);
  const base=point(carton,'bottom');near(base.x,7.3);near(base.y,1.35);near(base.z,-3);
  carton.dispose();truck.dispose();
 }
});
