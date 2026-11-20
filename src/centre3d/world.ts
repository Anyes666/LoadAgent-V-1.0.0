import * as T from 'three';
import {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';
import {AssetPool} from './assets3d/resources';
import {createDock,createForklift,createPallet,createRack,createTruck} from './assets3d/factory';
import {createAMR,createCarrier,createPalletJack} from './assets3d/secondary';
import {FLOOR,LINES,SAMPLE_UNITS,TRUCK_SAMPLES,rearX} from './sceneData';
import type {Selection,SampleUnit,View} from './sceneData';

type OwnedAsset={root:T.Group;dispose:()=>void};
type Entity={selection:Selection;root:T.Object3D;full?:T.Object3D;proxy?:T.Group;asset?:OwnedAsset;bounds?:T.Box3};
type InstanceEntry={mesh:T.InstancedMesh;items:Selection[]};
const INDUSTRIAL={concrete:'#9aa0a3',asphalt:'#4c5257',steel:'#5b6873',white:'#e9ecec',yellow:'#e8b93c'};
/** P0 工业写实色板：作业区、通道、安全标识与专线色分离。 */
export const SITE_COLORS={epoxy:'#7d8b84',aisle:'#8a9590',danger:'#c0453c',charging:'#5a7568'};
export class WarehouseWorld{
 readonly root=new T.Group();readonly pool=new AssetPool();readonly entities=new Map<string,Entity>();
 readonly samples=SAMPLE_UNITS;readonly staticRoot=new T.Group();readonly routeRoot=new T.Group();
 readonly truckAssets=new Map<string,ReturnType<typeof createTruck>>();
 private assets:OwnedAsset[]=[];private geometries=new Set<T.BufferGeometry>();private materials=new Map<string,T.MeshStandardMaterial>();private textures=new Set<T.Texture>();
 private instances:InstanceEntry[]=[];private pickables:T.Object3D[]=[];private labels:{sprite:T.Sprite;line:number}[]=[];
 private outline=new T.Box3Helper(new T.Box3(),new T.Color('#bd7d23'));private shellHidden:T.Object3D[]=[];
 constructor(runtime=false){
  this.samples=runtime?[]:SAMPLE_UNITS;
  this.root.name='Seven-line-centre-V2-A';this.root.add(this.staticRoot,this.routeRoot,this.outline);this.outline.visible=false;
  (this.outline.material as T.Material).depthTest=false;this.outline.renderOrder=100;
  this.buildArchitecture();if(!runtime){this.buildAssets();this.buildCargo();}this.buildRoutes();this.mergeStatic(this.staticRoot);
  this.root.updateMatrixWorld(true);
 }
 private mat(colour:string,roughness=.8,metalness=.05){const key=[colour,roughness,metalness].join(':');if(!this.materials.has(key)){const m=new T.MeshStandardMaterial({color:colour,roughness,metalness});m.envMapIntensity=metalness>.3?1:.65;this.materials.set(key,m)}return this.materials.get(key)!}
 private box(parent:T.Object3D,w:number,h:number,d:number,x:number,y:number,z:number,material:T.Material,name=''){
  const geo=new T.BoxGeometry(w,h,d);this.geometries.add(geo);const mesh=new T.Mesh(geo,material);mesh.position.set(x,y,z);mesh.name=name;mesh.castShadow=true;mesh.receiveShadow=true;parent.add(mesh);return mesh;
 }
 private paint(x:number,z:number,w:number,d:number,colour=INDUSTRIAL.yellow,y=FLOOR+.009){
  const key='paint:'+colour;let material=this.materials.get(key);
  if(!material){material=new T.MeshStandardMaterial({color:colour,roughness:.93,metalness:0,polygonOffset:true,polygonOffsetFactor:-1,polygonOffsetUnits:-1});this.materials.set(key,material)}
  const mesh=this.box(this.staticRoot,w,.009,d,x,y,z,material);mesh.castShadow=false;return mesh;
 }
 private label(text:string,w:number,h:number,colour='#24333f',background='#eef1f2',accent?:string){
  if(typeof document==='undefined')return null;const canvas=document.createElement('canvas');canvas.width=1024;canvas.height=256;
  const c=canvas.getContext('2d')!;c.fillStyle=background;c.fillRect(0,0,1024,256);
  if(accent){c.fillStyle=accent;c.fillRect(0,0,26,256);c.fillRect(0,0,1024,10);c.fillRect(0,246,1024,10)}
  c.strokeStyle='#00000022';c.lineWidth=4;c.strokeRect(2,2,1020,252);
  c.fillStyle=colour;c.font='700 116px "Microsoft YaHei",sans-serif';c.textAlign='center';c.textBaseline='middle';c.fillText(text,512,136,accent?920:960);
  const texture=new T.CanvasTexture(canvas);texture.colorSpace=T.SRGBColorSpace;texture.anisotropy=8;this.textures.add(texture);
  const material=new T.MeshStandardMaterial({map:texture,roughness:.7,metalness:.05,side:T.DoubleSide});this.materials.set('label:'+text+this.materials.size,material);
  const geo=new T.PlaneGeometry(w,h);this.geometries.add(geo);return new T.Mesh(geo,material);
 }
 private floorText(text:string,x:number,z:number,w=4,h=1.1,colour='#2f3b42',background='#d7dbd8'){
  const mesh=this.label(text,w,h,colour,background);if(mesh){mesh.rotation.x=-Math.PI/2;mesh.position.set(x,FLOOR+.025,z);this.staticRoot.add(mesh)}
 }
 /** 立式标牌：远距可读，取代纯地面小字。face=+1 面向 +X，-1 面向 -X。 */
 private signpost(text:string,x:number,y:number,z:number,w=5.4,h=1.35,face=1,accent?:string){
  const panel=this.label(text,w,h,'#1f2c36','#f2f4f4',accent);if(!panel)return;
  panel.position.set(x,y,z);panel.rotation.y=face*Math.PI/2;this.staticRoot.add(panel);
  this.box(this.staticRoot,.14,h+.16,w+.18,x-face*.09,y,z,this.mat('#5b6873',.6,.5));
  for(const dz of [-w/2+.3,w/2-.3])this.box(this.staticRoot,.10,y-FLOOR,.10,x-face*.12,FLOOR+(y-FLOOR)/2,z+dz,this.mat('#5b6873',.6,.5));
 }
 private patch(x:number,z:number,w:number,d:number,colour:string,y=FLOOR+.004){
  const mesh=this.box(this.staticRoot,w,.004,d,x,y,z,this.mat(colour,.94,0));mesh.castShadow=false;return mesh;
 }
 private safetyRect(x:number,z:number,w:number,d:number,colour:string,y=FLOOR+.009){for(const dx of [-w/2,w/2])this.paint(x+dx,z,.16,d,colour,y);for(const dz of [-d/2,d/2])this.paint(x,z+dz,w,.16,colour,y)}
 private grain(repeatX:number,repeatY:number){
  if(typeof document==='undefined')return null;const canvas=document.createElement('canvas');canvas.width=512;canvas.height=512;const c=canvas.getContext('2d')!,data=c.createImageData(512,512);let seed=1729;
  for(let i=0;i<data.data.length;i+=4){seed=(1664525*seed+1013904223)>>>0;const value=238+(seed%12);data.data[i]=value;data.data[i+1]=value;data.data[i+2]=value;data.data[i+3]=255}c.putImageData(data,0,0);
  const tex=new T.CanvasTexture(canvas);tex.colorSpace=T.SRGBColorSpace;tex.wrapS=tex.wrapT=T.RepeatWrapping;tex.repeat.set(repeatX,repeatY);tex.anisotropy=4;this.textures.add(tex);return tex;
 }
 private buildArchitecture(){
  const concrete=this.mat(INDUSTRIAL.concrete,.96,0),asphalt=this.mat(INDUSTRIAL.asphalt,.98,0),steel=this.mat(INDUSTRIAL.steel,.53,.62),wall=this.mat('#d4d9dc',.9,.02);
  concrete.map=this.grain(14,9);asphalt.map=this.grain(24,12);
  this.box(this.staticRoot,186,.32,100,0,-.19,0,this.mat('#8f9799',.97,0),'ground');
  this.box(this.staticRoot,160,.12,72,0,-.065,0,asphalt,'yard');
  // Leave real pits beneath the dock decks; a continuous slab here shares their top plane.
  const slab=(w:number,d:number,x:number,z:number)=>{const mesh=this.box(this.staticRoot,w,FLOOR,d,x,FLOOR/2,z,concrete,'building-slab');mesh.castShadow=false};
  slab(80,54,0,0);
  for(const [x,centres] of [[-41,[-12,0,12]],[41,LINES.map(l=>l.z)]] as [number,number[]][]){
   let start=-27;const halfPitWidth=1.32;
   for(const z of [...centres,27+halfPitWidth]){const end=z-halfPitWidth;if(end>start)slab(2,end-start,x,(start+end)/2);start=z+halfPitWidth}
  }
  // Concrete panels and subtle joints, distinct from lane paint.
  for(let x=-42;x<=42;x+=6)this.paint(x,0,.018,54,'#9ca19c',FLOOR+.005);
  for(let z=-27;z<=27;z+=6)this.paint(0,z,84,.018,'#9ca19c',FLOOR+.006);
  // Industrial open-cut architecture; perimeter structure remains visible.
  this.box(this.staticRoot,84,6.5,.22,0,FLOOR+3.25,-27,wall);
  this.box(this.staticRoot,84,.9,.22,0,FLOOR+.45,27,wall);
  const openingSegments=(centres:number[],half:number)=>{const edges=[-27,...centres.flatMap(z=>[z-half,z+half]),27];return edges.filter((_,i)=>i%2===0).map((a,i)=>[a,edges[i*2+1]])};
  for(const [a,b] of openingSegments([-12,0,12],1.9))this.box(this.staticRoot,.22,4.8,b-a,-42,FLOOR+2.4,(a+b)/2,wall);
  for(const [a,b] of openingSegments(LINES.map(l=>l.z),1.7))if(b>a)this.box(this.staticRoot,.20,3.7,b-a,42,FLOOR+1.85,(a+b)/2,wall);
  for(const x of [-41.7,-23.8,19.8,41.7])for(const z of [-26.6,26.6]){
   this.box(this.staticRoot,.28,7,.28,x,FLOOR+3.5,z,steel);this.box(this.staticRoot,.6,.06,.6,x,FLOOR+.03,z,steel);
  }
  for(const z of [-26.5,26.5]){
   this.box(this.staticRoot,84,.28,.20,0,FLOOR+6.9,z,steel);
   for(let x=-40;x<42;x+=6){const beam=this.box(this.staticRoot,5.0,.10,.1,x+2,FLOOR+6.65,z,steel);beam.rotation.z=(Math.round(x/6)%2?1:-1)*.1}
  }
  this.box(this.staticRoot,84,.13,4.4,0,FLOOR+7,-24.8,this.mat('#bdc5c8',.55,.45),'partial-roof');
  for(let x=-40;x<42;x+=3)this.box(this.staticRoot,.06,.045,4.4,x,FLOOR+7.09,-24.8,steel);
  for(const x of [-27,-1,23]){
   this.patch(x,0,6.4,44,SITE_COLORS.aisle);
   for(const dx of [-3,3])this.paint(x+dx,0,.18,44);
   for(let z=-20;z<22;z+=4)this.paint(x,z,.16,1.8,INDUSTRIAL.white);
  }
  this.floorText('A  叉车通道',-27,23,5,1.1);this.floorText('B  AMR通道',-1,23,5,1.1);this.floorText('C  装车通道',23,23,5,1.1);
  for(const l of LINES){
   // 专线色块 + 立牌：让“哪条专线在哪里”在全景就能读出来。
   this.patch(-14,l.z-1.6,19,2.8,l.colour,FLOOR+.005);
   this.patch(32,l.z,6,3.2,l.colour,FLOOR+.005);
   this.safetyRect(-14,l.z-1.6,19,2.8,l.colour);
   this.floorText(String(l.number).padStart(2,'0'),-21.5,l.z+1.5,2.4,1.3,l.colour);
   this.floorText(`OUT-${String(l.number).padStart(2,'0')}`,34,l.z+1.9,5,1,l.colour);
   this.safetyRect(32,l.z,6,3.2,l.colour);this.safetyRect(11,l.z-1.6,14,2.8,'#a2b9aa');
   for(let i=0;i<8;i++)this.safetyRect(-22+i*2,l.z-2.25,1.55,1.35,'#c4b279');
   for(const x of [-5.3,4.7]){this.safetyRect(x,l.z-2.25,1.8,1.55,'#d1bb70');this.floorText('让行',x,l.z+1.7,1.8,.6)}
   if(typeof document!=='undefined'){
    const canvas=document.createElement('canvas');canvas.width=512;canvas.height=112;const c=canvas.getContext('2d')!;c.fillStyle='#f8faf9ee';c.fillRect(0,0,512,112);c.fillStyle=l.colour;c.fillRect(0,0,12,112);c.fillStyle='#293e4e';c.font='bold 40px "Microsoft YaHei"';c.textAlign='center';c.fillText(`专线${String(l.number).padStart(2,'0')}  /  ${l.dock}`,260,72);
    const tex=new T.CanvasTexture(canvas);tex.colorSpace=T.SRGBColorSpace;this.textures.add(tex);const sm=new T.SpriteMaterial({map:tex,depthTest:false});const sprite=new T.Sprite(sm);sprite.scale.set(6.8,1.5,1);sprite.position.set(-.3,4.7,l.z);sprite.renderOrder=5;this.root.add(sprite);this.labels.push({sprite,line:l.number});
   }
  }
  for(const [idx,z] of [-12,0,12].entries()){
   this.floorText(`IN-${String(idx+1).padStart(2,'0')}`,-36,z+3,5,1);
   for(const p of [-39,-34])this.safetyRect(p,z,3,3,'#acb59f');
  }
  // 月台门楣编号立牌：全景与场外视角可直接读到月台号。
  for(const l of LINES)this.signpost(`月台 ${l.dock}`,42.05,FLOOR+5.1,l.z,3.6,1.05,1,l.colour);
  for(const [idx,z] of [-12,0,12].entries())this.signpost(`IN-${String(idx+1).padStart(2,'0')}`,-42.05,FLOOR+5.1,z,3.6,1.05,-1);
  this.signpost('装车作业区',42.05,FLOOR+6.2,-24,7.2,1.3,1,INDUSTRIAL.yellow);
  this.signpost('收货暂存区',-42.05,FLOOR+6.2,18,7.2,1.3,-1,INDUSTRIAL.yellow);
  for(const x of [-41.4,41.4])for(const z of [-21,-15,-9,-3,3,9,15,21]){
   this.box(this.staticRoot,.19,4.7,.19,x,FLOOR+2.35,z,steel);this.box(this.staticRoot,.33,.6,.33,x,FLOOR+.3,z,this.mat('#d5b950'));
  }
  for(const z of [-12,0,12])this.box(this.staticRoot,.38,.20,4.3,-42,FLOOR+4.4,z,steel);
  for(const l of LINES)this.box(this.staticRoot,.38,.20,3.8,42,FLOOR+4.2,l.z,steel);
  for(const [z,name,col] of [[20.2,'待分配','#b4a579'],[24.1,'异常缓冲','#ad837a']] as const){this.safetyRect(-36,z,9.5,3.2,col);this.floorText(name,-36,z,6,1,col)}
  this.safetyRect(10,-24,14,4,'#86a691');this.patch(10,-24,14,4,'#8fa39a',FLOOR+.005);this.floorText('设备待命 / 充电',10,-24,10,1.2,'#41594d');
  for(const x of [6,13]){
   // 充电桩：桩体、显示屏、充电枪与防撞柱，取代无标识灰盒。
   this.box(this.staticRoot,.62,1.15,.42,x,FLOOR+.575,-25.4,this.mat('#e6eaea',.6,.1));
   this.box(this.staticRoot,.5,.34,.05,x,FLOOR+.86,-25.17,this.mat('#1f4f6e',.35,.2));
   this.box(this.staticRoot,.34,.06,.06,x,FLOOR+.62,-25.16,this.mat('#5fd08a',.4,.1));
   this.box(this.staticRoot,.66,.08,.46,x,FLOOR+1.19,-25.4,this.mat('#5b6873',.5,.4));
   this.box(this.staticRoot,.16,.34,.16,x+.42,FLOOR+.42,-25.4,this.mat('#232b34',.7,.1));
   for(const dx of [-.75,.75]){this.box(this.staticRoot,.16,.7,.16,x+dx,FLOOR+.35,-24.6,this.mat('#e8b93c',.7,.1));this.box(this.staticRoot,.17,.16,.17,x+dx,FLOOR+.42,-24.6,this.mat('#232b34'))}
   this.safetyRect(x,-24.6,2.2,2.4,'#c9d3cd');
  }
  // P1 配套设施：托盘堆、月台门封与通道护栏，补齐物流现场常见物件。
  const palletWood=this.mat('#b98b52',.92,.02);
  for(const [sx,sz] of [[-37,16],[-37,19],[-33,16]] as [number,number][])
   for(let i=0;i<7;i++)this.box(this.staticRoot,1.2,.14,1,sx,FLOOR+.07+i*.15,sz,palletWood);
  for(const l of LINES)for(const dz of [-1.85,1.85])this.box(this.staticRoot,.5,3.4,.35,41.9,FLOOR+1.7,l.z+dz,this.mat('#232b34',.85,0),'dock-seal');
  for(const z of [-12,0,12])for(const dz of [-2.05,2.05])this.box(this.staticRoot,.5,3.6,.35,-41.9,FLOOR+1.8,z+dz,this.mat('#232b34',.85,0),'dock-seal');
  for(const x of [-27,-1,23])for(const z of [-21,21]){
   this.box(this.staticRoot,6.2,.10,.10,x,FLOOR+.55,z,this.mat('#e8b93c',.7,.1));
   for(const dx of [-3,3])this.box(this.staticRoot,.12,.55,.12,x+dx,FLOOR+.275,z,this.mat('#39434f',.7,.2));
  }
  // Exterior curb, planted strip and repeatable road markings.
  for(const z of [-37,37]){this.box(this.staticRoot,164,.18,.35,0,.03,z,this.mat('#c5c7bf'));for(let x=-76;x<=76;x+=10)this.box(this.staticRoot,5,.7,1.3,x,.35,z+(z>0?2:-2),this.mat('#84977b'))}
  for(const side of [-1,1]){
   for(const z of [-30,30])for(let x=46;x<78;x+=4)this.paint(side*x,z,1.8,.1,'#d8dace',.013);
   for(let z=-21;z<=21;z+=6){this.paint(side*60,z,15,.10,'#c7cbbf',.014);this.paint(side*60,z+2.2,15,.08,'#a7b3ae',.014)}
  }
  for(const x of [51,68])for(const z of [-32,-27.5])this.safetyRect(x,z,15,3.6,'#b9c3bd',.014);
 }
 private mergeStatic(group:T.Group){
  group.updateMatrixWorld(true);const batches=new Map<T.Material,T.BufferGeometry[]>();
  group.traverse(o=>{if(o instanceof T.Mesh&&!Array.isArray(o.material)){let g=o.geometry.clone();if(g.index){const previous=g;g=g.toNonIndexed();previous.dispose()}g.applyMatrix4(o.matrixWorld);if(!batches.has(o.material))batches.set(o.material,[]);batches.get(o.material)!.push(g)}});
  group.clear();for(const [mat,geos] of batches){const geo=mergeGeometries(geos);geos.forEach(g=>g.dispose());if(!geo)continue;this.geometries.add(geo);const mesh=new T.Mesh(geo,mat);mesh.castShadow=!(mat as T.MeshStandardMaterial).map&&(mat as T.MeshStandardMaterial).roughness<.9;mesh.receiveShadow=true;group.add(mesh)}
 }
 private addAsset(asset:OwnedAsset,id:string,kind:Selection['kind'],position:[number,number,number],yaw=0,line?:number){
  this.assets.push(asset);asset.root.position.set(0,0,0);asset.root.rotation.set(0,0,0);asset.root.updateMatrixWorld(true);
  const full=asset.root,proxy=new T.Group(),groups=new Map<T.Material,T.BufferGeometry[]>();
  full.traverse(o=>{if(!(o instanceof T.Mesh)||Array.isArray(o.material))return;let g=o.geometry.clone();if(g.index){const a=g;g=g.toNonIndexed();a.dispose()}g.applyMatrix4(o.matrixWorld);if(!groups.has(o.material))groups.set(o.material,[]);groups.get(o.material)!.push(g)});
  for(const [m,gs] of groups){const g=mergeGeometries(gs);gs.forEach(g=>g.dispose());if(g){this.geometries.add(g);const mesh=new T.Mesh(g,m);mesh.castShadow=true;mesh.receiveShadow=true;proxy.add(mesh)}}
  const root=new T.Group();root.position.set(...position);root.rotation.y=yaw;root.add(full,proxy);full.visible=false;root.userData.selection={id,kind,line};this.root.add(root);this.pickables.push(root);this.entities.set(id,{selection:{id,kind,line},root,full,proxy,asset});return root;
 }
 private buildAssets(){
  const forklifts:[string,[number,number,number],number][]=[['FL-01',[-35,FLOOR,7],Math.PI/2],['FL-02',[-27,FLOOR,-4],Math.PI/2],['FL-03',[23,FLOOR,11],-Math.PI/2]];
  for(const [id,pos,yaw] of forklifts)this.addAsset(createForklift(id,this.pool),id,'forklift',pos,yaw);
  for(const [n,x,z,angle] of [[1,-2.5,-8,0],[2,.5,9,Math.PI]])this.addAsset(createAMR(`AMR-0${n}`,this.pool),`AMR-0${n}`,'amr',[x,FLOOR,z],angle);
  this.addAsset(createPalletJack('PJ-01',this.pool),'PJ-01','pallet-jack',[32,FLOOR,-7.5],Math.PI/2,3);
  this.addAsset(createPalletJack('PJ-02',this.pool),'PJ-02','pallet-jack',[32,FLOOR,4.5],Math.PI/2,5);
  for(const [i,z] of [-24,-20.5].entries())this.addAsset(createRack({assetId:`RACK-0${i+1}`,width:6,depth:1.4,height:2.3,levels:2},this.pool),`RACK-0${i+1}`,'rack',[-36,FLOOR,z]);
  for(const l of LINES){
   const dock=createDock({assetId:l.dock,platformHeight:FLOOR,vehicleFloorHeight:1.35,deckWidth:2.4,deckLength:2,lipLength:.5,maxLift:.35},this.pool);
   const occupied=TRUCK_SAMPLES.some(v=>v.line===l.number);dock.update({dockLift:occupied?.15:0,lipAngle:occupied?0:1.2},0);this.addAsset(dock,l.dock,'dock',[40,0,l.z],Math.PI/2,l.number);
  }
  for(const [i,z] of [-12,0,12].entries()){
   const id=`IN-0${i+1}`,dock=createDock({assetId:id,platformHeight:FLOOR,vehicleFloorHeight:1.35,deckWidth:2.4,deckLength:2,lipLength:.5,maxLift:.35},this.pool);dock.update({dockLift:i===1?.15:0,lipAngle:i===1?0:1.2},0);this.addAsset(dock,id,'dock',[-40,0,z],-Math.PI/2);
  }
  for(const v of TRUCK_SAMPLES){const asset=createTruck({vehicleId:v.id,innerLength:v.length,innerWidth:2.4,innerHeight:2.5,floorHeight:1.35,maxPayloadKg:null,maxVolumeM3:null},this.pool);asset.update({doorOpen:1},0);this.truckAssets.set(v.id,asset);this.addAsset(asset,v.id,'truck',[rearX(),1.35,v.z],Math.PI/2,v.line)}
  const incoming=createTruck({vehicleId:'SAMPLE-IN',innerLength:4.2,innerWidth:2.4,innerHeight:2.5,floorHeight:1.35,maxPayloadKg:null,maxVolumeM3:null},this.pool);incoming.update({doorOpen:1},0);this.truckAssets.set('SAMPLE-IN',incoming);this.addAsset(incoming,'SAMPLE-IN','truck',[-rearX(),1.35,0],-Math.PI/2);
  for(const [i,x,z] of [[1,-5.3,-14.25],[2,4.7,-14.25],[3,-5.3,9.75],[4,4.7,9.75]])this.addAsset(createCarrier(`CARRIER-0${i}`,this.pool),`CARRIER-0${i}`,'carrier',[x,FLOOR,z]);
  const prototype=createPallet({assetId:'PALLET-PROTOTYPE',width:1.2,length:1,height:.15},this.pool);this.assets.push(prototype);prototype.root.updateMatrixWorld(true);
  const parts:T.BufferGeometry[]=[];let wood:T.Material|undefined;prototype.root.traverse(o=>{if(o instanceof T.Mesh){wood=o.material as T.Material;let g=o.geometry.clone();if(g.index){const p=g;g=g.toNonIndexed();p.dispose()}g.applyMatrix4(o.matrixWorld);parts.push(g)}});
  const geo=mergeGeometries(parts)!;parts.forEach(g=>g.dispose());this.geometries.add(geo);const pallets=new T.InstancedMesh(geo,wood!,56);pallets.castShadow=true;pallets.receiveShadow=true;const items:Selection[]=[];const matrix=new T.Matrix4();
  for(const l of LINES)for(let slot=0;slot<8;slot++){matrix.makeTranslation(-22+slot*2,FLOOR,l.z-2.25);const index=items.length;pallets.setMatrixAt(index,matrix);const selection:Selection={id:`SAMPLE-L${l.number}-PALLET-${slot+1}`,kind:'pallet',line:l.number};items.push(selection);geo.computeBoundingBox();this.entities.set(selection.id,{selection,root:pallets,bounds:geo.boundingBox!.clone().applyMatrix4(matrix)})}
  pallets.computeBoundingSphere();this.root.add(pallets);this.instances.push({mesh:pallets,items});this.pickables.push(pallets);
 }
 private buildCargo(){
  const cardboard=this.mat('#bf966b',.94,0),tape=this.mat('#d0b681',.7,.02),label=this.mat('#e8e5d9',.9,0);
  const geo=new T.BoxGeometry(1,1,1);this.geometries.add(geo);const layers=[{mat:cardboard,size:[1,1,1],offset:[0,.5,0]},{mat:tape,size:[.16,.006,1.002],offset:[0,1.003,0]},{mat:label,size:[.40,.006,.34],offset:[.21,1.01,.17]}];
  const dummy=new T.Object3D(),m=new T.Matrix4(),worldMatrix=new T.Matrix4();
  for(const layer of layers){const mesh=new T.InstancedMesh(geo,layer.mat,this.samples.length);mesh.castShadow=true;mesh.receiveShadow=true;
   this.samples.forEach((u,i)=>{dummy.position.set(u.position[0]+layer.offset[0]*u.size[0],u.position[1]+layer.offset[1]*u.size[1],u.position[2]+layer.offset[2]*u.size[2]);dummy.scale.set(u.size[0]*layer.size[0],u.size[1]*layer.size[1],u.size[2]*layer.size[2]);dummy.rotation.set(0,0,0);dummy.updateMatrix();m.copy(dummy.matrix);
    if(u.vehicleId){this.entities.get(u.vehicleId)!.root.updateMatrixWorld(true);worldMatrix.copy(this.entities.get(u.vehicleId)!.root.matrixWorld);m.premultiply(worldMatrix)}mesh.setMatrixAt(i,m);
    if(layer.mat===cardboard){const unitBox=new T.Box3(new T.Vector3(-.5,-.5,-.5),new T.Vector3(.5,.5,.5)).applyMatrix4(m),selection:Selection={id:u.id,kind:'cargo',line:u.line};this.entities.set(u.id,{selection,root:mesh,bounds:unitBox})}
   });mesh.computeBoundingSphere();this.root.add(mesh);this.instances.push({mesh,items:this.samples.map(u=>({id:u.id,kind:'cargo',line:u.line}))});this.pickables.push(mesh);
  }
 }
 private buildRoutes(){
  const paths:[number,number][][]=[[[-39,0],[-27,0],[-27,-5.25],[-16,-5.25],[-16,-8.25]],[[-5.3,-14.25],[-2.5,-14.25],[.5,-14.25],[4.7,-14.25]],[[-2.5,-22],[-2.5,22],[.5,22],[.5,-22]],[[23,12],[23,6.75],[32,6.75],[32,6]],[[rearX(),-6],[60,-6],[70,3],[79,3]]];
  paths.forEach((path,i)=>{const geo=new T.BufferGeometry().setFromPoints(path.map(([x,z])=>new T.Vector3(x,i===4?.04:FLOOR+.06,z)));this.geometries.add(geo);const mat=new T.LineDashedMaterial({color:i===1||i===2?'#448c86':i===4?'#587a9b':'#b18946',dashSize:1,gapSize:.5});const line=new T.Line(geo,mat);line.computeLineDistances();this.routeRoot.add(line)});this.routeRoot.visible=false;
 }
 setPresentation(view:View,line:number,selection:Selection|null,cut:boolean,routes:boolean){
  for(const o of this.shellHidden)o.visible=true;this.shellHidden=[];
  for(const e of this.entities.values()){if(e.full&&e.proxy){const full=e.selection.id===selection?.id||((view==='loading')&&e.selection.kind==='truck'&&e.selection.line===line);e.full.visible=!!full;e.proxy.visible=!full}}
  for(const l of this.labels)l.sprite.visible=view==='overview'||l.line===line;
  this.routeRoot.visible=routes;
  if(view==='loading'&&cut){const id=TRUCK_SAMPLES.find(v=>v.line===line)?.id;if(id){const e=this.entities.get(id)!;e.full?.traverse(o=>{if(o instanceof T.Mesh&&(o.name==='cargo-roof'||o.name==='cargo-wall'&&o.position.x>0)){o.visible=false;this.shellHidden.push(o)}})}}
  this.outline.visible=false;if(selection){const box=this.bounds(selection.id);if(box){this.outline.box.copy(box);this.outline.visible=true}}
 }
 bounds(id:string){this.root.updateMatrixWorld(true);const e=this.entities.get(id);if(!e)return null;if(e.bounds)return e.bounds.clone();const box=new T.Box3();e.root.traverse(o=>{if(o instanceof T.Mesh&&this.visible(o)){o.geometry.computeBoundingBox();box.union(o.geometry.boundingBox!.clone().applyMatrix4(o.matrixWorld))}});return box.isEmpty()?null:box}
 private visible(o:T.Object3D){let p:T.Object3D|null=o;while(p){if(!p.visible)return false;p=p.parent}return true}
 pick(ray:T.Raycaster){for(const hit of ray.intersectObjects(this.pickables,true)){if(!this.visible(hit.object))continue;const batch=this.instances.find(b=>b.mesh===hit.object);if(batch&&hit.instanceId!==undefined)return batch.items[hit.instanceId];let p:T.Object3D|null=hit.object;while(p){if(p.userData.selection)return p.userData.selection as Selection;p=p.parent}}return null}
 unit(id:string){return this.samples.find(u=>u.id===id)}
 entityList(){return [...this.entities.values()].filter(e=>!['cargo','pallet'].includes(e.selection.kind)).map(e=>e.selection)}
 inspect(){return {building:[84,54],floor:FLOOR,lines:7,outboundDocks:7,inboundDocks:3,physicalUnits:this.samples.length,stagingUnits:this.samples.filter(u=>u.location==='staging').length,truckUnits:this.samples.filter(u=>u.location==='truck').length,pallets:56,resources:this.pool.stats(),entities:this.entities.size}}
 dispose(){this.assets.forEach(a=>a.dispose());this.instances.forEach(b=>b.mesh.dispose());this.geometries.forEach(g=>g.dispose());this.materials.forEach(m=>m.dispose());this.textures.forEach(t=>t.dispose());this.labels.forEach(l=>l.sprite.material.dispose());this.routeRoot.traverse(o=>{if(o instanceof T.Line)(o.material as T.Material).dispose()});this.outline.geometry.dispose();(this.outline.material as T.Material).dispose();this.root.removeFromParent();this.root.clear();this.entities.clear()}
}
