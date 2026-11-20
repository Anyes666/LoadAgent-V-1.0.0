import * as T from 'three';
import {LoadingUnitInstances,type UnitPose,type VisualProfile} from '../assets3d/loadingUnitModels';
import {packagingIndex} from '../assets3d/replayPackaging';
import {instancedContactShadow} from './contactShadow';
import type {ReplayPiece} from './replay';
import type {Model} from '../warehouseState';
import type {Selection} from '../WarehouseScene';

export class ReplayCargo {
  readonly root=new T.Group();
  private packages=new LoadingUnitInstances();
  private geo=new T.BoxGeometry();
  private mat=new T.MeshStandardMaterial({color:0xffffff,roughness:.85});
  private boxes:T.InstancedMesh|null=null;
  private shadows:T.InstancedMesh|null=null;
  private fourLane=false;
  private profile=new Map<string,VisualProfile>();
  private ids=new Map<string,ReplayPiece>();
  private boxIds:ReplayPiece[]=[];
  private bounds=new Map<string,T.Matrix4>();
  private records=new Map<string,string>();
  private matrices:T.Matrix4[]=[];
  private envelopes:T.Matrix4[]=[];
  private transform=new T.Object3D();

  constructor(){this.root.add(this.packages.root)}
  bind(model:Model|null){
    this.fourLane=model?.scope==='FOUR_LANE_EXPERIMENT';
    this.profile=model?packagingIndex(model):new Map();this.root.visible=!!model;
    this.ids.clear();this.bounds.clear();this.records.clear();this.boxIds=[];
    if(this.boxes)this.boxes.count=0;
    if(this.shadows)this.shadows.count=0;
    this.packages.dispose();this.envelopes.length=0;this.matrices.length=0;
  }
  private capacity(count:number){
    const capacity=2**Math.ceil(Math.log2(Math.max(16,count)));
    if(this.boxes && this.boxes.instanceMatrix.count>=count)return;
    this.boxes?.removeFromParent();this.boxes?.dispose();
    if(this.shadows){this.shadows.removeFromParent();this.shadows.dispose();this.shadows.geometry.dispose();(this.shadows.material as T.Material).dispose()}
    this.boxes=new T.InstancedMesh(this.geo,this.mat,capacity);
    this.boxes.castShadow=true;this.boxes.receiveShadow=true;this.boxes.frustumCulled=false;
    this.boxes.boundingSphere=new T.Sphere(new T.Vector3(),Infinity);
    this.boxes.instanceMatrix.setUsage(T.DynamicDrawUsage);this.root.add(this.boxes);
    this.shadows=instancedContactShadow(capacity,.42);if(this.shadows)this.root.add(this.shadows);
  }
  update(pieces:ReplayPiece[],vehicles:Map<string,T.Object3D>,colour:(id:string)=>T.Color,selected:Selection|null|undefined,near:boolean){
    this.capacity(pieces.length);
    const poses:UnitPose[]=[],d=this.transform;
    this.ids.clear();this.boxIds.length=0;this.bounds.clear();this.records.clear();
    const boxes=this.boxes!;
    for(let i=0;i<pieces.length;i++){
      const piece=pieces[i],id=piece.id,[x,y,z]=piece.position,[w,h,l]=piece.size;
      const parent=piece.local&&piece.vehicleId?vehicles.get('vehicle:'+piece.vehicleId)?.matrixWorld:undefined;
      const yaw=piece.yaw??0;
      d.rotation.set(0,yaw,0);d.position.set(x,y+h/2,z);d.scale.set(w,h,l);d.updateMatrix();
      const envelope=this.envelopes[i]??(this.envelopes[i]=new T.Matrix4());
      envelope.copy(d.matrix);if(parent)envelope.premultiply(parent);this.bounds.set(id,envelope);
      this.ids.set(id,piece);if(!this.records.has(piece.cargoId))this.records.set(piece.cargoId,id);
      const p=this.profile.get(piece.physicalId??'')??this.profile.get(piece.cargoId);
      if(p){
        const swap=this.fourLane||Math.abs(Math.log(w/l)-Math.log(p.length_m/p.width_m))<Math.abs(Math.log(w/l)-Math.log(p.width_m/p.length_m));
        d.position.set(x,y,z);d.rotation.y=yaw+(swap?Math.PI/2:0);
        d.scale.set((swap?l:w)/p.width_m,h/p.height_m,(swap?w:l)/p.length_m);d.updateMatrix();
        const matrix=this.matrices[i]??(this.matrices[i]=new T.Matrix4());matrix.copy(d.matrix);if(parent)matrix.premultiply(parent);
        poses.push({id,unit:{profile:p},matrix,fixedDeck:this.fourLane&&h>.15});
      }else{
        const j=this.boxIds.length;this.boxIds.push(piece);boxes.setMatrixAt(j,envelope);boxes.setColorAt(j,colour(piece.cargoId));
      }
      if(this.shadows){
        d.position.set(x,y+.012,z);d.rotation.y=yaw;d.scale.set(w*1.3,1,l*1.3);d.updateMatrix();
        if(parent)d.matrix.premultiply(parent);this.shadows.setMatrixAt(i,d.matrix);
      }
    }
    boxes.count=this.boxIds.length;boxes.instanceMatrix.needsUpdate=true;if(boxes.instanceColor)boxes.instanceColor.needsUpdate=true;
    if(this.shadows){this.shadows.count=pieces.length;this.shadows.instanceMatrix.needsUpdate=true}
    const chosen=selected?.kind==='cargo'?(selected.physicalId??this.records.get(selected.id)):undefined;
    this.packages.update(poses,chosen,near);
  }
  probe(camera:T.Camera,width:number,height:number){
    return Array.from(this.ids.values(),p=>{
      const mat=this.bounds.get(p.id)!;
      const centre=new T.Vector3().setFromMatrixPosition(mat);
      const screen=centre.clone().project(camera);
      const profile=this.profile.get(p.physicalId??'')??this.profile.get(p.cargoId);
      return {id:p.id,order:p.cargoId,kind:profile?.kind??'generic',centre:centre.toArray(),size:p.size,
        vehicle:p.vehicleId,local:p.local??false,pixel:[(screen.x+1)*width/2,(1-screen.y)*height/2]};
    });
  }
  eachVisible(visit:(piece:ReplayPiece,matrix:T.Matrix4)=>void){for(const [id,piece] of this.ids){const matrix=this.bounds.get(id);if(matrix)visit(piece,matrix)}}
  box(selection:Selection){
    const key=selection.physicalId??this.records.get(selection.id);const matrix=key&&this.bounds.get(key);
    return matrix?new T.Box3(new T.Vector3(-.5,-.5,-.5),new T.Vector3(.5,.5,.5)).applyMatrix4(matrix):null;
  }
  pick(ray:T.Raycaster){
    if(!this.root.visible)return null;
    const packaged=this.packages.hit(ray);
    const box=this.boxes?.count?ray.intersectObject(this.boxes)[0]:undefined;
    let piece=packaged?this.ids.get(packaged.id):undefined,distance=packaged?.distance??Infinity;
    if(box?.instanceId!==undefined&&box.distance<distance){piece=this.boxIds[box.instanceId];distance=box.distance}
    return piece?{selection:{kind:'cargo',id:piece.cargoId,physicalId:piece.physicalId} as Selection,distance}:null;
  }
  dispose(){
    this.packages.dispose();this.boxes?.dispose();this.geo.dispose();this.mat.dispose();if(this.shadows){this.shadows.dispose();this.shadows.geometry.dispose();(this.shadows.material as T.Material).dispose()}this.root.clear();
  }
}

