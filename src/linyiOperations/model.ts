/** The browser only indexes sealed records. No dispatch or simulated clocks are recomputed here. */
export type Dict<T> = Record<string,T>
type NumMap = Dict<number>
export type Op=[string,string,number,number,number,string[]]
export type Span=[string,number,number]
export type Unit={id:string;carrier:string;mm:number[];grossG:number;netG:number;tareG:number;pieces:number;first:number;last:number;articleMm:number[]}
export type Order={
  id:string;kind:string;reason:string|null;lane:string;stop:string;risk:boolean;generic:boolean|null;reentry:boolean;
  scan:number;scanStart:number;inAt:number|null;inOut:number|null;holdArea:string|null;hold:number|null;
  decision:number;zone:string|null;zoneAt:number|null;zoneOut:number|null;handed:number|null;reserved:number|null;ready:number|null;
  trip:string|null;exit:number|null;segments:Span[];pieces:number;weightG:number;tareG:number|null;declaredMm3:number;
  freightFen:number;unitCount:number;leadA:number|null;leadS:number|null;onTimeS:boolean|null;onTimeA:boolean|null;reportedTicketFen:number|null
}
export type Trip={
  id:string;stop:string;orders:string[];units:string[];close:number;call:number;arrive:number;check:number;ready:number;back:number;exit:number;
  bay:string;placements:[string,number,number,number][];vehicle:string;decks:number[];dividers:number[];truckMm:number[];
  ticketCount:number;unitCount:number;netG:number;tareG:number;grossG:number;mountG:number;outerShare:number;declaredShare:number;
  lengthShare:number;massShare:number;freightFen:number;netFreightFen:number;grossRoomFen:number;netRoomFen:number;
  outsideS:number;truckWaitS:number;cargoWaitS:number;dockQueueS:number;serviceS:number;afterCloseS:number;arrivalProxy:number;roadPairs:number;
  receiptProxy:number;earlyProxy:number;lateProxy:number;laneServiceS:number;mountServiceS:number;slot?:number
}
type Stats={n:number;mean:number;sum:number;p50:number;p95:number;max:number}
export type Summary={
  id:string;name:string;control:string|null;n:number;shipped:number;transferred:number|null;reentry:number;automatic:number;
  assisted:number;trips:number;units:number;heldRisk:number;aboveNet:number;lastOperation:number;lastExit:number;
  deadline:Dict<{onTime:number;late:number;pSent:number;pAll:number;lead:Stats}>;snapshots:NumMap[];changedByClock:number;
  uncredited:number;scanLag:Stats;untrackedOverflow:number|null;measures:NumMap;departedStages:Dict<Stats>;genericShipped:number|null;
  vehicles:{truckWaitS:Stats;cargoWaitS:Stats;dockQueueS:Stats;single:number;byType:NumMap;waitForCargo:number;decks:number;dividers:number};
  commercial:{attached:NumMap;grossZeroQuoteCount:number;netZeroQuoteCount:number;bestGrossRoomFen:number;grossShortfallFen:number}
}
export type Zone={cap:number[];peak:number[];timeline:[number,number,number,number][]}
type Bound={ticketCountBound:number;maxAtZero:number;deficitFen:number;maxGroupFen:number}
export type Arm={
  sc:{id:string;name:string;branch:string;mix:boolean;tier:boolean;hetero:boolean;closeS:number;strict:boolean};
  summary:Summary;units:Dict<Unit>;orders:Order[];trips:Trip[];zones:Dict<Zone>|null;ops:Op[];stage:[string,string,number,number][];
  locks:[string,string,number,number][];scope:{departureConflictsUnderCurrentRule:number;currentRiskReview:string};
  byRole:Dict<{capacity:number;human:boolean;serviceS:number;lockedS:number;lockedIdleS:number;serviceShare:number;lockedShare:number;peakLocked:number}>;
  labor:{personS:number;illustrationFen:number;byDisposition:Dict<{personS:number}>};
  pair:{control:string;common:number;added:number;removed:number;earlier:number;later:number;equal:number;A:NumMap;S:NumMap;stageDeltaS:NumMap;leadDeltaS:number}|null;
  diagnostics:{mass:Dict<NumMap>;bounds:Dict<{groupCount:number;minVehicles:number;freightFen:Bound;netFreightFen:Bound}>;
    noReceiver:{minimumOutside:number;waves:number;minWaves:number;last:number}|null};
  audit:{admission?:{queuedOrders:number;waitSumS:number;blockedOrderSeconds:NumMap};intake?:{zones:Dict<NumMap>};calendar?:NumMap;
    status:string;ops:number;locks:number;clock_ticks:number}
}
type History={n:number;priced:number;gross:{n:number;pass_n:number;profit_pass_n:number;exact:number;cross:NumMap};freight:NumMap}
export type Study={version:string;day:string;audit:string;history:History&{matched:History};
  receipt:{totals:NumMap;gates:Dict<string>;controlExact:boolean};arms:Dict<Arm>;release:boolean;production:boolean;optimization:boolean;laborFenH:number}
export const num=(n:number, digits=0)=>n.toLocaleString('zh-CN',{maximumFractionDigits:digits})
export const pct=(n:number,d=1)=>(n*100).toFixed(d)+'%'
export const money=(fen:number|null)=>fen==null?'未核实':(fen<0?'−':'')+'¥'+num(Math.abs(fen)/100,2)
export const hours=(s:number,d=1)=>s>=3600?num(s/3600,d)+' 小时':s>=60?num(s/60,1)+' 分':s+' 秒'
const pad=(n:number)=>('0'+n).slice(-2)
export function clock(s:number|null|undefined,seconds=true) {
  if(s==null) return '—'
  return '4月'+(Math.floor(s/86400)+1)+'日 '+pad(Math.floor(s/3600)%24)+':'+pad(Math.floor(s/60)%60)+(seconds?':'+pad(Math.floor(s)%60):'')
}
export const delta=(n:number)=>n===0?'持平':n>0?'+'+num(n):'−'+num(-n)
export const carrier:Dict<string>={PALLET:'普通托盘',BAG:'袋装笼',DRUM:'桶架',LONG:'长材架',PANEL:'板材架',COIL:'卷材托架',ODD:'异形架'}
export const names:Dict<string>={
  upstream:'入口外待卸',unloadQueue:'卸货与候扫',screen:'扫描',review:'初审',zoneQueue:'等分区额度',put:'移入待核区',
  examine:'专项复核',repack:'复量重组',awaitReceiver:'等接收确认',handoff:'异常交接',reservation:'等载具与暂存位',
  rejoin:'回到作业线',feed:'转入作业线',workcell:'组具与转运',collect:'同车集齐',waitVehicle:'货等车',waitBay:'等月台',dock:'靠台与装车',
  before:'尚未到场',departed:'已离场',legacyHold:'旧版留置',handed:'已退接'
}
export const ops:Dict<string>={
  UNLOAD:'接货卸车',SCAN:'入库扫描',REVIEW:'准入初审',FEEDIN:'交给组托线',PUT:'移入复核区',EXAM:'专项复核',REPACK:'复量重组',
  REJOIN:'回线交料',HANDOFF:'异常责任移交',ADMIT:'输送线接件',DWS:'量方称重',FEED:'供件',CELL:'单元定位',ISSUE:'供托',
  SUPPLY:'补充空托',ASSEMBLE:'抓取码托',RECYCLE:'空箱回收',FILM:'缠膜',RELEASE:'移交接驳台',CART:'小车接托',
  TRANSFER:'移入暂存',RETURN:'空车返回',FORM_SETUP:'专具定位',FORM_PICK:'逐件装具',FORM_FIX:'固定复查',
  FORM_TRANSFER:'穿梭入位',BOOK:'预约响应',INBOUND:'车辆进场',CHECKIN:'门岗登记',BACK:'倒车靠台',PREPARE:'进厢准备',
  PARTITION:'安装隔板',BEAM:'安装层梁',POSITION:'叉车定位',PRESENT:'龙门交托',FORM_PRESENT:'穿梭交具',LOAD:'普通托进厢',FORM_LOAD:'专具进厢',
  SECURE:'车内固定复核',EXIT:'驶离仓门'
}
export const roles:Dict<string>={RECV:'收货位',PORTER:'搬运员',MOVER:'搬运设备',EXPERT:'复核员',ISOTECH:'隔离员',ISOMOVER:'隔离设备',
  RETURNBAY:'退接口',RFID:'扫码位',REVIEW:'初审员',STAGE:'暂存位',BELT:'输送线',DWS:'量方台',CELL:'组托单元',MAG:'托盘库',
  ARM:'机械臂',LIFT:'升降机',WRAP:'缠膜机',PAD:'接驳台',AGV:'搬运车',GANTRY:'龙门架',TABLE:'专具台',TECH:'专具技工',RIG:'装具机',
  SHUTTLE:'穿梭车',DOCK:'月台',YARD:'场内通道',PARK:'等候车位',GATE:'门岗',FORK:'叉装车',INSPECTOR:'固定检查员'}
export const reasons:Dict<string>={SCOPE:'超出适用范围',UNRESOLVED:'形态或准入信息不足',REVIEW:'待核实风险',FORM_LIMIT:'整票专具限制',
  PACKAGING:'包装信息不足',GROUP:'分组不成立',SIGNAL:'货名风险拦截',FILM:'缠膜限制',HANDLING:'搬运条件不足',GENERIC:'货名过宽'}
export const roleName=(s:string)=>s.split('.').map((v,i)=>i?v:roles[v]??v).join(' ')
export const notes:Dict<string>={
  BASE:'仅复现旧版。超额留置没有设容量上限，旧版出仓票中有 4 票按当前风险规则应被拦截。',
  GUARD:'加入货名拦截、有限仓容、收货与退接作业。多条规则同时改变。',
  TIGHT:'仅把待核区和隔离区的体积、重量及票位限额减半。',
  TRIM:'缩小专具底板，保留既有件组、皮重和工时。',
  SCALE:'底板已缩小。专具皮重的一半固定，另一半随底面积变化。',
  RETURN:'假设 11 票复量通过后重新组具。每两小时可调用 6 辆 9.6 米车，同点同族，整票同车。',
  FLEET:'每两小时可调用 6 辆车，按固定顺序提供四种车长。',
  MIX:'同一交接点允许普通托盘与袋装笼混装，换族时加隔板。',
  TIER:'同票连续普通托可用独立层梁。上层托仍占一个单元名额。',
  FOUR:'集货关单从两小时延长至四小时，车源频率保持不变。',
  JOIN:'组合异构车、同点混装、独立层梁和四小时关单。',
  STRICT:'宽泛货名待补证。准入集合缩小，原始订单仍全部保留。'
}
export function state(q:Order,s:number) {
  if(s<q.scan)return 'before'
  if(q.exit!=null&&s>=q.exit)return 'departed'
  if(q.handed!=null&&s>=q.handed)return 'handed'
  return q.segments.find(([,x,y])=>x<=s&&s<y)?.[0]??'legacyHold'
}
export function zoneAt(z:Zone,s:number) {
  let lo=0,hi=z.timeline.length
  while(lo<hi){ const mid=(lo+hi)>>1; if(z.timeline[mid][0]<=s)lo=mid+1; else hi=mid }
  return lo?z.timeline[lo-1].slice(1):[0,0,0]
}
export function exportRows(title:string,head:string[],body:(string|number|null)[][]) {
  const cell=(x:string|number|null)=>'"'+String(x??'').replaceAll('"','""')+'"'
  const uri=URL.createObjectURL(new Blob(['\ufeff'+[head,...body].map(r=>r.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}))
  const link=document.createElement('a')
  link.href=uri
  link.download=title+'.csv'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(uri),2000)
}
