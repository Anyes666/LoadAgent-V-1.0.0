import {hasDeclaredDimensions} from './assets3d/replayPackaging';
import type {Model,Vehicle,Event,Point} from './warehouseState';
import type {VehicleLoad,Placement} from './loadingTypes';

export type TaskChoice={id:string;display_name?:string;created_at?:string};
type SevenMetrics={rules:string;orders:number;trips:number;volume_pct:number;weight_pct:number|null;known_cost_cents:number;delay_seconds:number;cargo_wait_seconds:number;totals:Record<string,number>;regular:Record<string,number>;terminal:Record<string,number>;exception_reasons:Record<string,number>};
export type Ledger=Model & {input_sha?:string;business:Model['business'] & {competition?:{dispatch_rule?:string;resource_profile?:string;version:string;metrics:{cost_cents:number;order_hash:string;receipt_cents?:number;contribution_cents?:number;loss_trips?:number};scenario:string;call_mode:string};seven?:{metrics:SevenMetrics;exceptions?:Record<string,string>;resource_config:Record<string,number|string>};experiment?:{fleet:number;days:number;docks:number;admitted:number;unit_count:number;shipped:number;pending:number;trips:number;total:number;within48:number}}};
export const numberText=(value:number|null|undefined,digits=1)=>value==null||!Number.isFinite(value)?'—':value.toLocaleString('zh-CN',{maximumFractionDigits:digits});
export function strategyBadge(strategy?:string,version?:string,rule?:string){
 if(version==='S1_BATCH_V2'&&rule==='ECONOMIC_20H_V1')return '成本驱动的动态集货配载';
 if(version==='S1_BATCH_V2')return 'S1 · 规则调度';
 if(version==='COST_V2_REFERENCE_RESERVE_V1')return 'COST · 车源保护';
 return strategy||'策略未记录';
}
export function taskName(task:TaskChoice,ordinal?:number){
 const label=task.display_name?.trim();
 const standard=(text:string)=>text.replace(/COST(?:_V2|_NATIVE)?/g,'成本择时方案').replace(/\bS1\b/g,'常规配载方案');
 if(label&&!label.startsWith('RUN-'))return standard(label);
 const match=/^RUN-(?:(\d+)D-(\d+)V|4L02)-(COST|S1)$/.exec(task.id);
 if(match)return (match[1]?`${match[1]}天 · ${Number(match[2])}辆 · `:'四线路 · ')+standard(match[3]);
 return task.id.startsWith('PREVIEW')?'计划预览':`${task.created_at?.slice(5,16).replace('T',' ')||'运输作业'}${ordinal==null?'':' · '+(ordinal+1)}`;
}
export function planName(filename:string){return filename.replace(/\.(xlsx?|csv|json)$/i,'').replace(/货物事件计划/g,'运输计划')}
export function dockUsage(model:Ledger){
 const count=model.business.seven?7:model.business.experiment?.docks,start=model.start,end=model.end;if(!count||end<=start)return null;
 const windows=new Map<number,number[][]>();for(const trip of model.vehicles){if(trip.departure==null)continue;if(trip.dock_start==null||trip.dock<1||trip.dock>count||trip.departure<trip.dock_start)return null;const spans=windows.get(trip.dock)??[];spans.push([Math.max(start,trip.dock_start),Math.min(end,trip.departure)]);windows.set(trip.dock,spans)}
 let occupied=0;for(const spans of windows.values()){let last=start;for(const [from,to] of spans.sort((a,b)=>a[0]-b[0])){occupied+=Math.max(0,to-Math.max(from,last));last=Math.max(last,to)}}return 100*occupied/(count*(end-start));
}
export function wholeCargoSum(model:Ledger,shown:Placement[],field:'weight'|'volume'){
 const grouped=new Map<string,Set<string>>();for(const row of shown){const group=grouped.get(row.cargo_id)??new Set();group.add(row.physical_id);grouped.set(row.cargo_id,group)}let sum=0;const cargo=new Map(model.cargo.map(row=>[row.id,row]));for(const [id,group] of grouped){const row=cargo.get(id);if(!row?.inbound_pieces?.length||row.inbound_pieces.length!==group.size||!row.inbound_pieces.every(piece=>group.has(piece.physical_id))||!Number.isFinite(row[field]))return null;sum+=row[field]}return sum;
}
function tripWeightUtilization(trips:Vehicle[]){
 let loadedKg=0,capacityKg=0;
 for(const trip of trips){
  const {trip_weight:weight,max_weight:capacity}=trip;
  if(weight==null||!Number.isFinite(weight)||weight<0||capacity==null||!Number.isFinite(capacity)||capacity<=0)return null;
  loadedKg+=weight;
  capacityKg+=capacity;
 }
 return capacityKg>0?100*(loadedKg/capacityKg):null;
}
export function operatingFacts(model:Ledger){
 const trips=model.vehicles.filter(trip=>trip.departure!=null),cargo=new Map(model.cargo.map(row=>[row.id,row]));
 const tripByCargo=new Map<string,Vehicle|null>();
 for(const trip of trips){
  for(const load of trip.loads??[]){
   const previous=tripByCargo.get(load.cargo_id);
   tripByCargo.set(load.cargo_id,previous===undefined||previous===trip?trip:null);
  }
 }
 const departedPieces=new Set(trips.flatMap(trip=>(trip.loads??[]).map(load=>load.physical_id)));
 const byOrder=new Map<string,string[]>();for(const row of model.cargo){const key=row.order||row.id;const ids=byOrder.get(key)??[];ids.push(row.id);byOrder.set(key,ids)}
 const complete=new Set<string>();
 let cargoWaitSeconds=0,cargoWaitOrders=0;
 for(const [order,ids] of byOrder){
  if(!ids.every(id=>{const row=cargo.get(id);return tripByCargo.has(id)&&row?.loaded_at!=null&&(row.inbound_pieces??[]).every(piece=>departedPieces.has(piece.physical_id))}))continue;
  complete.add(order);
  const trip=tripByCargo.get(ids[0]);
  if(trip?.load_start==null||!Number.isFinite(trip.load_start)||!ids.every(id=>tripByCargo.get(id)===trip))continue;
  // Seven-dock replays record order readiness at arrival and staging admission at stored_at.
  const readyTimes=ids.map(id=>{const row=cargo.get(id)!;return model.business.seven?row.arrival:row.stored_at});
  if(!readyTimes.every(Number.isFinite))continue;
  const readyAt=readyTimes.reduce((latest,at)=>Math.max(latest,at));
  if(readyAt>trip.load_start)continue;
  cargoWaitSeconds+=trip.load_start-readyAt;
  cargoWaitOrders++;
 }
 const declared=model.business.experiment;
 const waits=trips.filter(trip=>Number.isFinite(trip.arrival)&&trip.load_start!=null&&Number.isFinite(trip.load_start)&&trip.load_start>=trip.arrival);
 const volumes=trips.map(trip=>trip as Vehicle&{inner_m?:number[]}).flatMap(trip=>{
  const dims=trip.inner_m;if(!dims||dims.length!==3||dims.some(value=>!(value>0))||!trip.loads?.length)return [];
  const cubes=trip.loads.map(load=>load.placement.dim_x*load.placement.dim_y*load.placement.dim_z/1e6);
  return cubes.every(value=>Number.isFinite(value)&&value>0)?[100*cubes.reduce((sum,value)=>sum+value,0)/dims.reduce((volume,value)=>volume*value,1)]:[];
 });
 return {vehicleWaitTrips:waits.length,cargoWaitOrders,cargoWaitHours:cargoWaitOrders?cargoWaitSeconds/cargoWaitOrders/3600:null,
  dock:dockUsage(model),orders:byOrder.size,admitted:new Set(byOrder.keys()),complete,shipped:declared?.shipped??complete.size,trips:trips.length,used:new Set(trips.flatMap(trip=>(trip.loads??[]).map(load=>(load.placement as {vehicle_id?:string}).vehicle_id).filter((id):id is string=>!!id))).size||null,wait:waits.length?waits.reduce((sum,trip)=>sum+trip.load_start!-trip.arrival,0)/waits.length/60:null,space:model.business.seven?.metrics.volume_pct??(volumes.length===trips.length&&volumes.length?volumes.reduce((sum,value)=>sum+value,0)/volumes.length:null),weightUtilization:model.business.seven?.metrics.weight_pct??tripWeightUtilization(trips),total:model.business.seven?model.business.seven.metrics.known_cost_cents/100:model.business.competition?model.business.competition.metrics.cost_cents/100:declared?.total,within48:model.business.seven?.metrics.terminal.ON_TIME??declared?.within48};
}
export function comparable(left:Ledger,right:Ledger){const a=left.business.experiment,b=right.business.experiment;return !!(a&&b&&[a.fleet,a.days,a.docks,a.admitted,a.unit_count].every(n=>Number.isFinite(n))&&left.business.strategy&&right.business.strategy&&left.key!==right.key&&left.input_sha&&left.input_sha===right.input_sha&&left.dataset_id===right.dataset_id&&left.business.strategy!==right.business.strategy&&a.fleet===b.fleet&&a.days===b.days&&a.docks===b.docks&&a.admitted===b.admitted&&a.unit_count===b.unit_count&&left.start===right.start&&left.end===right.end)}
export function comparisonKind(left:Ledger,right:Ledger){
 if(left.business.competition&&right.business.competition){
  const a=left.business.competition,b=right.business.competition;
  if(!left.input_sha||left.input_sha!==right.input_sha||left.dataset_id!==right.dataset_id||a.metrics.order_hash!==b.metrics.order_hash||a.scenario!==b.scenario||a.call_mode!==b.call_mode||left.start!==right.start||left.end!==right.end)return null;
  if((a.dispatch_rule??'NATIVE')!==(b.dispatch_rule??'NATIVE'))return 'descriptive';
  if(a.resource_profile===b.resource_profile&&a.version!==b.version)return 'controlled';
  return a.version===b.version&&a.resource_profile!==b.resource_profile?'descriptive':null;
 }
 if(left.business.seven&&right.business.seven&&left.input_sha===right.input_sha&&left.dataset_id===right.dataset_id&&left.business.seven.metrics.rules!==right.business.seven.metrics.rules&&JSON.stringify(left.business.seven.resource_config)===JSON.stringify(right.business.seven.resource_config))return 'controlled';
 if(left.business.competition?.dispatch_rule==='ECONOMIC_20H_V1'||right.business.competition?.dispatch_rule==='ECONOMIC_20H_V1')return null;
 if(comparable(left,right))return 'controlled';
 if(left.business.experiment||right.business.experiment||left.scope!=='FOUR_LANE_EXPERIMENT'||right.scope!==left.scope)return null;
 const sides=new Set([left.key,right.key]);if(!sides.has('RUN-4L02-COST')||!sides.has('RUN-4L02-S1'))return null;
 const params=(m:Ledger)=>JSON.stringify(Object.entries(m.params).sort(([a],[b])=>a.localeCompare(b)));
 return left.input_sha&&left.input_sha===right.input_sha&&left.dataset_id===right.dataset_id&&left.start===right.start&&left.end===right.end&&params(left)===params(right)?'descriptive':null;
}
export function dispatchedFleet(model:Ledger){
 const seen=new Map<string,{id:string;type:string;weight:number|null;volume:number|null;lanes:Set<string>;arrival:number;trips:number}>();
 for(const trip of model.vehicles){if(trip.departure==null)continue;const ids=new Set((trip.loads??[]).map(load=>(load.placement as {vehicle_id?:string}).vehicle_id).filter((id):id is string=>!!id));
  for(const id of ids){
   const row=seen.get(id)??{id,type:trip.type,weight:null,volume:null,lanes:new Set<string>(),arrival:trip.arrival,trips:0};
   row.weight??=trip.max_weight??null;
   row.volume??=trip.max_volume??null;
   row.lanes.add(trip.lane);row.arrival=Math.min(row.arrival,trip.arrival);row.trips++;seen.set(id,row);
  }
 }return [...seen.values()];
}
export function reasonText(reason?:string){
 if(!reason)return '';const labels:Record<string,string>={NO_FEASIBLE_BOOKING_LOAD:'已到货订单未找到满足尺寸、承压和卸货顺序的整票试装方案',NO_ELIGIBLE_ARRIVED_VEHICLE:'尚无已到场且可服务该线路的车辆',WAREHOUSE_RESOURCE_BUSY:'当前仓储作业资源正在使用',STAGING_NO_WHOLE_ORDER_FITS:'暂存区剩余空间放不下下一笔完整订单',HORIZON_REMAINING:'截至作业周期结束仍有订单待处理'};
 return labels[reason]??(/^[A-Z][A-Z_0-9]+$/.test(reason)?'详见作业记录':reason);
}
export function decisionCopy(event:Event){
 const texts:Record<string,[string,string]>={WAIT:['继续集货','这批货暂不启动装车'],START:['启动装车','本次选中的货物进入装车安排'],CALLED:['调派车辆','已发出叫车安排'],RESOURCE_BLOCK:['等待作业资源','相关作业暂缓'],EQUIPMENT_WAIT:['搬运设备等待','当前搬运工序暂停'],DEPARTURE:['车辆发车','本车次完成离场'],START_LOADING:['开始装车','货物按已保存的装序入厢']};
 return texts[event.kind];
}
export function legacyCargoGeometry(model:Model|null){
 return !!model && ['FOUR_LANE_EXPERIMENT','SOCIAL_SEVEN_V11'].includes(model.scope) && !hasDeclaredDimensions(model.business.geometry_contract);
}
export function recordedLoad(model:Ledger,trip:Vehicle):VehicleLoad{
 const source=trip as Vehicle&{inner_m?:Point;max_weight?:number;max_volume?:number};const cargo=new Map(model.cargo.map(row=>[row.id,row]));
 const arrivals=new Map(model.events.filter(e=>e.kind==='LOADED'&&e.physical_id).map(e=>[e.physical_id,e]));
 const placements:Placement[]=[...(trip.loads??[])].sort((a,b)=>a.load_seq-b.load_seq).map(load=>{
  const rec=cargo.get(load.cargo_id),item=load as typeof load&{unit_weight?:number;unit_volume?:number;event_id?:string;source_dimensions?:Point};const raw=load.placement;
  const pos=[raw.x,raw.y,raw.z].map(n=>n/100),dims=[raw.dim_x,raw.dim_y,raw.dim_z].map(n=>n/100),spatial=pos.every(Number.isFinite)&&dims.every(n=>Number.isFinite(n)&&n>0);
  const eventId=item.event_id??arrivals.get(load.physical_id)?.id;
  return {packaging_kind:load.packaging_kind,loading_unit:rec?.loading_unit,id:model.key+'/'+load.placement_ref,id_basis:'装车记录',physical_id:load.physical_id,cargo_id:load.cargo_id,order_id:rec?.order||'',waybill:rec?.waybill,lane:rec?.lane||trip.lane,quantity:rec?.quantity??0,record_weight:rec?.weight??null,record_volume:rec?.volume??null,weight:item.unit_weight??null,volume:item.unit_volume??null,source_dimensions:item.source_dimensions??rec?.inbound_pieces?.find(piece=>piece.physical_id===load.physical_id)?.size??[null,null,null],dimension_source:load.dimension_source??rec?.dimension_source??'未记录',unload_seq:load.unload_seq,can_stack:load.can_stack,fragile:load.fragile,max_top_load_kg:load.max_top_load_kg,load_seq:load.load_seq,position_m:spatial?pos:null,size_m:spatial?dims:null,scene_center_m:spatial?[pos[0]+dims[0]/2,pos[2]+dims[2]/2,pos[1]+dims[1]/2]:null,scene_size_m:spatial?[dims[0],dims[2],dims[1]]:null,orientation:null,start:load.start,end:load.end,placement_ref:load.placement_ref,target:eventId?{dataset_id:model.dataset_id,key:model.key,event_id:eventId,event_time:load.end,entity_type:'cargo',entity_id:load.cargo_id,zone:rec?.zone??0,source_type:'装车记录'}:null};
 });
 return {schema:'recorded-trip',dataset_id:model.dataset_id,key:model.key,vehicle_id:trip.id,strategy:model.business.strategy||'',source_label:model.source_label,blocking_pairs:trip.blocking_pairs,rule_results:trip.rule_results,mode:!placements.length?'empty':!legacyCargoGeometry(model)&&source.inner_m&&placements.every(row=>row.position_m)?'spatial':'sequence',issues:legacyCargoGeometry(model)?['历史货形来自仿真推算，缺少逐单元原始尺寸，仅显示装载顺序。']:[],coordinate_contract:'原车厢坐标',cursor:model.cursor,vehicle:{id:trip.id,type:trip.type,lane:trip.lane,inner_m:source.inner_m??null,outer_length_m:null,max_weight:source.max_weight??null,max_volume:source.max_volume??null,arrival:new Date(trip.arrival*1000).toISOString(),load_start:trip.load_start??null,loaded_at:trip.loaded_at??null,departure:trip.departure??null},placements,statistics:{records:new Set(placements.map(row=>row.cargo_id)).size,orders:new Set(placements.map(row=>row.order_id)).size,placements:placements.length,planned_units:placements.length,completed_simulation_units:placements.filter(row=>row.end!=null&&row.end<=model.cursor).length,weight:null,volume:null,dimension_source:'已保存装车位置'}};
}
