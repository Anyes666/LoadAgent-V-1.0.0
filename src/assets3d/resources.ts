import * as T from 'three';
import {RoundedBoxGeometry} from 'three/addons/geometries/RoundedBoxGeometry.js';
type Resource=T.BufferGeometry|T.Material|T.Texture;

/** Three r185 keeps a sprite quad and the physical lighting lookup alive across
 * WebGL renderers. Dispose their GPU bindings when closing a warehouse view.
 * Their CPU data remains available to any other view on its next draw. */
export function releaseWarehouseRenderBindings(renderer:T.WebGLRenderer,scene:T.Scene){
 let lightingLookup:T.Texture|undefined;
 const spriteGeometries=new Set<T.BufferGeometry>();
 scene.traverse(object=>{
  if(object instanceof T.Sprite)spriteGeometries.add(object.geometry);
  if(lightingLookup||!(object instanceof T.Mesh))return;
  const materials=Array.isArray(object.material)?object.material:[object.material];
  for(const material of materials){
   if(!renderer.properties.has(material))continue;
   const properties=renderer.properties.get(material) as {uniforms?:{dfgLUT?:{value?:T.Texture}}};
   const texture=properties.uniforms?.dfgLUT?.value;
   if(texture?.name==='DFG_LUT'){lightingLookup=texture;break}
  }
 });
 for(const geometry of spriteGeometries)geometry.dispose();
 lightingLookup?.dispose();
}
/** Per-library pool: each asset owns references, never another asset's lifetime. */
export class AssetPool{
 private entries=new Map<string,{resource:Resource;refs:number}>();
 private released=0;
 acquire<R extends Resource>(key:string,make:()=>R):R{let entry=this.entries.get(key);if(!entry){entry={resource:make(),refs:0};this.entries.set(key,entry)}entry.refs++;return entry.resource as R}
 release(key:string){const entry=this.entries.get(key);if(!entry)return;if(--entry.refs===0){entry.resource.dispose();this.entries.delete(key);this.released++}}
 stats(){return {resources:this.entries.size,references:[...this.entries.values()].reduce((n,e)=>n+e.refs,0),disposed:this.released}}
}
export class AssetScope{
 private held=new Map<string,Resource>();private closed=false;
 readonly pool:AssetPool;
 constructor(pool:AssetPool){this.pool=pool}
 get<R extends Resource>(key:string,make:()=>R):R{if(this.closed)throw Error('模型资源已释放');if(!this.held.has(key))this.held.set(key,this.pool.acquire(key,make));return this.held.get(key) as R}
 dispose(){if(this.closed)return;this.closed=true;for(const key of this.held.keys())this.pool.release(key);this.held.clear()}
}
/** Adapted from smart-crossdock kit; resources are owned instead of global caches. */
export function kit(scope:AssetScope){
 const box=(w:number,h:number,d:number)=>scope.get(`g:box:${w}:${h}:${d}`,()=>new T.BoxGeometry(w,h,d));
 const rounded=(w:number,h:number,d:number,r=.04)=>scope.get(`g:round:${w}:${h}:${d}:${r}`,()=>new RoundedBoxGeometry(w,h,d,2,r));
 const cyl=(r:number,h:number,segments=16)=>scope.get(`g:cyl:${r}:${h}:${segments}`,()=>new T.CylinderGeometry(r,r,h,segments));
 const mat=(name:string,color:number,options:T.MeshStandardMaterialParameters={})=>scope.get('m:'+name+':'+color+':'+JSON.stringify(Object.fromEntries(Object.entries(options).map(([k,v])=>[k,v&&typeof v==='object'&&'uuid' in v?v.uuid:v]))),()=>{
  const m=new T.MeshStandardMaterial({color,roughness:.68,metalness:.15,...options});
  m.envMapIntensity=(options.metalness??.15)>.3?1:.7;return m;
 });
 /** 车厢瓦楞板：用贴图而不是上百个凸条 Mesh，避免每辆车增加几十次 draw call。
  * Node 测试环境没有 document，自动降级为纯色材质。 */
 const corrugated=(name:string,color:number,repeat=8)=>scope.get(`m:corrugated:${name}:${color}:${repeat}`,()=>{
  const m=new T.MeshStandardMaterial({color,roughness:.55,metalness:.25});m.envMapIntensity=.8;
  if(typeof document!=='undefined'){
   const canvas=document.createElement('canvas');canvas.width=128;canvas.height=32;const c=canvas.getContext('2d')!;
   c.fillStyle='#ffffff';c.fillRect(0,0,128,32);
   for(let x=0;x<128;x+=16){c.fillStyle='#d8dde1';c.fillRect(x,0,3,32);c.fillStyle='#f4f7f9';c.fillRect(x+5,0,4,32);c.fillStyle='#b9c2c9';c.fillRect(x+12,0,2,32)}
   const tex=new T.CanvasTexture(canvas);tex.colorSpace=T.SRGBColorSpace;tex.wrapS=tex.wrapT=T.RepeatWrapping;tex.repeat.set(repeat,1);tex.anisotropy=4;m.map=tex;m.addEventListener('dispose',()=>tex.dispose());
  }
  return m;
 });
 const M={frame:mat('frame',0x39434f,{metalness:.55}),steel:mat('steel',0x7d8994,{metalness:.72}),silver:mat('silver',0xb9c3cc,{metalness:.82}),dark:mat('dark',0x232b34),black:mat('black',0x141a20),orange:mat('orange',0xd9661d),white:mat('white',0xe9edf1),blue:mat('blue',0x2f4f6e),yellow:mat('yellow',0xeab52a),rubber:mat('rubber',0x1e242a,{roughness:.96}),glass:mat('glass',0x86b0d0,{transparent:true,opacity:.5}),light:mat('light',0xf2f6f8,{emissive:0x9fb6c4,emissiveIntensity:.25,roughness:.35}),red:mat('red',0xa93226,{roughness:.5})};
 const group=(parent:T.Object3D|null,name:string)=>{const g=new T.Group();g.name=name;parent?.add(g);return g};
 const put=(parent:T.Object3D,geometry:T.BufferGeometry,material:T.Material,x=0,y=0,z=0,name='')=>{const mesh=new T.Mesh(geometry,material);mesh.position.set(x,y,z);mesh.name=name;mesh.castShadow=true;mesh.receiveShadow=true;parent.add(mesh);return mesh};
 const beam=(parent:T.Object3D,a:T.Vector3,b:T.Vector3,width:number,material:T.Material)=>{const mesh=put(parent,box(width,a.distanceTo(b),width),material);mesh.position.copy(a).add(b).multiplyScalar(.5);mesh.quaternion.setFromUnitVectors(new T.Vector3(0,1,0),b.clone().sub(a).normalize());return mesh};
 /** 充气轮胎 + 轮毂盖 + 螺栓 + 胎面。签名与旧版一致，所有车轮共用同一套几何缓存。 */
 const wheel=(parent:T.Object3D,x:number,y:number,z:number,r:number,width=.22)=>{
  const g=group(parent,'wheel');g.position.set(x,y,z);
  put(g,cyl(r,width,24),M.rubber).rotation.z=Math.PI/2;
  for(const side of [-1,1]){
   put(g,cyl(r*.86,width*.16,24),M.rubber,side*width*.46,0,0).rotation.z=Math.PI/2;
   put(g,cyl(r*.56,width*.2,20),M.silver,side*width*.52,0,0).rotation.z=Math.PI/2;
   put(g,cyl(r*.24,width*.24,16),M.steel,side*width*.6,0,0).rotation.z=Math.PI/2;
   for(let i=0;i<6;i++){const a=i*Math.PI/3;put(g,cyl(r*.055,width*.26,6),M.dark,side*width*.6,Math.sin(a)*r*.4,Math.cos(a)*r*.4).rotation.z=Math.PI/2}
  }
  for(let i=0;i<12;i++){const a=i*Math.PI/6;put(g,box(width*.96,.02,r*.14),M.black,0,Math.sin(a)*r*.97,Math.cos(a)*r*.97).rotation.x=-a}
  return g;
 };
 return {box,rounded,cyl,mat,corrugated,M,group,put,beam,wheel};
}
