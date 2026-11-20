import {packagingLabel} from './assets3d/replayPackaging';
import {OperationMarkers} from './centre3d/operationMarkers';
import {releaseWarehouseRenderBindings} from './assets3d/resources';
import {motionSampler} from './centre3d/motionWindows';
import {PlaybackClock} from './centre3d/playbackClock';
import {FleetInstances} from './centre3d/fleetInstances';
import {ReplayCargo} from './centre3d/replayCargo';
import {installFrameMetrics} from './centre3d/frameMetrics';
import {batchRigidParts} from './centre3d/rigidBatches';
import React,{useEffect,useRef} from 'react';
import * as T from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {RoomEnvironment} from 'three/addons/environments/RoomEnvironment.js';
import {WarehouseWorld} from './centre3d/world';
import {createForklift,createTruck,createRack,createDock} from './centre3d/assets3d/factory';
import {createAMR,createPalletJack} from './centre3d/assets3d/secondary';
import type {LogisticsAsset} from './centre3d/assets3d/contract';
import {replayLayout,replayFrame} from './centre3d/replay';
import {fitOperatingArea} from './centre3d/cameraFit';
import {contactShadow,disposeContactShadow} from './centre3d/contactShadow';
import {FLOOR,LINES} from './centre3d/sceneData';
import type {Model,Vehicle} from './warehouseState';
import type {Selection} from './WarehouseScene';
type Props={onHover:(text:string)=>void;showStandby:boolean;onFleet:(counts:{working:number;standby:number})=>void;lane?:string;attention?:{vehicle?:string;cargo?:string;lane?:string};clock:PlaybackClock;model:Model|null;zone:number;layers:Record<string,boolean>;view:string;reviewTrip?:Vehicle;reset:number;focus:Selection|null;selection?:Selection|null;onSelect:(s:Selection)=>void};

function WarehouseCentreScene(props:Props){
 const host=useRef<HTMLDivElement>(null),latest=useRef(props);latest.current=props;
 const orbit=useRef<OrbitControls|null>(null);
 // OrbitControls removes its keyboard listener via canvas.getRootNode().
 // Release it while React still has the canvas attached to the original document.
 React.useLayoutEffect(()=>()=>{orbit.current?.dispose();orbit.current=null},[]);
 useEffect(()=>{
  const el=host.current!;let renderer:T.WebGLRenderer;
  try{renderer=new T.WebGLRenderer({antialias:true,logarithmicDepthBuffer:true,powerPreference:'high-performance'})}catch{el.textContent='无法创建WebGL，请检查浏览器硬件加速。';return}
  renderer.setPixelRatio(Math.min(devicePixelRatio,1.5));renderer.setClearColor('#344a59');renderer.outputColorSpace=T.SRGBColorSpace;renderer.toneMapping=T.ACESFilmicToneMapping;renderer.toneMappingExposure=1.0;
  renderer.shadowMap.enabled=true;renderer.shadowMap.type=T.PCFSoftShadowMap;renderer.shadowMap.autoUpdate=false;
  renderer.domElement.setAttribute('aria-label','七专线业务仿真仓库');renderer.domElement.tabIndex=0;renderer.domElement.dataset.scene='seven-line';el.appendChild(renderer.domElement);
  const scene=new T.Scene(),world=new WarehouseWorld(true);world.setPresentation('collection',0,null,false,false);scene.add(world.root);const camera=new T.PerspectiveCamera(38,1,.5,550),controls=new OrbitControls(camera,renderer.domElement);
  orbit.current=controls;
  controls.enableDamping=true;controls.maxPolarAngle=Math.PI*.485;controls.minDistance=3;controls.maxDistance=320;
  scene.fog=new T.Fog('#344a59',230,460);
  scene.add(new T.HemisphereLight('#f4f8fc','#6f7a72',.8),new T.AmbientLight('#f7f3ea',.2));
  const sun=new T.DirectionalLight('#fff3dd',2.2);sun.position.set(45,80,28);sun.castShadow=true;sun.shadow.mapSize.set(2048,2048);sun.shadow.bias=-.00025;sun.shadow.normalBias=.035;sun.shadow.radius=3;Object.assign(sun.shadow.camera,{left:-100,right:100,top:80,bottom:-80,near:.5,far:250});scene.add(sun,sun.target);
  const room=new RoomEnvironment(),generator=new T.PMREMGenerator(renderer),environment=generator.fromScene(room,.04);scene.environment=environment.texture;scene.environmentIntensity=.6;room.dispose();generator.dispose();
  const metrics=installFrameMetrics(renderer,()=>({at:lastTime,cargo:cargo.probe(camera,el.clientWidth,el.clientHeight),
    visible:[...objects].filter(([,o])=>o.visible).map(([id,o])=>({id,position:o.position.toArray(),rotation:o.rotation.toArray()})),
    camera:camera.position.toArray(),target:controls.target.toArray()}));
  const merged:T.BufferGeometry[]=[],templates=new Map<string,LogisticsAsset>();
  const lifts=new Map<T.Object3D,T.Object3D>(),tilts=new Map<T.Object3D,T.Object3D>(),contactByGroup=new Map<T.Object3D,T.Object3D>();
  const assets=new Map<string,T.Group>(),objects=new Map<string,T.Object3D>(),fixtures:{root:T.Group;dispose:()=>void;metadata?:LogisticsAsset["metadata"]}[]=[];
  const dockLamps=new Map<T.Object3D,T.MeshStandardMaterial>(),lampDisposables:{dispose:()=>void}[]=[];
  for(const [side,centres] of [[1,LINES.map(l=>l.z)],[-1,[-12,0,12]]] as [number,number[]][]){for(const [i,z] of centres.entries()){
   const a=createDock({assetId:`${side===1?'OUT':'IN'}-${i+1}`,platformHeight:FLOOR,vehicleFloorHeight:1.35,deckWidth:2.4,deckLength:2,lipLength:.5,maxLift:.35},world.pool);a.root.position.set(side*40,0,z);a.root.rotation.y=side*Math.PI/2;a.update({dockLift:0,lipAngle:1.2},0);world.root.add(a.root);fixtures.push(a);
   // P0 月台状态灯：绿=空闲，红=车辆靠台作业。
   const lampMat=new T.MeshStandardMaterial({color:'#35b36b',emissive:'#35b36b',emissiveIntensity:.85,roughness:.4});
   const poleMat=new T.MeshStandardMaterial({color:'#5b6873',roughness:.6,metalness:.4});
   const poleGeo=new T.CylinderGeometry(.05,.05,2.4,8),lampGeo=new T.SphereGeometry(.17,16,12);
   const pole=new T.Mesh(poleGeo,poleMat);pole.position.set(side*42.7,FLOOR+1.2,z+2.05);pole.castShadow=true;
   const lamp=new T.Mesh(lampGeo,lampMat);lamp.position.set(side*42.7,FLOOR+2.5,z+2.05);
   world.root.add(pole,lamp);dockLamps.set(a.root,lampMat);lampDisposables.push(poleGeo,lampGeo,poleMat,lampMat);
  }}
  for(const [id,x,z] of [['AMR-01',-2.5,22],['AMR-02',.5,22],['PJ-01',32,22],['PJ-02',35,22]] as [string,number,number][]){const a=id.startsWith('AMR')?createAMR(id,world.pool):createPalletJack(id,world.pool);a.root.position.set(x,FLOOR,z);world.root.add(a.root);fixtures.push(a)}
  for(let i=0;i<2;i++){const a=createRack({assetId:`RACK-${i}`,width:6,depth:1.4,height:2.3,levels:2},world.pool);a.root.position.set(-36,FLOOR,-24+i*3.5);world.root.add(a.root);a.root.userData.selection={kind:'rack',id:String(i)};objects.set('rack:'+i,a.root);fixtures.push(a)}
  // Static docks share the same pit geometry as the accepted independent scene.
  // buildAssets is intentionally disabled: no demonstration cargo, vehicles or forklifts enter business replay.
  const cargo=new ReplayCargo(),fleet=new FleetInstances(),facility=new FleetInstances();scene.add(cargo.root,fleet.root,facility.root);
  let facilityDirty=true;
  const mounts=new Map<T.Object3D,T.Object3D>(),mountPoint=new T.Vector3();
  const arms=new Map<T.Object3D,[T.Object3D,T.Object3D]>(),rearAxles=new Map<T.Object3D,T.Object3D[]>();
  const dockJoints=new Set(['deck-hinge','lip-hinge','hydraulic-barrel','hydraulic-rod']);
  for(const fixture of fixtures){
    batchRigidParts(fixture.root,dockJoints,merged);
    if(fixture.metadata?.category==='dock'){
      fixture.root.removeFromParent();facility.add('dock',fixture.root);
    }
  }
  scene.updateMatrixWorld(true);scene.matrixAutoUpdate=false;world.root.matrixAutoUpdate=false;
  world.staticRoot.traverse(o=>{o.matrixAutoUpdate=false});
  const shadowDisposables:{dispose:()=>void}[]=[];
  function attachShadow(root:T.Object3D,w:number,d:number,opacity=.5){const s=contactShadow(w,d,opacity);if(!s)return null;root.add(s);shadowDisposables.push(s.geometry,s.material as T.Material);return s}
  const outline=new T.Box3Helper(new T.Box3(),new T.Color('#bd7d23'));outline.visible=false;(outline.material as T.Material).depthTest=false;scene.add(outline);
  const routes=new T.LineSegments(new T.BufferGeometry(),new T.LineBasicMaterial({color:'#6b9490'}));scene.add(routes);
  const labels:T.Sprite[]=[];
  function clearLabels(){labels.forEach(s=>{s.material.map?.dispose();s.material.dispose();s.removeFromParent()});labels.length=0}
  function lineLabels(names:string[],dockByRoute?:Record<string,number>){
    clearLabels();
    function addSign(text:string,line:number,x:number,width:number,dock=false){
      const canvas=document.createElement('canvas');canvas.width=512;canvas.height=80;
      const ctx=canvas.getContext('2d')!;ctx.fillStyle='#f1f0e7';ctx.fillRect(0,0,512,80);
      ctx.fillStyle=dock?'#243c50':LINES[line].colour;ctx.font=(dock?'40':'32')+'px Microsoft YaHei';ctx.textAlign='center';ctx.fillText(text,256,dock?54:52,490);
      const texture=new T.CanvasTexture(canvas);texture.colorSpace=T.SRGBColorSpace;
      const sprite=new T.Sprite(new T.SpriteMaterial({map:texture,depthTest:false}));
      sprite.scale.set(width,1,1);sprite.position.set(x,3,LINES[line].z);
      world.root.add(sprite);labels.push(sprite);
    }
    names.slice(0,7).forEach((name,i)=>addSign(name,i,-12,6));
    for(const [lane,dock] of Object.entries(dockByRoute??{})){
      if(Number.isInteger(dock)&&dock>=1&&dock<=LINES.length)addSign(`月台 ${dock} · ${lane}`,dock-1,34,7,true);
    }
  }
  function labelB2(model:Model){
   const slots=new Map<string,[number,number,number]>();
   for(const v of model.vehicles)for(const l of v.loads??[]){
    if(l.b2_position)slots.set(l.b2_position.join(','),l.b2_position);
   }
   for(const point of slots.values()){
    const canvas=document.createElement('canvas');canvas.width=256;canvas.height=96;
    const ctx=canvas.getContext('2d')!;
    ctx.fillStyle='#113449';ctx.fillRect(12,8,232,80);
    ctx.fillStyle='#fff';ctx.font='bold 38px Microsoft YaHei';
    ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText('B2',128,49);
    const texture=new T.CanvasTexture(canvas);texture.colorSpace=T.SRGBColorSpace;
    const sprite=new T.Sprite(new T.SpriteMaterial({map:texture,depthTest:false,transparent:true}));
    sprite.position.set(point[0],point[1]+1.75,point[2]);sprite.scale.set(2.6,.98,1);
    sprite.renderOrder=4;world.root.add(sprite);labels.push(sprite);
   }
  }
  let dirty=true,id=0,lastModel:Model|null=null,lastTime=NaN,lastZone=-1,lastLayers:Props['layers']|null=null,lastView='',lastFocus:Selection|null=null,lastSelection:Selection|null|undefined;let layout:ReturnType<typeof replayLayout>|null=null;
  function showYardDuringReview(trip:Vehicle|undefined,at:number){
   if(!trip)return false;
   const dockReady=layout?.dockWindows.get(trip.id)?.ready??trip.dock_ready??trip.dock_start??trip.arrival;
   return at<Math.max(dockReady,trip.load_start??dockReady)||at>=(trip.departure??Infinity);
  }
  let laneTint=new Map<string,T.Color>(),cargoLane=new Map<string,string>();const cargoColours=new Map<string,T.Color>();
  function colourFor(id:string){let c=cargoColours.get(id);if(!c){const lane=cargoLane.get(id),tint=lane?laneTint.get(lane):undefined;c=new T.Color('#c69a6b');if(tint)c.lerp(tint,.45);cargoColours.set(id,c)}return c}
  let manualView=false,initialised=false;
  let transition:{from:T.Vector3;to:T.Vector3;fromTarget:T.Vector3;target:T.Vector3;start:number}|null=null;
  function moveCamera(position:T.Vector3,target:T.Vector3,animate:boolean){
    if(animate){transition={from:camera.position.clone(),to:position,fromTarget:controls.target.clone(),target,start:performance.now()}}
    else {transition=null;camera.position.copy(position);controls.target.copy(target);controls.update()}
    dirty=true;
  }
  function fit(animate=false,at=latest.current.clock.sample()){const p=latest.current,box=new T.Box3(new T.Vector3(-44,0,-29),new T.Vector3(59,8.3,29));let direction=new T.Vector3(1.05,1.1,1.15);
   const b2=p.model?.vehicles.flatMap(v=>v.loads??[]).find(l=>l.b2_position)?.b2_position;
   if(p.view==='dock'&&b2){
    box.set(new T.Vector3(b2[0]-8,0,b2[2]-6),new T.Vector3(b2[0]+11,4.2,b2[2]+5));
    direction.set(-.7,1,1.2);
   }else if(p.view==='top')direction.set(0,1,.001);
   else if(p.view==='close'){
    const trip=p.reviewTrip;
    const dock=trip&&LINES.find(line=>line.number===trip.dock);
    if(dock&&trip&&showYardDuringReview(trip,at)){
     const bay=layout?.waiting.get(trip.id);
     const length=layout?.dimensions.get(trip.id)?.size[0]??14;
     box.set(new T.Vector3(27,0,Math.min(dock.z-5,(bay?.[2]??dock.z)-4)),
       new T.Vector3(Math.max(96,bay?.[0]??0)+length+4,6,Math.max(dock.z+5,(bay?.[2]??dock.z)+4)));
     direction.set(.15,1.25,1);
    }else if(dock){
     box.set(new T.Vector3(27,0,dock.z-5),new T.Vector3(65,6,dock.z+5));
     direction.set(-.55,1.25,1);
    }else{
     box.set(new T.Vector3(25,0,-23),new T.Vector3(60,6,23));
     direction.set(-1,.8,1);
    }
   }
   const framed=fitOperatingArea(box,direction,camera.fov,Math.max(1,el.clientWidth),Math.max(1,el.clientHeight));
   moveCamera(framed.position,framed.target,animate);
  }
  const observer=new ResizeObserver(()=>{const w=el.clientWidth,h=el.clientHeight;if(!w||!h)return;renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();if(!initialised||!manualView)fit(initialised);initialised=true;dirty=true});observer.observe(el);
  const manual=()=>{manualView=true;transition=null};controls.addEventListener('start',manual);
  let controlsChanged=true;const change=()=>{dirty=true;controlsChanged=true};controls.addEventListener('change',change);const ray=new T.Raycaster(),mouse=new T.Vector2();let down=[0,0];
  function pick(e:MouseEvent|PointerEvent){const r=renderer.domElement.getBoundingClientRect();mouse.set((e.clientX-r.left)/r.width*2-1,-(e.clientY-r.top)/r.height*2+1);ray.setFromCamera(mouse,camera);
   const cargoHit=cargo.pick(ray),markHit=marks.pick(ray);const unit=markHit&&(!cargoHit||markHit.distance<cargoHit.distance)?markHit:cargoHit;
   for(const hit of ray.intersectObjects([...objects.values()].filter(o=>o.visible),true)){
    if(unit&&unit.distance<=hit.distance)return unit.selection;
    let selectable=true;for(let o:T.Object3D|null=hit.object;o;o=o.parent)if(!o.visible||o.userData.noPick)selectable=false;
    if(!selectable)continue;
    for(let o:T.Object3D|null=hit.object;o;o=o.parent)if(o.userData.selection)return o.userData.selection as Selection;
   }return unit?.selection??null;
  }
  function focus(s:Selection){let box:T.Box3|null=null;const o=objects.get(s.kind+':'+s.id);if(o)box=new T.Box3().setFromObject(o);else if(s.kind==='cargo')box=cargo.box(s);
   if(box){manualView=true;const framed=fitOperatingArea(box,new T.Vector3(1,.8,1),38,el.clientWidth,el.clientHeight);moveCamera(framed.position,framed.target,true)}
  }
  const onDown=(e:PointerEvent)=>{down=[e.clientX,e.clientY]},click=(e:MouseEvent)=>{if(Math.hypot(e.clientX-down[0],e.clientY-down[1])<5){const s=pick(e);if(s)latest.current.onSelect(s)}},double=(e:MouseEvent)=>{const s=pick(e);if(s)focus(s)},move=(e:PointerEvent)=>{
   const hit=pick(e);
   const item=hit?.kind==='cargo'?latest.current.model?.cargo.find(c=>c.id===hit.id):undefined;
   const unit=hit?.physicalId?item?.inbound_pieces?.find(p=>p.physical_id===hit.physicalId):undefined;
   const label=unit?.packaging_kind?' · '+packagingLabel[unit.packaging_kind]:'';
   latest.current.onHover(item?`${item.id} · ${item.lane} · ${item.quantity}件${label}`:hit?.id??'');
  },leave=()=>latest.current.onHover('');
  const handlers={pointerdown:onDown,click,dblclick:double,pointermove:move,pointerleave:leave};for(const [event,fn] of Object.entries(handlers))renderer.domElement.addEventListener(event,fn as EventListener);
  const transientGeometry:T.BufferGeometry[]=[];
  function clearAssets(){
    for(const a of assets.values())a.removeFromParent();
    fleet.clear();mounts.clear();arms.clear();rearAxles.clear();assets.clear();lifts.clear();tilts.clear();contactByGroup.clear();templates.forEach(a=>a.dispose());templates.clear();
    transientGeometry.splice(0).forEach(g=>g.dispose());
    for(const key of objects.keys())if(!key.startsWith('rack:'))objects.delete(key);
    shadowDisposables.splice(0).forEach(d=>d.dispose());
  }
  function mobile(kind:'forklift'|'vehicle',key:string,templateKey:string,make:()=>LogisticsAsset,width:number,length:number){
    let group=assets.get(key);
    if(group)return group;
    let template=templates.get(templateKey);
    if(!template){
      template=make();
      if(kind==='vehicle'){template.update({doorOpen:1},0);template.root.traverse(o=>{if(o.name==='cargo-roof'||o.name==='cargo-wall')o.visible=false})}
      batchRigidParts(template.root,new Set(['mast-tilt','mast-lift','fork-left','fork-right','rear-steer']),transientGeometry);
      attachShadow(template.root,width,length,.48);
      templates.set(templateKey,template);
    }
    group=template.root.clone(true);
    group.userData.selection={kind,id:key.slice(kind.length+1)};
    const lift=group.getObjectByName('mast-lift');if(lift)lifts.set(group,lift);
    const mount=group.getObjectByName('loadMount');if(mount)mounts.set(group,mount);
    const tilt=group.getObjectByName('mast-tilt');if(tilt)tilts.set(group,tilt);
    const left=group.getObjectByName('fork-left'),right=group.getObjectByName('fork-right');
    if(left&&right){arms.set(group,[left,right]);rearAxles.set(group,group.getObjectsByProperty('name','rear-steer'))}
    const shadow=group.getObjectByName('contact-shadow');if(shadow)contactByGroup.set(group,shadow);
    group.traverse(o=>{o.updateMatrix();o.matrixAutoUpdate=false});
    fleet.add(templateKey,group);assets.set(key,group);objects.set(key,group);return group;
  }
  function place(group:T.Group,position:[number,number,number],yaw:number,visible:boolean){
    group.visible=visible;
    if(!visible){group.removeFromParent();return}
    group.position.set(...position);group.rotation.y=yaw;group.updateMatrix();group.updateWorldMatrix(false,false);
  }
  let visualSample=(time:number)=>time;
  let routeKey='',lastNear=false,lastYardShot=false,physical=0,visibleForklifts=0,visibleVehicles=0;
  const marks=new OperationMarkers(scene),centre=new T.Vector3();let fleetState='',lastStandby:boolean|undefined,lastLane:string|undefined,lastAttention:Props['attention'];
  const dockBusy=new Map<T.Object3D,boolean>();
  function frame(timestamp:number){
    id=requestAnimationFrame(frame);const p=latest.current,m=p.model,layers=p.layers;
    let start=metrics?performance.now():0,stateEnd=start,matrixStart=start,matrixEnd=start;
    if(m!==lastModel){
      clearAssets();marks.begin(0);marks.finish();cargo.bind(m);layout=m?replayLayout(m):null;visualSample=m&&layout?motionSampler(m,layout):(at=>at);lineLabels(layout?.lanes||[],m?.business.experiment?.dock_by_route);
      laneTint=new Map((layout?.lanes??[]).map((name,i)=>[name,new T.Color(LINES[i%LINES.length].colour)]));
      cargoLane=new Map((m?.cargo??[]).map(c=>[c.id,c.lane]));cargoColours.clear();
      if(m&&layout?.timed)labelB2(m);lastTime=NaN;dirty=true;lastModel=m;routeKey='';dockBusy.clear();
      routes.geometry.dispose();routes.geometry=new T.BufferGeometry();
    }
    const clockAt=p.clock.sample(timestamp),time=visualSample(clockAt);
    metrics?.activity(!!m&&time!==lastTime&&time===clockAt);
    const viewKey=p.view+':'+p.reset+':'+(p.view==='close'?p.reviewTrip?.id??'':'');
    const yardShot=p.view==='close'&&showYardDuringReview(p.reviewTrip,clockAt);
    if(viewKey!==lastView){manualView=false;fit(!!lastView,clockAt);lastView=viewKey}
    else if(yardShot!==lastYardShot&&!manualView)fit(!yardShot,clockAt);
    lastYardShot=yardShot;
    if(transition){
      const u=Math.min(1,Math.max(0,(timestamp-transition.start)/420)),k=u*u*(3-2*u);
      camera.position.lerpVectors(transition.from,transition.to,k);controls.target.lerpVectors(transition.fromTarget,transition.target,k);
      if(u===1)transition=null;dirty=true;
    }
    controls.update();
    const near=camera.position.distanceTo(controls.target)<30;
    if(m&&layout&&(time!==lastTime||p.zone!==lastZone||layers!==lastLayers||lastSelection!==p.selection||near!==lastNear||lastStandby!==p.showStandby||lastLane!==p.lane||lastAttention!==p.attention)){
      const f=replayFrame(m,time,p.zone,layout);
      stateEnd=metrics?performance.now():0;
      const active=f.forklifts.flatMap(fl=>fl.active?[fl.active]:[]);
      const nextRoute=layers.routes===false?'':active.map(task=>task.id).join('|');
      if(routeKey!==nextRoute){
        const path:number[]=[];
        if(layers.routes!==false)for(const task of active){
          const [a,b]=layout.endpoints(task);
          const points=layout.fourLane?.paths.get(task.id)??(layout.timed&&task.path?.length?task.path:[a,[a[0],a[1],b[2]],b]);
          for(let i=1;i<points.length;i++)path.push(points[i-1][0],FLOOR+.06,points[i-1][2],points[i][0],FLOOR+.06,points[i][2]);
        }
        routes.geometry.dispose();routes.geometry=new T.BufferGeometry();routes.geometry.setAttribute('position',new T.Float32BufferAttribute(path,3));routeKey=nextRoute;
      }
      for(const fixture of fixtures){
        if(fixture.metadata?.category!=='dock')continue;
        const dock=fixture as LogisticsAsset,occupied=dock.root.position.x>0&&f.vehicles.some(v=>v.atDock&&Math.abs(v.position[2]-dock.root.position.z)<.01);
        if(occupied===dockBusy.get(dock.root))continue;
        facilityDirty=true;dockBusy.set(dock.root,occupied);dock.update({dockLift:occupied?.15:0,lipAngle:occupied?0:1.2},time);
        const lamp=dockLamps.get(dock.root);if(lamp){lamp.color.set(occupied?'#277dc4':'#35b36b');lamp.emissive.copy(lamp.color)}
      }
      visibleVehicles=0;visibleForklifts=0;let working=0,standby=0;
      for(const v of f.vehicles){
        const key='vehicle:'+v.id,shown=v.visible&&layers.vehicles!==false;
        if(!v.visible){const old=assets.get(key);if(old){old.visible=false;old.removeFromParent()}continue}
        const type=layout.byVehicle.get(v.id)?.type;
        const group=mobile('vehicle',key,'truck:'+v.size.join(',')+':'+type,()=>createTruck({vehicleId:v.id,innerLength:v.size[0],innerWidth:v.size[1],innerHeight:v.size[2],floorHeight:1.35,maxPayloadKg:null,maxVolumeM3:null,vehicleType:type},world.pool),v.size[1]+1.2,v.size[0]+3.6);
        // The cargo layer needs the vehicle transform even when the vehicle layer is hidden.
        place(group,v.position,v.yaw,true);group.visible=shown;if(shown)visibleVehicles++;
        const sh=contactByGroup.get(group);if(sh){sh.position.y=.02-v.position[1];sh.updateMatrix()}
      }
      for(const fl of f.forklifts){
        const parked=(!!layout.fourLane||layout.seven)&&('working' in fl?!fl.working:!fl.active);
        if(fl.visible){if(parked)standby++;else working++}
        const key='forklift:'+fl.id,shown=fl.visible&&layers.forklifts!==false&&(!parked||p.showStandby||p.selection?.kind==='forklift'&&p.selection.id===fl.id);
        if(!shown){const old=assets.get(key);if(old){old.visible=false;old.removeFromParent()}continue}
        const group=mobile('forklift',key,'forklift',()=>createForklift(fl.id,world.pool),2.4,4.4);
        place(group,fl.position,fl.yaw,true);
        const pitch='pitch' in fl&&typeof fl.pitch==='number'?fl.pitch:0;
        group.rotation.set(pitch,fl.yaw,0,'YXZ');group.updateMatrix();
        const tilt=tilts.get(group);if(tilt){tilt.rotation.x=-pitch;tilt.updateMatrix()}
        const lift=lifts.get(group);if(lift){lift.position.y=fl.liftHeight;lift.updateMatrix()}
        const steering='steering' in fl&&typeof fl.steering==='number'?fl.steering:0;
        for(const axle of rearAxles.get(group)??[]){axle.rotation.y=steering;axle.updateMatrix()}
        const pair=arms.get(group),spacing='tineSpacing' in fl&&typeof fl.tineSpacing==='number'?fl.tineSpacing:.64;
        if(pair){pair[0].position.x=-spacing/2;pair[1].position.x=spacing/2;pair.forEach(arm=>arm.updateMatrix())}
        const mount=mounts.get(group);
        if(mount?.parent&&layout.fourLane&&'servicePoint' in fl&&fl.servicePoint){
          mountPoint.set(...fl.servicePoint);mount.parent.worldToLocal(mountPoint);
          mount.position.copy(mountPoint);mount.updateMatrix();
        }
        const sh=contactByGroup.get(group);if(sh){sh.position.y=.02;sh.updateMatrix()}
        visibleForklifts++;
      }
      if(facilityDirty){facility.update(camera);facilityDirty=false}
      fleet.update(camera);
      cargo.root.visible=layers.cargo!==false;cargo.update(cargo.root.visible?f.pieces:[],objects,colourFor,p.selection,near);
      lastStandby=p.showStandby;const signature=working+':'+standby;if(signature!==fleetState){fleetState=signature;p.onFleet({working,standby})}
      lastLane=p.lane;lastAttention=p.attention;
      const watch=p.attention,activeLane=p.lane;
      marks.begin(activeLane||watch?f.pieces.length+2*f.vehicles.length:0);
      if(activeLane||watch){
        if(layers.cargo!==false)cargo.eachVisible((piece,matrix)=>{const lane=cargoLane.get(piece.cargoId);const warn=!!watch&&(watch.cargo===piece.cargoId||!!watch.vehicle&&piece.vehicleId===watch.vehicle||!watch.cargo&&!watch.vehicle&&!!watch.lane&&watch.lane===lane);if(!warn&&(!activeLane||activeLane!==lane))return;centre.setFromMatrixPosition(matrix);marks.add(centre.x,centre.y+piece.size[1]/2+.03,centre.z,Math.max(.4,piece.size[0]*.73),Math.max(.4,piece.size[2]*.73),{kind:'cargo',id:piece.cargoId,physicalId:piece.physicalId},warn)});
        if(layers.vehicles!==false)for(const item of f.vehicles){if(!item.visible)continue;const trip=layout.byVehicle.get(item.id);const warn=!!watch?.vehicle&&watch.vehicle===item.id;if(!warn&&(!activeLane||!trip?.lane.split('、').includes(activeLane)))continue;const target:Selection={kind:'vehicle',id:item.id};marks.add(item.position[0],.07,item.position[2],3.4,3.4,target,warn);if(item.atDock)marks.add(39,FLOOR+.06,item.position[2],2.2,2.2,target,warn)}
      }
      marks.finish();
      physical=f.pieces.reduce((sum,p)=>sum+Number(!!p.physicalId),0);
      lastTime=time;lastZone=p.zone;lastNear=near;renderer.shadowMap.needsUpdate=true;dirty=true;
    }
    if(layers!==lastLayers){fixtures.forEach(a=>{if(a.metadata?.category==='rack')a.root.visible=layers.racks!==false});routes.visible=layers.routes!==false;lastLayers=layers;dirty=true}
    if(p.focus!==lastFocus){if(p.focus)focus(p.focus);lastFocus=p.focus}
    if(lastSelection!==p.selection){lastSelection=p.selection;dirty=true}
    if(dirty){
      outline.visible=false;if(p.selection){
        const o=objects.get(p.selection.kind+':'+p.selection.id);
        const box=o?.visible?new T.Box3().setFromObject(o):p.selection.kind==='cargo'&&cargo.root.visible?cargo.box(p.selection):null;
        if(box){outline.box.copy(box);outline.visible=true}
      }
      // Update world matrices once, outside WebGL submission, so exclusive CPU stages can be measured.
      matrixStart=metrics?performance.now():0;
      scene.updateMatrixWorld();camera.updateMatrixWorld();scene.matrixWorldAutoUpdate=false;camera.matrixWorldAutoUpdate=false;
      matrixEnd=metrics?performance.now():0;metrics?.beginFrame();
      renderer.render(scene,camera);scene.matrixWorldAutoUpdate=true;camera.matrixWorldAutoUpdate=true;
      metrics?.finish(start,stateEnd,matrixStart,matrixEnd,{visibleVehicles,visibleForklifts,visibleCargo:physical});
      const canvas=renderer.domElement;canvas.dataset.drawCalls=String(renderer.info.render.calls);canvas.dataset.mode=m?.run_id?'RUN':'PREVIEW';canvas.dataset.physicalUnits=String(physical);
      if(controlsChanged){canvas.dataset.cameraDirection=camera.position.clone().sub(controls.target).normalize().toArray().map(n=>n.toFixed(5)).join(',');controlsChanged=false}
      dirty=false;
    }
  }
  facility.update(camera);renderer.shadowMap.needsUpdate=true;fit();id=requestAnimationFrame(frame);
  return()=>{cancelAnimationFrame(id);releaseWarehouseRenderBindings(renderer,scene);observer.disconnect();controls.removeEventListener('change',change);controls.removeEventListener('start',manual);for(const [event,fn] of Object.entries(handlers))renderer.domElement.removeEventListener(event,fn as EventListener);metrics?.dispose();marks.dispose();cargo.dispose();facility.clear();clearAssets();fixtures.forEach(a=>a.dispose());merged.forEach(g=>g.dispose());lampDisposables.forEach(d=>d.dispose());dockLamps.clear();clearLabels();world.dispose();routes.geometry.dispose();routes.material.dispose();outline.geometry.dispose();(outline.material as T.Material).dispose();environment.dispose();disposeContactShadow();renderer.dispose();renderer.forceContextLoss();el.replaceChildren()};
 },[]);
 return <div className="warehouse-canvas" ref={host}/>;
}
export default React.memo(WarehouseCentreScene);
