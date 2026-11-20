import test from 'node:test';import assert from 'node:assert/strict';import * as T from 'three';
import {loadTS} from './asset_loader.mjs';
const {createLoadingUnitModel,LoadingUnitInstances}=await import(await loadTS(new URL('../src/assets3d/loadingUnitModels.ts',import.meta.url)));
const profiles=[['PALLET-STD','standard-pallet',1.2,1,.9],['PALLET-LONG','standard-pallet',.8,1.4,1.05],['CAGE-STD','cage-pallet',1.2,1,1.17],['CAGE-SMALL','cage-pallet',1,.8,1],['WRAP-STD','wrapped-pallet',1.2,1,1.2],['WRAP-TALL','wrapped-pallet',.8,1.6,1.5]].map(([id,kind,width_m,length_m,height_m])=>({id,kind,width_m,length_m,height_m,version:1}));
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-6,`${a} != ${b}`);
test('six profile envelopes and five fully supported pallet cartons',()=>{
 for(const p of profiles){const a=createLoadingUnitModel(p);const b=a.getBounds(),sz=b.getSize(new T.Vector3());near(sz.x,p.width_m);near(sz.y,p.height_m);near(sz.z,p.length_m);near(b.min.y,0);
 if(p.kind==='standard-pallet'){const cartons=a.root.children.filter(o=>o.name.startsWith('carton-body'));assert.equal(cartons.length,5);const upper=new T.Box3().setFromObject(cartons[4]),base=new T.Box3().setFromObject(cartons[0]);near(upper.min.y,base.max.y);assert.ok(upper.min.x>=base.min.x&&upper.max.x<=base.max.x&&upper.min.z>=base.min.z&&upper.max.z<=base.max.z)}
 if(p.kind==='cage-pallet'){assert.ok(a.root.getObjectByName('transport-latch'));assert.equal(a.root.children.filter(o=>o.name==='stack-locator').length,4)}
 a.dispose();a.dispose();}
});
test('2000 units batch by six profiles, resources released and selection keeps identity',()=>{
 const batch=new LoadingUnitInstances();const poses=Array.from({length:2000},(_,i)=>({id:'U'+i,unit:{profile:profiles[i%6]},matrix:new T.Matrix4().makeTranslation(i%50,0,Math.floor(i/50)*2)}));batch.update(poses);assert.ok(batch.root.children.length<50);assert.ok(batch.root.children.every(m=>m instanceof T.InstancedMesh));batch.update(poses,'U0');assert.equal(batch.root.children.at(-1).userData.unitId,'U0');batch.dispose();assert.equal(batch.root.children.length,0);batch.dispose();
});

test('scaled replay boxes retain absolute fork clearance and their selected detail envelope',()=>{
 for(const [id,width,height,under] of [['visual-parcel-low',.464,.5,.105],['visual-parcel',.65,.7,.128],['visual-pallet',1.1,1.34,.128]]){
  const profile={id,kind:id==='visual-pallet'?'standard-pallet':'parcel',width_m:.55,length_m:.65,height_m:.55};
  const item={id:'shipment-1',unit:{profile},matrix:new T.Matrix4().makeScale(width/.55,height/.55,1.2),fixedDeck:true};
  const batches=new LoadingUnitInstances();batches.update([item],item.id,true);
  const detail=batches.root.children.at(-1);detail.updateMatrixWorld(true);
  const deck=detail.getObjectByName('deck-board'),bounds=new T.Box3().setFromObject(deck,true);
  near(bounds.min.y,under);
  const hull=new T.Box3().setFromObject(detail,true);
  near(hull.min.y,0);near(hull.max.y,height);near(hull.max.x-hull.min.x,width);
  for(let frame=0;frame<3;frame++)batches.update([item],item.id,true);
  assert.equal(batches.root.children.at(-1),detail);
  batches.dispose();
 }
});

test('inferred replay packaging presents a level solid top beneath an equally sized upper unit',async()=>{
 const {inferredProfile}=await import(await loadTS(new URL('../src/assets3d/replayPackaging.ts',import.meta.url)));
 const down=new T.Vector3(0,-1,0),ray=new T.Raycaster();
 for(const size of [[.55,.55,.55],[1,1,1],[.95,.95,.95],[1.12,1.12,1.12]]){
  const profile=inferredProfile(size);
  for(const lod of ['overview','detail']){
   const model=createLoadingUnitModel(profile,lod),solids=[];
   model.root.traverse(n=>{if(/^(corrugated-box|wrapped-cargo|cage-content|carton-body-\d+)$/.test(n.name))solids.push(n)});
   let hits=0;
   for(let x=0;x<40;x++)for(let z=0;z<40;z++){
    ray.set(new T.Vector3(((x+.5)/40-.5)*profile.width_m,profile.height_m+.001,((z+.5)/40-.5)*profile.length_m),down);
    if((ray.intersectObjects(solids,false)[0]?.distance??Infinity)<=.0011)hits++;
   }
   assert.ok(hits>=.8*1600,profile.id+' '+lod+' solid coverage '+hits/1600);
   model.dispose();
  }
 }
});

test('declared packaging selects the same geometry in the warehouse and single-truck views',async()=>{
 const {placementProfile,packagingIndex}=await import(await loadTS(new URL('../src/assets3d/replayPackaging.ts',import.meta.url)));
 const kinds=['parcel','standard-pallet','cage-pallet','wrapped-pallet'],size=[.94,.46,.32];
 const pieces=kinds.map((packaging_kind,i)=>({physical_id:'HU'+i,packaging_kind,size}));
 const model={scope:'FOUR_LANE_EXPERIMENT',business:{geometry_contract:'competition-orders-v3'},cargo:[{id:'ONE',inbound_pieces:pieces}]};
 const warehouse=packagingIndex(model);
 for(const piece of pieces){
  const p=placementProfile({...piece,source_dimensions:size,unload_seq:1},false);
  assert.strictEqual(p,warehouse.get(piece.physical_id));assert.equal(p.kind,piece.packaging_kind);
  const asset=createLoadingUnitModel(p);
  asset.root.rotation.y=Math.PI/2;asset.root.scale.set(size[1]/p.width_m,size[2]/p.height_m,size[0]/p.length_m);
  const bounds=asset.getBounds(),extent=bounds.getSize(new T.Vector3());near(extent.x,size[0]);near(extent.z,size[1]);near(extent.y,size[2]);near(bounds.min.y,0);
  assert.equal(!!asset.root.getObjectByName('deck-board'),p.kind!=='parcel');
  asset.dispose();
 }
 const legacy={...model,business:{geometry_contract:'competition-orders-v2'},cargo:[{id:'OLD',inbound_pieces:[{physical_id:'OLD-1',size}]}]};
 assert.equal(packagingIndex(legacy).size,0);
 assert.equal(placementProfile({source_dimensions:size,unload_seq:1},true),undefined);
});
