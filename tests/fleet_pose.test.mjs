import test from 'node:test';
import assert from 'node:assert/strict';
import * as Three from 'three';
import {loadTS} from './asset_loader.mjs';
const {FleetInstances}=await import(await loadTS(new URL('../src/centre3d/fleetInstances.ts',import.meta.url)));
test('cargo anchor lookup does not leave the rendered chassis behind',()=>{
 const fleet=new FleetInstances(),root=new Three.Group(),body=new Three.Mesh(new Three.BoxGeometry(),new Three.MeshBasicMaterial()),joint=new Three.Group(),mount=new Three.Object3D(),camera=new Three.PerspectiveCamera();
 root.add(body,joint);joint.add(mount);root.traverse(part=>{part.updateMatrix();part.matrixAutoUpdate=false});fleet.add('forklift',root);
 for(const distance of [0,4,12,22,2]){
  root.position.x=distance;root.updateMatrix();root.updateWorldMatrix(false,false);root.updateMatrix();joint.worldToLocal(new Three.Vector3());fleet.update(camera);
  const drawn=new Three.Matrix4();fleet.root.children[0].getMatrixAt(0,drawn);assert.equal(drawn.elements[12],distance);
 }
 fleet.clear();body.geometry.dispose();body.material.dispose();
});
