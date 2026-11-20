import {choosePlaybackTimings} from './trafficTiming';
import type { Model, Point, Task } from '../warehouseState';
import { hasDeclaredDimensions, inferredProfile } from '../assets3d/replayPackaging';
import { FLOOR, LINES } from './sceneData';
import { FORKLIFT_LOAD_REACH as REACH } from './assets3d/factory';

const EAST = Math.PI / 2;
// On the two perimeter lanes, opposite traffic keeps right. Storage aisles
// connect to the nearest end of the hall; the stage cell itself is unchanged.
const perimeter=(z:number,eastward:boolean)=>(z<0?-24.9:24.9)+(eastward?-.78:.78);
const TINE_TOP = .1025;
const PALLET_DECK_UNDERSIDE = .128;
const PARCEL_DECK_UNDERSIDE = .105;
const deckRun=Math.sqrt(2**2-.15**2);
const ground = (x: number) => FLOOR + .15 * Math.max(0, Math.min(1, (x - 40) / deckRun));
const angleDelta = (a: number, b: number) => Math.atan2(Math.sin(b-a), Math.cos(b-a));
type Key = { x: number; z: number; lift: number; yaw: number };
type Leg = { from: Key; to: Key; end: number; radius?:number;worldHeight?:number };
type Run = { legs: Leg[]; cost: number; pickup: number; restLift:number; reach:number; skew?:number; spread?: {from:number;to:number;until:number} };

function support(x:number,yaw:number){
 const sine=Math.sin(yaw);
 let pitch=0,bodyY=ground(x);
 // The two axle centres rotate on the chassis while the steering mast compensates
 // the grade. Solve wheel-centre heights above the ramp, including wheel radii.
 if(x>38.8&&x<43.7){
  for(let i=0;i<3;i++){
   const c=Math.cos(pitch),s=Math.sin(pitch);
   const front=ground(x+sine*(.38*s+.86*c))+.38*(1-c);
   const rear=ground(x+sine*(.28*s-1.02*c))+.28*(1-c);
   pitch=Math.asin(Math.max(-1,Math.min(1,(rear-front)/1.88)));
   bodyY=front+.86*Math.sin(pitch);
  }
 }
 return {pitch,bodyY};
}

function bearingKey(p:Point,restLift:number,reach:number,yaw=EAST):Key{
  const direction=Math.sin(yaw);
  let x=p[0]-direction*reach;
  for(let i=0;i<3;i++){
   const {pitch}=support(x,yaw);
   x=p[0]-direction*(1.12*Math.cos(pitch)+reach-1.12);
  }
  const {bodyY,pitch}=support(x,yaw);
  return {x,z:p[2],lift:p[1]-bodyY+1.12*Math.sin(pitch)+restLift,yaw};
}

function buildRun(points: Point[], pickupIndex: number, reverse: boolean, restLift:number,
                  initialRest=restLift, finalRest=restLift, entryIndex=-1,reach=REACH,westIndex=-1): Run {
 const legs: Leg[] = [];
 let cost = 0, pickup = 0;
 const key=(p:Point,index:number)=>bearingKey(p,restLift,reach,index===westIndex?-EAST:EAST);
 let current = key(points[0],0);
 current.lift+=initialRest-restLift;
 function add(to: Key, weight: number, radius?:number,worldHeight?:number) {
  if(weight > 1e-8) { cost += weight; legs.push({from:current,to,end:cost,radius,worldHeight}); }
  current = to;
 }
 function turn(yaw: number) {
  const angle=angleDelta(current.yaw,yaw);
  if(Math.abs(angle)<1e-7)return;
  // A rear-steer truck cannot spin in place. Three circular arcs (+,-,+)
  // change heading and bring the chassis reference back to its waypoint.
  const sign=Math.sign(angle),sweep=Math.abs(angle);
  const tightAisle=current.x>-28&&current.x<34&&Math.abs(current.z)<23.5;
  const parts=tightAisle?Math.ceil(sweep/(Math.PI/6)):1;
  const part=sweep/parts,outside=part/2-Math.asin(.5*Math.sin(part/2));
  const radius=2.55*sign;
  for(let turn=0;turn<parts;turn++){
   for(const [step,r] of [[outside*sign,radius],[(part-2*outside)*sign,-radius],[outside*sign,radius]]){
    const a=current.yaw,b=a+step;
    add({...current,yaw:b,x:current.x+r*(Math.cos(a)-Math.cos(b)),z:current.z+r*(Math.sin(b)-Math.sin(a))},Math.abs(r*step)/1.4,r);
   }
  }
 }
 function raise(lift:number){add({...current,lift},Math.abs(lift-current.lift)/.65);}
 if(!reverse&&pickupIndex===0)raise(current.lift+.12);
 for(let i=1;i<points.length;i++) {
  const next = key(points[i],i), dx=next.x-current.x, dz=next.z-current.z, distance=Math.hypot(dx,dz);
  if(distance>1e-8) {
   const direction = Math.atan2(dx,dz);
   const backwards = reverse || Math.abs(angleDelta(current.yaw,direction))>Math.PI*.65;
   turn(direction+(backwards?Math.PI:0));
   const inserting=entryIndex>=0&&i>entryIndex;
   const commanded=inserting?Math.min(2.5,Math.max(0,next.lift)):current.lift;
   add({...next,lift:commanded,yaw:current.yaw},distance/(i<=pickupIndex?2.8:1.8),undefined,inserting?points[i][1]:undefined);
  }
  if(i===pickupIndex || i===points.length-1) turn(next.yaw);
  const final=i===points.length-1;
  const clearance=!reverse && i>=pickupIndex && !final && (entryIndex<0||i<entryIndex) ? Math.min(.12,Math.max(0,2.5-next.lift)) : 0;
  if(i===pickupIndex){raise(next.lift);pickup=cost;}
  raise(Math.max(0,Math.min(2.5,next.lift+clearance+(final?finalRest-restLift:0))));
 }
 if(!legs.length)legs.push({from:current,to:current,end:1});
 return {legs,cost:cost||1,pickup:pickup/(cost||1),restLift,reach};
}

export function sampleRun(run: Run, fraction: number) {
 const progress=Math.max(0,Math.min(1,fraction));
 const startPhase=progress<run.pickup?0:run.pickup,endPhase=progress<run.pickup?run.pickup:1;
 const uPhase=(progress-startPhase)/(endPhase-startPhase||1);
 const warped=progress+(run.skew??0)*(endPhase-startPhase)*uPhase*(1-uPhase);
 const at=warped*run.cost;
 let lo=0,hi=run.legs.length-1;
 while(lo<hi){const mid=(lo+hi)>>>1;if(run.legs[mid].end<at)lo=mid+1;else hi=mid;}
 const leg=run.legs[lo], start=lo?run.legs[lo-1].end:0;
 const u=(at-start)/(leg.end-start);
 // Each maneuver starts and finishes at rest. Position and heading share the same clock.
 const k=u*u*(3-2*u),mix=(a:number,b:number)=>a+(b-a)*k;
 const yaw=mix(leg.from.yaw,leg.to.yaw);
 const x=leg.radius?leg.from.x+leg.radius*(Math.cos(leg.from.yaw)-Math.cos(yaw)):mix(leg.from.x,leg.to.x);
 const z=leg.radius?leg.from.z+leg.radius*(Math.sin(yaw)-Math.sin(leg.from.yaw)):mix(leg.from.z,leg.to.z);
 const sine=Math.sin(yaw),cosine=Math.cos(yaw);
 const {bodyY,pitch}=support(x,yaw);
 const requestedLift=leg.worldHeight==null?mix(leg.from.lift,leg.to.lift):Math.min(2.5,Math.max(0,leg.worldHeight-bodyY+1.12*Math.sin(pitch)+run.restLift));
 const liftHeight=Math.max(0,Math.min(2.5,requestedLift));
 const position:Point=[x,bodyY,z];
 const horizontalReach=1.12*Math.cos(pitch)+run.reach-1.12;
 const servicePoint:Point=[x+horizontalReach*sine,bodyY-1.12*Math.sin(pitch)+liftHeight-run.restLift,z+horizontalReach*cosine];
 const spread=run.spread;
 const adjustment=spread?Math.max(0,Math.min(1,fraction/Math.max(1e-7,spread.until))):0;
 const tineSpacing=spread?spread.from+(spread.to-spread.from)*adjustment*adjustment*(3-2*adjustment):.64;
 return {position,yaw,pitch,loadReach:run.reach,steering:leg.radius?-Math.atan(1.88/leg.radius):0,servicePoint,liftHeight,requestedLift,tineSpacing};
}
// Service points at the two parking positions serving each dispatch door.
export function relayHome(id:string):Point {
 const unit=Number(id.slice(3)),dock=Math.ceil(unit/2);
 return [unit%2?33:39,FLOOR,LINES[dock-1].z+(unit%2?-1.8:1.8)];
}
export function buildFourLaneMotion(m: Model, forklifts: Map<string,Task[]>) {
 const paired=m.business.experiment?.forklifts_per_dock===2;
 const routeCache=new Map<string,Point[]>();
 const returnDurations=new Map<string,number>();
 const idles=new Map<string,{run:Run;duration:number}>();
 const runs=new Map<string,Run>(),stages=new Map<string,Point>(),receipts=new Map<string,Point>();
 // Each storage row has a longitudinal approach aisle. Reserve the full envelope
 // until the end of loading, so a unit awaiting pickup still owns its position.
 const rows=Array.from({length:12},()=>[] as {z:number;end:number;until:number}[]);
 const receiverByUnit=new Map<string,number>(),otherLoads=new Map<string,Task[]>();
 for(const [id,ts] of forklifts){
  for(const t of ts)if(t.kind==='RECEIVE_TO_STAGE'&&t.physical_id)receiverByUnit.set(t.physical_id,Number(id.slice(3))-3);
  if(ts.some(t=>t.kind==='LOAD_FROM_B2'))otherLoads.set(id,ts.filter(t=>t.kind==='LOAD_FROM_B2'));
 }
 const portZ=(index:number)=>{
  const order=[2,8,5,10,0,6,3,9,1,7,4,11],near=order[Math.floor(Math.max(0,index)/2)%order.length];
  return -23+(index%2===0?near:23-near)*1.9;
 };
 const concurrent=new Set<string>();
 const streams=[...otherLoads.values()];
 for(let a=0;a<streams.length;a++)for(let b=a+1;b<streams.length;b++){
  let i=0,j=0;
  while(i<streams[a].length&&j<streams[b].length){
   const p=streams[a][i],q=streams[b][j];
   if(p.start<q.end&&q.start<p.end){concurrent.add(p.id);concurrent.add(q.id);}
   if(p.end<=q.end)i++;else j++;
  }
 }
 const simultaneousByRow=new Map<number,Map<number,number[]>>();
 const rejectedStages:string[]=[];
 const spacings=new Map<string,number>(),restByPiece=new Map<string,number>(),reaches=new Map<string,number>(),deckUndersides=new Map<string,number>();
 const loads=new Map(m.vehicles.flatMap(v=>(v.loads??[]).map(l=>[l.physical_id,{l,v}] as const)));
 const inbound=m.cargo.flatMap(c=>(c.inbound_pieces??[]).map(p=>({p,arrival:c.arrival})))
  .sort((a,b)=>a.arrival-b.arrival||a.p.physical_id.localeCompare(b.p.physical_id));
 for(const {p,arrival} of inbound) {
  // Cartons use their lateral bearing width. Pallet channels lie midway
  // between the centre runner and the outer runners of the rendered carrier.
  const smallParcel=!p.packaging_kind&&!hasDeclaredDimensions(m.business.geometry_contract)&&inferredProfile(p.size)?.id==='visual-parcel-low';
  const underside=p.packaging_kind==='parcel'?0:smallParcel?PARCEL_DECK_UNDERSIDE:PALLET_DECK_UNDERSIDE;
  const rest=underside-TINE_TOP;
  deckUndersides.set(p.physical_id,underside);
  restByPiece.set(p.physical_id,rest);
  let reach=REACH;
  const item=loads.get(p.physical_id);
  if(item){
   const pg=item.l.placement;
   const target:Point=[42.5+(pg.x+pg.dim_x/2)/100,1.35+pg.z/100,0];
   // Keep the rear edge ahead of the vertical fork heel throughout handling.
   const minimum=1.32+p.size[0]/2+.01;
   while(bearingKey(target,rest,reach).lift<0 && reach-.01>=minimum)reach-=.01;
  }
  reaches.set(p.physical_id,reach);
  spacings.set(p.physical_id,Math.max(.15,Math.min(.82,p.size[1]*.42)));
  const width=p.size[1]+.10;
  const batch=simultaneousByRow.get(p.staged_at)??new Map<number,number[]>();
  simultaneousByRow.set(p.staged_at,batch);
  const port=receiverByUnit.get(p.physical_id)??0;
  const preferredZ=paired&&item?LINES[item.v.dock-1].z:portZ(port);
  const preferredRow=(port*5+2)%rows.length;
  let best:{row:number;z:number;score:number}|undefined;
  for(let i=0;i<rows.length;i++){
   const taken=rows[i].filter(slot=>slot.until>arrival);
   rows[i]=taken;
   let from=-23;
   for(let j=0;j<=taken.length;j++){
    const gap=(taken[j]?.z??23)-from;
    if(gap>=width){
     // Three 1.52 m forklifts cannot share a 1.52 m span with only
     // two longitudinal fork-entry directions. Try the next clear centre
     // in this free interval, then other rows, before allocating the cell.
     const peers=batch.get(i)??[];
     const low=from+width/2,high=from+gap-width/2;
     let centre=Math.abs(preferredZ-low)<Math.abs(preferredZ-high)?low:high;
     for(let n=1;n<peers.length;n++){
      const left=peers[n-1],right=peers[n];
      if(right-left<1.54&&centre>right-1.54&&centre<left+1.54)centre=left+1.54;
     }
     const zonePenalty=preferredZ*centre<0?18:0;
     const score=Math.abs(centre-preferredZ)*.65+zonePenalty+Math.abs(i-preferredRow)*.7+(gap-width)*.30+peers.length*11;
     if(centre+width/2<=from+gap+1e-8&&(!best||score<best.score))best={row:i,z:centre-width/2,score};
    }
    if(j<taken.length)from=taken[j].end;
   }
  }
  if(!best){rejectedStages.push(p.physical_id);continue;}
  rows[best.row].push({z:best.z,end:best.z+width,until:loads.get(p.physical_id)?.l.end??Infinity});
  rows[best.row].sort((a,b)=>a.z-b.z);
  const centre=best.z+width/2,peers=batch.get(best.row)??[];
  peers.push(centre);peers.sort((a,b)=>a-b);batch.set(best.row,peers);
  stages.set(p.physical_id,[-24+best.row*5,FLOOR,centre]);
 }
 // Neighboring simultaneous deliveries can approach the same row from opposite
 // sides. Only the orientation of the staged rectangle changes; the cell and
 // source timestamp stay fixed. Include adjacent rows when comparing endpoints.
 const westStages=new Set<string>();
 const stageBatches=new Map<number,string[]>();
 for(const {p} of inbound){const batch=stageBatches.get(p.staged_at)??[];batch.push(p.physical_id);stageBatches.set(p.staged_at,batch);}
 for(const batch of stageBatches.values()){
  if(batch.length<2)continue;
  const ordered=batch.filter(id=>stages.has(id)).sort((a,b)=>stages.get(a)![2]-stages.get(b)![2]||a.localeCompare(b));
  const cells=ordered.map(id=>({id,x:stages.get(id)![0],z:stages.get(id)![2],reach:reaches.get(id)!}));
  const signs:number[]=[];
  const hits=(i:number,sign:number)=>{
   const cell=cells[i],x=cell.x+sign*cell.reach;
   let count=0;
   for(let j=0;j<i;j++)if(Math.abs(cells[j].z-cell.z)<1.52&&Math.abs(cells[j].x+signs[j]*cells[j].reach-x)<2.9)count++;
   return count;
  };
  let overlaps=0;
  for(let i=0;i<cells.length;i++){
   const east=hits(i,-1),west=hits(i,1);
   signs.push(west<east?1:-1);overlaps+=Math.min(east,west);
  }
  if(overlaps){
   const fallback=[...signs];
   let remaining=4096;
   const solve=(i:number):boolean=>{
    if(i===cells.length)return true;
    if(--remaining<0)return false;
    for(const sign of [fallback[i],-fallback[i]]){
     if(hits(i,sign))continue;
     signs[i]=sign;
     if(solve(i+1))return true;
    }
    return false;
   };
   if(!solve(0))signs.splice(0,signs.length,...fallback);
  }
  cells.forEach((cell,i)=>{if(signs[i]===1)westStages.add(cell.id);});
 }
 for(const [id,tasks] of forklifts) {
  const port=Number(id.slice(3))-3;
  const receive:Point=[-35,FLOOR,portZ(port)];
  let prior:Point|undefined,priorStage:Point|undefined,priorWest=false,priorRest:number|undefined,priorReach=REACH;
  for(const [index,task] of tasks.entries()) {
   const pid=task.physical_id??'',stage=stages.get(pid),rest=restByPiece.get(pid)??priorRest??0,reach=reaches.get(pid)??priorReach;
   const west=westStages.has(pid);
   if(paired&&(task.kind==='FEED'||task.kind==='LOAD_FROM_B2')) {
    const loaded=loads.get(pid);if(!loaded)continue;
    const dockZ=LINES[loaded.v.dock-1].z,park=relayHome(id);
    const begin:Point=prior?[prior[0]+reach-priorReach,prior[1],prior[2]]:park;
    const feeding=task.kind==='FEED',exchange=feeding?task.target:task.origin;
    const p=loaded.l.placement,width=(loaded.v as typeof loaded.v&{inner_m:Point}).inner_m[1];
    const target:Point=feeding?exchange:[42.5+(p.x+p.dim_x/2)/100,1.35+p.z/100,dockZ+width/2-(p.y+p.dim_y/2)/100];
    if(feeding){
     const cell=stage??task.origin;
     const aisle=cell[0]+reach+(west?2.5:-2.5),edge=perimeter(cell[2],true);
     const path:Point[]=[begin,[33,FLOOR,begin[2]],[33,FLOOR,edge],[aisle,FLOOR,edge],[aisle,FLOOR,cell[2]],cell,
      [aisle,FLOOR,cell[2]],[aisle,FLOOR,edge],[33,FLOOR,edge],[33,FLOOR,dockZ],exchange];
     runs.set(task.id,buildRun(path,5,false,rest,priorRest,rest,-1,reach,west?5:-1));
    }else{
     // The loader picks up from the east side of the handoff. Only it enters the trailer.
     const path:Point[]=[begin,[39,FLOOR,begin[2]],[39,FLOOR,dockZ],exchange,[39,FLOOR,dockZ],[39,FLOOR,target[2]],[39,target[1],target[2]],target];
     runs.set(task.id,buildRun(path,3,false,rest,priorRest,rest,path.length-2,reach,3));
    }
    prior=target;
    const gap=(tasks[index+1]?.start??Infinity)-task.end;
    if(gap>0){
     const via:Point=[park[0],FLOOR,target[2]];
     const idle=buildRun([target,via,park],0,true,rest,rest,rest,-1,reach);
     idles.set(task.id,{run:idle,duration:Math.min(gap,Math.max(6,idle.cost))});
     prior=park;
    }
   } else if(task.kind==='LOAD_FROM_B2'&&stage) {
    const loaded=loads.get(pid);if(!loaded)continue;
    const {v,l}=loaded,p=l.placement;
    const width=(v as typeof v&{inner_m:Point}).inner_m[1];
    const dockZ=LINES[v.dock-1].z, target:Point=[42.5+(p.x+p.dim_x/2)/100,1.35+p.z/100,dockZ+width/2-(p.y+p.dim_y/2)/100];
    const laneX=id==='FL-01'?35.8:38.2;
    const edgePreference=concurrent.has(task.id)?(id==='FL-01'?-1:1):stage[2];
    const begin:Point=prior?[prior[0]+reach-priorReach,prior[1],prior[2]]:[laneX,FLOOR,dockZ];
    const aisleX=stage[0]+(reach+(west?2.5:-2.5)),emptyEdge=perimeter(edgePreference,false),loadedEdge=perimeter(edgePreference,true);
    
    const points:Point[]=[begin,[laneX,FLOOR,begin[2]],[laneX,FLOOR,emptyEdge],[aisleX,FLOOR,emptyEdge],[aisleX,FLOOR,stage[2]],stage,
     [aisleX,FLOOR,stage[2]],[aisleX,FLOOR,loadedEdge],[laneX,FLOOR,loadedEdge],[laneX,FLOOR,dockZ],[laneX,FLOOR,target[2]],[39,FLOOR,target[2]],
     [39,target[1],target[2]],target];
    runs.set(task.id,buildRun(points,5,false,rest,priorRest,rest,points.length-2,reach,west?5:-1));prior=target;
    const gap=(tasks[index+1]?.start??Infinity)-task.end;
    if(gap>=6){
     const park:Point=[39,FLOOR,id==='FL-01'?-22:-8];
     const idle=buildRun([target,[39,FLOOR,target[2]],[39,FLOOR,park[2]],park],0,true,rest,rest,rest,-1,reach);
     idles.set(task.id,{run:idle,duration:Math.min(gap,Math.max(12,idle.cost))});
     prior=park;
    }
   } else if(task.kind==='RECEIVE_TO_STAGE'&&stage) {
    receipts.set(pid,receive);
    const edgeZ=perimeter(stage[2],true),aisleX=stage[0]+reach+(west?2.5:-2.5);
    runs.set(task.id,buildRun([receive,[-29,FLOOR,receive[2]],[-29,FLOOR,edgeZ],[aisleX,FLOOR,edgeZ],[aisleX,FLOOR,stage[2]],stage],0,false,rest,rest,rest,-1,reach,west?5:-1));
    priorStage=stage;priorWest=west;
   } else if(task.kind==='RETURN'&&priorStage) {
    const edgeZ=perimeter(priorStage[2],false),aisleX=priorStage[0]+reach+(priorWest?2.5:-2.5);
    const nextId=tasks[index+1]?.physical_id??'',nextReach=reaches.get(nextId)??reach;
    const end:Point=[receive[0]+reach-nextReach,FLOOR,receive[2]];
    runs.set(task.id,buildRun([priorStage,[aisleX,FLOOR,priorStage[2]],[aisleX,FLOOR,edgeZ],[-29,FLOOR,edgeZ],[-29,FLOOR,receive[2]],end],0,true,rest,rest,restByPiece.get(nextId)??rest,-1,reach,priorWest?0:-1));
   }
   priorRest=rest;priorReach=reach;
  }
 }
 for(const tasks of forklifts.values()){
  let previous=.64;
  for(let i=0;i<tasks.length;i++){
   const task=tasks[i],run=runs.get(task.id);if(!run)continue;
   if(task.kind==='RETURN'){
    const duration=task.end-task.start;
    // Business start/end stay intact. An empty return can continue in the
    // recorded idle interval before the same forklift next handles cargo.
    returnDurations.set(task.id,Math.min((tasks[i+1]?.start??Infinity)-task.start,Math.max(duration,run.cost)));
   }
   const next=spacings.get(task.physical_id??'')??spacings.get(tasks[i+1]?.physical_id??'')??previous;
   if(i===0||task.kind==='RECEIVE_TO_STAGE')previous=next;
   run.spread={from:previous,to:next,until:run.pickup||1};
   const idle=idles.get(task.id);if(idle)idle.run.spread={from:next,to:next,until:1};
   previous=next;
  }
 }
 choosePlaybackTimings(m.tasks.flatMap(t=>{
  const run=runs.get(t.id);
  return run?[{start:t.start,end:t.start+(returnDurations.get(t.id)??t.end-t.start),actor:t.forklift_id,id:t.id,run}]:[];
 }),sampleRun);
 const paths={get(id:string){
  const known=routeCache.get(id);if(known)return known;
  const run=runs.get(id);if(!run)return undefined;
  const first=run.legs[0].from;
  const points:Point[]=[[first.x,ground(first.x),first.z]];
  for(const {from,to,radius} of run.legs){
   if(radius){
    for(const fraction of [.25,.5,.75]){
     const yaw=from.yaw+(to.yaw-from.yaw)*fraction;
     const x=from.x+radius*(Math.cos(from.yaw)-Math.cos(yaw));
     points.push([x,ground(x),from.z+radius*(Math.sin(yaw)-Math.sin(from.yaw))]);
    }
   }
   const prev=points[points.length-1];
   if(Math.hypot(prev[0]-to.x,prev[2]-to.z)>1e-6)points.push([to.x,ground(to.x),to.z]);
  }
  routeCache.set(id,points);return points;
 }};
 return {runs,idles,paths,stages,receipts,rejectedStages,deckUndersides,reaches,returnDurations,westStages};
}
