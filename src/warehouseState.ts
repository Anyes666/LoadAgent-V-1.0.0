import type {PackagingKind} from './assets3d/replayPackaging';
import type {LoadingUnit} from './assets3d/loadingUnitModels';
export type Point=[number,number,number];
export type Load={packaging_kind?:PackagingKind;dimension_source?:string;unload_seq?:number;fragile?:boolean;can_stack?:boolean;max_top_load_kg?:number;cargo_id:string;physical_id:string;start:number;end:number;load_seq:number;b2_from?:number;b2_until?:number;b2_position?:Point;transfer_path?:Point[];placement_ref:string;placement:{layout_version?:string;x:number;y:number;z:number;dim_x:number;dim_y:number;dim_z:number}};
export type Cargo={exception_reason?:string|null;loading_unit?:LoadingUnit;id:string;order:string;waybill:string;lane:string;quantity:number;weight:number;volume:number;dimension_source:string;dimensions_m?:Point;arrival:number;unloaded_at:number;move_start:number;stored_at:number;slot:Point;slot_id:string;rack_id:string;zone:number;level:number;pick_start?:number;staged_at?:number;load_start?:number;loaded_at?:number;vehicle_id?:string;loads?:Load[];inbound_pieces?:{packaging_kind?:PackagingKind;physical_id:string;receive:Point;stage:Point;staged_at:number;size:Point;dimension_source?:string}[]};
export type Vehicle={blocking_pairs?:number;rule_results?:{rule_id:string;rule_name?:string;status:string}[];dispatch_economics?:{trigger:string;receipt_cents:number;transport_cents:number;wait_cents:number;contribution_cents:number};yardCallAt?:number;id:string;type:string;lane:string;arrival:number;dock:number;physical_vehicle?:string;trip_weight?:number|null;max_weight?:number|null;max_volume?:number|null;dock_start?:number;dock_ready?:number;load_start?:number;loaded_at?:number;departure?:number;loads?:Load[]};
export type Task={id:string;forklift_id:string;cargo_id:string;start:number;end:number;origin:Point;target:Point;home:Point;kind:string;physical_id?:string;vehicle_id?:string;dock?:number;provenance?:string;decision_id?:string;path?:Point[];reverse_legs?:number[];carrying?:boolean};
export type Event={vehicle_type?:string;decision_detail?:{why:string;dispatch_rule?:string};route?:string;cycle?:number;eligible?:string[];id:string;kind:string;at:number;source_kind:string;cargo_id?:string;vehicle_id?:string;slot_id?:string;physical_id?:string;reason?:string;until?:number;b2_slot?:number};
export type Params={unload_seconds:number;putaway_seconds:number;pick_seconds:number;forklifts:number;storage_mode:string};
export type Model={key:string;dataset_id:string;run_id:string|null;scope:string;filename:string;source_label:string;cursor:number;start:number;end:number;zones:number;cargo:Cargo[];vehicles:Vehicle[];tasks:Task[];events:Event[];conflicts:{cargo_id:string;reason:string;at:number}[];params:Params;business:{geometry_contract?:string;status:string;strategy?:string;placements:unknown[];experiment?:{trips:number;dock_by_route?:Record<string,number>;forklifts_per_dock?:number}}};
/** Completed trips have keyed visit IDs. A called vehicle may arrive and wait through the horizon. */
export function withExperimentYardVisits(model:Model|null):Model|null{
 if(!model?.business.experiment)return model;
 const tripIds=new Set(model.vehicles.map(v=>v.id)), calls=new Map<string,number>(), waiting:Vehicle[]=[];
 for(const e of model.events){
  const id=e.vehicle_id;if(!id||tripIds.has(id))continue;
  const cycle=id+'#'+e.cycle;
  if(e.kind==='CALLED')calls.set(cycle,e.at);
  if(e.kind==='VEHICLE_ARRIVAL'){
   waiting.push({id,type:e.vehicle_type??(model.scope==='FOUR_LANE_EXPERIMENT'?'13.75米':'车型未记录'),lane:e.eligible?.join('、')||'',arrival:e.at,
     dock:0,yardCallAt:calls.get(cycle)??e.at,loads:[]});
  }
 }
 return waiting.length?{...model,vehicles:[...model.vehicles,...waiting]}:model;
}
export type PlanCargoDimensions={id:string;raw:Record<string,unknown>};
export function withPlanDimensions(model:Model|null,rows:readonly PlanCargoDimensions[]|undefined):Model|null{
 if(!model||!rows?.length)return model;
 const dimensions=new Map<string,Point>();
 for(const row of rows){
  const size=['长度米','宽度米','高度米'].map(key=>{
   const value=row.raw[key];
   return typeof value==='number'||typeof value==='string'&&value.trim()?Number(value):NaN;
  });
  if(size.every(n=>Number.isFinite(n)&&n>0))dimensions.set(row.id,size as Point);
 }
 return {...model,cargo:model.cargo.map(c=>{
  const size=dimensions.get(c.id);
  return size?{...c,dimensions_m:size}:c;
 })};
}
export function warehouseBoxSize(c:Cargo):Point{
 const size=c.dimensions_m;
 return size?[size[0],size[2],size[1]]:[1.2,.8,1];
}
const formatter=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
export const stamp=(t:number)=>formatter.format(new Date(t*1000));
const indexes=new WeakMap<Model,{cargo:Map<string,Task[]>;forklifts:Map<string,Task[]>;staging:Map<string,Point>;tasks:Task[]}>();
export function taskIndex(m:Model){
 if(!indexes.has(m)){
  const cargo=new Map<string,Task[]>(),forklifts=new Map<string,Task[]>(),staging=new Map<string,Point>(),zones=new Map<number,number>(),byId=new Map(m.cargo.map(c=>[c.id,c]));
  // Spread record symbols within the virtual staging area; frozen model coordinates stay intact.
  for(const c of m.cargo){const i=zones.get(c.zone)||0;zones.set(c.zone,i+1);staging.set(c.id,[15.3+Math.floor(i%45/15)*1.7,Math.floor(i/45)*1.2,3.7-i%15*1.55])}
  const lastPosition=new Map<string,Point>();
  const tasks=m.tasks.map(original=>{
   const c=byId.get(original.cargo_id);const t={...original,home:lastPosition.get(original.forklift_id)||original.home};
   if(c&&t.kind==='PICK'){if(c.slot_id==='DIRECT-STAGING')t.origin=staging.get(c.id)!;t.target=staging.get(c.id)!}
   lastPosition.set(t.forklift_id,[t.target[0],0,t.target[2]]);
   if(!cargo.has(t.cargo_id))cargo.set(t.cargo_id,[]);cargo.get(t.cargo_id)!.push(t);
   if(!forklifts.has(t.forklift_id))forklifts.set(t.forklift_id,[]);forklifts.get(t.forklift_id)!.push(t);
   return t;
  });
  indexes.set(m,{cargo,forklifts,staging,tasks});
 }
 return indexes.get(m)!;
}
export const lerp=(a:Point,b:Point,k:number):Point=>a.map((v,i)=>v+(b[i]-v)*Math.max(0,Math.min(1,k))) as Point;
export function travel(a:Point,b:Point,k:number):Point{if(a.every((v,i)=>v===b[i]))return a;const path:Point[]=[a,[a[0],0,12],[b[0],0,12],b];const lengths=path.slice(1).map((p,i)=>Math.hypot(p[0]-path[i][0],p[2]-path[i][2]));let d=Math.max(0,Math.min(1,k))*lengths.reduce((s,n)=>s+n,0);for(let i=0;i<lengths.length;i++){if(d<=lengths[i])return lerp(path[i],path[i+1],lengths[i]?d/lengths[i]:1);d-=lengths[i]}return b}
export function cargoStatus(c:Cargo,t:number){if(t<c.arrival)return '待到场';if(c.exception_reason)return '异常待核验';if(c.loaded_at!=null&&t>=c.loaded_at)return '已装车';if(c.load_start!=null&&t>=c.load_start)return '规划装车中';if(c.staged_at!=null&&t>=c.staged_at)return '出库暂存';if(c.pick_start!=null&&t>=c.pick_start)return '虚拟拣选';if(t>=c.stored_at)return c.slot_id==='DIRECT-STAGING'?'直发暂存':'在库';if(t>=c.move_start)return '虚拟上架';if(t>=c.unloaded_at)return '收货暂存';return '虚拟卸货'}
export function vehicleStatus(v:Vehicle,t:number){if(t<v.arrival)return '待到场';if(v.departure!=null&&t>=v.departure)return '已离场';if(v.loaded_at!=null&&t>=v.loaded_at)return '装车完成';if(v.load_start!=null&&t>=v.load_start)return '规划装车中';return '等待作业'}
export function warehouseCounts(m:Model|null,t:number){
 const counts={pending:0,inbound:0,stored:0,storedUnits:0,picking:0,loading:0,departed:0};
 for(const c of m?.cargo||[]){const status=cargoStatus(c,t);if(status==='待到场')counts.pending++;else if(['虚拟卸货','收货暂存','虚拟上架'].includes(status))counts.inbound++;else if(['在库','直发暂存','出库暂存'].includes(status)){counts.stored++;counts.storedUnits+=c.quantity}else if(status==='虚拟拣选')counts.picking++}
 for(const v of m?.vehicles||[]){const status=vehicleStatus(v,t);if(status==='规划装车中')counts.loading++;else if(status==='已离场')counts.departed++}
 return counts;
}
export const dock=(v:Vehicle):Point=>[25,0,-9+(v.dock-1)*9];
export function cargoPosition(c:Cargo,t:number,m:Model):Point{
 const status=cargoStatus(c,t);const task=taskIndex(m).cargo.get(c.id)?.find(x=>x.start<=t&&x.end>t);
 if(task){const k=(t-task.start)/(task.end-task.start);return k<.25?task.origin:travel(task.origin,task.target,(k-.25)/.75)}
 if(status==='已装车'){const v=m.vehicles.find(v=>v.id===c.vehicle_id);return v?dock(v):[20,0,0]}
 if(status==='规划装车中')return [18,0,-7+(m.vehicles.find(v=>v.id===c.vehicle_id)?.dock||1)*8-8];
 if(status==='出库暂存'||status==='直发暂存')return taskIndex(m).staging.get(c.id)!;
 if(status==='在库')return c.slot;
 if(status==='虚拟卸货')return lerp([-29,0,-8],[-20,0,-8],(t-c.arrival)/(c.unloaded_at-c.arrival));
 return [-20,0,-8+(c.zone%8)*1.2];
}
export const eventNames:Record<string,string>={ORDER_OPEN:'开单',LOADING_COMPLETED:'装车完成',RESOURCE_ACQUIRED:'分配作业资源',RESOURCE_RELEASED:'释放作业资源',COST_BOOKED:'费用入账',HORIZON_END:'本次作业周期结束',NO_PLAN:'本轮未安排装车',WAIT:'等待集货',START:'启动装车',CALLED:'调派车辆',START_LOADING:'开始装车',VEHICLE_RETURN:'车辆返场',RESOURCE_BLOCK:'等待资源',MANUAL_REVIEW_WAIT:'等待人工复核',MANUAL_REVIEW_STARTED:'人工复核中',MANUAL_REVIEW_COMPLETED:'人工复核完成',MANUAL_SECURING_STARTED:'整车固定中',MANUAL_SECURING_COMPLETED:'整车固定完成',READY_TO_DEPART:'具备离场条件',CARGO_ARRIVAL:'货物到场',VEHICLE_ARRIVAL:'车辆到场',UNLOAD:'虚拟卸货',RECEIVE:'收货暂存',PUTAWAY:'叉车上架',STORED:'虚拟上架完成',PICK:'虚拟拣选',STAGED:'暂存就绪',LOAD:'规划装载',LOADED:'货物装入车厢',DEPARTURE:'车辆发车',CONFLICT:'时间冲突',
 COST_ADVICE:'调度决策',STAGING_RESERVED:'暂存货位分配',PIECE_STAGED:'货物进入暂存',
 STAGING_RELEASED:'暂存货位释放',SHIFT_ENDED:'仿真收班',DOCK_APPROACH:'车辆开始靠台',
 SHARED_CORRIDOR_ACQUIRED:'进入 B2 共用通道',SHARED_CORRIDOR_RELEASED:'释放 B2 共用通道',
 EQUIPMENT_WAIT:'设备等待',DOCK_DEPARTURE_CHECK:'离场检查',
 DOCK_READY:'车辆靠台完成',FEED_PICKED:'供托设备取货',B2_DROPPED:'供托放入 B2',
 B2_PICKED:'装车设备从 B2 取货',PIECE_PLACED:'货物入厢放置',DOCK_DEPARTED:'车辆离场',
};
export function eventColor(e:Event){return e.kind==='CONFLICT'?'#da4554':e.kind==='DEPARTURE'?'#16a772':e.kind==='VEHICLE_ARRIVAL'?'#e29828':e.source_kind==='INPUT_PLAN'?'#1358e8':e.source_kind==='PLANNED_LOADING_REPLAY'?'#885cdb':'#11a5b5'}

export const equipmentEventNames:Record<string,string>={MANUAL_REVIEW_WAIT:'等待人工复核',MANUAL_REVIEW_STARTED:'人工复核中',MANUAL_REVIEW_COMPLETED:'人工复核完成',MANUAL_SECURING_STARTED:'整车固定中',MANUAL_SECURING_COMPLETED:'整车固定完成',READY_TO_DEPART:'具备离场条件',
 DOCK_APPROACH:'车辆开始靠台',DOCK_READY:'车辆靠台完成',FEED_PICKED:'供托设备取货',
 B2_DROPPED:'供托放入 B2',B2_PICKED:'装车设备从 B2 取货',
 PIECE_PLACED:'货物入厢放置',DOCK_DEPARTED:'车辆离场',
};

const receiveQueueIndex=new WeakMap<Model,Map<string,number[]>>();
export function receivingQueue(model:Model|null,t:number){
 if(!model||model.scope==='FOUR_LANE_EXPERIMENT'||model.business.strategy!=='COST_V2'||!model.cargo.some(c=>c.inbound_pieces))return null;
 let pickups=receiveQueueIndex.get(model);
 if(!pickups){
  pickups=new Map();
  for(const task of model.tasks){
   if(task.kind!=='RECEIVE_PICK')continue;
   const times=pickups.get(task.cargo_id)??[];
   times.push(task.end);
   pickups.set(task.cargo_id,times);
  }
  receiveQueueIndex.set(model,pickups);
 }
 const lanes=new Map<string,{lane:string;pieces:number;orders:Set<string>}>();
 let pieces=0;
 const orders=new Set<string>();
 for(const c of model.cargo){
  if(c.unloaded_at>t)continue;
  const moved=pickups.get(c.id)?.filter(at=>at<=t).length??0;
  const queued=Math.max(0,c.quantity-moved);
  if(!queued)continue;
  const lane=lanes.get(c.lane)??{lane:c.lane,pieces:0,orders:new Set<string>()};
  lane.pieces+=queued; lane.orders.add(c.order); lanes.set(c.lane,lane);
  pieces+=queued; orders.add(c.order);
 }
 return {pieces,orders:orders.size,lanes:[...lanes.values()].sort((a,b)=>a.lane.localeCompare(b.lane,'zh-CN'))};
}

export function placementOverlaps(tasks:readonly Task[]){
 const placements=tasks.filter(task=>task.kind==='LOAD_PLACE'&&task.dock!=null);
 const overlaps:{start:number;end:number}[]=[];
 for(const a of placements)for(const b of placements){
  if(a.dock!>=b.dock!)continue;
  const start=Math.max(a.start,b.start),end=Math.min(a.end,b.end);
  if(start<end)overlaps.push({start,end});
 }
 return overlaps.sort((a,b)=>a.start-b.start);
}

const dockTaskLabels:Record<string,string>={
 FEED_APPROACH:'供托叉车前往取货',FEED_PICK:'供托叉车取货',
 FEED_TO_CORRIDOR:'运往 B2 通道',FEED_WAIT:'等待 B2 通道释放',FEED_TO_B2:'供托送往 B2',
 FEED_HANDOFF:'放入 B2',LOADER_APPROACH:'装车设备前往 B2',LOADER_HANDOFF:'装车设备从 B2 取货',
 LOAD_FROM_B2:'向车厢转运',LOAD_PLACE:'正在入厢放置',LOADER_RETURN:'装车设备退出',
};
const dockWaitLabels:Record<string,string>={
 B2_FULL:'等待 B2 空位',HANDOFF_BUSY:'等待 B2 通道释放',FEEDER_BUSY:'等待供托叉车',
 LOADER_BUSY:'等待本月台装车设备',
};

export function dockProgress(v:Vehicle,t:number,tasks:readonly Task[],events:readonly Event[]){
 const loads=v.loads??[];
 const loaded=loads.filter(load=>load.end<=t).length;
 const active=tasks.filter(task=>task.start<=t&&t<task.end);
 const wait=events.find(event=>event.kind==='EQUIPMENT_WAIT'&&event.at<=t&&t<(event.until??event.at));
 const action=active.find(task=>task.kind==='LOAD_PLACE')??active.find(task=>task.kind==='LOAD_FROM_B2')
  ??active.find(task=>dockTaskLabels[task.kind]);
 const human=events.find(e=>['MANUAL_REVIEW_WAIT','MANUAL_REVIEW_STARTED','MANUAL_SECURING_STARTED'].includes(e.kind)&&e.at<=t&&t<(e.until??e.at));
 const ready=events.some(e=>e.kind==='READY_TO_DEPART'&&e.at<=t);
 const phase=human?eventNames[human.kind]:ready?'具备离场条件':t<(v.dock_ready??v.dock_start??t)?'正在靠台':
  v.loaded_at!=null&&t>=v.loaded_at?'装毕 · 离场检查':
  action?dockTaskLabels[action.kind]:
  wait?dockWaitLabels[wait.reason??'']??'等待资源':'等待下一件货';
 return {loaded,total:loads.length,phase};
}
