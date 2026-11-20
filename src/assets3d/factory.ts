import * as T from 'three';
import {AssetPool,AssetScope,kit} from './resources';
import {ASSET_VERSION,clamp,positive} from './contract';
import type {AssetKind,AssetMetadata,LogisticsAsset,MechanismState,TruckConfiguration,PalletConfiguration,CartonConfiguration,RackConfiguration,DockConfiguration,Dimensions} from './contract';

type Built={root:T.Group;anchors:Record<string,T.Object3D>;update:(s:MechanismState,t:number)=>void};
const anchor=(parent:T.Object3D,name:string,x=0,y=0,z=0)=>{const a=new T.Object3D();a.name=name;a.position.set(x,y,z);parent.add(a);return a};
function make(kind:AssetKind,id:string,dimensions:Dimensions,origin:string,pool:AssetPool,build:(k:ReturnType<typeof kit>)=>Built):LogisticsAsset{
 for(const key of ['length','width','height'] as const)positive(dimensions[key],key);if(!id)throw Error('模型编号不能为空');
 const scope=new AssetScope(pool);let built:Built;
 try{built=build(kit(scope))}catch(error){scope.dispose();throw error}
 const capabilities:Record<AssetKind,string[]>={forklift:['rear-steering','mast-lift','mast-tilt','load-anchor'],truck:['parametric-cargo-box','rear-doors','wheel-roll'],pallet:['fork-channels','support-anchor'],carton:['parametric-size','physical-id','record-id'],dock:['deck-lift','hinged-lip','hydraulic-actuators'],rack:['parametric-size','configurable-levels','shelf-anchors']};
 const metadata:AssetMetadata={assetId:id,version:ASSET_VERSION,category:kind,dimensions:{length:dimensions.length,width:dimensions.width,height:dimensions.height},origin,source:{project:kind==='rack'?'logistics-3d':'smart-crossdock-3d',model:kind==='rack'?'buildRack/cPostGeo':kind==='carton'?'buildCargo':'build'+kind[0].toUpperCase()+kind.slice(1)},capabilities:capabilities[kind],displayOnly:true};
 built.root.name=id;built.root.userData={...built.root.userData,assetId:id,assetKind:kind,displayOnly:true};let disposed=false;
 return {root:built.root,metadata,update(s,t){if(!disposed)built.update(s,t)},getAnchors:()=>built.anchors,dispose(){if(disposed)return;disposed=true;built.root.removeFromParent();built.root.traverse(o=>{if(o instanceof T.InstancedMesh)o.dispose()});built.root.clear();scope.dispose()}};
}

export const FORKLIFT_LOAD_REACH=2.12;

/** P1 重建：工业橙车身、驾驶室细节、门架链条、工作灯与充气轮胎。
 * 锚点、起升行程、转向范围与 FORKLIFT_LOAD_REACH 全部保持原值。 */
export function createForklift(id:string,pool=new AssetPool()):LogisticsAsset{
 return make('forklift',id,{length:4.125,width:1.52,height:2.45},'ground-contact',pool,k=>{
  const {group,put,box,rounded,cyl,M,wheel}=k,root=group(null,id),chassis=group(root,'chassis');
  put(chassis,rounded(1.22,.86,1.35,.16),M.orange,0,.60,-.95,'counterweight');put(chassis,rounded(1.10,.60,1.30,.09),M.frame,0,.52,.15);
  // 配重后格栅与品牌条，避免“一块橙色积木”。
  put(chassis,box(.84,.30,.03),M.dark,0,.58,-1.63);put(chassis,box(.9,.10,.02),M.white,0,.95,-1.625);
  for(let i=0;i<5;i++)put(chassis,box(.80,.02,.035),M.steel,0,.46+i*.055,-1.645);
  // 驾驶舱地板、座椅、扶手、仪表台与显示屏。
  put(chassis,box(1.0,.05,.95),M.dark,0,.86,.15);
  put(chassis,rounded(.56,.14,.52),M.black,0,1.02,-.28);put(chassis,rounded(.54,.56,.12),M.black,0,1.32,-.54);
  for(const x of [-.33,.33])put(chassis,rounded(.07,.08,.42),M.dark,x,1.14,-.30);
  put(chassis,rounded(.52,.20,.22),M.frame,0,1.10,.50);put(chassis,box(.22,.13,.02),M.blue,0,1.16,.61);
  put(chassis,cyl(.035,.42),M.dark,0,1.20,.35).rotation.x=.5;put(chassis,cyl(.19,.035),M.black,0,1.35,.47).rotation.x=Math.PI/2.4;
  for(let i=0;i<3;i++)put(chassis,cyl(.016,.30,8),M.steel,-.28+i*.16,1.15,.44).rotation.x=-.25;
  for(const x of [-.56,.56])for(const z of [-1.37,-.07])put(chassis,box(.075,1.95,.075),M.frame,x,1.30,z);
  put(chassis,rounded(1.22,.09,1.42),M.frame,0,2.28,-.72);for(let i=0;i<5;i++)put(chassis,box(1.15,.035,.05),M.dark,0,2.34,-1.28+i*.28);
  for(const x of [-.45,.45])put(chassis,box(.13,.07,.05),M.light,x,2.24,.02,'work-light');
  put(chassis,cyl(.075,.05),M.dark,.48,2.35,-.95);put(chassis,cyl(.055,.10),M.yellow,.48,2.42,-.95,'beacon');
  const wheels:T.Group[]=[],rear:T.Group[]=[];
  for(const x of [-.63,.63]){wheels.push(wheel(chassis,x,.38,.86,.38,.26));const steering=group(chassis,'rear-steer');steering.position.set(x*.55/.63,.28,-1.02);rear.push(steering);wheels.push(wheel(steering,0,0,0,.28,.20))}
  const tilt=group(root,'mast-tilt');tilt.position.set(0,0,1.12);
  for(const x of [-.53,.53]){put(tilt,box(.11,2.30,.15),M.frame,x,1.15,0);put(tilt,box(.05,2.10,.05),M.silver,x*.47/.53,1.15,.09)}
  for(const y of [.14,2.28])put(tilt,box(1.18,.10,.16),M.frame,0,y,0);
  for(const x of [-.30,.30]){put(tilt,cyl(.055,1.25),M.dark,x,.72,-.12);put(tilt,cyl(.028,1.10),M.silver,x,1.55,-.12)}
  for(const x of [-.12,.12])put(tilt,cyl(.012,1.95,6),M.black,x,1.12,.12,'lift-chain');
  const lift=group(tilt,'mast-lift');for(const x of [-.42,.42])put(lift,box(.085,1.90,.11),M.steel,x,1.05,.06);
  put(lift,box(1.02,.44,.09),M.frame,0,.38,.14);put(lift,cyl(.04,.7,10),M.silver,0,.38,.20).rotation.z=Math.PI/2;
  const forks=group(lift,'forks');for(const x of [-.32,.32]){
   const arm=group(forks,x<0?'fork-left':'fork-right');arm.position.x=x;
   put(arm,box(.13,.44,.055),M.dark,0,.36,.21);put(arm,box(.13,.055,1.20),M.steel,0,.075,.78,'fork-tine');
  }
  // Pallet top underside .129m minus fork top .1025m = .0265m take-up.
  const loadMount=anchor(forks,'loadMount',0,-.0265,FORKLIFT_LOAD_REACH-tilt.position.z);
  const anchors={ground:anchor(root,'ground'),forkTip:anchor(forks,'forkTip',0,.1025,1.38),loadMount,rearSteer:rear[0]};
  return {root,anchors,update(s){const height=clamp(s.liftHeight??0,0,2.5);lift.position.y=height;tilt.rotation.x=clamp(s.mastTilt??0,-.18,.12);rear.forEach(g=>g.rotation.y=clamp(s.steering??0,-.65,.65));wheels.forEach(g=>g.rotation.x=s.wheelAngle??0)}};
 });
}

/** P1 重建：瓦楞板车厢（贴图实现）、车头灯具/雨刷/导流罩/车牌、反光条与支腿。
 * 内尺寸、地板高度、floorRear/floorFront/wheelContact 与门铰链角度保持原契约。 */
export function createTruck(c:TruckConfiguration,pool=new AssetPool()):LogisticsAsset{
 const {innerLength:L,innerWidth:W,innerHeight:H,floorHeight:F}=c;positive(F,'地板高度');
 if(F<.7||F>1.6)throw Error('DEMO地板高度须在0.7–1.6米');
 for(const [name,n] of [['载重',c.maxPayloadKg],['容积',c.maxVolumeM3]] as const)if(n!==null)positive(n,name);
 const heavy=c.vehicleType?/半挂|牵引|13\s*米|17\.5\s*米|9\.6\s*米/.test(c.vehicleType):L>=9.6;
 return make('truck',c.vehicleId,{length:L+2.65,width:W+.36,height:F+H+.1},'rear-door-floor-centre',pool,k=>{
  const {group,put,box,rounded,cyl,M,wheel,mat,corrugated}=k,root=group(null,c.vehicleId),chassis=group(root,'chassis');
  for(const x of [-W*.34,W*.34])put(chassis,box(.16,.22,L+2.6),M.frame,x,-.22,(L+1.3)/2);
  const cab=group(chassis,'cab');cab.position.set(0,-F+.53,L+1.35);
  put(cab,rounded(W,2.12,2.25,.12),M.white,0,1.06,0);put(cab,rounded(W*.97,.30,2.15),M.blue,0,2.12,0);
  put(cab,box(W*.91,1.02,.05),M.glass,0,1.68,1.13).rotation.x=-.20;
  put(cab,box(W*.93,1.06,.03),M.dark,0,1.68,1.09).rotation.x=-.20;
  for(const x of [-W*.25,W*.25])put(cab,box(.025,.42,.02),M.black,x,1.44,1.17).rotation.z=.45;
  if(heavy)put(cab,rounded(W*.94,.46,1.55,.1),M.white,0,2.33,-.25,'air-deflector');
  for(const x of [-1,1]){
   put(cab,box(.05,.92,1.02),M.glass,x*W/2,1.62,-.05);
   put(cab,cyl(.02,.34,8),M.steel,x*(W/2+.12),1.85,.68).rotation.z=Math.PI/2;
   put(cab,rounded(.30,.40,.10),M.black,x*(W/2+.21),1.8,.68);
   put(cab,box(.34,.12,.04),M.yellow,x*W*.34,.66,1.17);
   put(cab,box(.30,.17,.05),M.light,x*W*.36,.76,1.19,'headlight');
   put(cab,box(.13,.09,.04),M.yellow,x*W*.40,.42,1.20,'fog-light');
   put(cab,box(.06,.5,.06),M.frame,x*(W/2-.02),.35,.9,'cab-step');
  }
  put(cab,box(W*.67,.52,.06),M.frame,0,.62,1.14);for(let i=0;i<7;i++)put(cab,box(W*.63,.035,.02),M.silver,0,.45+i*.06,1.18);
  put(cab,rounded(W+.05,.22,.28),M.dark,0,.18,1.18);
  put(cab,box(.42,.13,.02),M.blue,0,.30,1.335,'number-plate');
  const wheels:T.Group[]=[];for(const x of [-1,1])for(const z of [L*.24,L*.40,L+1.15])wheels.push(wheel(chassis,x*(W/2-.03),.45-F,z,.45,.25));
  if(heavy)for(const x of [-W*.35,W*.35]){put(chassis,box(.13,.55,.13),M.steel,x,-.48,L*.66,'landing-gear');put(chassis,box(.24,.05,.24),M.dark,x,-.74,L*.66)}
  put(root,box(W,.09,L),M.dark,0,-.045,L/2,'cargo-floor');
  const wall=corrugated('truckWall',0xe9edf1,Math.max(4,Math.round(L/1.2)));
  for(const x of [-1,1]){
   put(root,box(.055,H,L),wall,x*(W/2+.0275),H/2,L/2,'cargo-wall');
   for(let z=.7;z<L;z+=1.2)put(root,box(.04,H,.06),M.silver,x*(W/2+.06),H/2,z);
   put(root,box(.075,.09,L),M.white,x*(W/2+.04),H+.045,L/2);
   put(root,box(.06,.12,L),M.silver,x*(W/2+.05),.06,L/2,'side-guard');
  }
  put(root,box(W,H,.06),wall,0,H/2,L+.03,'cargo-front');put(root,box(W,.035,L),mat('roof',0xdce9f2,{roughness:.55,metalness:.2}),0,H+.0175,L/2,'cargo-roof');
  const doors:T.Group[]=[];for(const x of [-1,1]){const hinge=group(root,'door-hinge');hinge.position.x=x*W/2;put(hinge,box(W/2-.012,H-.02,.055),M.white,-x*W/4,H/2,-.03);put(hinge,box(.04,H*.7,.04),M.steel,-x*W*.42,H/2,-.08);doors.push(hinge)}
  for(let i=0;i<4;i++)put(root,box(.22,.07,.02),i%2?M.red:M.white,-W/2+.45+i*(W-.9)/3,.24,-.065,'reflector');
  const anchors={floorRear:anchor(root,'floorRear'),floorFront:anchor(root,'floorFront',0,0,L),wheelContact:anchor(root,'wheelContact',W/2-.03,-F,L+1.15),cargoSpace:anchor(root,'cargoSpace',0,H/2,L/2)};
  root.position.y=F;
  return {root,anchors,update(s){doors[0].rotation.y=clamp(s.doorOpen??0,0,1)*1.85;doors[1].rotation.y=-clamp(s.doorOpen??0,0,1)*1.85;wheels.forEach(g=>g.rotation.x=s.wheelAngle??0)}};
 });
}

export function createPallet(c:PalletConfiguration,pool=new AssetPool()):LogisticsAsset{
 const {width:W,length:L,height:H}=c;if(H<.12)throw Error('托盘高度须保留叉孔');
 return make('pallet',c.assetId,{width:W,length:L,height:H},'bottom-centre',pool,k=>{
  const {group,put,box,rounded,mat}=k,root=group(null,c.assetId),wood=mat('palletWood',0xb98b52,{roughness:.92,metalness:.02}),board=H*.14;
  for(let i=0;i<7;i++)put(root,rounded(W,board,L/7*.82,.004),wood,0,H-board/2,-L/2+L/14+i*L/7);
  // Nine blocks, three longitudinal bottom runners: two unobstructed fork channels.
  for(const x of [-W*.42,0,W*.42]){put(root,box(W*.12,board,L),wood,x,board/2,0);for(const z of [-L*.42,0,L*.42])put(root,box(W*.12,H-board*2,L*.14),wood,x,H/2,z)}
  return {root,anchors:{bottom:anchor(root,'bottom'),supportTop:anchor(root,'supportTop',0,H,0),forkEntryLeft:anchor(root,'forkEntryLeft',-W*.21,H/2,-L/2),forkEntryRight:anchor(root,'forkEntryRight',W*.21,H/2,-L/2)},update(){}};
 });
}

export function createCarton(c:CartonConfiguration,pool=new AssetPool()):LogisticsAsset{
 if(!c.recordId||!c.physicalId)throw Error('测试记录与物理件编号须分别提供');
 return make('carton',c.assetId,c,'bottom-centre',pool,k=>{
  const {group,put,box,rounded,mat,M}=k,root=group(null,c.assetId),{width:W,length:L,height:H}=c;
  put(root,rounded(W,H,L,Math.min(.012,H*.06)),mat('cardboard',0xc79a63,{roughness:.94,metalness:0}),0,H/2,0,'corrugated-box');
  const t=c.topMarkingThicknessM??.002;
  put(root,box(W*.98,t,L*.10),M.yellow,0,H+t/2,0);for(const z of [-L*.25,L*.25])put(root,box(W*.10,t,L*.48),M.yellow,0,H+t/2,z);
  // Shared neutral label plate; selected physical ID is shown by the page tooltip.
  put(root,box(W*.35,t,L*.32),M.white,0,H+1.5*t,0);
  put(root,box(W*.42,H*.16,.002),M.white,0,H*.62,L/2+.001,'side-label');
  put(root,box(W*.30,H*.03,.002),M.dark,0,H*.60,L/2+.002);
  if(c.fragile)put(root,box(.06,H*.25,.002),mat('fragile',0xb04a12),-W*.25,H*.65,L/2+.001);
  root.userData.recordId=c.recordId;root.userData.physicalId=c.physicalId;
  return {root,anchors:{bottom:anchor(root,'bottom'),top:anchor(root,'top',0,H,0)},update(){}};
 });
}

/** P1 重建：C 型立柱、横梁、层网、背拉、地脚、护脚与层载标识。锚点数量与标高公式不变。 */
export function createRack(c:RackConfiguration,pool=new AssetPool()):LogisticsAsset{
 if(!Number.isInteger(c.levels)||c.levels<1||c.levels>8)throw Error('层数须为1–8');
 return make('rack',c.assetId,{width:c.width,length:c.depth,height:c.height},'bottom-centre',pool,k=>{
  const {group,put,box,mat,M,beam}=k,root=group(null,c.assetId),{width:W,depth:D,height:H,levels}=c;
  const blue=mat('rackBlue',0x1f5aa8),orange=mat('rackOrange',0xe3661d),anchors:Record<string,T.Object3D>={ground:anchor(root,'ground')};
  for(const x of [-W/2+.04,W/2-.04])for(const z of [-D/2+.04,D/2-.04]){
   put(root,box(.04,H,.004),blue,x,H/2,z-.038);for(const dx of [-.018,.018])put(root,box(.004,H,.08),blue,x+dx,H/2,z);put(root,box(.13,.01,.12),blue,x,.005,z);
   put(root,box(.10,.10,.015),M.yellow,x,.05,z+D*.03);put(root,box(.10,.03,.016),M.black,x,.075,z+D*.03);
  }
  for(const x of [-W/2+.04,W/2-.04]){beam(root,new T.Vector3(x,.1,-D/2+.04),new T.Vector3(x,H-.04,D/2-.04),.014,blue);beam(root,new T.Vector3(x,.1,D/2-.04),new T.Vector3(x,H-.04,-D/2+.04),.014,blue)}
  for(let i=0;i<levels;i++){const y=.35+(H-.45)*i/Math.max(1,levels-1);for(const z of [-D/2+.025,D/2-.025])put(root,box(W-.03,.06,.04),orange,0,y-.03,z);put(root,box(W-.06,.008,D-.07),M.steel,0,y+.004,0);
   for(const z of [-D/2+.045,D/2-.045])put(root,box(W-.06,.018,.005),M.silver,0,y-.005,z);
   for(let n=1;n<6;n++)put(root,box(.008,.006,D-.07),M.silver,-W/2+n*W/6,y+.009,0);
   put(root,box(.20,.10,.004),M.white,-W/2+.22,y+.07,D/2,'load-rating-plate');
   anchors['shelf-'+i]=anchor(root,'shelf-'+i,0,y+.008,0)}
  return {root,anchors,update(){}};
 });
}

/** Platform root is pit-ground centre; rear hinge is the fixed warehouse platform. */
export function createDock(c:DockConfiguration,pool=new AssetPool()):LogisticsAsset{
 for(const [name,n] of Object.entries(c))if(typeof n==='number')positive(n,name);
 if(Math.abs(c.vehicleFloorHeight-c.platformHeight)>c.maxLift)throw Error('车辆地板超出平台升降范围');
 return make('dock',c.assetId,{width:c.deckWidth+.24,length:c.deckLength+c.lipLength,height:c.platformHeight+c.maxLift},'pit-ground-centre',pool,k=>{
  const {group,put,box,cyl,M}=k,root=group(null,c.assetId),{deckWidth:W,deckLength:L,platformHeight:H}=c;
  put(root,box(W+.20,.12,L+.14),M.frame,0,.06,L/2,'pit-base');
  for(const x of [-W/2-.05,W/2+.05])put(root,box(.10,H-.12,L+.14),M.frame,x,H/2,L/2,'pit-frame');
  const hinge=group(root,'deck-hinge');hinge.position.y=H;
  put(hinge,box(W,.08,L),M.steel,0,-.04,L/2,'platform-deck');
  for(let i=-3;i<=3;i++)put(hinge,box(W-.06,.004,.015),M.dark,0,.002,L/2+i*L*.12);
  const lip=group(hinge,'lip-hinge');lip.position.z=L;put(lip,box(W-.05,.055,c.lipLength),M.silver,0,-.0275,c.lipLength/2,'lip');
  for(let i=0;i<3;i++)put(lip,box(W-.10,.004,.02),M.dark,0,.002,c.lipLength*(i+1)/4);
  for(const x of [-W/2-.05,W/2+.05]){
   put(root,box(.08,H+.12,.1),M.yellow,x,(H+.12)/2,0);
   put(root,box(.085,.14,.105),M.black,x,.32,0);
   put(root,box(.16,.34,.14),M.rubber,x,H-.17,-.08,'dock-bumper');
  }
  const anchors={pit:anchor(root,'pit'),hinge,deckEnd:anchor(hinge,'deckEnd',0,0,L),lipTip:anchor(lip,'lipTip',0,0,c.lipLength)};
  const hydraulics=[-W*.30,W*.30].map(x=>({base:new T.Vector3(x,.15,L*.2),top:new T.Vector3(x,-.12,L*.72),barrel:put(root,cyl(.055,1,12),M.dark,0,0,0,'hydraulic-barrel'),rod:put(root,cyl(.026,1,10),M.silver,0,0,0,'hydraulic-rod')}));
  const axis=new T.Vector3(1,0,0),up=new T.Vector3(0,1,0),end=new T.Vector3(),direction=new T.Vector3(),joint=new T.Vector3();
  function update(s:MechanismState){const delta=clamp(s.dockLift??0,-Math.min(c.maxLift,L*.5),Math.min(c.maxLift,L*.5));const angle=-Math.asin(delta/L);hinge.rotation.x=angle;lip.rotation.x=clamp(s.lipAngle??0,-1.3,1.3)-angle;
   for(const h of hydraulics){end.copy(h.top).applyAxisAngle(axis,angle).add(hinge.position);direction.copy(end).sub(h.base);const length=direction.length(),barrelLength=Math.min(.65,length*.65);direction.normalize();joint.copy(h.base).addScaledVector(direction,barrelLength);h.barrel.position.copy(h.base).add(joint).multiplyScalar(.5);h.barrel.quaternion.setFromUnitVectors(up,direction);h.barrel.scale.y=barrelLength;h.rod.position.copy(joint).add(end).multiplyScalar(.5);h.rod.quaternion.copy(h.barrel.quaternion);h.rod.scale.y=length-barrelLength}
  }
  update({});return {root,anchors,update};
 });
}
