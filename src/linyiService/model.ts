export type Side = 'A'|'B'
export type Op = [string,string,number,number,number,string[]]
export type Lock = [string,string,number,number]
export type Stock = [number,string,number,number,string]
export type Placement = [string,number,number,number]
export type Unit = {
  id:string;carrier:string;mm:number[];liftMm:number;articleMm:number[];netG:number;tareG:number;grossG:number
  declaredMm3:number;pieces:number;first:number;last:number;grid?:number[];proof:string;times:Record<string,number>
}
export type Order = {
  id:string;kind:'AUTO'|'FORM'|'NEW'|'HOLD';reason:string|null;side:Side;lane:string;stop:string
  pieces:number;weightG:number;declaredMm3:number;unitIds:string[];tareG:number;hard:boolean;generic:boolean
  reentry:boolean;scan:number;inAt:number;inOut:number;scanStart:number;screen:number;decision:number
  zone:'WAIT'|'ISO'|null;zoneAt:number|null;zoneOut:number|null;assessed:number|null;hold:number|null
  confirm:number|null;handed:number|null;queueAt:number|null;reserved:number|null;ready:number|null
  floorOut:number|null;trip:string|null;exit:number|null;staffS:number;freightFen:number;netFreightFen:number
  leadS:number|null;leadA:number|null;timeS:boolean|null;timeA:boolean|null;receiptProxy:number|null
}
export type Item = {
  group:string;hint:string;redFlags:string[];ref:string;oldKind:string;oldReason:string|null
  hard:boolean;generic:boolean;oldSignals:string[];side:Side
}
export type Ledger = {
  A:Account|null;B:Account|null;commonS:number;staffS:number
}
export type Account = {
  n:number;declaredMm3:number;weightG:number;freightFen:number;netFreightFen:number;staffS:number;allocatedS:number;costFen:number
}
export type Trip = {
  id:string;orders:string[];units:string[];placements:Placement[];grossG:number;outerMm3:number;depthMm:number
  slot:number;stop:string;close:number;call:number;arrive:number;check:number;ready:number;back:number;exit:number;bay:string
  mixed:boolean;timeS:boolean;timeA:boolean;tareG:number;declaredMm3:number;areaMm2:number;roadPairs:number;roadProxyS:number
  arrivalProxy:number;receiptProxy:number;earlyProxy:number;lateProxy:number;projection:Projection;account:Ledger
}
export type Projection = {xMm:number;yMm:number;dxMm:number;dyMm:number;centered:boolean}
export type Capacity = {zones:Record<string,{capacity:number[];peak:number[];utilization:number[]}>;
  stage:{capacity:number;peak:number};outside:{peakOrders:number;waitMaxS:number;waitSumS:number;queuedOrders:number};
  handoff:{periodS:number;capacity:number[];peak:number[];windows:number[][]};stock:Record<string,{capacity:number;remaining:number;supplied:number;withdrawn:number}>}
export type Role = {capacity:number;lockedS:number;serviceS:number;lockedIdleS:number;peakLocked:number;peakService:number;personS:number}
export type Arm = {
  id:string;name:string;control:string;closeS:number;mix:boolean;factor:number;last:number;cuts:number[][]
  orders:Order[];trips:Trip[];units:Record<string,Unit>;ops:Op[];locks:Lock[];stock:Stock[]
  capacity:Capacity;roles:Record<string,Role>;people:string[];summary:Summary
}
export type Study = {
  version:string;quotes:Record<string,number>;arms:Record<string,Arm>;items:Record<string,Item>
  vehicle:{mm:number[];door_mm:number[];payload_g:number;limit_mm3:number}
  receipt:{controlExact:boolean;totalOps:number;totalLocks:number;totalCycles:number;correction:'C1';seconds:number;release:false}
  legacy:{n:number;shipped:number;trips:number;onTimeS:number;onTimeA:number}
}
export type Summary = {
  n:number;shipped:number;trips:number;transferred:number;newN:number;mixed:number;onTimeS:number;onTimeA:number
  allOnTime:number;centered:number;staffS:number;unshippedS:number;outsidePeak:number;grossG:number;tareG:number
  outerMm3:number;declaredMm3:number;areaMm2:number;leadMedianS:number;leadP95S:number
}
export const carrier:Record<string,string>={
  TOTE:'周转箱',LOOSE:'原封散件',SKID:'复核组托',PALLET:'自动组托',BAG:'袋装笼',DRUM:'桶架',
  LONG:'长材架',PANEL:'板材架',COIL:'卷材架',ODD:'异形架'
}
export const action:Record<string,string>={
  UNLOAD:'卸车收货',SCAN:'入库扫描',REVIEW:'初审',PUT:'送入复核区',EXAM:'核实货性',REPACK:'复量重组',
  HANDOFF:'外部责任移交',FEEDIN:'整票交料',REJOIN:'确认回线',ADMIT:'接料输送',DWS:'称重测量',FEED:'输送进站',
  CELL:'交接定位',SUPPLY:'补入空托',ISSUE:'出托',ASSEMBLE:'机械码垛',RECYCLE:'升降复位',FILM:'缠膜',
  RELEASE:'交入接驳台',CART:'自动车承接',TRANSFER:'入备货场',RETURN:'空车返程',FORM_SETUP:'专具上台',
  FORM_PICK:'吊具取放',FORM_FIX:'专具固定',FORM_TRANSFER:'穿梭转运',GAUGE:'工位复尺',BUILD:'逐件归组',
  BIND:'闭合与加固',DOLLY:'台车入场',BOOK:'应约',INBOUND:'车辆进场',CHECKIN:'门检',BACK:'倒车靠台',
  PREPARE:'开厢准备',ACCEPT:'双方共验',POSITION:'叉具对位',PRESENT:'承托交接',LOAD:'入厢落位',
  SECURE:'固定复核',EXIT:'通过门岗'
}
export const role:Record<string,string>={
  RFID:'扫码器',REVIEW:'初审岗',STAGE:'线边工位',BELT:'输送线',DWS:'量检门',CELL:'码垛位',MAG:'空托库',
  ARM:'码垛臂',LIFT:'升降机',WRAP:'缠膜机',PAD:'接驳台',AGV:'自动搬运车',GANTRY:'移载桁架',
  TABLE:'专具台',TECH:'专具岗',RIG:'吊具',SHUTTLE:'穿梭车',DOCK:'装车口',YARD:'场内通道',PARK:'车位',
  GATE:'门岗',FORK:'叉装设备',INSPECTOR:'复核岗',RECV:'卸货口',PORTER:'收货岗',MOVER:'搬运设备',
  EXPERT:'复量岗',ISOTECH:'隔离岗',ISOMOVER:'隔离搬运车',RETURNBAY:'移交口',BENCH:'复核工位',
  GAUGE:'复尺设备',HAND:'辅助岗',PACKBOT:'归组机械臂',LID:'封箱机',CARTON:'绑扎机',DOLLY:'接驳台车',HOIST:'组托吊具',CARRIER:'货权确认岗'
}
export const qty=(v:number,digits=0)=>v.toLocaleString('zh-CN',{maximumFractionDigits:digits})
export const amount=(fen:number|null)=>fen==null?'未知':'¥'+(fen/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
export const hours=(v:number|null)=>v==null?'—':(v/3600).toFixed(2)+' h'
export const pct=(v:number)=> (v*100).toFixed(1)+'%'
export function clock(s:number|null){
  if(s==null)return '—'
  const n=Math.floor(s), d=Math.floor(n/86400)
  return '4/'+(d+1)+' '+[Math.floor(n/3600)%24,Math.floor(n/60)%60,n%60].map(t=>String(t).padStart(2,'0')).join(':')
}
