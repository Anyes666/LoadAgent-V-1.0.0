import type {VehicleLoad} from './loadingTypes';

export function loadingCapacity(vehicle:VehicleLoad['vehicle']|undefined){
 const declared=vehicle?.declared_max_volume??vehicle?.max_volume??null;
 const dims=vehicle?.inner_m;
 const geometry=vehicle?.geometry_volume??(dims?.length===3&&dims.every(n=>Number.isFinite(n)&&n>0)?dims.reduce((a,b)=>a*b,1):null);
 const effective=vehicle?.effective_volume??(declared!=null&&geometry!=null?Math.min(declared,geometry):null);
 return {declared,geometry,effective};
}
