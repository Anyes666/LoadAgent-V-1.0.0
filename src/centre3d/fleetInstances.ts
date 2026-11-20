import * as T from 'three';

type Entry={root:T.Group;parts:T.Mesh[]};
type FleetType={entries:Entry[];batches:T.InstancedMesh[];capacity:number};
/** Render identical articulated equipment together while retaining individual world poses for picking. */
export class FleetInstances{
 readonly root=new T.Group();
 private types=new Map<string,FleetType>();
 add(key:string,root:T.Group){
  const family=this.types.get(key)??{entries:[],batches:[],capacity:0};
  const parts:T.Mesh[]=[];root.traverseVisible(o=>{if(o instanceof T.Mesh)parts.push(o)});
  family.entries.push({root,parts});this.types.set(key,family);
 }
 update(camera:T.Camera){
  for(const family of this.types.values()){
   const visible=family.entries.filter(e=>e.root.visible);
   if(!visible.length){for(const mesh of family.batches)mesh.count=0;continue}
   // Preserve back-to-front blending for repeated glass and contact shadows.
   visible.sort((a,b)=>b.root.position.distanceToSquared(camera.position)-a.root.position.distanceToSquared(camera.position));
   if(visible.length>family.capacity){
    this.free(family);family.capacity=2**Math.ceil(Math.log2(Math.max(8,visible.length)));
    for(const part of visible[0].parts){
     const batch=new T.InstancedMesh(part.geometry,part.material,family.capacity);
     batch.castShadow=part.castShadow;batch.receiveShadow=part.receiveShadow;batch.renderOrder=part.renderOrder;
     batch.frustumCulled=false;batch.instanceMatrix.setUsage(T.DynamicDrawUsage);
     family.batches.push(batch);this.root.add(batch);
    }
   }
   for(const [i,entry] of visible.entries()){
    entry.root.updateMatrixWorld(true);
    for(let j=0;j<entry.parts.length;j++)family.batches[j].setMatrixAt(i,entry.parts[j].matrixWorld);
   }
   for(const batch of family.batches){batch.count=visible.length;batch.instanceMatrix.needsUpdate=true}
  }
 }
 private free(family:FleetType){for(const batch of family.batches){batch.removeFromParent();batch.dispose()}family.batches.length=0}
 clear(){for(const f of this.types.values())this.free(f);this.types.clear()}
}

