import type {Cargo,Model} from '../warehouseState';
import type {VisualProfile} from './loadingUnitModels';

const prototypes:VisualProfile[]=[
  {id:'visual-parcel',kind:'parcel',width_m:.55,length_m:.65,height_m:.55},
  {id:'visual-pallet',kind:'standard-pallet',width_m:1.2,length_m:1,height_m:.9},
  {id:'visual-cage',kind:'cage-pallet',width_m:1,length_m:.8,height_m:1},
  {id:'visual-wrap',kind:'wrapped-pallet',width_m:1.2,length_m:1,height_m:1.2},
];
export type PackagingKind=VisualProfile['kind'];
export const hasDeclaredDimensions=(contract?:string)=>contract==='competition-orders-v2'||contract==='competition-orders-v3';
const declaredCarton:VisualProfile={...prototypes[0],id:'declared-carton'};
export function declaredProfile(kind:PackagingKind){
  return kind==='parcel'?declaredCarton:prototypes.find(profile=>profile.kind===kind);
}
const lowParcel:VisualProfile={...prototypes[0],id:'visual-parcel-low'};
function distance(a:number,b:number){return Math.log(a/b)**2}
export function inferredProfile(size:NonNullable<Cargo['inbound_pieces']>[number]['size']){
  const [length,width,height]=size;
  if(!size.every(n=>Number.isFinite(n)&&n>0))return undefined;
  const score=(p:VisualProfile)=>distance(height,p.height_m)+Math.min(
    distance(length,p.length_m)+distance(width,p.width_m),
    distance(length,p.width_m)+distance(width,p.length_m));
  const chosen=prototypes.reduce((best,p)=>score(p)<score(best)?p:best);
  return chosen.kind==='parcel'&&Math.max(length,width,height)<=.55?lowParcel:chosen;
}
export const packagingLabel={parcel:'纸箱','standard-pallet':'托盘箱货','cage-pallet':'笼式托盘','wrapped-pallet':'缠膜托盘'};
export function placementProfile(row:{packaging_kind?:PackagingKind|null;unload_seq?:number;loading_unit?:{profile:VisualProfile};source_dimensions:(number|null)[]},allowInference:boolean){
 if(row.packaging_kind)return declaredProfile(row.packaging_kind);
 if(row.loading_unit)return row.loading_unit.profile;
 if(row.unload_seq!=null)return undefined; // The explicit manifest describes the outer shape only.
 const size=row.source_dimensions;if(!allowInference||size.length!==3||!size.every(n=>typeof n==='number'&&Number.isFinite(n)&&n>0))return undefined;
 return inferredProfile(size as [number,number,number]);
}
export function packagingIndex(model:Model){
  const result=new Map<string,VisualProfile>();
  for(const c of model.cargo){
    if(c.loading_unit){result.set(c.id,c.loading_unit.profile);continue}
    if(model.scope!=='FOUR_LANE_EXPERIMENT')continue;
    for(const piece of c.inbound_pieces??[]){
      const profile=piece.packaging_kind?declaredProfile(piece.packaging_kind):
        hasDeclaredDimensions(model.business?.geometry_contract)?undefined:inferredProfile(piece.size);
      if(profile)result.set(piece.physical_id,profile);
    }
  }
  return result;
}

