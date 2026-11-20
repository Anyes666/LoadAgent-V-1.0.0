import * as T from 'three';
import {createCarton} from './factory';
import {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';
export type UnitProfile={id:string;version:number;kind:'standard-pallet'|'cage-pallet'|'wrapped-pallet';width_m:number;length_m:number;height_m:number;max_top_kg:number;max_layers:number;support:string};
export type LoadingUnit={unit_id:string;profile:UnitProfile;profile_hash:string;net_kg:number;gross_kg:number;inner_count:number;contents_fragile:boolean;weight_source:string};
export type VisualProfile=Pick<UnitProfile,'id'|'width_m'|'length_m'|'height_m'>&{kind:UnitProfile['kind']|'parcel'; version?:number};
export type UnitPose={id:string;unit:{profile:VisualProfile};matrix:T.Matrix4;fixedDeck?:boolean};
/** Bottom centre; local X=width, Y=up, Z=length, metres. Decorations stay inside the envelope. */
export function createLoadingUnitModel(p:VisualProfile,lod:'detail'|'overview'='detail'){
 const root=new T.Group();root.name=p.id;root.userData={profile:p,contract:'loading-unit-plan-v2',origin:'bottom-centre'};
 const textures:T.Texture[]=[];const geos=new Set<T.BufferGeometry>(),mats=new Map<string,T.MeshStandardMaterial>();
 const material=(color:string,opacity=1,metalness=0)=>{const key=[color,opacity,metalness].join(':');let m=mats.get(key);if(!m){m=new T.MeshStandardMaterial({color,roughness:metalness?.4:.8,metalness,opacity,transparent:opacity<1,depthWrite:opacity===1});mats.set(key,m)}return m};
 const wood=material('#b98a52'),card=material('#c69a68'),tape=material('#e9dcc0'),white=material('#f3f2e9'),steel=material('#8d99a5',1,.7),dark=material('#394e55'),yellow=material('#e3c132');
 const bareCarton=p.id==='declared-carton';
 const W=p.width_m,L=p.length_m,H=p.height_m,PH=bareCarton?0:p.id==='visual-parcel-low'?.125:.15;
 const deckThickness=p.id==='visual-parcel-low'?.020:.022;
 const runnerWidth=W*(p.id==='visual-parcel-low'?.08:.12);
 let parcel:ReturnType<typeof createCarton>|undefined;
 function box(name:string,w:number,h:number,d:number,x:number,y:number,z:number,m:T.Material){const g=new T.BoxGeometry(w,h,d);geos.add(g);const mesh=new T.Mesh(g,m);mesh.name=name;mesh.position.set(x,y,z);mesh.castShadow=true;mesh.receiveShadow=true;root.add(mesh);return mesh}
 if(!bareCarton){
 for(let i=0;i<(lod==='detail'?7:3);i++){const n=lod==='detail'?7:3;box('deck-board',W,deckThickness,L/n*.82,0,PH-deckThickness/2,-L/2+L/n*(i+.5),wood)}
 for(const x of [-W*.42,0,W*.42]){box('bottom-runner',runnerWidth,.022,L,x,.011,0,wood);for(const z of [-L*.42,0,L*.42])box('pallet-foot',runnerWidth,PH-.044,L*.14,x,PH/2,z,wood)}
 if(lod==='detail'&&!p.id.startsWith('visual-'))for(const z of [-L/2+.003,L/2-.003])for(const x of [-W*.21,W*.21])box('fork-hole',W*.26,PH-.053,.004,x,PH/2,z,dark);
 }
 function carton(name:string,x:number,z:number,w:number,d:number,bottom:number,height:number){
  const tapeThickness=p.id.startsWith('visual-') ? .00002 : .002;
  const h=height-tapeThickness;box(name,w,h,d,x,bottom+h/2,z,card);
  if(lod==='detail'){box('cross-tape',w*.98,tapeThickness,d*.1,x,bottom+h+tapeThickness/2,z,tape);box('cross-tape',w*.1,tapeThickness,d*.98,x,bottom+h+tapeThickness/2,z,tape);box('shipping-label',w*.26,h*.2,.002,x+w*.18,bottom+h*.58,Math.min(L/2-.001,z+d/2+.002),white)}
 }
 for(const child of root.children)child.userData.deck=true;
 if(p.kind==='parcel'){
  const footprint=bareCarton?1:.98;
  parcel=createCarton({assetId:p.id,physicalId:p.id,recordId:p.id,width:W*footprint,length:L*footprint,height:H-PH,topMarkingThicknessM:.00002});
  const bounds=new T.Box3().setFromObject(parcel.root),size=bounds.getSize(new T.Vector3()),centre=bounds.getCenter(new T.Vector3());
  parcel.root.position.set(-centre.x,-bounds.min.y,-centre.z);
  const content=new T.Group();content.position.y=PH;content.scale.set(W*footprint/size.x,(H-PH)/size.y,L*footprint/size.z);content.add(parcel.root);root.add(content);
 }else if(p.kind==='standard-pallet'&&p.id==='visual-pallet'){
  // The replay provides a stackable box envelope, without a carton manifest.
  // Keep a level course above the pallet in both LODs, with visible carton seams.
  const layer=(H-PH)/2;
  for(let i=0;i<3;i++)carton('carton-body-'+(i+1),W*(i-1)/3,0,W/3-.002,L-.004,PH,layer);
  for(let i=0;i<2;i++)carton('carton-body-'+(i+4),0,L*(i-.5)/2,W-.004,L/2-.002,PH+layer,layer);
 }else if(p.kind==='standard-pallet'){
  // Four base cartons plus one fully supported upper carton. Exactly five bodies.
  const high=(H-PH)*.58;
  carton('carton-body-1',-W*.25,-L*.25,W*.46,L*.46,PH,high);
  carton('carton-body-2',W*.25,-L*.25,W*.42,L*.44,PH,high*.9);
  carton('carton-body-3',-W*.25,L*.25,W*.44,L*.44,PH,high*.8);
  carton('carton-body-4',W*.25,L*.25,W*.42,L*.42,PH,high*.7);
  carton('carton-body-5',-W*.25,-L*.25,W*.40,L*.40,PH+high-.002,H-PH-high+.002);
  const mark=box('carrier-mark',W*.14,.06,.002,0,.08,L*.42+.002,tape);
  mark.userData.deck=true;
  if(typeof document!=='undefined'){const canvas=document.createElement('canvas');canvas.width=128;canvas.height=64;const ctx=canvas.getContext('2d')!;ctx.fillStyle='#e9dcc0';ctx.fillRect(0,0,128,64);ctx.fillStyle='#433422';ctx.font='bold 32px sans-serif';ctx.textAlign='center';ctx.fillText('EPAL',64,44);const texture=new T.CanvasTexture(canvas);texture.colorSpace=T.SRGBColorSpace;textures.push(texture);const m=new T.MeshStandardMaterial({map:texture,roughness:.9});mats.set('carrier-mark',m);mark.material=m;}
 }else if(p.kind==='cage-pallet'){
  const ch=H-PH,packed=p.id==='visual-cage';
  const inset=packed ? .02 : .03,post=packed ? .035 : .05,rail=packed ? .03 : .04;
  for(const x of [-W/2+inset,W/2-inset])for(const z of [-L/2+inset,L/2-inset]){box('corner-post',post,ch-.02,post,x,PH+(ch-.02)/2,z,steel);box('stack-locator',2*inset,.02,2*inset,x,H-.01,z,steel)}
  for(const y of [PH+.025,H-.04]){for(const z of [-L/2+inset,L/2-inset])box('frame-rail',W-2*inset,.04,rail,0,y,z,steel);for(const x of [-W/2+inset,W/2-inset])box('frame-rail',rail,.04,L-2*inset,x,y,0,steel)}
  const nx=lod==='detail'?20:6,ny=lod==='detail'?12:4;
  for(let i=1;i<nx;i++)for(const z of [-L/2+.03,L/2-.03])box('mesh-wire',.006,ch-.1,.006,-W/2+W*i/nx,PH+ch/2,z,steel);
  for(let i=1;i<nx;i++)for(const x of [-W/2+.03,W/2-.03])box('mesh-wire',.006,ch-.1,.006,x,PH+ch/2,-L/2+L*i/nx,steel);
  for(let i=1;i<ny;i++){for(const z of [-L/2+.03,L/2-.03])box('mesh-wire',W-.08,.006,.006,0,PH+ch*i/ny,z,steel);for(const x of [-W/2+.03,W/2-.03])box('mesh-wire',.006,.006,L-.08,x,PH+ch*i/ny,0,steel)}
  box('closed-double-door-seam',.02,ch-.1,.02,0,PH+ch/2,L/2-.025,steel);box('transport-latch',.16,.025,.025,0,PH+ch*.55,L/2-.014,steel);
  if(packed){
   // The archived envelope has a flat top. Show packed contents inside the
   // illustrated cage up to that plane, leaving the corner posts exposed.
   carton('cage-content',0,0,W-4*inset,L-4*inset,PH,ch);
  }else carton('cage-content',0,0,W*.72,L*.70,PH,ch*.55);
  box('yellow-tag',W*.20,.13,.004,-W*.22,PH+ch*.72,L/2-.003,yellow);
 }else{
  const filled=p.id==='visual-wrap',bodyHeight=H-PH-(filled ? .00002 : .035);
  const bodyScale=filled ? .958 : .91;
  box('wrapped-cargo',W*bodyScale,bodyHeight,L*bodyScale,0,PH+bodyHeight/2,0,dark);
  const film=material('#74cdc4',.30),band=material('#c9f2ec',.42);
  box('film-envelope',W*.96,H-PH,L*.96,0,PH+(H-PH)/2,0,film);
  for(let i=0;i<(lod==='detail'?14:5);i++){const n=lod==='detail'?14:5;box('film-band',W*.965,.007,L*.965,0,PH+(H-PH)*(i+.5)/n,0,band)}
  box('folded-film-corner',W*.16,.006,L*.12,W*.33,H-.003,L*.33,film);box('shipping-label',W*.25,.17,.003,W*.18,PH+(H-PH)*.60,L*.485,white);
 }
 root.updateMatrixWorld(true);let disposed=false;
 return {root,getBounds:()=>new T.Box3().setFromObject(root),dispose(){if(disposed)return;disposed=true;parcel?.dispose();geos.forEach(g=>g.dispose());mats.forEach(m=>m.dispose());textures.forEach(t=>t.dispose());root.clear()}};
}
type UnitMesh=T.InstancedMesh<T.BufferGeometry,T.Material>;
type Batch={asset:ReturnType<typeof createLoadingUnitModel>;meshes:UnitMesh[];ids:string[]};
function batchProfile(profile:VisualProfile,lod:'detail'|'overview',capacity:number):Batch{
 const asset=createLoadingUnitModel(profile,lod),byMaterial=new Map<string,{mat:T.Material;deck:boolean;geos:T.BufferGeometry[]}>();
 for(const child of asset.root.children){
  const deck=!!child.userData.deck;
  child.traverse(node=>{
   if(!(node instanceof T.Mesh))return;
   const mat=node.material as T.Material,key=mat.uuid+deck;
   const part=byMaterial.get(key)??{mat,deck,geos:[]};
   const g=node.geometry.index?node.geometry.toNonIndexed():node.geometry.clone();g.applyMatrix4(node.matrixWorld);
   part.geos.push(g);byMaterial.set(key,part);
  });
 }
 const meshes:UnitMesh[]=[];
 for(const part of byMaterial.values()){
  const g=mergeGeometries(part.geos)!;part.geos.forEach(geo=>geo.dispose());
  const mesh=new T.InstancedMesh(g,part.mat,capacity);
  mesh.userData.deck=part.deck;mesh.frustumCulled=false;mesh.boundingSphere=new T.Sphere(new T.Vector3(),Infinity);
  mesh.instanceMatrix.setUsage(T.DynamicDrawUsage);mesh.castShadow=true;mesh.receiveShadow=true;meshes.push(mesh);
 }
 return {asset,meshes,ids:[]};
}
/** Scale the contents above the deck. Keep the fork pocket at an absolute physical height. */
function deckCorrection(pose:UnitPose,deck:boolean,out:T.Matrix4){
 out.identity();if(!pose.fixedDeck||pose.unit.profile.id==='declared-carton')return out;
 const e=pose.matrix.elements,sy=Math.hypot(e[4],e[5],e[6]),p=pose.unit.profile;
 const h=p.id==='visual-parcel-low'?.125:.15;
 const k=deck?1/sy:(sy*p.height_m-h)/((p.height_m-h)*sy);
 out.makeScale(1,k,1);
 if(!deck)out.elements[13]=h/sy-k*h;
 return out;
}
export class LoadingUnitInstances{
 readonly root=new T.Group();
 private batches=new Map<string,Batch>();
 private detail:ReturnType<typeof createLoadingUnitModel>|null=null;
 private detailKey='';
 private originals=new Map<T.Object3D,T.Matrix4>();
 private zero=new T.Matrix4().makeScale(0,0,0);
 private base=new T.Matrix4();private content=new T.Matrix4();private local=new T.Matrix4();
 update(poses:UnitPose[],selected='',near=false){
  const groups=new Map<string,UnitPose[]>();
  for(const pose of poses){
   const p=pose.unit.profile,key=[p.id,p.version,p.width_m,p.length_m,p.height_m,near].join(':');
   const list=groups.get(key)??[];list.push(pose);groups.set(key,list);
  }
  for(const batch of this.batches.values())for(const mesh of batch.meshes)mesh.count=0;
  for(const [key,items] of groups){
   let b=this.batches.get(key);
   if(b&&b.meshes[0].instanceMatrix.count<items.length){this.release(key);b=undefined}
   if(!b){
    b=batchProfile(items[0].unit.profile,near?'detail':'overview',2**Math.ceil(Math.log2(Math.max(16,items.length))));
    for(const mesh of b.meshes)this.root.add(mesh);this.batches.set(key,b);
   }
   for(const mesh of b.meshes){mesh.count=items.length;mesh.instanceMatrix.needsUpdate=true}
   b.ids.length=items.length;
   for(const [i,item] of items.entries()){
    b.ids[i]=item.id;
    deckCorrection(item,true,this.base).premultiply(item.matrix);
    deckCorrection(item,false,this.content).premultiply(item.matrix);
    for(const mesh of b.meshes)mesh.setMatrixAt(i,item.id===selected?this.zero:mesh.userData.deck?this.base:this.content);
   }
  }
  const chosen=selected?poses.find(p=>p.id===selected):undefined;
  const key=chosen?JSON.stringify(chosen.unit.profile):'';
  if(key!==this.detailKey){
   this.detail?.root.removeFromParent();this.detail?.dispose();this.detail=null;this.originals.clear();this.detailKey=key;
   if(chosen){
    this.detail=createLoadingUnitModel(chosen.unit.profile);this.detail.root.matrixAutoUpdate=false;
    for(const ch of this.detail.root.children){ch.updateMatrix();ch.matrixAutoUpdate=false;this.originals.set(ch,ch.matrix.clone())}
    this.root.add(this.detail.root);
   }
  }
  if(chosen&&this.detail){
   this.detail.root.userData.unitId=chosen.id;this.detail.root.matrix.copy(chosen.matrix);this.detail.root.matrixWorldNeedsUpdate=true;
   for(const [ch,original] of this.originals){ch.matrix.multiplyMatrices(deckCorrection(chosen,!!ch.userData.deck,this.local),original);ch.matrixWorldNeedsUpdate=true}
  }
 }
 pick(ray:T.Raycaster){return this.hit(ray)?.id??null}
 hit(ray:T.Raycaster){
  if(!this.root.visible)return null;
  for(const hit of ray.intersectObject(this.root,true)){
   for(let node:T.Object3D|null=hit.object;node;node=node.parent)if(node.userData.unitId)return {id:node.userData.unitId as string,distance:hit.distance};
   if(hit.instanceId!=null)for(const b of this.batches.values())if(b.meshes.includes(hit.object as UnitMesh))return {id:b.ids[hit.instanceId],distance:hit.distance};
  }
  return null;
 }
 private release(key:string){const b=this.batches.get(key)!;for(const mesh of b.meshes){mesh.removeFromParent();mesh.geometry.dispose();mesh.dispose()}b.asset.dispose();this.batches.delete(key)}
 dispose(){for(const key of [...this.batches.keys()])this.release(key);this.detail?.dispose();this.detail=null;this.detailKey='';this.originals.clear();this.root.clear()}
}
