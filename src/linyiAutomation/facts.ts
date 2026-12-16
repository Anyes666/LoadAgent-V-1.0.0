import type { Playback } from './playback'
import type { Journey, Operation, Result, ScenarioCode, Shift, Trip } from './types'

export const notes:Record<ScenarioCode,string>={
  NORMAL:'固定 8 趟车，逐票观察收货、组托、叉装与目的站交接。',
  MAINT:'08:15 至 08:30 暂停码托。不能在检修前完成的任务等到复机再开始。',
  HOLD:'S003 整票隔离。两托都不能进入正常流程，同车其余票保留待处理。',
  TRUCK:'T03 确认后未到场。货物保留在原暂存位，不临时改派。',
  ARRIVE:'T01 晚到 50 分钟，先看货等车，再看车货齐备后的排队。',
  SAFETY:'T04 固定复核未通过，留置 N7。后续 T06 和 T08 不能绕过占用。',
  ROAD:'T01 在途增加 10 小时，目的站承诺不顺延。始发时限仍按入库扫描计算。',
  AGE:'S001 带期初票龄 48 小时，现场处理从本班次开始。罚金金额未知。',
  BILL:'T01 采用两种教学结算口径，分别判断 3,000 元毛利目标，不据此放行。',
}
export const words:Record<string,string>={
  REGISTER:'入库扫描',ADMIT:'并入量检线',DWS:'量方称重',DWS_SCAN:'扫描量检',REVIEW:'远程复核',FEED:'输送分拣',
  CELL:'进入配托区',SUPPLY:'补给空托',ASSEMBLE:'逐箱码托',FILM:'缠膜贴签',RELEASE:'交接台出料',
  CART:'自动搬运',TRANSFER:'龙门接货入位',RETURN:'空车返回',BOOK:'邀车确认',TRAVEL_IN:'车辆来仓',CHECKIN:'进场核验',
  BACK:'倒车靠台',PREPARE:'装前准备',LOAD:'叉车装货',SECURE:'固定复核',EXIT:'驶离仓库',ROAD:'干线运输',
  STOP_WAIT:'等候收货',UNLOAD:'网点卸车',RECEIPT:'交接签收',STAGED:'入位完成',ON_TRUCK:'叉装完成',
  NO_VEHICLE:'车辆未到',NO_SHOW:'车辆未到',AT_GATE:'抵达门外',HOLD_WHOLE_TICKET:'整票隔离',PLAN_HOLD:'车单暂停',
  SIM_CHECK_ONLY:'模拟复核完成',SAFETY_HOLD:'复核留车',LOCKED:'复核留车',EXITED:'离场发运',DESTINATION:'到达网点',
  HANDED_OVER:'完成交接',DONE:'已交接',HANDED:'已交接',PENDING:'待处理',ISOLATED:'整票隔离',RECHECKED:'复测完成',
  INLET_FULL:'入口已满',LANE_FIFO:'等待前批',TAIL_GAP:'并线间隔',ENTRY_GAP:'入口间隔',INFEED_SETTLE:'待检定位',
  RECEIVING_FIFO:'等待前批量检',SORT_FULL:'分拣位已满',BELT_INDEX:'输送带移位',AWAIT_FULL_BATCH:'等待整车齐货',
  MAINTENANCE:'设备检修',Y1:'候车位 Y1',Y2:'候车位 Y2',N6:'月台 N6',N7:'月台 N7',TRUNK:'共用通道',
  POSITION:'空叉先就位',PRESENT:'龙门送至取托位',ISSUE:'底托分离',RECYCLE:'空盘回流',FORK_BEHIND:'空叉已停稳',
  PICK_FACE_READY:'地面交接就绪',TRAY_RETURNED:'空盘已回收',BRIDGE_READY:'桥板已就位',CART_DOCK:'小车对中',
  FORK_PARK:'空车停稳',FORK_PROVE:'进叉承托确认',PALLET_SCAN:'识别叉孔',DEPOSIT_CHECK:'厢内落位复核',
  CART_BRAKE:'到位制动',CART_TOUCH:'顶板接触',DECK_HOME:'顶板回落',G_SEEK:'纵移寻位',G_TRAVERSE:'小车横移对位',
  G_ALIGN:'校准中心',G_DOWN:'吊具下降',G_CLOSE:'侧叉入孔',G_TOUCH:'托住面板',G_PROVE:'承托确认',
  G_HOIST:'带托起升',G_CROSS:'带载横移',G_SET:'缓降落托',G_SEATED:'就位检查',G_UNWEIGHT:'卸力',
  G_OPEN:'退出侧叉',G_RAISE:'空吊具回升',G_PARK:'回到中线',G_LOCKED:'侧叉保持',LAND1:'取托位 1',LAND2:'取托位 2',
  PAD_STOP:'到位停止',PAD_IN:'双链接入',PAD_RESET:'空台回升',PAD_LOWER:'交接台下降',CHAIN_UP:'链条顶升',CHAIN_DOWN:'落至辊道',
  CHAIN:'双链输送',SPLIT:'分托器',FEEDER:'分托器',LABEL:'贴标机',TRAY_LIFT:'回空升降机',RETURN_LINE:'空盘回流线',
  DOCK1:'N6 联锁',DOCK2:'N7 联锁',SPLIT_IN:'插入第二托',SPLIT_CONTACT:'叉指就位',SPLIT_LIFT:'提起余垛',
  SPLIT_RETAIN:'余垛保持',SPLIT_LOWER:'余垛回落',SPLIT_RELEASE:'分托卸力',SPLIT_OUT:'分托叉退出',
  SPLIT_RESET:'分托器复位',SPLIT_LAST:'送出末托',SPLIT_CLEAR:'抬臂让位',SPLIT_OVERHEAD:'上方保持',
  SPLIT_RETURN:'夹臂复位',MAG_CHECK:'备托检查',MAG_ADVANCE:'整垛补托',MAG_STOP:'余垛到位',MAG_FEED:'送出底托',
  MAG_LOCATE:'空托就位',MAG_HOLD:'底托待分离',TRAY_OUT:'空底盘退出',TRAY_BRIDGE:'高架回流',RETURN_LIFT_UP:'空盘上升',
  LIFT_UP:'平台抬升',LIFT_WAIT:'高位保持',LIFT_HOME:'空台复位',FILM_UP:'上行缠膜',FILM_DOWN:'下行缠膜',
  CUT_FILM:'切膜',RING_STOP:'转臂停止',LABEL_INDEX:'标签对位',LABEL_APPROACH:'贴标伸出',PRINT_PRESS:'压贴标签',
  LABEL_RETRACT:'贴标回撤',LABEL_HOME:'贴标归位',PROFILE:'车厢扫描',DOCK_CLAMP:'锁车',SHUTTER_OPEN:'月台门上升',
  BRIDGE_DEPLOY:'伸出桥板',TRAILER_OPEN:'厢门开启',VERIFY:'离场扫描',TRAILER_CLOSE:'关闭厢门',
  DOCK_RELEASE:'解除锁车',SHUTTER_CLOSE:'关闭月台门',BRIDGE_CLOSE:'收回桥板',
  EAST_X:'东侧交叉口',QA:'复测位',ARM:'码托夹具',PAD:'交接台',P1:'远程值守 P1',G1:'侧叉龙门 G1',G2:'侧叉龙门 G2',
  C1:'搬运车 C1',C2:'搬运车 C2',F1:'无人叉车 F1',F2:'无人叉车 F2',GRIP:'码托夹具',PARK:'返回待命位',
  FORK_FETCH:'空叉接货',ALIGN:'对准叉孔',INSERT:'前向插取',CONTACT:'接触托盘',FORK_PICK:'举升',
  FORK_CARRY:'载托行驶',SIDE_SHIFT:'货叉侧移',INSIDE:'进厢',FORK_SET:'厢内落托',DISENGAGE:'卸载脱离',
  CLEAR_DOOR:'退叉出厢',CENTER:'货叉回中',FORK_HOME:'回到待命位',CARRY:'载货行驶',EMPTY:'空车返程',FETCH:'空车接货',
  AGV_PICK:'顶升接货',WEST_X:'通过主交叉口',WEST_X_BACK:'空返过路口',GATE_CHECK:'门岗核验',LIFT_CASE:'提箱',CARRY_CASE:'移箱',SET_CASE:'落箱',
  OPEN_GRIP:'松开夹具',RESET:'回到取箱位',ENGAGE:'下降吸附',HOME_GRIP:'夹具复位',
  WRAP:'缠膜',RECEIVE:'接货',SCAN_SLOT:'待检定位',INDEX:'入口移位',SORT:'入配托区',BELT:'输送带转运',
  INFEED:'进入并线口',MERGE:'并线',STEP_UP:'待检前移',QUARANTINE:'隔离中',OUTFEED:'交接台出料',
  STACK:'逐箱码托',ROLLER:'输送至包装位',ON_BOARD:'随车离场',MAGAZINE:'空托出库',SUPPLY_RAIL:'补托轨道',
}
export const text=(id:string):string=>words[id]??(id.includes(',')?id.split(',').map(text).join('、'):id)
export const two=(n:number)=>String(n).padStart(2,'0')
export function clock(t:number,day=true) {
  if (!Number.isFinite(t)) return '—'
  const sec=Math.floor(t)+28800, n=Math.floor(sec/86400), v=sec-86400*n
  return (day&&n!==0?(n>0?'+'+n:n)+'天 ':'')+two(Math.floor(v/3600))+':'+two(Math.floor(v/60)%60)+':'+two(v%60)
}
export function duration(raw:number|null|undefined) {
  if (raw==null || !Number.isFinite(raw) || raw<0) return '—'
  const t=Math.floor(raw),hr=Math.floor(t/3600),m=Math.floor(t/60)%60
  return (hr?hr+'时':'')+(m?m+'分':'')+((t%60||!hr&&!m)?t%60+'秒':'')
}
export const money=(v:number|null)=>v==null?'待核':(v/100).toLocaleString('zh-CN')+' 元'
export const pct=(n:number)=>String(Number((n*100).toFixed(2)))+'%'
export function manifest(s:Shift,tr:Trip) {
  const items=tr.units.map(i=>s.lots[i])
  const gross=items.reduce((a,u)=>a+u.gross,0)
  const volume=items.reduce((a,u)=>a+1200000*u.envelope[2],0)
  const wood=items.reduce((a,u)=>a+u.gross-u.net,0)
  let cx=0,cy=0,cz=0
  for(const u of items){
    const [d,w,h]=u.article,nx=Math.floor(1000/w),ny=Math.floor(1200/d)
    const x=u.place[0]-s.geom.dock[tr.bay],y=-u.place[1]
    const part=u.net/u.pieces
    cx+=(u.gross-u.net)*x
    cy+=(u.gross-u.net)*y
    cz+=(u.gross-u.net)*75
    for(let j=0;j<u.pieces;j++){
      cx+=part*(x+(j%nx)*w-Math.floor((nx-1)*w/2))
      cy+=part*(y-(Math.floor(j/nx)%ny)*d+Math.floor((ny-1)*d/2))
      cz+=part*(150+(Math.floor(j/(nx*ny))+.5)*h)
    }
  }
  return {items,gross,volume,wood,volumeFraction:volume/tr.cube,weightFraction:gross/tr.payload,
    area:items.length*1200000/(tr.box[0]*tr.box[1]),center:[cx,cy,cz].map(a=>a/gross)}
}
/** Waiting clocks at an observation cutoff. Unobserved events must not leak into present values. */
export function waiting(row:Journey,stamp:number) {
  const t=Math.min(28800,stamp)
  const a=row[1]>=0 && row[1]<=t?row[1]:null, s=row[2]>=0 && row[2]<=t?row[2]:null
  const b=row[3]>=0 && row[3]<=t?row[3]:t
  return {truck:a==null?null:Math.max(0,(s??b)-a),cargo:s==null?null:Math.max(0,(a??b)-s),
    together:a==null||s==null?null:b-Math.max(a,s),open:row[3]<0||row[3]>stamp}
}
export function summary(r:Result,t=r.ends) {
  const done=(step:string)=>r.ops.filter(v=>v[1]===step&&v[3]<=t).length
  const active=new Set(r.ops.filter(v=>v[1]==='REGISTER'&&v[2]<=t).map(v=>v[0].split('.')[0]))
  const late=r.tickets.filter(x=>x[4]>=0&&x[4]<=t&&Number(x[7])>0).length
  const aged=r.tickets.filter(x=>active.has(x[0]) && ((x[3]<0?Math.min(r.cut,t):Math.min(t,x[3]))-x[2])>172800).length
  const warnings=r.events.filter(e=>e[0]<=t&&['SAFETY_HOLD','NO_VEHICLE','PLAN_HOLD'].includes(e[2])).length
  return {active:active.size,checked:done('DWS'),staged:done('TRANSFER'),loaded:done('LOAD'),
    exits:done('EXIT'),sign:done('RECEIPT'),signed:r.tickets.filter(q=>q[4]>=0 && q[4]<=t).length,
    late,aged,warnings}
}
export function live(sim:Playback,k:string,t:number) {
  const journey=sim.data.trips.find(row=>row[0]===k)
  if (journey && t>=sim.data.cut && journey[4]<0) {
    return ['NO_SHOW','LOCKED','PLAN_HOLD'].includes(journey[8])?text(journey[8]):'待处理'
  }
  const onFork=sim.data.ops.find(v=>v[7]===k&&['PRESENT','POSITION','LOAD'].includes(v[1])&&v[2]<=t && t<v[3])
  if(onFork)return text(onFork[1])
  const job=sim.actors.get(k)?.find(op=>op[2]<=t&&t<op[3])
  if(job)return text(job[1])
  const wait=sim.data.waits.find(op=>op[0]===k&&op[2]<=t&&t<op[3])
  if(wait)return wait[4]==='AWAIT_FULL_BATCH'?'车等货':text(wait[4])+'排队'
  const mark=sim.data.events.filter(e=>e[0]<=t&&e[1]===k).at(-1)
  if(mark)return text(mark[2])
  return t<sim.data.cut?'未开始':'待处理'
}
export function deviceStatus(sim:Playback,k:string,t:number) {
  const device=k==='GRIP'?'ARM':k==='SPLIT'?'FEEDER':k
  const window=sim.shift.cases.find(c=>c.id===sim.data.id)?.shutdown
  if (device==='ARM'&&window&&t>=window[0]&&t<window[1]) return '检修中'
  if (t>=sim.data.cut) return '已关班'
  const path=sim.leg(k,t)
  if (path && path[2]>t) return text(path[9])
  const held=sim.data.holds.find(v=>v[0]===device&&v[2]<=t&&t<v[3])
  if (!held) return '待命'
  const op=activeStep(sim.actors.get(held[1])??[],t)
  return op?text(op[1]):'资源保留'
}
export function activeStep(ops:Operation[],t:number) {
  return ops.find(v=>v[2]<=t&&t<v[3])
}
export const on=(stamp:number,t:number)=>stamp>=0 && stamp<=t && Number.isFinite(stamp)
export type BadgeLevel='normal'|'warn'|'muted'|'bad'
export const severity=(status:string):BadgeLevel=>{
  if (/未到|留车|隔离|暂停|迟交|超时|已过承诺/.test(status)) return 'bad'
  if (/未开始|已关班/.test(status)) return 'muted'
  if (/待|排队|等货|复测|检修/.test(status)) return 'warn'
  return 'normal'
}
