import type {Cargo,Load,Model,Point,Task,Vehicle} from '../warehouseState';
import {cargoStatus,lerp,warehouseBoxSize} from '../warehouseState';
import {buildFourLaneMotion,relayHome,sampleRun} from './fourLaneMotion';
import {FLOOR,LINES} from './sceneData';
import {FORKLIFT_LOAD_REACH} from './assets3d/factory';
import {vehicleExitTime,vehicleReplayTiming} from './vehicleReplayTiming';

// Display coordinates only. Source slots, allocation, times and Placement stay immutable.
const DOCK_X=42.5;
export function replayLayout(m:Model){
 const seven=m.scope==='SOCIAL_SEVEN_V11';
 const paired=m.business.experiment?.forklifts_per_dock===2;
 const timing=vehicleReplayTiming(m);
 const {timed,dockWindows}=timing;
 const sharedStaging=timed&&m.tasks.some(t=>t.kind==='RECEIVE_TO_STAGE'&&t.reverse_legs?.length);
 const waiting=new Map<string,Point>();
 if(timed){
  const sorted=[...m.vehicles].sort((a,b)=>a.id.localeCompare(b.id));
  if(!seven&&m.scope!=='FOUR_LANE_EXPERIMENT')sorted.forEach((v,i)=>waiting.set(v.id,[61+Math.floor(i/12)*18,1.35,22-i%12*4]));
  const busyUntil:number[]=[];
  if(seven||m.scope==='FOUR_LANE_EXPERIMENT')for(const v of [...sorted].sort((a,b)=>a.arrival-b.arrival)){
   let i=busyUntil.findIndex(end=>end<=v.arrival);
   if(i<0)i=busyUntil.length;
   busyUntil[i]=v.dock_ready??v.dock_start??v.departure??Infinity;
   waiting.set(v.id,[61+Math.floor(i/12)*18,1.35,22-i%12*4]);
  }
 }
 const byCargo=new Map(m.cargo.map(c=>[c.id,c])),byVehicle=new Map(m.vehicles.map(v=>[v.id,v]));
 const transfers=new Map<string,Task>();
 const tasksByForklift=new Map<string,Task[]>(),loadsByCargo=new Map<string,NonNullable<Cargo['loads']>>();
 const receivingStart=new Map<string,number>();
 for(const t of m.tasks){
  if(!tasksByForklift.has(t.forklift_id))tasksByForklift.set(t.forklift_id,[]);
  tasksByForklift.get(t.forklift_id)!.push(t);
  if(t.kind==='LOAD_FROM_B2'&&t.physical_id)transfers.set(t.physical_id,t);
  if(t.kind==='RECEIVE_APPROACH'&&t.physical_id)receivingStart.set(t.physical_id,t.start);
 }
 tasksByForklift.forEach(ts=>ts.sort((a,b)=>a.start-b.start));
 for(const v of m.vehicles)for(const l of v.loads||[]){if(!loadsByCargo.has(l.cargo_id))loadsByCargo.set(l.cargo_id,[]);loadsByCargo.get(l.cargo_id)!.push(l)}
 const fourLane=m.scope==='FOUR_LANE_EXPERIMENT'?buildFourLaneMotion(m,tasksByForklift):undefined;
 if(dockWindows.size){
  const occupied=new Map<number,number[]>();
  for(const v of [...m.vehicles].sort((a,b)=>a.arrival-b.arrival)){
   const window=dockWindows.get(v.id);if(!window)continue;
   const bays=occupied.get(v.dock)??[];occupied.set(v.dock,bays);
   let i=bays.findIndex(end=>end<=window.inbound);if(i<0)i=bays.length;
   bays[i]=window.ready;
   const dockZ=LINES[v.dock-1].z;
   waiting.set(v.id,[76,1.35,dockZ+(v.dock===1?-1:1)*(4.1+i*4.1)]);
  }
 }
 const dimensions=new Map(m.vehicles.map(v=>[v.id,vehicleDimensions(v)]));
 const loadByPiece=new Map(m.vehicles.flatMap(v=>(v.loads??[]).map(l=>[l.physical_id,l] as const)));
 const lanes=[...new Set([...m.cargo.map(c=>c.lane),...m.vehicles.map(v=>v.lane)])].sort();
 const line=(lane:string)=>lanes.indexOf(lane)%7;
 const slots=new Map<string,Point>();const offsets=new Map<string,number>();
 for(const c of m.cargo){const key=c.zone+':'+c.lane,n=offsets.get(key)||0;offsets.set(key,n+1);slots.set(c.id,[-22+(n%10)*1.8,FLOOR+Math.floor(n/40)*.8,LINES[line(c.lane)].z-2+Math.floor(n/10)%4*.95])}
 const stage=(c:Cargo):Point=>slots.get(c.id)!;
 const receiving=(c:Cargo):Point=>[-36,FLOOR,LINES[line(c.lane)].z];
 const dockLine=(v:Vehicle)=>Math.max(0,Math.min(6,(v.dock||1)-1));
 const outbound=(c:Cargo):Point=>{const v=byVehicle.get(c.vehicle_id||'');return [32,FLOOR,LINES[v?dockLine(v):line(c.lane)].z]};
 const endpoints=(task:Task):[Point,Point]=>{const c=byCargo.get(task.cargo_id)!;return timed&&task.path?.length?[task.path[0],task.path[task.path.length-1]]:task.kind==='PICK'?[stage(c),outbound(c)]:[receiving(c),stage(c)]};
 return {seven,paired,fourLane,...timing,dimensions,loadByPiece,sharedStaging,transfers,waiting,receivingStart,lanes,line,dockLine,stage,receiving,outbound,endpoints,byVehicle,tasksByForklift,loadsByCargo};
}
export function route(a:Point,b:Point,k:number):Point{
 return followPath([a,[a[0],a[1],b[2]],b],k);
}
function followPath(points:Point[],k:number):Point{
 const distances=points.slice(1).map((p,i)=>Math.hypot(...p.map((x,j)=>x-points[i][j])));
 let left=Math.max(0,Math.min(1,k))*distances.reduce((a,b)=>a+b,0);
 for(let i=0;i<distances.length;i++){
  const length=distances[i];
  if(length>0&&left<=length)return lerp(points[i],points[i+1],left/length);
  left-=length;
 }
 return points[points.length-1];
}
function pathHeading(path:Point[]|undefined,progress:number){
 if(!path?.length)return undefined;
 const before=followPath(path,progress-.001),next=followPath(path,progress+.001);
 return Math.hypot(next[0]-before[0],next[2]-before[2])>1e-6?
  Math.atan2(next[0]-before[0],next[2]-before[2]):undefined;
}
function taskHeading(task:Task|undefined,progress:number){
 const path=task?.path;
 if(!path?.length)return undefined;
 if(!task?.reverse_legs){
  const yaw=pathHeading(path,progress);
  return yaw!=null&&task?.kind.endsWith('_RETURN')?yaw+Math.PI:yaw;
 }
 const lengths=path.slice(1).map((p,i)=>Math.hypot(p[0]-path[i][0],p[2]-path[i][2]));
 let remaining=Math.max(0,Math.min(1,progress))*lengths.reduce((a,b)=>a+b,0);
 for(const [i,length] of lengths.entries()){
  if(length>0&&(remaining<=length||i===lengths.length-1)){
   const a=path[i],b=path[i+1];
   return Math.atan2(b[0]-a[0],b[2]-a[2])+(task.reverse_legs.includes(i)?Math.PI:0);
  }
  remaining-=length;
 }
}
export function forkliftPose(m:Model,id:string,t:number,layout=replayLayout(m)){
 const tasks=layout.tasksByForklift.get(id)||[];
 let lo=0,hi=tasks.length;
 while(lo<hi){const mid=(lo+hi)>>>1;if(tasks[mid].end<=t)lo=mid+1;else hi=mid}
 const current=tasks[lo],active=current&&current.start<=t?current:undefined,previous=tasks[lo-1];
 if(layout.timed){
  const progress=active?(t-active.start)/(active.end-active.start):0;
  const sampled=active??previous??current;
  const motion=sampled&&layout.fourLane?.runs.get(sampled.id);
  if(motion){
   const emptyDuration=layout.fourLane?.returnDurations.get(sampled.id);
   const fraction=emptyDuration?(t>=sampled.start+emptyDuration?1:Math.max(0,(t-sampled.start)/emptyDuration)):active?progress:previous?1:0;
   const idle=!active&&previous?layout.fourLane?.idles.get(previous.id):undefined;
   const pose=idle?sampleRun(idle.run,t>=previous.end+idle.duration?1:(t-previous.end)/idle.duration):sampleRun(motion,fraction);
   return {id,...pose,working:!!active||!!(previous&&((emptyDuration!=null&&t<previous.start+emptyDuration)||(idle&&t<previous.end+idle.duration))),visible:!!(active||previous)||m.business.experiment?.forklifts_per_dock===2,carrying:active?.carrying&&fraction>=motion.pickup?active.physical_id??active.cargo_id:null,active};
  }
  if(!sampled&&m.business.experiment?.forklifts_per_dock===2){
   const home=relayHome(id);
   return {id,position:[home[0]-FORKLIFT_LOAD_REACH,FLOOR,home[2]] as Point,servicePoint:home,
    yaw:Math.PI/2,pitch:0,loadReach:FORKLIFT_LOAD_REACH,steering:0,tineSpacing:.64,
    visible:true,working:false,liftHeight:0,carrying:null,active};
  }
  const path=active?.path;
  const servicePoint=path?.length?followPath(path,progress):
   previous?layout.endpoints(previous)[1]:tasks[0]?.origin??(layout.seven?[27+(Number(id.slice(3))-1)%5*2.6,1.2,Number(id.slice(3))<=5?-24:24]:[-27,FLOOR,22]) as Point;
  let yaw=taskHeading(active,progress);
  if(yaw==null){
   for(let i=lo-1;i>=0&&yaw==null;i--){
    const prior=tasks[i];
    yaw=taskHeading(prior,1);
   }
   yaw??=taskHeading(current,0)??0;
  }
  const position:Point=[servicePoint[0]-Math.sin(yaw)*FORKLIFT_LOAD_REACH,servicePoint[1],
                        servicePoint[2]-Math.cos(yaw)*FORKLIFT_LOAD_REACH];
  if(layout.seven)position[1]=FLOOR+.15*Math.max(0,Math.min(1,(position[0]-40)/2.5));
  return {id,position,servicePoint,yaw,pitch:0,loadReach:FORKLIFT_LOAD_REACH,steering:0,tineSpacing:.64,visible:!layout.fourLane||tasks.length>0,liftHeight:layout.seven?Math.max(0,servicePoint[1]-position[1]):active?.carrying?.25:0,carrying:active?.carrying?active.physical_id??active.cargo_id:null,active};
 }
 let position:Point=previous?layout.endpoints(previous)[1]:[-27,FLOOR,22];let yaw=0;let carrying:string|null=null;
 if(active){const [a,b]=layout.endpoints(active),i=tasks.indexOf(active),home=i?layout.endpoints(tasks[i-1])[1]:[-27,FLOOR,22] as Point,k=(t-active.start)/(active.end-active.start);
  const origin=k<.25?home:a,target=k<.25?a:b,progress=k<.25?k/.25:(k-.25)/.75;
  position=route(origin,target,progress);const next=route(origin,target,Math.min(1,progress+.001));yaw=Math.atan2(next[0]-position[0],next[2]-position[2]);if(k>=.25)carrying=active.cargo_id;
 }
 return {id,position,yaw,pitch:0,loadReach:FORKLIFT_LOAD_REACH,steering:0,carrying,active,tineSpacing:.64,visible:true,liftHeight:carrying?.25:0};
}
/** P1 车型尺寸表：计划中的车辆类型 → 厢体内尺寸（米）。
 * 仅在没有 inner_m、也没有装载包络可推算时使用；不改变任何业务坐标。 */
export const VEHICLE_TYPE_DIMENSIONS:[RegExp,Point][]=[
 [/17\.5\s*米|17\.5\s*m/i,[17.5,2.8,2.8]],
 [/13\s*米|13\s*m/i,[13,2.45,2.6]],
 [/9\.6\s*米|9\.6\s*m/i,[9.6,2.45,2.6]],
 [/7\.6\s*米|7\.6\s*m/i,[7.6,2.4,2.5]],
 [/6\.8\s*米|6\.8\s*m/i,[6.8,2.4,2.5]],
 [/6\s*米|6\s*m/i,[6,2.4,2.5]],
 [/4\.2\s*米|4\.2\s*m/i,[4.2,2.4,2.5]],
];
export function vehicleDimensions(v:Vehicle){
 const input=(v as Vehicle&{inner_m?:number[]}).inner_m;
 if(input?.length===3&&input.every(x=>Number.isFinite(x)&&x>0))return {size:input as Point,basis:'输入车厢尺寸'};
 const loads=v.loads||[];
 if(loads.length){const extent=(axis:'x'|'y'|'z',dim:'dim_x'|'dim_y'|'dim_z',fallback:number)=>Math.max(fallback,...loads.map(l=>(l.placement[axis]+l.placement[dim])/100));
  return {size:[extent('x','dim_x',4.2),extent('y','dim_y',2.4),extent('z','dim_z',2.5)] as Point,basis:'Placement包络 / 展示车型'}}
 for(const [pattern,size] of VEHICLE_TYPE_DIMENSIONS)if(pattern.test(v.type||''))return {size:[...size] as Point,basis:'车型尺寸表 · '+v.type};
 return {size:[4.2,2.4,2.5] as Point,basis:'默认展示车型'};
}
export function vehiclePose(v:Vehicle,t:number,layout:ReturnType<typeof replayLayout>){
 const dock:Point=[DOCK_X,1.35,LINES[layout.dockLine(v)].z];
 const yaw=Math.PI/2;
 if(layout.timed){
  const bay=layout.waiting.get(v.id)??dock;
  if(v.yardCallAt!=null){
   const entry=Math.max(v.yardCallAt,v.arrival-16);
   const u=Math.max(0,Math.min(1,(t-entry)/Math.max(1e-6,v.arrival-entry)));
   return {position:lerp([96,bay[1],bay[2]],bay,t>=v.arrival?1:u*u*(3-2*u)),yaw,visible:t>=entry,
    atDock:false,phase:t<entry?'pending':t<v.arrival?'inbound':'waiting'};
  }
  const window=layout.dockWindows.get(v.id);
  if(window){
   if(t<v.arrival){
    const k=Math.max(0,Math.min(1,(t-window.inbound)/Math.max(1e-6,v.arrival-window.inbound)));
    return {position:lerp([96,bay[1],bay[2]],bay,k*k*(3-2*k)),yaw,visible:t>=window.inbound,atDock:false,phase:t<window.inbound?'pending':'inbound'};
   }
   const fraction=Math.max(0,Math.min(1,(t-window.enter)/(window.ready-window.enter)));
   const progress=fraction*fraction*(3-2*fraction);
   // Reverse into the dock. Cubic lateral easing gives matching eastward headings at both ends.
   const x=bay[0]+(dock[0]-bay[0])*progress;
   const turnSpan=15, turn=Math.max(0,Math.min(1,(dock[0]+turnSpan-x)/turnSpan));
   const blend=turn*turn*(3-2*turn);
   const z=bay[2]+(dock[2]-bay[2])*blend;
   const heading=Math.atan2(1,(bay[2]-dock[2])*6*turn*(1-turn)/turnSpan);
   if(t<window.ready)return {position:[x,dock[1],z] as Point,yaw:heading,visible:t>=v.arrival,atDock:false,phase:t<v.arrival?'pending':t<window.enter?'waiting':'approaching'};
   if(v.departure==null||t<v.departure)return {position:dock,yaw,visible:true,atDock:true,phase:'working'};
   const u=Math.max(0,Math.min(1,(t-v.departure)/(window.exit-v.departure)));
   return {position:lerp(dock,[96,dock[1],dock[2]],u*u*(3-2*u)),yaw,visible:t<window.exit,atDock:false,phase:t<window.exit?'departing':'gone'};
  }
  if(t<v.arrival)return {position:bay,yaw,visible:false,atDock:false,phase:'pending'};
  if(v.dock_start==null||t<v.dock_start)return {position:bay,yaw,visible:true,atDock:false,phase:'waiting'};
  const ready=Math.max(v.dock_start,v.dock_ready??v.dock_start);
  if(t<ready){
   const approach:Point=[61,dock[1],dock[2]+4];
   const path:Point[]=[bay,[bay[0],bay[1],approach[2]],approach,[dock[0],dock[1],approach[2]],dock];
   const progress=(t-v.dock_start)/(ready-v.dock_start);
   return {position:followPath(path,progress),yaw:pathHeading(path,progress)??yaw,visible:true,atDock:false,phase:'approaching'};
  }
  if(v.departure==null||t<v.departure)return {position:dock,yaw,visible:true,atDock:true,phase:'working'};
  const exitAt=vehicleExitTime(v,layout)!;
  const exit:Point=[81,dock[1],dock[2]];
  if(t<exitAt)
   return {position:lerp(dock,exit,(t-v.departure)/(exitAt-v.departure)),yaw,visible:true,atDock:false,phase:'departing'};
  return {position:exit,yaw,visible:false,atDock:false,phase:'gone'};
 }
 let position=dock;
 if(t<v.arrival+8)position=lerp([68,1.35,dock[2]],dock,(t-v.arrival)/8);
 const exitAt=vehicleExitTime(v);
 if(v.departure!=null&&exitAt!=null&&t>=v.departure)position=lerp(dock,[81,1.35,dock[2]],(t-v.departure)/(exitAt-v.departure));
 const visible=t>=v.arrival&&(exitAt==null||t<exitAt);
 return {position,yaw,visible,atDock:visible&&position[0]===DOCK_X,phase:'legacy'};
}
export type ReplayPiece={id:string;cargoId:string;physicalId?:string;quantity:number;yaw?:number;position:Point;size:Point;vehicleId?:string;local?:boolean};
function timedPiece(c:Cargo,piece:NonNullable<Cargo['inbound_pieces']>[number],load:Load|undefined,
                    v:Vehicle|undefined,t:number,layout:ReturnType<typeof replayLayout>,
                    poses:Map<string,ReturnType<typeof vehiclePose>>,carriers:Map<string,ReturnType<typeof forkliftPose>>):ReplayPiece|null{
 const physicalId=piece.physical_id;
 const receiveAt=layout.receivingStart.get(physicalId);
 if(receiveAt!=null&&t<receiveAt)return null;
 const base={id:physicalId,cargoId:c.id,physicalId,quantity:1};
 const p=load?.placement;
 const input=layout.fourLane?piece.size:c.dimensions_m??piece.size;
 const originalSize:Point=[input[0],input[2],input[1]];
 const size:Point=p?[p.dim_x/100,p.dim_z/100,p.dim_y/100]:originalSize;
 if(load&&p&&v&&t>=load.start){
  const pose=poses.get(v.id)!;
  if(!pose.visible)return null;
  const width=layout.dimensions.get(v.id)!.size[1];
  const local:Point=[(p.y+p.dim_y/2)/100-width/2,p.z/100,(p.x+p.dim_x/2)/100];
  if(t>=load.end){
   if(layout.fourLane)return {...base,size,position:local,yaw:-Math.PI/2,vehicleId:v.id,local:true};
   return {...base,size:[size[2],size[1],size[0]],position:local,vehicleId:v.id,local:true};
  }
  if(layout.seven){const carrier=carriers.get(physicalId);if(carrier)return {...base,size,position:carrier.servicePoint??carrier.position,yaw:carrier.yaw-Math.PI/2}}
  const transfer=layout.transfers.get(physicalId);
  if(layout.fourLane){
   const carrier=carriers.get(physicalId);
   const handedOff=transfer&&layout.paired&&t>=transfer.start;
   const resting=handedOff?transfer.origin:layout.fourLane.stages.get(physicalId)??piece.stage;
   return {...base,size,position:carrier?.servicePoint??resting,yaw:carrier?carrier.yaw-Math.PI/2:!handedOff&&layout.fourLane.westStages.has(physicalId)?Math.PI:0};
  }
  const dock=pose.position;
  const target:Point=[dock[0]+local[2],dock[1]+local[1],dock[2]-local[0]];
  const from=load.b2_position??piece.stage;
  const mouth:Point=[dock[0]-size[0]/2,dock[1],target[2]];
  return {...base,size,position:followPath(load.transfer_path?[...load.transfer_path.slice(0,-1),target]:[from,[mouth[0],mouth[1],from[2]],mouth,target],
   (t-load.start)/((transfer?.end??load.end)-load.start))};
 }
 if(load?.b2_position&&load.b2_from!=null&&load.b2_until!=null&&t>=load.b2_from&&t<load.b2_until)
  return {...base,size:originalSize,position:load.b2_position};
 const carrier=carriers.get(physicalId);
 const contact=carrier&&'servicePoint' in carrier?carrier.servicePoint:undefined;
 if(layout.fourLane){
  const stage=layout.fourLane.stages.get(physicalId)??piece.stage;
  const receive=layout.fourLane.receipts.get(physicalId)??piece.receive;
  return {...base,size:originalSize,position:contact??(t<piece.staged_at?receive:stage),yaw:carrier?carrier.yaw-Math.PI/2:t>=piece.staged_at&&layout.fourLane.westStages.has(physicalId)?Math.PI:0};
 }
 const position:Point=contact?[contact[0],contact[1]+.2235,contact[2]]:
  t<piece.staged_at?piece.receive:piece.stage;
 return {...base,size:originalSize,position};
}
export function replayFrame(m:Model,t:number,zone:number,layout=replayLayout(m)){
 const forklifts=Array.from({length:m.params.forklifts},(_,i)=>forkliftPose(m,`FL-${String(i+1).padStart(2,'0')}`,t,layout));const pieces:ReplayPiece[]=[];
 const vehicles=m.vehicles.map(v=>({id:v.id,...vehiclePose(v,t,layout),...layout.dimensions.get(v.id)!}));
 const poses=new Map(vehicles.map(v=>[v.id,v]));
 const carriers=new Map(forklifts.filter(f=>f.carrying).map(f=>[f.carrying!,f]));
 for(const c of m.cargo){if((!layout.sharedStaging&&c.zone!==zone)||t<c.arrival)continue;
  const loads=c.loads||layout.loadsByCargo.get(c.id)||[];
  if(layout.timed&&c.inbound_pieces){
   const v=layout.byVehicle.get(c.vehicle_id||'');
   if((layout.fourLane||layout.seven)&&v&&poses.get(v.id)?.phase==='gone')continue;
   if(layout.seven&&t<c.stored_at)continue;
   for(const source of c.inbound_pieces){
    const piece=timedPiece(c,source,layout.loadByPiece.get(source.physical_id)??loads.find(l=>l.physical_id===source.physical_id),v,t,layout,poses,carriers);
    if(piece)pieces.push(piece);
   }
   continue;
  }
  const started=loads.filter(l=>l.start<=t);const remaining=Math.max(0,c.quantity-started.length);
  let position=layout.stage(c);const status=cargoStatus(c,t),carrier=forklifts.find(f=>f.carrying===c.id);
  if(t<c.stored_at)position=layout.receiving(c);if(status==='出库暂存'||status==='规划装车中')position=layout.outbound(c);
  if(carrier)position=[carrier.position[0]+Math.sin(carrier.yaw)*2.12,carrier.position[1]+.3525,carrier.position[2]+Math.cos(carrier.yaw)*2.12];
  if(remaining){
   const v=layout.byVehicle.get(c.vehicle_id||''),departed=v?.departure!=null&&t>=v.departure+18;
   if(!departed){
    const boxSize=warehouseBoxSize(c);
    if(status==='已装车'&&v)pieces.push({id:'record:'+c.id,cargoId:c.id,quantity:remaining,position:[0,0,.7+(Number(c.id.replace(/\D/g,''))||0)%5*.8],size:[boxSize[2],boxSize[1],boxSize[0]],vehicleId:v.id,local:true});
    else pieces.push({id:'record:'+c.id,cargoId:c.id,quantity:remaining,position,size:boxSize});
   }
  }
  for(const l of started){const v=layout.byVehicle.get(c.vehicle_id||'');if(!v||v.departure!=null&&t>=v.departure+18)continue;const p=l.placement,ds=vehicleDimensions(v).size;
   const local:Point=[(p.y+p.dim_y/2)/100-ds[1]/2,p.z/100,(p.x+p.dim_x/2)/100],size:Point=[p.dim_y/100,p.dim_z/100,p.dim_x/100];
   if(t>=l.end)pieces.push({id:l.physical_id,cargoId:c.id,physicalId:l.physical_id,quantity:1,position:local,size,vehicleId:v.id,local:true});
   else{const vp=vehiclePose(v,t,layout).position,target:Point=[vp[0]+local[2],vp[1]+local[1],vp[2]-local[0]];pieces.push({id:l.physical_id,cargoId:c.id,physicalId:l.physical_id,quantity:1,position:lerp(layout.outbound(c),target,(t-l.start)/(l.end-l.start)),size:[size[2],size[1],size[0]]})}
  }
 }
 return {pieces,forklifts,vehicles};
}
