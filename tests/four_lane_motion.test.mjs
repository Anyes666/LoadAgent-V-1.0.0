import test from 'node:test';
import assert from 'node:assert/strict';
import {loadTS} from './asset_loader.mjs';

const {replayLayout,replayFrame,forkliftPose,vehiclePose}=await import(await loadTS(new URL('../src/centre3d/replay.ts',import.meta.url)));
const {motionSampler}=await import(await loadTS(new URL('../src/centre3d/motionWindows.ts',import.meta.url)));
const {tripReplayWindows}=await import(await loadTS(new URL('../src/warehouseReplayRange.ts',import.meta.url)));
const gap=(a,b)=>Math.hypot(...a.map((v,i)=>v-b[i]));
function fixture(){
  const receive=[-36,1.2,-18],stage=[-23,1.2,-20],size=[.6,.4,.5],cargoId='ORDER',physicalId='UNIT';
  const load={physical_id:physicalId,cargo_id:cargoId,load_seq:1,start:300,end:360,placement:{x:100,y:80,z:0,dim_x:60,dim_y:40,dim_z:50}};
  const task=(id,kind,actor,start,end,path)=>({id,kind,forklift_id:actor,start,end,path,origin:path[0],target:path.at(-1),home:path[0],
    cargo_id:cargoId,physical_id:kind==='RETURN'?undefined:physicalId,carrying:kind!=='RETURN',vehicle_id:kind==='LOAD_FROM_B2'?'TRIP':undefined});
  return {start:0,end:600,scope:'FOUR_LANE_EXPERIMENT',params:{forklifts:3},business:{strategy:'COST_V2'},zones:1,
    events:[{at:140,kind:'CALLED',vehicle_id:'TRIP'}],
    cargo:[{id:cargoId,order:cargoId,vehicle_id:'TRIP',zone:0,lane:'L',arrival:10,quantity:1,dimensions_m:[9,8,7],
      inbound_pieces:[{physical_id:physicalId,receive,stage,size,staged_at:44}]}],
    vehicles:[{id:'TRIP',lane:'L',dock:1,arrival:180,dock_start:300,dock_ready:300,loaded_at:360,departure:380,inner_m:[7,2.4,2.5],loads:[load]}],
    tasks:[task('RECEIVE','RECEIVE_TO_STAGE','FL-03',10,44,[receive,stage]),
           task('EMPTY','RETURN','FL-03',44,53,[stage,receive]),
           task('LOAD','LOAD_FROM_B2','FL-01',300,360,[stage,[42.5,1.35,-18]])]};
}
test('zero dock duration, cargo handoff, true unit dimensions and standby equipment',()=>{
  const m=fixture(),source=structuredClone(m),layout=replayLayout(m),v=m.vehicles[0],dt=1/120;
  const dock=vehiclePose(v,v.dock_start,layout),priorDock=vehiclePose(v,v.dock_start-dt,layout);
  assert.ok(gap(dock.position,priorDock.position)<.1);
  assert.equal(forkliftPose(m,'FL-02',300,layout).visible,false);
  const at=t=>replayFrame(m,t,0,layout).pieces.find(p=>p.id==='UNIT');
  assert.deepEqual(at(100).size,[.6,.5,.4]);
  const before=at(360-dt),after=at(360),p=vehiclePose(v,360,layout).position;
  assert.equal(after.local,true);assert.equal(after.vehicleId,'TRIP');
  const world=[p[0]+after.position[2],p[1]+after.position[1],p[2]-after.position[0]];
  assert.ok(gap(before.position,world)<.02);
  assert.deepEqual(m,source);
});
test('the renderer continues through a reconstructed empty return and samples the exact resting pose',()=>{
  const m=fixture(),layout=replayLayout(m),end=44+layout.fourLane.returnDurations.get('EMPTY');
  assert.ok(end>53);const sample=motionSampler(m,layout);
  assert.equal(sample((53+end)/2),(53+end)/2);
  const parked=t=>forkliftPose(m,'FL-03',t,layout);
  assert.deepEqual(parked(end),parked(end+1));
});

test('the trip preview starts at the first inbound frame and ends after the rendered departure',()=>{
  const m=fixture(),v=m.vehicles[0];
  v.load_start=v.dock_start;
  const layout=replayLayout(m);
  const [window]=tripReplayWindows(m.vehicles,m,m,layout);
  const sample=motionSampler(m,layout);
  const pose=at=>vehiclePose(v,sample(at),layout);
  assert.equal(window.start,164);
  assert.equal(window.end,392);
  assert.equal(pose(window.start).phase,'inbound');
  assert.ok(gap(pose(window.start).position,pose(window.start+8).position)>1);
  assert.equal(pose(v.departure+6).phase,'departing');
  assert.ok(gap(pose(v.departure).position,pose(v.departure+6).position)>1);
  assert.equal(pose(window.end).phase,'gone');
  assert.equal(pose(window.end).visible,false);
});


test('dedicated dock relay moves two distinct units concurrently and preserves custody across handoff',()=>{
 const m=fixture(),vehicle=m.vehicles[0],cargo=m.cargo[0];
 m.params.forklifts=8;m.business.experiment={trips:1,forklifts_per_dock:2};
 const l=vehicle.loads[0],p=cargo.inbound_pieces[0],exchange=[34,1.2,-18],target=[42.5,1.35,-18];
 vehicle.loads.push({...l,physical_id:'UNIT2',start:330,end:390,load_seq:2});
 cargo.inbound_pieces.push({...p,physical_id:'UNIT2'});
 vehicle.loaded_at=390;vehicle.departure=990;
 m.tasks=vehicle.loads.flatMap(load=>[
  {id:'F'+load.physical_id,kind:'FEED',forklift_id:'FL-01',start:load.start,end:load.start+30,origin:p.stage,target:exchange},
  {id:'L'+load.physical_id,kind:'LOAD_FROM_B2',forklift_id:'FL-02',start:load.start+30,end:load.end,origin:exchange,target}
 ].map(t=>({...t,cargo_id:cargo.id,physical_id:load.physical_id,dock:1,carrying:true,vehicle_id:vehicle.id,path:[t.origin,t.target]})));
 const layout=replayLayout(m),before=replayFrame(m,220,0,layout),mid=replayFrame(m,342,0,layout);
 assert.equal(new Set(before.forklifts.filter(f=>f.visible).map(f=>f.position.join(','))).size,8);
 assert.deepEqual(mid.forklifts.filter(f=>f.active).map(f=>[f.id,f.active.physical_id]),[['FL-01','UNIT2'],['FL-02','UNIT']]);
 const pieceAt=t=>replayFrame(m,t,0,layout).pieces.find(p=>p.id==='UNIT');
 for(const t of [329.999,330,330.001])assert.ok(gap(pieceAt(t).position,exchange)<.015);
 assert.equal(pieceAt(360).vehicleId,vehicle.id);
});

test('a long manifest unit retains the same three extents in storage, transfer and the trailer',()=>{
  const m=fixture(),unit=m.cargo[0].inbound_pieces[0],load=m.vehicles[0].loads[0];
  m.business.geometry_contract='competition-orders-v2';
  unit.size=[1.55,.43,.35];
  Object.assign(load.placement,{dim_x:155,dim_y:43,dim_z:35});
  const layout=replayLayout(m);
  for(const t of [100,320,360]){
    const piece=replayFrame(m,t,0,layout).pieces.find(p=>p.id===unit.physical_id);
    assert.deepEqual(piece.size,[1.55,.35,.43]);
  }
});
