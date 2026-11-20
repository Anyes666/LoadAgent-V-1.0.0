import {hasDeclaredDimensions,packagingLabel} from './assets3d/replayPackaging';
import {taskName,decisionCopy,reasonText,legacyCargoGeometry} from './operationsFacts';
import {AskHere} from './RunGuide';
import React,{useEffect,useMemo,useRef,useState} from 'react';
import WarehouseScene,{Selection} from './WarehouseScene';
import {inferredProfile} from './assets3d/replayPackaging';
import {tripReplayWindows,tripReplayPhase,replayDayAt,replayDays,replayRange,type TripReplayWindow} from './warehouseReplayRange';
import {vehicleReplayTiming} from './centre3d/vehicleReplayTiming';
import {PlaybackClock} from './centre3d/playbackClock';
import WarehouseCentreScene from './WarehouseCentreScene';
import WarehouseDrawer from './WarehouseDrawer';
import './warehouseWorkspace.css';
import AssetDemoControls from './AssetDemoControls';
import {DEFAULT_DEMO} from './assets3d/demoWorld';
import type {DemoConfiguration,DemoMeasurements} from './assets3d/demoWorld';
import WarehouseEventTrack from './WarehouseEventTrack';
import {Model,Params,Event,Cargo,Vehicle,Task,stamp,cargoStatus,vehicleStatus,warehouseCounts,receivingQueue,placementOverlaps,dockProgress,eventNames,eventColor,equipmentEventNames,withPlanDimensions,withExperimentYardVisits,type PlanCargoDimensions} from './warehouseState';
import './warehouse.css';
import {warehouseApi as api} from './warehouseApi';
import {LINES} from './centre3d/sceneData';
/** P0：首次进入不要停在空场景。没有已保存进度时，跳到第一辆车到场的作业时刻。 */
function openingTime(m:Model){
 if(m.cursor>m.start+.5)return m.cursor;
 if(['FOUR_LANE_EXPERIMENT','SOCIAL_SEVEN_V11'].includes(m.scope)){
  const starts=m.vehicles.flatMap(v=>v.load_start==null?[]:[v.load_start+3]);
  if(starts.length)return Math.min(m.end,...starts);
 }
 const arrivals=m.vehicles.map(v=>v.arrival).filter(Number.isFinite);
 if(arrivals.length)return Math.min(m.end,Math.min(...arrivals)+1);
 const first=m.events[0]?.at;
 return Number.isFinite(first)?Math.min(m.end,first!):m.cursor;
}
function sevenLineAvailable(m:Model){return new Set([...m.cargo.map(c=>c.lane),...m.vehicles.map(v=>v.lane)]).size<=7}
type Props={planCargo?:readonly PlanCargoDimensions[];availabilityMessage?:string;onManageData?:()=>void;datasetId?:string;runId?:string;onStatus:(status:string)=>void;onRun:(id:string)=>void;onDate:(day:string)=>void;navigation?:{key:string;eventId:string}};
const defaultParams:Params={unload_seconds:20,putaway_seconds:40,pick_seconds:40,forklifts:2,storage_mode:'rack'};
export default function WarehousePage({planCargo,availabilityMessage,onManageData,datasetId,runId,onStatus,onRun,onDate,navigation}:Props){
 const [ctx,setCtx]=useState<any>(null),[rawModel,setModel]=useState<Model|null>(null),[selectedRun,setSelectedRun]=useState(runId||''),[t,publishTime]=useState(0),[playing,setPlaying]=useState(false),[speed,setSpeed]=useState(1),[view,setView]=useState('overview'),[reset,setReset]=useState(0),[zone,setZone]=useState(0),[selected,setSelected]=useState<Selection|null>(null),[focus,setFocus]=useState<Selection|null>(null),[params,setParams]=useState(defaultParams),[busy,setBusy]=useState(false),[error,setError]=useState(''),[confirmed,setConfirmed]=useState(false),[loadSeconds,setLoadSeconds]=useState(3),[departSeconds,setDepartSeconds]=useState(10),[horizon,setHorizon]=useState(3600),[layers,setLayers]=useState({racks:true,cargo:true,forklifts:true,vehicles:true,routes:true}),[locate,setLocate]=useState(''),[eventMenuOpen,setEventMenuOpen]=useState(false);
 const [clock]=useState(()=>new PlaybackClock());
 function setT(at:number){clock.seek(at);publishTime(at)}
 const model=useMemo(()=>rawModel?.dataset_id===datasetId?withExperimentYardVisits(withPlanDimensions(rawModel,planCargo)):null,
  [rawModel,datasetId,planCargo]);
 const [replayDay,setReplayDay]=useState<number|null>(null);
 const [loadingTripId,setLoadingTripId]=useState('');
 const [centreScene,setCentreScene]=useState(true);
 const equipmentEvents=useMemo(()=>model?.business.strategy==='COST_V2'
  ?model.events.filter(event=>Object.hasOwn(equipmentEventNames,event.kind)):[],[model]);
 const sevenLineSupported=useMemo(()=>!model||sevenLineAvailable(model),[model]);
 const oldGeometry=legacyCargoGeometry(model);
 const explicitUnits=hasDeclaredDimensions(model?.business.geometry_contract);
 const useCentreScene=(centreScene||equipmentEvents.length>0||oldGeometry||explicitUnits)&&sevenLineSupported;
 const sceneLayers=useMemo(()=>oldGeometry?{...layers,cargo:false}:layers,[layers,oldGeometry]);
 const vehicleTiming=useMemo(()=>model&&useCentreScene?vehicleReplayTiming(model):undefined,[model,useCentreScene]);
 const days=useMemo(()=>model?replayDays(model):[],[model]);
 const range=useMemo(()=>replayRange(model??{start:0,end:1},replayDay),[model,replayDay]);
 const loadingWindows=useMemo(()=>model?tripReplayWindows(model.vehicles,model,range,vehicleTiming):[],[model,range,vehicleTiming]);
 const loadingWindow=loadingWindows.find(w=>w.trip.id===loadingTripId);
 const playbackRange=loadingWindow??range;
 const axisStart=loadingWindow?Math.floor(loadingWindow.start):range.axisStart;
 const axisEnd=loadingWindow?Math.ceil(loadingWindow.end):range.axisEnd;
 const eventsInRange=useMemo(()=>{
  if(!model)return [];
  return replayDay===null?model.events:model.events.filter(e=>e.at>=range.start&&e.at<=range.end);
 },[model,replayDay,range]);
 function seekTo(at:number,bounds:{start:number;end:number}){
  clock.configure(false,speed,bounds.end);
  setPlaying(false);
  setT(Math.min(bounds.end,Math.max(bounds.start,at)));
 }
 function showRange(m:Model,day:number|null,at:number){
  setReplayDay(day);setLoadingTripId('');
  seekTo(at,replayRange(m,day));
 }
 function openReplay(m:Model){
  const at=openingTime(m);
  setModel(m);showRange(m,replayDayAt(m,at),at);
 }
 function changeDay(value:string){
  if(!model)return;
  const day=value==='all'?null:Number(value);
  const at=clock.sample();
  const sameDay=day===null||day===replayDayAt(model,at);
  showRange(model,day,sameDay?at:day);
  setHighlightedEvent('');setEventMenuOpen(false);
 }
 const [demoMode,setDemoMode]=useState(false),[demo,setDemo]=useState<DemoConfiguration>({...DEFAULT_DEMO}),[demoStats,setDemoStats]=useState<DemoMeasurements|null>(null);
 const [progressError,setProgressError]=useState(''),[progressRetry,setProgressRetry]=useState(0);
 const page=useRef<HTMLElement>(null),state=useRef({model,t});state.current={model:demoMode?null:model,t};const latestStatus=useRef(onStatus);latestStatus.current=onStatus;
 const [drawer,setDrawer]=useState<'settings'|'info'|null>(null),[more,setMore]=useState(false),[seeking,setSeeking]=useState(false),[nativeFull,setNativeFull]=useState(false),[expanded,setExpanded]=useState(false);
 const stage=useRef<HTMLDivElement>(null),drawerOrigin=useRef<HTMLElement|null>(null),settingsButton=useRef<HTMLButtonElement>(null),infoButton=useRef<HTMLButtonElement>(null),playback=useRef<HTMLDivElement>(null);
 const full=nativeFull||expanded;
 const [hoverText,setHoverText]=useState('');
 useEffect(()=>setHoverText(''),[demoMode,useCentreScene,model]);
 const openDrawer=(kind:'settings'|'info')=>{drawerOrigin.current=document.activeElement as HTMLElement;setMore(false);if(kind==='info')setSelected(null);setDrawer(v=>v===kind?null:kind)};
 useEffect(()=>{if(selected){drawerOrigin.current=document.activeElement as HTMLElement;setDrawer('info');setMore(false)}},[selected]);
 useEffect(()=>{setDrawer(null);setMore(false)},[datasetId,selectedRun]);
 useEffect(()=>{const sync=()=>setNativeFull(document.fullscreenElement===stage.current);document.addEventListener('fullscreenchange',sync);return()=>document.removeEventListener('fullscreenchange',sync)},[]);
 useEffect(()=>{if(!expanded)return;const previous=document.body.style.overflow;document.body.style.overflow='hidden';return()=>{document.body.style.overflow=previous}},[expanded]);
 useEffect(()=>{const key=(e:KeyboardEvent)=>{if(e.key!=='Escape'||drawer)return;if(more){setMore(false);return}if(expanded)setExpanded(false);else if(document.fullscreenElement===stage.current)document.exitFullscreen().catch(()=>{})};const outside=(e:PointerEvent)=>{if(more&&!playback.current?.contains(e.target as Node))setMore(false)};document.addEventListener('keydown',key);document.addEventListener('pointerdown',outside);return()=>{document.removeEventListener('keydown',key);document.removeEventListener('pointerdown',outside)}},[drawer,more,expanded]);
 async function toggleFullscreen(){if(document.fullscreenElement===stage.current){await document.exitFullscreen();return}if(expanded){setExpanded(false);return}try{if(!stage.current?.requestFullscreen)throw Error('fullscreen unavailable');await stage.current.requestFullscreen()}catch{setExpanded(true)}}
 useEffect(()=>{const el=page.current!;const measure=()=>{el.style.setProperty('--warehouse-top',Math.max(0,el.getBoundingClientRect().top+window.scrollY)+'px')};const observer=new ResizeObserver(measure);el.parentElement?.querySelectorAll(':scope > .global,:scope > .dispatch-new').forEach(n=>observer.observe(n));window.addEventListener('resize',measure);measure();return()=>{observer.disconnect();window.removeEventListener('resize',measure)}},[]);
 const key=selectedRun||'PREVIEW-'+datasetId;
 const [highlightedEvent,setHighlightedEvent]=useState('');const appliedNavigation=useRef('');
 useEffect(()=>{if(!navigation){appliedNavigation.current='';return}if(!model||model.key!==navigation.key)return;const token=navigation.key+':'+navigation.eventId;if(appliedNavigation.current===token)return;const e=model.events.find(e=>e.id===navigation.eventId);if(!e){setError('目标事件不存在于当前运行');return}appliedNavigation.current=token;showRange(model,replayDayAt(model,e.at),e.at);setHighlightedEvent(e.id);const c=model.cargo.find(c=>c.id===e.cargo_id);const task=model.tasks.find(t=>t.id===(e as any).task_id);let object:Selection|null=null;if(task&&(e.kind==='PUTAWAY'||e.kind==='PICK'))object={kind:'forklift',id:task.forklift_id};else if(c&&e.kind==='STORED')object={kind:'rack',id:String(Number(c.rack_id.match(/-R(\d+)$/)?.[1]||1)-1)};else if(c)object={kind:'cargo',id:c.id};else if(e.vehicle_id)object={kind:'vehicle',id:e.vehicle_id};if(c)setZone(c.zone);setSelected(object);const a=requestAnimationFrame(()=>requestAnimationFrame(()=>{if(object)setFocus(object)}));return()=>cancelAnimationFrame(a)},[model,navigation?.key,navigation?.eventId]);
 useEffect(()=>{setSelectedRun(runId||'')},[datasetId,runId]);
 useEffect(()=>{let active=true;setModel(null);setReplayDay(null);setLoadingTripId('');setCtx(null);setPlaying(false);setSelected(null);setZone(0);setError('');setProgressError('');setConfirmed(false);if(!datasetId)return;
 Promise.all([api('context?dataset_id='+encodeURIComponent(datasetId)+(selectedRun?'&run_id='+encodeURIComponent(selectedRun):'')),api('result?key='+encodeURIComponent(key))]).then(([c,m])=>{if(!active)return;setCtx(c);if(m){openReplay(m);setParams(m.params);const options=(m.business as any).options||{};setLoadSeconds(options.load_seconds??3);setDepartSeconds(options.departure_seconds??10);setHorizon(options.horizon_seconds??3600);latestStatus.current('回放就绪')}else{setT(0);latestStatus.current('未开始')}}).catch(e=>active&&setError(String(e)));return()=>{active=false}},[datasetId,selectedRun]);
 React.useLayoutEffect(()=>{
  clock.configure(playing,speed,model?playbackRange.end:Infinity);
  publishTime(clock.sample());
  if(!playing||!model)return;
  // Only panel text and the slider are sampled here. Three.js reads the clock directly.
  const timer=window.setInterval(()=>{
   if(document.hidden)return;
   const at=clock.sample();publishTime(at);if(at>=playbackRange.end)setPlaying(false);
  },centreScene&&sevenLineAvailable(model)&&!demoMode?125:32);
  return ()=>clearInterval(timer);
 },[clock,playing,speed,model,centreScene,demoMode,playbackRange.end]);
 useEffect(()=>{
  const visibility=()=>{clock.visibility(document.hidden);publishTime(clock.sample())};
  visibility();document.addEventListener('visibilitychange',visibility);
  return ()=>document.removeEventListener('visibilitychange',visibility);
 },[clock]);
 useEffect(()=>{if(!model||demoMode||seeking)return;let active=true;latestStatus.current(playing?'回放中':'回放暂停');const timer=setTimeout(()=>api('progress',{key:model.key,at:Math.min(t,model.end)}).then(()=>{if(active)setProgressError('')}).catch(e=>{if(active)setProgressError('回放进度保存失败：'+e.message)}),350);return()=>{active=false;clearTimeout(timer)}},[t,playing,model?.key,progressRetry,demoMode,seeking]);
 useEffect(()=>()=>{const s=state.current;if(s.model)api('progress',{key:s.model.key,at:Math.min(clock.sample(),s.model.end)},{keepalive:true}).catch(()=>{})},[]);
 async function startPreview(){if(!datasetId||!confirmed)return;setBusy(true);setError('');try{const m=await api('start',{dataset_id:datasetId,run_id:selectedRun||undefined,params,compute:false});openReplay(m);setPlaying(false);setDrawer(null);latestStatus.current('回放就绪')}catch(e){setError(String(e))}finally{setBusy(false)}}
 const fourLane=model?.scope==='FOUR_LANE_EXPERIMENT'||model?.scope==='SOCIAL_SEVEN_V11';
 const decisions=useMemo(()=>eventsInRange.filter(e=>e.source_kind==='DECISION'),[eventsInRange]);
 const lastDecision=decisions.filter(e=>e.at<=t).at(-1);
 const nextWait=decisions.find(e=>e.kind==='WAIT'&&e.at>t);
 const nextStart=decisions.find(e=>e.kind==='START'&&e.at>t);
 const equipmentStep=equipmentEvents.filter(event=>event.at>=range.start&&event.at<=t).at(-1);
 const nextEquipment=equipmentEvents.find(event=>event.at>t&&event.at<=range.end);
 const dockVisits=useMemo(()=>[...(model?.vehicles??[])].filter(v=>v.dock_start!=null)
  .sort((a,b)=>a.dock_start!-b.dock_start!),[model]);
 const nextDockVisit=dockVisits.find(v=>v.dock_start!>t&&v.dock_start!<=range.end);
 const dockProgressDetails=useRef<HTMLDetailsElement>(null);
 const dockVehicles=dockVisits.filter(v=>v.dock_start!<=t&&(v.departure==null||t<v.departure));
 const dockOperations=useMemo(()=>{
  const tasks=new Map<string,Task[]>(),events=new Map<string,Event[]>();
  for(const task of model?.tasks??[]){
   if(!task.vehicle_id)continue;
   const rows=tasks.get(task.vehicle_id)??[];rows.push(task);tasks.set(task.vehicle_id,rows);
  }
  for(const event of model?.events??[]){
   if(!event.vehicle_id||event.kind!=='EQUIPMENT_WAIT')continue;
   const rows=events.get(event.vehicle_id)??[];rows.push(event);events.set(event.vehicle_id,rows);
  }
  return {tasks,events,overlaps:placementOverlaps(model?.tasks??[])};
 },[model]);

 const overlapsInRange=useMemo(()=>dockOperations.overlaps.filter(row=>row.end>range.start&&row.start<=range.end),[dockOperations,range]);
 function stepEquipment(){
  const next=nextEquipment;
  if(next){setFocus(null);setView('dock');setHighlightedEvent(next.id);jump(next.at)}
 }
 const counts=useMemo(()=>warehouseCounts(model,t),[model,t]);
 const sceneLanes=useMemo(()=>[...new Set([...(model?.cargo??[]).map(c=>c.lane),...(model?.vehicles??[]).map(v=>v.lane)])].sort(),[model]);
 const receiveQueue=useMemo(()=>receivingQueue(model,t),[model,t]);
 const [activeLane,setActiveLane]=useState(''),[showStandby,setShowStandby]=useState(true),[fleetCounts,setFleetCounts]=useState({working:0,standby:0});
 const fixedDocks=model?.business.experiment?.dock_by_route;
 const paired=model?.business.experiment?.forklifts_per_dock===2;
 const laneVisits=useMemo(()=>fixedDocks&&activeLane
   ?dockVisits.filter(v=>v.lane===activeLane&&v.dock===fixedDocks[activeLane]&&v.loaded_at!=null&&v.loaded_at>range.start&&v.load_start!=null&&v.load_start<=range.end)
   :[],[fixedDocks,activeLane,dockVisits,range]);
 function locateDockWork(){
   const trip=laneVisits.find(v=>v.loaded_at!>t)??laneVisits[0];
   const window=loadingWindows.find(w=>w.trip.id===trip?.id);
   if(window&&trip?.load_start!=null&&trip.loaded_at!=null)openLoading(window,(Math.max(range.start,trip.load_start)+Math.min(range.end,trip.loaded_at))/2);
 }
 const attentionEvents=useMemo(()=>model?.events.filter(event=>['WAIT','RESOURCE_BLOCK','EQUIPMENT_WAIT','CONFLICT'].includes(event.kind))??[],[model]);
 const watch=useMemo(()=>{let lower=0,upper=attentionEvents.length;while(lower<upper){const middle=(lower+upper)>>>1;if(attentionEvents[middle].at<=t)lower=middle+1;else upper=middle}const event=attentionEvents[lower-1];return event&&(t===event.at||event.until!=null&&t<event.until)?event:undefined},[attentionEvents,t]);
 const attention=useMemo(()=>{if(!watch)return undefined;const vehicle=model?.vehicles.find(v=>v.id===watch.vehicle_id);const cargo=model?.cargo.find(c=>c.id===watch.cargo_id);return {vehicle:watch.vehicle_id,cargo:watch.cargo_id,lane:watch.route??cargo?.lane??vehicle?.lane??sceneLanes.find(lane=>watch.reason===lane)}},[model,watch,sceneLanes]);
 const followUp=useMemo(()=>watch&&attention?.lane?model?.events.find(row=>row.at>watch.at&&row.at<=range.end&&row.kind==='START'&&(row.route===attention.lane||row.reason?.split(' · ')[0]===attention.lane)):undefined,[model,watch,attention,range.end]);
 const nextAttention=attentionEvents.find(event=>event.at>t&&event.at<=range.end);
 const currentEvent=useMemo(()=>model?.events.filter(e=>e.at<=t).at(-1),[model,t]);
 const day=replayDay!==null&&!loadingWindow?stamp(replayDay).slice(0,10):t?stamp(t).slice(0,10):'';
 const daily=replayDay!==null;
 const atDayEnd=!loadingWindow&&daily&&t===range.end&&model!=null&&model.end>=range.axisEnd;
 const cursorLabel=atDayEnd?day+' 24:00:00':t?stamp(t):'暂无运行';
 const rangeTime=(at:number)=>daily?(at===range.axisEnd?'24:00:00':stamp(at).slice(11)):stamp(at);
 const reviewOvernight=loadingWindow&&stamp(axisStart).slice(0,10)!==stamp(axisEnd).slice(0,10);
 const reviewTime=(at:number)=>stamp(at).slice(reviewOvernight?5:11);
 useEffect(()=>onRun(selectedRun),[selectedRun]);
 useEffect(()=>onDate(day),[day]);
 function jump(at:number){
  if(loadingWindow&&at>=loadingWindow.start&&at<=loadingWindow.end){seekTo(at,loadingWindow);return}
  setLoadingTripId('');
  seekTo(at,range);
 }
 function openLoading(window:TripReplayWindow,at=window.start){
  setLoadingTripId(window.trip.id);
  seekTo(at,window);
  setSelected(null);setFocus(null);setView('close');setReset(value=>value+1);
 }
 function toggleLoading(){
  const at=clock.sample();
  if(loadingWindow&&model){showRange(model,daily?replayDayAt(model,at):null,at);return}
  const active=loadingWindows.find(w=>w.trip.load_start!<=at&&at<(w.trip.loaded_at??w.end))
   ??loadingWindows.find(w=>w.start<=at&&at<w.end);
  const window=active??loadingWindows.find(w=>at<w.start)??loadingWindows.at(-1);
  if(window)openLoading(window);
 }
 function jumpToNextLoad(){
  if(!nextStart)return;
  const window=loadingWindows.find(w=>w.trip.id===nextStart.vehicle_id&&w.start<=nextStart.at&&nextStart.at<w.end);
  if(window)openLoading(window,nextStart.at);
  else jump(nextStart.at);
 }
 function step(direction:number){
  const event=direction>0?eventsInRange.find(e=>e.at>t):eventsInRange.filter(e=>e.at<t).at(-1);
  if(event){setHighlightedEvent(event.id);jump(event.at)}
 }
 function select(s:Selection){setSelected(s);if(s)setDrawer('info')}
 function find(){const q=locate.trim();if(!q)return;
  const c=model?.cargo.find(c=>[c.id,c.order,c.waybill].includes(q))??model?.cargo.find(c=>c.inbound_pieces?.some(p=>p.physical_id===q));
  const v=model?.vehicles.find(v=>v.id===q);
  if(c){const s:Selection={kind:'cargo',id:c.id,physicalId:c.inbound_pieces?.find(p=>p.physical_id===q)?.physical_id};setZone(c.zone);setSelected(s);setFocus(s)}else if(v){setSelected({kind:'vehicle',id:v.id});setFocus({kind:'vehicle',id:v.id})}else setError('未找到该货物或车辆编号')}
 const eventOptions=useMemo(()=>eventMenuOpen?eventsInRange.map(e=><option value={e.id} key={e.id}>{rangeTime(e.at)} {eventNames[e.kind]} {e.cargo_id||e.vehicle_id}</option>):[],[eventsInRange,eventMenuOpen,daily,range.axisEnd]);
 function eventJump(e:Event){setHighlightedEvent(e.id);jump(e.at);if(e.cargo_id){const c=model?.cargo.find(c=>c.id===e.cargo_id);if(c){setZone(c.zone);setSelected({kind:'cargo',id:c.id});setFocus({kind:'cargo',id:c.id})}}else if(e.vehicle_id){setSelected({kind:'vehicle',id:e.vehicle_id});setFocus({kind:'vehicle',id:e.vehicle_id})}}
 const cargo=selected?.kind==='cargo'?model?.cargo.find(c=>c.id===selected.id):undefined;
 const vehicle=selected?.kind==='vehicle'?model?.vehicles.find(v=>v.id===selected.id):undefined;
 const guideTrip=rawModel?.vehicles.find(v=>v.id===(vehicle?.id??loadingWindow?.trip.id));
 const task=selected?.kind==='forklift'?model?.tasks.filter(x=>x.forklift_id===selected.id&&x.start<=t&&x.end>t)[0]:undefined;
 const rackCargo=selected?.kind==='rack'?model?.cargo.filter(c=>c.zone===zone&&c.rack_id.endsWith('R'+String(Number(selected.id)+1).padStart(2,'0'))):[];
 const rackStored=rackCargo?.filter(c=>cargoStatus(c,t)==='在库')||[];
 const sourcePiece=cargo?.inbound_pieces?.find(piece=>piece.physical_id===selected?.physicalId);
 const declaredPackaging=sourcePiece?.packaging_kind?packagingLabel[sourcePiece.packaging_kind]:
  [...new Set((cargo?.inbound_pieces??[]).flatMap(p=>p.packaging_kind?[packagingLabel[p.packaging_kind]]:[]))].join('、');
 const samplePackaging=sourcePiece&&fourLane&&!explicitUnits&&!oldGeometry&&!cargo?.loading_unit?inferredProfile(sourcePiece.size):undefined;
 const packagingNames={parcel:'快递箱与搬运小托盘','standard-pallet':'纸箱托盘','cage-pallet':'仓储笼','wrapped-pallet':'缠膜托盘'};
 const entries:[string,unknown][]=cargo?[
 ...(sourcePiece?[['装载单元',sourcePiece.physical_id]] as [string,unknown][]:[]),
 ...(declaredPackaging?[[sourcePiece?'包装类型':'本票包装类型',declaredPackaging]] as [string,unknown][]:[]),
 ...(sourcePiece?.packaging_kind?[['外长 × 宽 × 高',sourcePiece.size.map(v=>Number((v*100).toFixed(4))).join(' × ')+' 厘米']] as [string,unknown][]:[]),
 ...(samplePackaging?[['仿真包装',packagingNames[samplePackaging.kind]+'（按尺寸匹配）']] as [string,unknown][]:[]),
 ...(cargo.loading_unit?[["包装规格",cargo.loading_unit.profile.id],["内部件数",cargo.loading_unit.inner_count],["货物净重",cargo.loading_unit.net_kg+' kg'],["单元毛重",cargo.loading_unit.gross_kg+' kg'],["顶部附加载荷上限",cargo.loading_unit.profile.max_top_kg+' kg（仿真）'],["最多堆叠层数",cargo.loading_unit.profile.max_layers]] as [string,unknown][]:[]),
 ['订单号',cargo.order],['运单号',cargo.waybill||'UNKNOWN'],['货物ID',cargo.id],['专线',cargo.lane],['到场时间',stamp(cargo.arrival)],['件数',cargo.quantity],['重量',cargo.weight+' kg'],['当前状态',cargoStatus(cargo,t)],['当前区域',cargoStatus(cargo,t)==='在库'?(fourLane?'集货暂存区':'虚拟货架区'):cargoStatus(cargo,t)],['当前货位',cargoStatus(cargo,t)==='在库'?cargo.slot_id:'—'],['所在车辆',cargo.vehicle_id||'—'],['数据来源',model?.source_label],['装载单元外长 × 宽 × 高',oldGeometry?'未提供原始尺寸':sourcePiece?sourcePiece.size.join(' × ')+' m':cargo.dimensions_m?cargo.dimensions_m.join(' × ')+' m':fourLane?'按装载单元记录':'未提供 · 使用占位模型'],['尺寸来源',sourcePiece?.dimension_source??(cargo.dimension_source==='synthetic'?'模拟尺寸':cargo.dimension_source||'未提供')]
 ]:vehicle?[
 ['车辆ID',vehicle.id],['车型',vehicle.type],['到场时间',stamp(vehicle.arrival)],['当前月台',vehicle.yardCallAt!=null?'等待分配':(equipmentEvents.length?vehicle.dock_start!=null&&vehicle.dock_start<=t&&(vehicle.departure==null||t<vehicle.departure):t>=vehicle.arrival)?'月台 '+vehicle.dock:'—'],['当前状态',vehicleStatus(vehicle,t)],[fourLane?'已装载单元数':'已装件数',vehicle.loads?.filter(l=>l.end<=t).length||0],...(fourLane?[]:[['已装重量',(vehicle.loads?.filter(l=>l.end<=t).reduce((sum,l)=>{const c=model!.cargo.find(c=>c.id===l.cargo_id)!;return sum+c.weight/c.quantity},0)||0).toFixed(2)+' kg'] as [string,unknown]]),[vehicle.loaded_at!=null&&t>=vehicle.loaded_at?'实际仿真装车完成时间':'计划装车完成时间',vehicle.loaded_at!=null?stamp(vehicle.loaded_at):'尚无规划结果'],[vehicle.departure!=null&&t>=vehicle.departure?'实际仿真离场时间':'计划仿真离场时间',vehicle.departure!=null?stamp(vehicle.departure):'未提供'],['离场时间依据',vehicle.departure?'原作业服务 · 显式仿真规则':'等待业务事件']
 ]:selected?.kind==='rack'?[
 ['货架编号',`Z${String(zone+1).padStart(3,'0')}-R${String(Number(selected.id)+1).padStart(2,'0')}`],['逻辑货位数量',30],['已占用货位',rackStored.length],['空闲货位',30-rackStored.length],['当前货物',rackStored.map(c=>c.id).join('、')||'空'],['最近虚拟上架',rackStored.length?stamp(Math.max(...rackStored.map(c=>c.stored_at))):'—']
 ]:selected?.kind==='forklift'?[
 ['叉车编号',selected.id],...(paired?[['专属发货月台',Math.ceil(Number(selected.id.slice(3))/2)],['分工',Number(selected.id.slice(3))%2?'集货区送料':'交接位接货入厢']] as [string,unknown][]:[]),['当前任务',fourLane&&task?({RECEIVE_TO_STAGE:'收货搬运',LOAD_FROM_B2:'取货装车',RETURN:'空载返回',APPROACH:'从待命位出发',PARK:'返回待命位',PICK_APPROACH:'前往集货位取货',FEED:'运至交接位',CLEAR:'退出交接位',LOAD_APPROACH:'前往交接位接货',LOAD:'入厢放置'}[task.kind]||task.kind):task?task.kind==='PICK'?'虚拟拣选':'虚拟上架':'待命'],['正在搬运货物',task?.carrying===false?'—':task?.physical_id||task?.cargo_id||'—'],['起点',paired&&task?(task.kind==='FEED'?'线路集货区':'月台交接位'):model?.scope==='SOCIAL_SEVEN_V11'&&task?task.origin.map(x=>x.toFixed(2)).join(' / ')+' m':task?task.kind==='PICK'?model?.cargo.find(c=>c.id===task.cargo_id)?.slot_id:'收货暂存区':'—'],['目标位置',paired&&task?(task.kind==='FEED'?'月台交接位':'车厢内装载位置'):model?.scope==='SOCIAL_SEVEN_V11'&&task?task.target.map(x=>x.toFixed(2)).join(' / ')+' m':task?task.kind==='PUTAWAY'?model?.cargo.find(c=>c.id===task.cargo_id)?.slot_id:'出库暂存区':'—'],['当前状态',task?(task.carrying===false?'空载返回':'作业中'):'待命']
 ]:[];
 const frozen=!!model||!!ctx?.dispatch?.managed;
 const detailTitle=selected?selected.kind==='cargo'?'货物作业详情':selected.kind==='vehicle'?'车辆作业详情':selected.kind==='rack'?'货架详情':'叉车作业详情':'作业信息';
 return <main className="warehouse-page warehouse-workspace" ref={page}>
 <header className="warehouse-workspace-header"><div className="warehouse-title"><h1>仓储仿真</h1><span className="warehouse-status"><i className={playing?'is-playing':''}/>{demoMode?'设备演示':model?(playing?'回放中':'回放暂停'):'未开始'}</span></div>
 <div className="warehouse-header-actions"><select aria-label="仓储运行选择" title={selectedRun||'运输计划预览'} value={selectedRun} onChange={e=>setSelectedRun(e.target.value)}><option value="">运输计划预览</option>{ctx?.runs?.map((r:any)=><option value={r.id} key={r.id}>{taskName(r,ctx.runs.indexOf(r))}</option>)}</select><button ref={infoButton} aria-expanded={drawer==='info'} onClick={()=>openDrawer('info')}>作业信息</button><button ref={settingsButton} aria-expanded={drawer==='settings'} onClick={()=>openDrawer('settings')}><span aria-hidden="true">⚙</span> 设施设置</button></div></header>
 <div ref={stage} className={'warehouse-stage'+(expanded?' is-expanded':'')+(full?' is-fullscreen':'')+((!demoMode&&model)||drawer?' has-sidebar':'')+(drawer?' has-inspector':'')} data-testid="warehouse-stage">
 <div className="warehouse-visual">
 <div className="warehouse-stage-top"><span className="warehouse-view-label">视角</span><div className="warehouse-view-switch" role="group" aria-label="场景视角">{[['overview','全景'],['top','俯视'],['close','作业近景']].map(([v,label])=><button key={v} aria-pressed={view===v} onClick={()=>setView(v)}>{label}</button>)}<button aria-label="恢复视角" title="恢复视角" onClick={()=>{setView('overview');setFocus(null);setReset(v=>v+1)}}>↺</button></div><span className="warehouse-object-readout" title={oldGeometry?'历史档案缺少逐单元原始尺寸，仅回放设备与作业事件':hoverText}>{oldGeometry?'历史档案缺少逐单元原始尺寸，仅回放设备与作业事件':hoverText||'指向场景对象查看信息'}</span><div className="warehouse-stage-actions">{full&&<><button aria-label="全屏作业信息" onClick={()=>openDrawer('info')}>作业信息</button><button aria-label="全屏设施设置" onClick={()=>openDrawer('settings')}>设施设置</button></>}<button aria-label={full?'退出全屏':'场景全屏'} title={full?'退出全屏':'场景全屏'} aria-pressed={full} onClick={toggleFullscreen}><span aria-hidden="true">⛶</span>{full?'退出全屏':'全屏'}</button></div></div>
 {(!model&&!demoMode)&&<div className="warehouse-empty-hint"><strong>{availabilityMessage?'恢复数据集后开始回放':'选择任务，查看仓储作业'}</strong><span>{availabilityMessage||'选择一份运输计划和已有任务，或在设施设置中准备作业。'}</span>{availabilityMessage&&<button onClick={onManageData}>管理数据集</button>}</div>}
 {(error||progressError)&&<div className="warehouse-stage-error" role="alert"><span>{error||progressError}</span>{!error&&progressError&&<button onClick={()=>setProgressRetry(v=>v+1)}>重试保存</button>}<button aria-label="关闭仓储提示" onClick={()=>{setError('');setProgressError('')}}>×</button></div>}
 <div className="warehouse-scene-host">{!demoMode&&useCentreScene?<WarehouseCentreScene onHover={setHoverText} showStandby={showStandby} onFleet={setFleetCounts} lane={activeLane} attention={attention} clock={clock} model={model} zone={zone} layers={sceneLayers} view={view} reviewTrip={loadingWindow?.trip} reset={reset} focus={focus} selection={selected} onSelect={select}/>:<WarehouseScene onHover={setHoverText} demo={demoMode?demo:undefined} onDemoSelect={id=>{setDemo(v=>({...v,selected:id}));setDrawer('settings')}} onDemoStats={setDemoStats} model={demoMode?null:model} time={t} zone={zone} layers={sceneLayers} view={view} reset={reset} focus={focus} selection={selected} onSelect={select}/>}
 {model && !demoMode && t > 0 && <time className="warehouse-simulation-clock" aria-label="仿真时间" title="仿真时间">{cursorLabel.slice(11,16)}</time>}
 </div>
 {!demoMode&&<div ref={playback} className="warehouse-player" role="group" aria-label="仿真播放控制" onPointerDown={e=>e.stopPropagation()} onWheel={e=>e.stopPropagation()}>
 <button className="warehouse-play-toggle" aria-label={playing?'暂停仿真':'播放仿真'} disabled={!model||playbackRange.start>=playbackRange.end} onClick={()=>{if(!playing&&clock.sample()>=playbackRange.end)setT(playbackRange.start);setPlaying(v=>!v)}}><span aria-hidden="true">{playing?'Ⅱ':'▶'}</span></button>
 <label className="warehouse-replay-date">回放日期<select aria-label="回放日期" disabled={!model} value={replayDay??'all'} onChange={e=>changeDay(e.target.value)}><option value="all">全部日期</option>{days.map(dayStart=><option value={dayStart} key={dayStart}>{stamp(dayStart).slice(0,10)}</option>)}</select></label>
 <div className="warehouse-progress">
 {loadingWindows.length>0&&<div className="warehouse-loading-controls">
  <button type="button" aria-pressed={!!loadingWindow} onClick={toggleLoading}>{loadingWindow?'退出细看':'装车细看'}</button>
  {loadingWindow&&<>
   <select aria-label="装车车次" value={loadingTripId} onChange={e=>{const window=loadingWindows.find(w=>w.trip.id===e.target.value);if(window)openLoading(window)}}>
    {loadingWindows.map(w=><option key={w.trip.id} value={w.trip.id}>{w.trip.lane} · {stamp(w.start).slice(5)} · {w.trip.id}</option>)}
   </select>
   {fourLane&&<span>{loadingWindow.trip.loads?.[0]?.placement?.layout_version==='locked-front-low-v1.1'
    ?'靠车头排布 v1.1':(loadingWindow.trip.loads?.[0]?.placement?.layout_version??'排布版本未记录')}</span>}
   <span data-testid="trip-replay-phase">{tripReplayPhase(loadingWindow,t)}</span>
   {loadingWindow.trip.loads?.length?<span>已装 {loadingWindow.trip.loads.filter(load=>load.end<=t).length} / {loadingWindow.trip.loads.length} {fourLane?'单元':'件'}</span>:null}
  </>}
 </div>}
 <div className="warehouse-progress-times">
  <span title={model?stamp(playbackRange.start):undefined}>{model?(loadingWindow?reviewTime(axisStart):daily?'00:00':stamp(axisStart).slice(5,16)):'—'}</span>
  <strong data-testid="warehouse-clock">{loadingWindow?reviewTime(t):daily?cursorLabel.slice(11):cursorLabel}</strong>
  <span title={model?stamp(playbackRange.end):undefined}>{model?(loadingWindow?reviewTime(axisEnd):daily?'24:00':stamp(axisEnd).slice(5,16)):'—'}</span>
 </div>
 <input className="global-range" aria-label={loadingWindow?'完整车次时间轴':'全局仿真时间轴'} type="range" min={axisStart} max={axisEnd} step={1} value={atDayEnd||t===loadingWindow?.end?axisEnd:t} disabled={!model} aria-valuetext={cursorLabel} onPointerDown={()=>{setPlaying(false);setSeeking(true)}} onPointerUp={()=>setSeeking(false)} onPointerCancel={()=>setSeeking(false)} onBlur={()=>setSeeking(false)} onKeyDown={e=>{if(['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End','PageUp','PageDown'].includes(e.key)){setPlaying(false);setSeeking(true)}}} onKeyUp={()=>setSeeking(false)} onChange={e=>seekTo(Number(e.target.value),playbackRange)}/>
 {loadingWindow&&<div className="warehouse-trip-jumps" aria-label="车次阶段">
  {([['进场',loadingWindow.start],['开装',loadingWindow.trip.load_start],['装毕',loadingWindow.trip.loaded_at],['发车',loadingWindow.trip.departure]] as const)
   .filter(([,at])=>at!=null&&at>=loadingWindow.start&&at<=loadingWindow.end)
   .map(([label,at])=><button type="button" key={label} title={reviewTime(at!)} onClick={()=>seekTo(at!,loadingWindow)}>{label}</button>)}
 </div>}
 {seeking&&<output className="warehouse-seek-preview" aria-live="polite">{cursorLabel}</output>}
 </div>
 <select aria-label="回放倍速" title="回放倍速" disabled={!model} value={speed} onChange={e=>setSpeed(Number(e.target.value))}>{(fourLane?[1,5,10,60,300,1800]:[.5,1,2,5,10]).map(v=><option key={v} value={v}>{v}×</option>)}</select><button className="warehouse-events-toggle" aria-label="更多回放控制" title={daily?'查看当天事件':'查看全部日期事件'} aria-expanded={more} onClick={()=>setMore(v=>!v)} disabled={!model}>事件 {eventsInRange.length.toLocaleString()}</button>
 {more&&<div className="warehouse-player-more" role="region" aria-label="更多回放控制"><header><strong>回放定位</strong><button aria-label="关闭更多回放控制" onClick={()=>setMore(false)}>×</button></header><div className="warehouse-event-actions"><button disabled={!eventsInRange.length||eventsInRange[0].at>=t} onClick={()=>step(-1)}>上一步事件</button><button disabled={!eventsInRange.length||eventsInRange[eventsInRange.length-1].at<=t} onClick={()=>step(1)}>下一步事件</button><button disabled={!model} onClick={()=>jump(range.start)}>重新回放</button></div>
 <div className="day-events"><span>{daily?day:'全部日期'} · {eventsInRange.length?eventsInRange.length.toLocaleString()+' 项事件':'暂无事件'}</span><WarehouseEventTrack events={eventsInRange} start={range.axisStart} end={range.axisEnd} daily={daily} onJump={eventJump} activeEventId={highlightedEvent}/><select aria-label={daily?'当天全部事件':'全部日期事件'} onFocus={()=>setEventMenuOpen(true)} onPointerDown={()=>setEventMenuOpen(true)} onBlur={()=>setEventMenuOpen(false)} value="" disabled={!eventsInRange.length} onChange={e=>{const event=eventsInRange.find(x=>x.id===e.target.value);if(event)eventJump(event)}}><option value="">{daily?'定位当天事件':'定位全部日期事件'}</option>{eventOptions}</select></div><div className="event-legend">{[['#1358e8','货物到场'],['#11a5b5','虚拟仓储'],['#e29828','车辆到场'],['#885cdb','规划装载'],['#16a772','仿真发车'],['#da4554','异常']].map(([color,name])=><span key={name}><i style={{background:color}}/>{name}</span>)}</div>
 </div>}
 </div>}
 </div>
 {(!demoMode&&model||drawer)&&<div className="warehouse-side">
 <aside className="warehouse-rail" aria-label="现场作业" hidden={drawer!==null}>
 {!demoMode&&fourLane&&model&&<section className="warehouse-equipment-controls" aria-label="动态调度">
  <header className="warehouse-rail-heading"><h2>智能决策说明</h2><AskHere key={model.key} dataset={model.dataset_id} run={model.key} playing={playing}
   pause={()=>seekTo(clock.sample(),playbackRange)} scope={{view:'clock',at:Math.floor(t),event:lastDecision?.id,
    vehicle:guideTrip?.id,lane:guideTrip?.lane||activeLane||undefined}}/></header>
  <div className="warehouse-decision-current"><strong>{lastDecision?'全场最近决定 · '+eventNames[lastDecision.kind]:(daily?'当日暂无调度决策':'等待调度')}</strong>
   {lastDecision&&<p>{[lastDecision.reason,lastDecision.vehicle_id].filter(Boolean).join(' · ')}</p>}</div>
  <div className="warehouse-decision-jumps"><button disabled={!nextWait} onClick={()=>nextWait&&jump(nextWait.at)}>下一次等待集货</button><button disabled={!nextStart} onClick={jumpToNextLoad}>下一次启动装车</button></div>
  <div className="warehouse-dock-tallies"><div><span>已发车次</span><b>{counts.departed} / {model.business.experiment?.trips??model.vehicles.length}</b></div>
   {dockVehicles.map(v=><div key={v.id}><span>月台 {v.dock} · 已装单元</span><b>{v.loads?.filter(l=>l.end<=t).length??0} / {v.loads?.length??0}</b></div>)}</div>
 </section>}
 {!demoMode&&!fourLane&&equipmentEvents.length>0&&<div className="warehouse-equipment-controls" aria-label="B2 交接回放">
 <button type="button" onClick={()=>{setFocus(null);setView('dock');setReset(value=>value+1)}}>B2 交接区近景</button>
 <button type="button" onClick={stepEquipment} disabled={!nextEquipment}>下一步交接</button>
 {dockVisits.length>0&&<><button type="button" disabled={!nextDockVisit} onClick={()=>{
  if(nextDockVisit){setFocus(null);setView('dock');jump(nextDockVisit.dock_start!)}
 }}>下一辆车</button>
 {overlapsInRange.length>0&&<button type="button" onClick={()=>{
  const overlap=overlapsInRange.find(row=>row.end>t)??overlapsInRange[0];
  setFocus(null);setView('overview');jump((Math.max(range.start,overlap.start)+Math.min(range.end,overlap.end))/2);
  if(dockProgressDetails.current)dockProgressDetails.current.open=true;
 }}>看同时入厢</button>}
 <details ref={dockProgressDetails} className="warehouse-dock-progress" data-testid="dock-vehicle">
 <summary>{dockVehicles.length?dockVehicles.map(v=>'月台 '+v.dock+' · '+v.id).join(' / '):'月台空闲'}</summary>
 {dockVehicles.map(v=>{
  const {loaded,total,phase}=dockProgress(v,t,dockOperations.tasks.get(v.id)??[],dockOperations.events.get(v.id)??[]);
  return <div className="warehouse-dock-progress-row" key={v.id}><b>月台 {v.dock}</b><span>{phase}</span><span>已装 {loaded} / {total} 件</span></div>;
 })}
 </details></>}

 <span data-testid="equipment-step">{equipmentStep?'最近事件 · '+equipmentEventNames[equipmentStep.kind]:'等待车辆与货物'}</span>
 </div>}
 {!demoMode&&model&&<section className="warehouse-scene-legend" aria-label="线路联动">
  <header className="warehouse-rail-heading"><h2>运输线路</h2></header>
  <div className="warehouse-lane-list">{sceneLanes.filter(name=>model.cargo.some(c=>c.lane===name)).map(name=><button key={name} disabled={!centreScene||!sevenLineSupported} aria-pressed={activeLane===name} onClick={()=>setActiveLane(activeLane===name?'':name)}>
   <i style={{background:LINES[sceneLanes.indexOf(name)%7].colour}}/>{fixedDocks?.[name]?<><span>{name}</span><small>月台 {fixedDocks[name]}</small></>:name}</button>)}</div>
  <p className="warehouse-lane-note">{activeLane?'蓝环标示该线路的货物、车辆和月台':'选择线路，在场景中定位关联作业。'}</p>
  {laneVisits.length>0&&<button type="button" onClick={locateDockWork}>查看{activeLane}装车</button>}
  {fourLane&&centreScene&&<button className="standby-toggle" aria-pressed={showStandby} onClick={()=>setShowStandby(value=>!value)} title="展开或收起待命设备，不改变作业安排">叉车 {fleetCounts.working} 作业 · {fleetCounts.standby} 待命 <span aria-hidden="true">{showStandby?'−':'+'}</span></button>}
 </section>}
 {!demoMode&&model&&<details className={'ops-watch'+(watch?' attention':'')} key={model.key}><summary>{watch?'作业提醒 · '+(decisionCopy(watch)?.[0]||'工序冲突'):'作业概览'}　{counts.loading} 车装载中</summary><p>收货中 {counts.inbound} 条 · 暂存 {counts.stored} 条 · 发车 {counts.departed} 次</p>{model.vehicles.filter(v=>v.dock>0&&(v.dock_ready??v.dock_start??v.load_start??Infinity)<=t&&(v.departure==null||t<v.departure)).map(v=><button className="ops-dock-now" key={v.id} onClick={()=>{select({kind:'vehicle',id:v.id});setFocus({kind:'vehicle',id:v.id})}}>月台 {v.dock} · {v.id} · {v.loaded_at!=null&&t>=v.loaded_at?'待发车':v.load_start!=null&&t>=v.load_start?'装车中':'等待开装'}</button>)}{watch?<><b>影响：{watch.vehicle_id||watch.cargo_id||(attention?.lane?attention.lane+'线路':'相关作业')}</b><p>原因：{watch.reason===attention?.lane?'该线路正在等待作业资源':reasonText(watch.reason)||'档案未单列原因'}</p><p>记录动作：{decisionCopy(watch)?.[1]||'记录工序冲突，未记录改道'}</p>{attention?.lane&&<p>橙环标识关联对象 · {attention.lane}线路</p>}{followUp&&<button onClick={()=>jump(followUp.at)}>查看该线路下次开装 · {stamp(followUp.at).slice(5,16)}</button>}</>:<p>此刻没有已记录的作业提醒。</p>}<button disabled={!nextAttention} onClick={()=>{if(nextAttention)jump(nextAttention.at)}}>定位下一个作业提醒</button></details>}
 {!demoMode&&receiveQueue&&<details className="warehouse-receive-queue">
 <summary>收货待搬 <strong>{receiveQueue.orders.toLocaleString()} 票 / {receiveQueue.pieces.toLocaleString()} 件</strong></summary>
 {receiveQueue.lanes.length>0&&<ul>{receiveQueue.lanes.map(lane=><li key={lane.lane}><span>{lane.lane}</span><b>{lane.orders.size.toLocaleString()} 票 / {lane.pieces.toLocaleString()} 件</b></li>)}</ul>}
 </details>}
 </aside>
 {drawer&&<WarehouseDrawer key={drawer} title={drawer==='settings'?'设施设置':detailTitle} onClose={()=>setDrawer(null)} returnFocus={drawerOrigin.current||(drawer==='settings'?settingsButton.current:infoButton.current)}>{drawer==='settings'?<>
 <section className="warehouse-setting-group"><h3>作业参数</h3>{frozen&&<p className="warehouse-drawer-note">当前运行参数已冻结，新参数请在新建调度运行中配置。</p>}<div className="warehouse-settings"><div className="parameter-grid">{[['unload_seconds','虚拟卸货 / 秒'],['putaway_seconds','叉车上架 / 秒'],['pick_seconds','叉车拣选 / 秒'],['forklifts','虚拟叉车 / 台']].map(([k,label])=><label key={k}>{label}<input type="number" min={1} max={k==='forklifts'?8:3600} aria-label={label} disabled={!!model||!!ctx?.dispatch?.managed} value={params[k as keyof Params]} onChange={e=>setParams({...params,[k]:Number(e.target.value)})}/></label>)}<label>暂存流程<select disabled={!!model||!!ctx?.dispatch?.managed} value={params.storage_mode} onChange={e=>setParams({...params,storage_mode:e.target.value})}><option value="rack">虚拟货架暂存</option><option value="direct">直发暂存</option></select></label><label>逐件装车 / 秒<input disabled={!!model||!!ctx?.dispatch?.managed} type="number" min={1} value={loadSeconds} onChange={e=>setLoadSeconds(Number(e.target.value))}/></label><label>完成后离场 / 秒<input disabled={!!model||!!ctx?.dispatch?.managed} type="number" min={1} value={departSeconds} onChange={e=>setDepartSeconds(Number(e.target.value))}/></label><label>末次到场后观察 / 秒<input disabled={!!model||!!ctx?.dispatch?.managed} type="number" min={1} max={172800} value={horizon} onChange={e=>setHorizon(Number(e.target.value))}/></label></div>{!model&&!!ctx?.preflight?.issues?.length&&<p className="preflight">完整装车仿真待补：{ctx.preflight.issues.join('；')}。可先生成虚拟仓储预览。</p>}{!datasetId&&<p className="preflight">请先在顶部选择已保存的数据集。</p>}</div></section>
 <section className="warehouse-setting-group"><h3>显示设置</h3><div className="warehouse-layer-list">{[['racks','货架'],['cargo','货物'],['forklifts','叉车'],['vehicles','车辆'],['routes','搬运路线']].map(([k,label])=><label key={k}>{label}<input aria-label={label} type="checkbox" checked={layers[k as keyof typeof layers]} onChange={e=>setLayers({...layers,[k]:e.target.checked})}/></label>)}</div>{model&&model.zones>1&&<label className="warehouse-field">逻辑分区<select aria-label="虚拟分区" value={zone} onChange={e=>setZone(Number(e.target.value))}>{Array.from({length:model.zones},(_,i)=><option key={i} value={i}>逻辑分区 {i+1} / {model.zones}</option>)}</select></label>}</section>
 <details className="warehouse-advanced"><summary>高级选项</summary><label className="warehouse-field">回放模式<select aria-label="回放模式" value={demoMode?'demo':'business'} onChange={e=>{setPlaying(false);setDemoMode(e.target.value==='demo');setDemoStats(null)}}><option value="business">业务仓储回放</option><option value="demo">核心设备测试（DEMO）</option></select></label><label className="warehouse-field">三维场景<select aria-label="三维场景" disabled={demoMode||equipmentEvents.length>0} value={centreScene||equipmentEvents.length>0?'centre':'legacy'} onChange={e=>setCentreScene(e.target.value==='centre')}><option value="centre">七线场景</option><option value="legacy">旧场景</option></select></label><p className="warehouse-drawer-note">{model?model.source_label+' · '+model.scope:'尚未加载运行'}</p>{!sevenLineSupported&&<p className="warehouse-drawer-note">当前超过七条线路，使用旧场景显示。</p>}{demoMode&&<AssetDemoControls value={demo} onChange={setDemo} stats={demoStats}/>}</details>
 {!model&&!ctx?.dispatch?.managed&&<footer className="warehouse-settings-footer"><label><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>确认本次作业条件</label><button className="primary" disabled={!datasetId||!confirmed||busy} onClick={startPreview}>{busy?'正在生成…':'生成仓储预览'}</button><small>新建配载任务请使用「任务管理 → 新建任务」。</small></footer>}
 </>:<div className="warehouse-info"><form className="object-search" onSubmit={e=>{e.preventDefault();find()}}><input placeholder="定位货物、装载单元、订单、运单或车辆" aria-label="定位场景对象" value={locate} onChange={e=>setLocate(e.target.value)}/><button disabled={!model} type="submit">定位</button></form><div className="warehouse-info-scroll">{selected?<dl className="warehouse-detail">{entries.map(([k,v])=><React.Fragment key={k}><dt>{k}</dt><dd>{String(v??'UNKNOWN')}</dd></React.Fragment>)}</dl>:<><div className="warehouse-counts">{[['待入库货物',counts.pending],['在库与暂存货物',counts.stored],['收货与上架中',counts.inbound],['虚拟拣选中',counts.picking],['正在装车车辆',counts.loading],['已离场车辆',counts.departed]].map(([name,value])=><div key={name}><small>{name}</small><strong>{model?value:'—'}</strong></div>)}</div>{model&&<p className="subtle">货物按记录数统计，在库与暂存共 {counts.storedUnits} 件；{fourLane?'集货暂存和装车均按装载单元显示。':'七线场景：暂存块代表剩余件数，装车按物理件显示；逻辑储位映射至集货带。'}</p>}<h3>当前作业</h3><p>{currentEvent?eventNames[currentEvent.kind]:'等待开始'}</p><p className="subtle">{currentEvent?.cargo_id||currentEvent?.vehicle_id||'—'}</p><h3>回放说明</h3>{fourLane&&<p>本次档案有 {sceneLanes.length} 个方向，实际使用月台 {[...new Set(dockVisits.map(v=>v.dock))].sort((a,b)=>a-b).join('、')||'—'}。包装类别与内部码放按装载单元尺寸示意。</p>}<p className="subtle">虚拟仓储按确认参数编排；规划装载按原服务Placement与顺序回放。</p>{!!model?.conflicts.length&&<div className="warehouse-conflicts">{model.conflicts.length}项作业时间冲突：{model.conflicts[0].reason}</div>}</>}{model&&<div className="scene-object-shortcuts"><h3>当前分区对象</h3>{model.cargo.filter(c=>c.zone===zone&&c.arrival<=t).slice(0,5).map(c=><button key={c.id} onClick={()=>select({kind:'cargo',id:c.id})}>{c.id} · {cargoStatus(c,t)}</button>)}{model.vehicles.filter(v=>v.arrival<=t).slice(0,5).map(v=><button key={v.id} onClick={()=>select({kind:'vehicle',id:v.id})}>{v.id} · {vehicleStatus(v,t)}</button>)}</div>}</div></div>}</WarehouseDrawer>}
 </div>}
 </div></main>;
}
