export const FLOOR=1.2;
export const LINE_COLOURS=['#5f829b','#5f9189','#b09360','#8d819c','#af8175','#8b9971','#708b9a'];
export const LINES=Array.from({length:7},(_,i)=>({id:`SP-${String(i+1).padStart(2,'0')}`,number:i+1,label:`专线${String(i+1).padStart(2,'0')}`,dock:`OUT-${String(i+1).padStart(2,'0')}`,z:-18+i*6,colour:LINE_COLOURS[i]}));
export type View='overview'|'receiving'|'collection'|'dispatch'|'loading'|'departure';
export const VIEWS:{id:View;name:string;sub:string}[]=[{id:'overview',name:'全景总览',sub:'空间与设备'},{id:'receiving',name:'到货搬运',sub:'接货与分配'},{id:'collection',name:'动态集货',sub:'七条专线'},{id:'dispatch',name:'智能调度',sub:'决策与任务'},{id:'loading',name:'三维装车',sub:'车辆与货物'},{id:'departure',name:'发车记录',sub:'七口状态'}];
export type Selection={id:string;kind:'cargo'|'pallet'|'truck'|'forklift'|'amr'|'pallet-jack'|'dock'|'rack'|'carrier';line?:number};
export type SampleUnit={id:string;recordId:string;orderId:string;line:number;size:[number,number,number];position:[number,number,number];location:'staging'|'truck';vehicleId?:string;slot?:number};
export const TRUCK_SAMPLES=[{id:'SAMPLE-V03',line:3,length:6,z:-6},{id:'SAMPLE-V05',line:5,length:9.6,z:6}];
export function sampleUnits():SampleUnit[]{
 const result:SampleUnit[]=[];
 for(const l of LINES){const total=l.number===7?42:43;const loaded=[3,5].includes(l.number)?30:0;for(let n=0;n<total;n++){
  const base={id:`SAMPLE-L${l.number}-HU-${String(n+1).padStart(3,'0')}`,recordId:`SAMPLE-L${l.number}-REC-${Math.floor(n/2)+1}`,orderId:`SAMPLE-L${l.number}-ORD-${Math.floor(n/6)+1}`,line:l.number,size:[.44,.32,.36] as [number,number,number]};
  if(n<loaded){const i=n,depth=Math.floor(i/6),column=i%3,level=Math.floor(i%6/3);result.push({...base,location:'truck',vehicleId:`SAMPLE-V0${l.number}`,position:[-.76+column*.76,level*.32,.6+depth*.66]})}
  else{const i=n-loaded,slot=Math.floor(i/6),j=i%6;result.push({...base,location:'staging',slot,position:[-22+slot*2+(j%2? .24:-.24),FLOOR+.15+Math.floor(j/4)*.32,l.z-2.25+(Math.floor(j/2)%2?.20:-.20)]})}
 }}return result;
}
export const SAMPLE_UNITS=sampleUnits();
export const rearX=(floor=1.35)=>40+Math.sqrt(4-(floor-FLOOR)**2)+.5;
