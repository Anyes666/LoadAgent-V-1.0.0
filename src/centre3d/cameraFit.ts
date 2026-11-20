import * as T from 'three';

/** Fit every box corner into the view, including deep boxes and narrow canvases. */
export function fitCameraPosition(box:T.Box3,target:T.Vector3,direction:T.Vector3,fov:number,aspect:number):T.Vector3{
 const forward=direction.clone().normalize();
 const right=new T.Vector3().crossVectors(new T.Vector3(0,1,0),forward).normalize();
 const up=new T.Vector3().crossVectors(forward,right).normalize();
 const tanV=Math.tan(T.MathUtils.degToRad(fov)/2),tanH=tanV*aspect;
 let distance=5;
 for(const x of [box.min.x,box.max.x])for(const y of [box.min.y,box.max.y])for(const z of [box.min.z,box.max.z]){
  const relative=new T.Vector3(x,y,z).sub(target),depth=relative.dot(forward);
  distance=Math.max(distance,depth+Math.abs(relative.dot(right))/tanH,depth+Math.abs(relative.dot(up))/tanV);
 }
 return target.clone().addScaledVector(forward,distance*1.10);
}

/** Frame the operating area inside the unoccluded canvas, with its projected centre aligned. */
export function fitOperatingArea(box:T.Box3,direction:T.Vector3,fov:number,width:number,height:number){
 const left=Math.min(16,width*.035),right=left,top=Math.min(16,height*.035),bottom=top;
 const usableW=width-left-right,usableH=height-top-bottom,tanV=Math.tan(T.MathUtils.degToRad(fov)/2),tanH=tanV*width/height;
 const centre=box.getCenter(new T.Vector3()),forward=direction.clone().normalize(),rightAxis=new T.Vector3().crossVectors(new T.Vector3(0,1,0),forward).normalize(),up=new T.Vector3().crossVectors(forward,rightAxis).normalize();
 const camera=new T.PerspectiveCamera(fov,width/height,.5,550),desired=new T.Vector2((left-right)/width,(bottom-top)/height);
 const corners:T.Vector3[]=[];for(const x of [box.min.x,box.max.x])for(const y of [box.min.y,box.max.y])for(const z of [box.min.z,box.max.z])corners.push(new T.Vector3(x,y,z));
 function project(distance:number){
  const target=centre.clone(),position=centre.clone().addScaledVector(forward,distance);
  const bounds=()=>{camera.position.copy(position);camera.lookAt(target);camera.updateMatrixWorld(true);const ps=corners.map(v=>v.clone().project(camera));return {minX:Math.min(...ps.map(p=>p.x)),maxX:Math.max(...ps.map(p=>p.x)),minY:Math.min(...ps.map(p=>p.y)),maxY:Math.max(...ps.map(p=>p.y)),depthOK:ps.every(p=>p.z>-1&&p.z<1)}};
  for(let i=0;i<7;i++){const b=bounds(),dx=(b.minX+b.maxX)/2-desired.x,dy=(b.minY+b.maxY)/2-desired.y;if(Math.abs(dx)<.0001&&Math.abs(dy)<.0001)break;const shift=rightAxis.clone().multiplyScalar(dx*distance*tanH).addScaledVector(up,dy*distance*tanV);position.add(shift);target.add(shift)}
  const b=bounds(),fits=b.depthOK&&b.minX>=-1+2*left/width&&b.maxX<=1-2*right/width&&b.minY>=-1+2*bottom/height&&b.maxY<=1-2*top/height;
  return {position,target,fits};
 }
 const safeFov=T.MathUtils.radToDeg(2*Math.atan(tanV*usableH/height));
 let high=fitCameraPosition(box,centre,direction,safeFov,usableW/usableH).distanceTo(centre),low=Math.max(...corners.map(v=>v.clone().sub(centre).dot(forward)))+.6;
 while(!project(high).fits&&high<500)high*=1.1;
 for(let i=0;i<24;i++){const middle=(low+high)/2;if(project(middle).fits)high=middle;else low=middle}
 const result=project(high*1.055);return {position:result.position,target:result.target,insets:{left,right,top,bottom}};
}
