import * as T from 'three';
import {createCarton,createDock,createForklift,createPallet,createRack,createTruck} from './factory';
import {AssetPool,AssetScope,kit} from './resources';
import type {Action,LogisticsAsset,Vec3} from './contract';
import {contactShadow,instancedContactShadow,disposeContactShadow} from '../centre3d/contactShadow';
export interface DemoConfiguration{
 count:number;selected:string;focusRequest?:number;action:Action;lift:number;steering:number;tilt:number;extension:number;
 door:number;dockLift:number;lipAngle:number;truckLength:number;floorHeight:number;drive:number;playing:boolean;
}
export const DEFAULT_DEMO:DemoConfiguration={count:30,selected:'DEMO-FL-01',action:'Idle',lift:0,steering:0,tilt:0,extension:0,door:1,dockLift:0,lipAngle:1.2,truckLength:6,floorHeight:1.35,drive:0,playing:false};
export interface DemoMeasurements{wheelGround:number;floorHeight:number;lipHeight:number;dockError:number;forkLoad:Vec3;resources:number;drawCalls?:number;fps?:number;heapMB?:number;loadMs?:number;geometries?:number;textures?:number;unitCount:number;recordCount:number;deviceCount:number}
const asPoint=(p:T.Vector3):Vec3=>[p.x,p.y,p.z];
export class DemoWorld{
 readonly root=new T.Group();readonly pool=new AssetPool();private scope=new AssetScope(this.pool);
 private unitBox=this.scope.get('g:box:1:1:1',()=>new T.BoxGeometry(1,1,1));
 private assets=new Map<string,LogisticsAsset>();private batches:T.InstancedMesh[]=[];private cartonGroups=new Map<T.InstancedMesh,number[]>();private prototypeAssets:LogisticsAsset[]=[];
 private count=0;private truckKey='';private attached=false;private measurements!:DemoMeasurements;
 private outline=new T.Box3Helper(new T.Box3(),new T.Color('#1358e8'));
 private ownedShadows:T.Mesh[]=[];private truckShadows:T.Mesh[]=[];private cartonShadow:T.InstancedMesh|null=null;
 /** P0 接触阴影：只随资产 root 走，不参与拾取、测量与包围盒断言。 */
 private makeShadow(id:string,w:number,d:number,localY:number,opacity:number):T.Mesh[]{
  const asset=this.assets.get(id);if(!asset)return [];const s=contactShadow(w,d,opacity);if(!s)return [];
  s.position.y=localY;asset.root.add(s);return [s];
 }
 private clearTruckShadows(){for(const s of this.truckShadows){s.removeFromParent();s.geometry.dispose();(s.material as T.Material).dispose()}this.truckShadows=[]}
 constructor(){
  this.root.name='DEMO-core-assets';const k=kit(this.scope);k.put(this.root,k.box(40,.12,42),k.mat('floor',0xd4dee8),0,-.06,8,'DEMO-ground');
  const grid=new T.GridHelper(40,40,0x9eafc4,0xc4cfdd);grid.position.set(0,.002,8);this.root.add(grid);
  // GridHelper owns private resources outside the shared asset pool.
  this.scope.get('g:grid',()=>grid.geometry);this.scope.get('m:grid',()=>grid.material as T.Material);
  this.outline.visible=false;this.root.add(this.outline);this.scope.get('g:outline',()=>this.outline.geometry);this.scope.get('m:outline',()=>this.outline.material as T.Material);
  this.add(createForklift('DEMO-FL-01',this.pool),[-8,0,-3]);
  this.add(createPallet({assetId:'DEMO-PALLET-01',width:1.2,length:1,height:.15},this.pool),[-8,0,-.28]);
  this.add(createCarton({assetId:'DEMO-HU-0001',recordId:'DEMO-REC-0001',physicalId:'DEMO-HU-0001',width:.42,length:.34,height:.30,fragile:true},this.pool),[0,.15,0],this.assets.get('DEMO-PALLET-01')!.root);
  this.add(createRack({assetId:'DEMO-RACK-01',width:3,depth:1,height:3,levels:4},this.pool),[-3,0,-7]);
  this.ownedShadows.push(...this.makeShadow('DEMO-FL-01',2.5,4.5,.02,.45),...this.makeShadow('DEMO-RACK-01',3.4,1.4,.02,.4));
 }
 private add(asset:LogisticsAsset,p:Vec3,parent=this.root){asset.root.position.set(...p);parent.add(asset.root);this.assets.set(asset.metadata.assetId,asset)}
 private rebuildTruck(c:DemoConfiguration){
  const key=c.truckLength+':'+c.floorHeight;if(key===this.truckKey)return;this.truckKey=key;
  for(const id of ['DEMO-TRUCK-01','DEMO-DOCK-01']){this.assets.get(id)?.dispose();this.assets.delete(id)}
  const delta=c.floorHeight-1.2;
  this.add(createTruck({vehicleId:'DEMO-TRUCK-01',innerLength:c.truckLength,innerWidth:2.4,innerHeight:2.5,floorHeight:c.floorHeight,maxPayloadKg:null,maxVolumeM3:null},this.pool),[6,c.floorHeight,-8+Math.sqrt(4-delta*delta)+.5]);
  this.add(createDock({assetId:'DEMO-DOCK-01',platformHeight:1.2,vehicleFloorHeight:c.floorHeight,deckWidth:2.4,deckLength:2,lipLength:.5,maxLift:.35},this.pool),[6,0,-8]);
  this.clearTruckShadows();
  this.truckShadows.push(...this.makeShadow('DEMO-TRUCK-01',3.4,c.truckLength+3.6,.02-c.floorHeight,.5),...this.makeShadow('DEMO-DOCK-01',3.0,2.8,.02,.4));
 }
 private rebuildCartons(count:number){
  if(count===this.count)return;this.count=count;for(const mesh of this.batches){mesh.removeFromParent();mesh.dispose()}this.batches=[];this.cartonGroups.clear();this.prototypeAssets.forEach(a=>a.dispose());this.prototypeAssets=[];
  const dimensions=[[.42,.34,.30],[.62,.48,.42],[.82,.62,.56]];
  const groups=new Map<string,{geometry:T.BufferGeometry;material:T.Material|T.Material[];matrices:T.Matrix4[];indices:number[]}>();
  for(let kind=0;kind<3;kind++){
   const [width,length,height]=dimensions[kind],prototype=createCarton({assetId:'DEMO-PROTO-'+kind,recordId:'DEMO-PROTO',physicalId:'DEMO-PROTO',width,length,height},this.pool);this.prototypeAssets.push(prototype);
   prototype.root.updateMatrixWorld(true);
   prototype.root.traverse(part=>{
    if(!(part instanceof T.Mesh))return;
    const box=part.geometry.type==='BoxGeometry';
    const geometry=box?this.unitBox:part.geometry;
    const key=geometry.uuid+':'+[part.material].flat().map(m=>m.uuid).join(',');
    const group=groups.get(key)??{geometry,material:part.material,matrices:new Array<T.Matrix4>(),indices:new Array<number>()};
    groups.set(key,group);
    const transform=part.matrixWorld.clone();
    if(box){const size=part.geometry.parameters;transform.scale(new T.Vector3(size.width,size.height,size.depth))}
    for(let index=1;index<count;index++){
     if(index%3!==kind)continue;
     group.matrices.push(new T.Matrix4().makeTranslation(...this.cargoPoint(index)).multiply(transform));
     group.indices.push(index);
    }
   });
  }
  for(const group of groups.values()){
   if(!group.indices.length)continue;
   const mesh=new T.InstancedMesh(group.geometry,group.material,group.indices.length);
   mesh.castShadow=true;mesh.receiveShadow=true;
   group.matrices.forEach((matrix,index)=>mesh.setMatrixAt(index,matrix));
   mesh.computeBoundingSphere();this.root.add(mesh);this.batches.push(mesh);this.cartonGroups.set(mesh,group.indices);
  }
  if(this.cartonShadow){this.cartonShadow.removeFromParent();this.cartonShadow.geometry.dispose();(this.cartonShadow.material as T.Material).dispose();this.cartonShadow.dispose();this.cartonShadow=null}
  const shadow=instancedContactShadow(Math.max(0,count-1),.35);
  if(shadow){const m=new T.Matrix4(),q=new T.Quaternion(),pos=new T.Vector3(),scl=new T.Vector3();let n=0;
   for(let index=1;index<count;index++){const [w,l]=dimensions[index%3];const [x,y,z]=this.cargoPoint(index);pos.set(x,y+.012,z);scl.set(w*1.35,1,l*1.35);m.compose(pos,q,scl);shadow.setMatrixAt(n++,m)}
   shadow.count=n;shadow.computeBoundingSphere();this.root.add(shadow);this.cartonShadow=shadow}
 }
 private cargoPoint(index:number):Vec3{const columns=this.count>300?36:this.count>30?20:10;return [-14+(index%columns)*.92,0,5+Math.floor(index/columns)*.90]}
 update(c:DemoConfiguration,t:number){
  this.rebuildTruck(c);this.rebuildCartons(c.count);
  const fork=this.assets.get('DEMO-FL-01')!,pallet=this.assets.get('DEMO-PALLET-01')!;
  fork.root.position.set(-8,0,-3+c.drive+c.extension);fork.update({action:c.action,wheelAngle:c.playing?t*2:0,steering:c.steering,mastTilt:c.tilt,liftHeight:c.lift},t);
  const carrying=['Lift','Carry','Lower'].includes(c.action);
  if(carrying&&!this.attached){fork.getAnchors().loadMount.add(pallet.root);pallet.root.position.set(0,0,0);pallet.root.rotation.set(0,0,0);this.attached=true}
  if((c.action==='Release'||c.action==='Idle')&&this.attached){this.root.attach(pallet.root);this.attached=false}
  if(!carrying&&c.action==='Idle'){pallet.root.position.set(-8,0,-.28);pallet.root.rotation.set(0,0,0)}
  this.assets.get('DEMO-TRUCK-01')!.update({doorOpen:c.door,wheelAngle:0},t);this.assets.get('DEMO-DOCK-01')!.update({dockLift:c.dockLift,lipAngle:c.lipAngle},t);
  this.root.updateMatrixWorld(true);this.outline.visible=false;
  const chosen=this.assets.get(c.selected);
  if(chosen){this.outline.box.setFromObject(chosen.root);this.outline.visible=true}
  else if(c.selected.startsWith('DEMO-HU-')){const index=Number(c.selected.split('-').at(-1))-1;if(index>0&&index<c.count){const [x,y,z]=this.cargoPoint(index),[w,l,h]=[[.42,.34,.30],[.62,.48,.42],[.82,.62,.56]][index%3];this.outline.box.min.set(x-w/2,y,z-l/2);this.outline.box.max.set(x+w/2,y+h,z+l/2);this.outline.visible=true}}
  const point=(id:string,key:string)=>this.assets.get(id)!.getAnchors()[key].getWorldPosition(new T.Vector3());
  const lip=point('DEMO-DOCK-01','lipTip'),floor=point('DEMO-TRUCK-01','floorRear');
  this.measurements={wheelGround:point('DEMO-TRUCK-01','wheelContact').y,floorHeight:floor.y,lipHeight:lip.y,dockError:lip.distanceTo(floor),forkLoad:asPoint(point('DEMO-FL-01','loadMount')),resources:this.pool.stats().resources,unitCount:c.count,recordCount:Math.ceil(c.count/2),deviceCount:5};
 }
 inspect(){return this.measurements}
 label(id:string){const asset=this.assets.get(id);return asset?(asset.metadata.category==='carton'?`${id} · 记录 ${asset.root.userData.recordId} · DEMO测试物理件`:`${id} · ${asset.metadata.category} · DEMO测试模型`):`${id} · DEMO测试物理件 · 记录 DEMO-REC-${String(Math.ceil(Number(id.split('-').at(-1))/2)).padStart(4,'0')}`}
 focus(id:string){const a=this.assets.get(id);return a?new T.Box3().setFromObject(a.root).getCenter(new T.Vector3()):new T.Vector3(...this.cargoPoint(Math.max(1,Number(id.split('-').at(-1))-1)))}
 pick(ray:T.Raycaster){for(const hit of ray.intersectObject(this.root,true)){
   if(hit.object instanceof T.InstancedMesh){const indices=this.cartonGroups.get(hit.object);if(indices&&hit.instanceId!==undefined)return 'DEMO-HU-'+String(indices[hit.instanceId]+1).padStart(4,'0')}
   let o:T.Object3D|null=hit.object;while(o){if(o.userData.assetId)return o.userData.assetId as string;o=o.parent}
  }return null}
 dispose(){for(const s of [...this.ownedShadows,...this.truckShadows]){s.removeFromParent();s.geometry.dispose();(s.material as T.Material).dispose()}this.ownedShadows=[];this.truckShadows=[];if(this.cartonShadow){this.cartonShadow.geometry.dispose();(this.cartonShadow.material as T.Material).dispose();this.cartonShadow.dispose();this.cartonShadow=null}disposeContactShadow();this.assets.forEach(a=>a.dispose());this.assets.clear();this.batches.forEach(m=>m.dispose());this.prototypeAssets.forEach(a=>a.dispose());this.scope.dispose();this.root.removeFromParent();this.root.clear()}
}
