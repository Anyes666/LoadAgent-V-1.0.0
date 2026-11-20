import * as T from 'three';
import type {Selection} from '../WarehouseScene';

export class OperationMarkers{
 private geometry=new T.RingGeometry(.82,1,32).rotateX(-Math.PI/2);
 private material=new T.MeshBasicMaterial({color:0xffffff,side:T.DoubleSide,toneMapped:false,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-1});
 private mesh:T.InstancedMesh;private transform=new T.Object3D();private targets:Selection[]=[];
 private blue=new T.Color('#197ddb');private amber=new T.Color('#e59124');
 private tags:{sprite:T.Sprite;target:Selection|null}[]=[];
 constructor(private parent:T.Scene){this.mesh=this.allocate(16);this.tags=[this.badge('所选线路','#125282'),this.badge('作业关注','#985713')]}
 private badge(label:string,background:string){const canvas=document.createElement('canvas');canvas.width=256;canvas.height=72;const ctx=canvas.getContext('2d')!;ctx.fillStyle=background;ctx.fillRect(0,0,256,64);ctx.beginPath();ctx.moveTo(118,64);ctx.lineTo(128,72);ctx.lineTo(138,64);ctx.fill();ctx.font='bold 34px Microsoft YaHei,sans-serif';ctx.textAlign='center';ctx.fillStyle='white';ctx.fillText(label,128,46);const map=new T.CanvasTexture(canvas);map.colorSpace=T.SRGBColorSpace;const sprite=new T.Sprite(new T.SpriteMaterial({map,depthTest:false,depthWrite:false,toneMapped:false}));sprite.renderOrder=5;sprite.center.set(.5,0);sprite.scale.set(8,2.25,1);sprite.visible=false;this.parent.add(sprite);return {sprite,target:null}}

 private allocate(capacity:number){const mesh=new T.InstancedMesh(this.geometry,this.material,capacity);mesh.frustumCulled=false;mesh.count=0;mesh.instanceMatrix.setUsage(T.DynamicDrawUsage);this.parent.add(mesh);return mesh}
 begin(capacity:number){if(capacity>this.mesh.instanceMatrix.count){this.mesh.removeFromParent();this.mesh.dispose();this.mesh=this.allocate(2**Math.ceil(Math.log2(capacity)))}this.targets.length=0;this.mesh.count=0;for(const tag of this.tags){tag.target=null;tag.sprite.visible=false}}
 add(x:number,y:number,z:number,rx:number,rz:number,target:Selection,attention:boolean){const index=this.mesh.count++;this.transform.position.set(x,y,z);this.transform.scale.set(rx,1,rz);this.transform.updateMatrix();this.mesh.setMatrixAt(index,this.transform.matrix);this.mesh.setColorAt(index,attention?this.amber:this.blue);this.targets.push(target);const tag=this.tags[Number(attention)];if(!tag.target){tag.target=target;tag.sprite.visible=true;tag.sprite.position.set(x,y+1.3,z)}}
 finish(){this.mesh.visible=this.mesh.count>0;if(this.mesh.visible){this.mesh.instanceMatrix.needsUpdate=true;if(this.mesh.instanceColor)this.mesh.instanceColor.needsUpdate=true;this.mesh.boundingSphere=null}}
 pick(ray:T.Raycaster){if(!this.mesh.visible)return null;for(const tag of this.tags){if(tag.target&&tag.sprite.visible){const hit=ray.intersectObject(tag.sprite)[0];if(hit)return {selection:tag.target,distance:hit.distance}}}const hit=ray.intersectObject(this.mesh)[0];return hit?.instanceId!=null?{selection:this.targets[hit.instanceId],distance:hit.distance}:null}
 dispose(){for(const tag of this.tags){tag.sprite.removeFromParent();tag.sprite.material.map?.dispose();tag.sprite.material.dispose()}this.mesh.removeFromParent();this.mesh.dispose();this.geometry.dispose();this.material.dispose()}
}
