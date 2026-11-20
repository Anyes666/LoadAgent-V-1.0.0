import {finite,positive} from './contract';
import type {Vec3} from './contract';
export interface FinalPlacement{x:number;y:number;z:number;dim_x:number;dim_y:number;dim_z:number;orientation?:number}
/** Placement is already oriented. Returned position is cargo BOTTOM centre. */
export function placementToCargoPose(p:FinalPlacement,v:{innerLength:number;innerWidth:number;innerHeight:number}){
 for(const k of ['innerLength','innerWidth','innerHeight'] as const)positive(v[k],k);
 for(const k of ['x','y','z'] as const)if(finite(p[k],k)<0)throw Error('Placement坐标不能为负');
 for(const k of ['dim_x','dim_y','dim_z'] as const)positive(p[k],k);
 if(p.orientation!==undefined&&(!Number.isInteger(p.orientation)||p.orientation<0||p.orientation>5))throw Error('朝向编号无效');
 if(p.x+p.dim_x>v.innerLength*100+1e-6||p.y+p.dim_y>v.innerWidth*100+1e-6||p.z+p.dim_z>v.innerHeight*100+1e-6)throw Error('Placement超出车厢');
 return {position:[(p.y+p.dim_y/2)/100-v.innerWidth/2,p.z/100,(p.x+p.dim_x/2)/100] as Vec3,
  size:[p.dim_y/100,p.dim_z/100,p.dim_x/100] as Vec3};
}
/** Only for pure checks. Scene integration uses Object3D.localToWorld once. */
export function localToWorldXZ(p:Vec3,origin:Vec3,heading:number):Vec3{
 finite(heading,'heading');[...p,...origin].forEach(n=>finite(n,'坐标'));
 const c=Math.cos(heading),s=Math.sin(heading);
 return [origin[0]+p[0]*c+p[2]*s,origin[1]+p[1],origin[2]-p[0]*s+p[2]*c];
}
