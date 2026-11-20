import * as T from 'three';
import {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';

/** Combine rigid, opaque mesh parts in the coordinate system of their moving joint.
 * Keep articulated joints, array materials, and transparent surfaces independent. */
export function batchRigidParts(root:T.Object3D, joints:ReadonlySet<string>, owned:T.BufferGeometry[]) {
  root.updateWorldMatrix(true,true);
  const inverse=new T.Matrix4().copy(root.matrixWorld).invert();
  const buckets=new Map<string,T.Mesh<T.BufferGeometry,T.Material>[]>();
  function collect(node:T.Object3D) {
    if(!node.visible)return;
    if(node!==root && joints.has(node.name)){
      if(!(node instanceof T.Mesh))batchRigidParts(node,joints,owned);
      return;
    }
    if(node instanceof T.Mesh && !Array.isArray(node.material) && !node.material.transparent && !(node instanceof T.InstancedMesh)){
      const key=[node.material.uuid,node.castShadow,node.receiveShadow,node.renderOrder].join(':');
      const list=buckets.get(key)??[];list.push(node);buckets.set(key,list);
    }
    for(const child of node.children)collect(child);
  }
  collect(root);
  for(const parts of buckets.values()){
    if(parts.length<2)continue;
    const geometries=parts.map(mesh=>{
      const geometry=mesh.geometry.index?mesh.geometry.toNonIndexed():mesh.geometry.clone();
      geometry.clearGroups();
      geometry.applyMatrix4(new T.Matrix4().multiplyMatrices(inverse,mesh.matrixWorld));
      return geometry;
    });
    const geometry=mergeGeometries(geometries);
    geometries.forEach(g=>g.dispose());
    if(!geometry)continue;
    const first=parts[0],mesh=new T.Mesh(geometry,first.material);
    mesh.castShadow=first.castShadow;mesh.receiveShadow=first.receiveShadow;mesh.renderOrder=first.renderOrder;
    root.add(mesh);owned.push(geometry);
    for(const part of parts)part.removeFromParent();
  }
}

