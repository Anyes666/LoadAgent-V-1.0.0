import {test} from 'node:test';
import assert from 'node:assert/strict';
import {loadTS} from './asset_loader.mjs';
const {comparisonKind,dockUsage,dispatchedFleet,operatingFacts,recordedLoad,wholeCargoSum,reasonText}=await loadTS(new URL('../src/operationsFacts.ts',import.meta.url)).then(url=>import(url));
const load={physical_id:'box',cargo_id:'goods',placement_ref:'trip/1',start:30,end:40,load_seq:1,placement:{vehicle_id:'truck',x:100,y:50,z:25,dim_x:100,dim_y:50,dim_z:50}};
const trip={id:'trip',dock:1,lane:'长春',type:'货车',arrival:10,dock_start:20,load_start:30,departure:50,inner_m:[2,1,1],loads:[load]};
test('fleet list keeps documented limits, including a later visit, and leaves missing limits unknown',()=>{
 const data=model();
 assert.equal(dispatchedFleet(data)[0].volume,null);
 data.vehicles.push({...trip,max_weight:33000,max_volume:101});
 const [vehicle]=dispatchedFleet(data);
 assert.deepEqual([vehicle.weight,vehicle.volume,vehicle.trips],[33000,101,2]);
});
function model(){return {key:'RUN-4L02-COST',scope:'FOUR_LANE_EXPERIMENT',dataset_id:'plan',input_sha:'same',start:0,end:100,cursor:41,params:{forklifts:1},business:{strategy:'COST'},cargo:[{id:'goods',order:'order',lane:'长春',quantity:8,weight:16,volume:0.3,loaded_at:40,inbound_pieces:[{physical_id:'box'}]}],vehicles:[trip],events:[]}}
test('comparisons with different freight tariffs and admission rules are descriptive',()=>{
 const old=model(), current=model();
 old.business.competition={version:'S1_BATCH_V2',resource_profile:'four-dock-relay-v1',scenario:'BASE',call_mode:'near_start',metrics:{order_hash:'orders'}};
 current.key='new';
 current.business.competition={...old.business.competition,version:'COST_V2_REFERENCE_RESERVE_V1',dispatch_rule:'ECONOMIC_20H_V1'};
 assert.equal(comparisonKind(current,old),'descriptive');
 old.business.competition.dispatch_rule='ECONOMIC_20H_V1';
 assert.equal(comparisonKind(current,old),'controlled');
});
test('one departed trip, one whole order; waiting is minutes, geometry is not declared volume',()=>{const value=operatingFacts(model());assert.equal(value.shipped,1);assert.equal(value.used,1);assert.equal(value.wait,20/60);assert.equal(value.space,12.5);assert.equal(value.dock,null);assert.equal(value.total,undefined)});
test('vehicle wait is per trip; cargo wait starts when the whole order is ready and ends at trip loading start',()=>{
 const data=model();
 const cargo=(id,order,ready,pieces)=>({id,order,stored_at:ready,loaded_at:9000,inbound_pieces:pieces.map(physical_id=>({physical_id}))});
 const unit=(cargo_id,physical_id)=>({...load,cargo_id,physical_id,start:8900});
 data.cargo=[cargo('a','A',0,['a1','a2']),cargo('b','A',3600,['b1']),cargo('c','C',7200,['c1']),cargo('d','D',0,['d1'])];
 data.vehicles=[{...trip,arrival:6600,load_start:7200,departure:9100,loads:[unit('a','a1'),unit('b','b1'),unit('c','c1'),unit('a','a2')]}];
 const facts=operatingFacts(data);
 assert.deepEqual([facts.wait,facts.vehicleWaitTrips],[10,1]);
 assert.deepEqual([facts.cargoWaitHours,facts.cargoWaitOrders],[0.5,2]);
 data.vehicles[0].loads.pop();
 assert.deepEqual([operatingFacts(data).cargoWaitHours,operatingFacts(data).cargoWaitOrders],[0,1]);
});
test('missing or reversed timestamps and orders spanning multiple trips cannot supply an order wait',()=>{
 const data=model();
 data.cargo[0].stored_at=null;
 data.vehicles=[{...trip,arrival:null}];
 assert.equal(operatingFacts(data).wait,null);
 assert.equal(operatingFacts(data).cargoWaitHours,null);
 data.cargo[0].stored_at=31;
 assert.equal(operatingFacts(data).cargoWaitHours,null);
 data.cargo[0].stored_at=0;
 data.cargo[0].inbound_pieces.push({physical_id:'other'});
 data.vehicles.push({...trip,id:'second',loads:[{...load,physical_id:'other'}]});
 assert.equal(operatingFacts(data).cargoWaitOrders,0);
});
test('seven-dock order readiness precedes admission to staging',()=>{
 const data=model();
 data.business.seven={metrics:{terminal:{ON_TIME:1},known_cost_cents:0}};
 Object.assign(data.cargo[0],{arrival:0,stored_at:20});
 assert.equal(operatingFacts(data).cargoWaitHours,30/3600);
});
test('weight utilization divides loaded weight by rated capacity over departed trips',()=>{
 const data=model();
 data.vehicles=[
  {...trip,trip_weight:900,max_weight:1000},
  {...trip,id:'larger-trip',trip_weight:300,max_weight:3000},
  {...trip,id:'still-loading',departure:null},
 ];
 assert.equal(operatingFacts(data).weightUtilization,30);
 data.vehicles[1].max_weight=null;
 assert.equal(operatingFacts(data).weightUtilization,null);
 data.vehicles[1].max_weight=3000;
 data.vehicles[1].trip_weight=null;
 assert.equal(operatingFacts(data).weightUtilization,null);
});
test('an order with another record left behind is not complete; missing measurements do not become zeroes',()=>{const data=model();data.cargo.push({...data.cargo[0],id:'unshipped'});data.vehicles=[{...trip,inner_m:null,load_start:null}];const value=operatingFacts(data);assert.equal(value.shipped,0);assert.equal(value.space,null);assert.equal(value.wait,null)});
test('count trucks separately from trips; dock occupation is the union of overlapping intervals',()=>{const data=model();data.business.experiment={docks:2};data.vehicles.push({...trip,id:'second',dock_start:40,departure:80});assert.equal(dispatchedFleet(data)[0].trips,2);assert.equal(operatingFacts(data).used,1);assert.equal(dockUsage(data),30)});
test('saved placements preserve minimum corner, axes, order weight and physical membership',()=>{const data=model();const row=recordedLoad(data,trip).placements[0];assert.deepEqual(row.position_m,[1,0.5,0.25]);assert.deepEqual(row.scene_center_m,[1.5,0.5,0.75]);assert.equal(row.weight,null);assert.equal(row.volume,null);assert.equal(wholeCargoSum(data,[row],'volume'),0.3);assert.equal(wholeCargoSum(data,[row],'weight'),16);data.cargo[0].inbound_pieces.push({physical_id:'other'});assert.equal(wholeCargoSum(data,[row],'weight'),null)});
test('matched archives are classified; changed input, fleet or unknown conditions cannot imply controlled comparison',()=>{const left=model(),right={...model(),key:'RUN-4L02-S1',business:{strategy:'S1'}};assert.equal(comparisonKind(left,right),'descriptive');assert.equal(comparisonKind(left,{...right,input_sha:'different'}),null);left.business.experiment={docks:2,days:1,fleet:4,admitted:1,unit_count:1};right.business.experiment={...left.business.experiment};assert.equal(comparisonKind(left,right),'controlled');right.business.experiment.fleet=8;assert.equal(comparisonKind(left,right),null);right.business.experiment={};left.business.experiment={};assert.equal(comparisonKind(left,right),null)});
test('technical reason has a business meaning, not a fictional resolution',()=>{assert.equal(reasonText('NO_ELIGIBLE_ARRIVED_VEHICLE'),'尚无已到场且可服务该线路的车辆');assert.equal(reasonText('UNKNOWN_REASON'),'详见作业记录')});

test('historical inferred geometry switches to sequence while an explicit unit retains its source',()=>{
 const m=model();
 assert.equal(recordedLoad(m,trip).mode,'sequence');
 m.business.geometry_contract='competition-orders-v2';
 const explicit={...trip,loads:[{...load,dimension_source:'包装规格档案',unload_seq:2,can_stack:false,max_top_load_kg:0}]};
 const projected=recordedLoad(m,explicit);
 assert.equal(projected.mode,'spatial');
 assert.equal(projected.placements[0].dimension_source,'包装规格档案');
 assert.equal(projected.placements[0].unload_seq,2);
 assert.equal(projected.placements[0].can_stack,false);
});
