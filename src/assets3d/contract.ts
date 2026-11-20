import type * as THREE from 'three';
export type Vec3=[number,number,number];
export type AssetKind='forklift'|'truck'|'pallet'|'carton'|'dock'|'rack';
export type Action='Idle'|'Drive'|'Steering'|'ForkInsert'|'Lift'|'Tilt'|'Carry'|'Lower'|'Release';
/** Local X=width, Y=up, Z=length; all positions and dimensions are metres. */
export interface Dimensions{length:number;width:number;height:number}
export interface AssetMetadata{
 assetId:string;version:string;category:AssetKind;dimensions:Dimensions;origin:string;
 source:{project:string;model:string};capabilities:string[];
 displayOnly:true;
}
export interface MechanismState{
 action?:Action;wheelAngle?:number;steering?:number;liftHeight?:number;mastTilt?:number;
 doorOpen?:number;dockLift?:number;lipAngle?:number;
}
export interface LogisticsAsset{
 root:THREE.Group;metadata:AssetMetadata;
 update(state:MechanismState,time:number):void;
 getAnchors():Readonly<Record<string,THREE.Object3D>>;
 dispose():void;
}
export interface TruckConfiguration{
 vehicleId:string;innerLength:number;innerWidth:number;innerHeight:number;
 maxPayloadKg:number|null;maxVolumeM3:number|null;floorHeight:number;
 /** 计划中的车型文本（如“13米厢式半挂车”），仅用于外观与车头形式，不改变内尺寸。 */
 vehicleType?:string;
}
export interface PalletConfiguration{assetId:string;width:number;length:number;height:number}
export interface CartonConfiguration extends Dimensions{assetId:string;recordId:string;physicalId:string;fragile?:boolean;label?:string;topMarkingThicknessM?:number}
export interface RackConfiguration{assetId:string;width:number;depth:number;height:number;levels:number}
export interface DockConfiguration{
 assetId:string;platformHeight:number;vehicleFloorHeight:number;deckWidth:number;deckLength:number;
 lipLength:number;maxLift:number;
}
export const ASSET_VERSION='loadagent-core-assets-v1';
export const finite=(n:number,name:string)=>{if(!Number.isFinite(n))throw Error(name+'须为有限数');return n};
export const positive=(n:number,name:string)=>{finite(n,name);if(n<=0)throw Error(name+'须大于0');return n};
export const clamp=(n:number,min:number,max:number)=>Math.min(max,Math.max(min,finite(n,'机构参数')));
