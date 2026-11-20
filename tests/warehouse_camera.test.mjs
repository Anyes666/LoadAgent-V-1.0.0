import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {loadTS} from './asset_loader.mjs';
const {fitOperatingArea}=await import(await loadTS(new URL('../src/centre3d/cameraFit.ts',import.meta.url)));
test('warehouse corners fit the unobstructed canvas and stay visually centred across viewports',()=>{
 const box=new T.Box3(new T.Vector3(-44,0,-29),new T.Vector3(59,8.3,29));
 for(const [w,h] of [[1640,840],[1160,650],[620,500],[440,400],[1920,1080]])for(const direction of [new T.Vector3(1.05,1.1,1.15),new T.Vector3(0,1,.001)]){
  const f=fitOperatingArea(box,direction,38,w,h),camera=new T.PerspectiveCamera(38,w/h,.5,550);camera.position.copy(f.position);camera.lookAt(f.target);camera.updateMatrixWorld(true);const points=[];
  for(const x of [box.min.x,box.max.x])for(const y of [box.min.y,box.max.y])for(const z of [box.min.z,box.max.z]){
   const p=new T.Vector3(x,y,z).project(camera),px=(p.x+1)*w/2,py=(1-p.y)*h/2;points.push([px,py]);assert.ok(px>=f.insets.left-1&&px<=w-f.insets.right+1&&py>=f.insets.top-1&&py<=h-f.insets.bottom+1,`corner occluded at ${w}x${h}`);
  }
  assert.equal(f.insets.top,f.insets.bottom);assert.equal(f.insets.left,f.insets.right);
  const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);assert.ok(Math.abs((Math.min(...xs)+Math.max(...xs))/2-w/2)<w*.01);assert.ok(Math.abs((Math.min(...ys)+Math.max(...ys))/2-(h+f.insets.top-f.insets.bottom)/2)<h*.01);
  assert.ok(Math.max((Math.max(...xs)-Math.min(...xs))/(w-f.insets.left-f.insets.right),(Math.max(...ys)-Math.min(...ys))/(h-f.insets.top-f.insets.bottom))>.88,'operating area is unnecessarily small');
 }
});
