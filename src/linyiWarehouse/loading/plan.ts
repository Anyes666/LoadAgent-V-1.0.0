import type {Index, Op, Trip, Unit} from '../types'
import {layout, type Layout, type Point} from '../fixture/motion'
import {ramp} from '../../linyiAutomation/playback'

/** Local +x points towards cab and y is vertical. Only this isolated port is drawn.
 * Source/receiver positions are fixture coordinates, never inferred from STAGE id. */
export type Leg=[string,number,number,number,number,number,number,number,number,string,string]
export type Load={unit:Unit,rig:Layout|null,at:Point}
export type Seat={
  truck:Trip,group:Load[],load:Load,seq:number,bay:number,start:number,end:number,
  clocks:Op[],landing:number,stock:Point,
  standard:null|{fetch:Leg[],present:Leg[],load:Leg[],reference:number,offset:number,lot:string,name:string}
}
export const xyz=(x:number,y=0,z=0):Point=>({x,y,z})
const same=(u:number,v:number)=>Math.abs(u-v)<1e-8

export function prepare(ix:Index,truck:Trip,id:string):Seat{
  const seq=truck.units.indexOf(id), bay=truck.bay==='DOCK.1'?0:1
  if(seq<0 || !/^DOCK\.[12]$/.test(truck.bay)) throw Error('该车次缺少交接位置')
  const group=truck.placements.map(([k,x,z,y],i)=>{
    const unit=ix.units.get(k)!
    const rig=unit.carrier==='PALLET'?null:layout(unit,ix.data.specs.carriers[unit.carrier])
    const at=xyz((x+unit.mm[0]/2)/1000,y/1000,(z+unit.mm[1]/2-1225)/1000)
    if(!same(at.z,0)||!same(at.y,0)||k!==truck.units[i]||unit.carrier!==truck.carrier)
      throw Error('车内终点与单排模型不符')
    return {unit,at,rig}
  })
  const load=group[seq]
  const clocks=ix.ops.get(truck.id)!.filter(o=>['POSITION','PRESENT','LOAD','FORM_PRESENT','FORM_LOAD'].includes(o[1])).slice(seq*3,seq*3+3)
  const [a,b,c]=clocks
  if(clocks.length!==3||a[1]!=='POSITION'||a[4]-a[3]!==8||a[4]>b[3]||b[4]>c[3]||
    b[1]!== (load.rig?'FORM_PRESENT':'PRESENT') || c[1]!== (load.rig?'FORM_LOAD':'LOAD') ||
    b[4]-b[3]!==load.unit.times[b[1]]) throw Error('逐位装车时段不匹配')
  const basics={truck,bay,group,load,seq,clocks,start:a[3],end:c[4]}
  if(load.rig){
    const p=load.rig,landing=-p.length/2-1.2
    if(c[4]-c[3]!==load.unit.times.FORM_LOAD)throw Error('专具入厢节拍缺失')
    return {...basics,landing,stock:xyz(landing,p.rest,-p.width-1.25),standard:null}
  }
  const ref=ix.data.traces.find(t=>t.sample.trip.bay===bay)
  const d=ix.data.dock.find(t=>t.sample.trip.bay===bay&&t.sample.index===seq)
  const pos=ref.ops.find((o:any)=>o[1]==='POSITION'), pres=ref.ops.find((o:any)=>o[1]==='PRESENT')
  const phase=(op:any)=>ref.legs.filter((row:Leg)=>row[1]>=op[2]&&row[2]<=op[3]) as Leg[]
  if(!d||d.duration_s!==c[4]-c[3]||pres[3]-pres[2]!==b[4]-b[3]||pos[3]-pos[2]!==a[4]-a[3]||
    d.sample.depth_mm!==Math.round(load.at.x*1000)||d.sample.group!=='revised')throw Error('装车轨迹和台账不匹配')
  const dock=ix.data.scene.geom.dock[bay]
  const landing=-(ix.data.scene.geom.truckGap+ref.sample.lot.slot[1])/1000
  return {...basics,landing,stock:xyz(landing,.22,(dock-ref.sample.lot.slot[0])/1000),
    standard:{fetch:phase(pos),present:phase(pres),load:d.legs,reference:pos[2],
      offset:dock,lot:ref.sample.lot.id,name:d.sample.lot.id}}
}

export type PortFrame={
  step:number,owner:string,action:string,point:Point,seat:boolean,
  fork:Point,head:Point,jaw:number,skates:Point,side:Point,stage:string
}
const blend=(t:number,a:number,b:number)=>ramp((t-a)/(b-a))
const actions:Record<string,string>={
 FORK_FETCH:'空叉后退对位',FORK_PARK:'对位保持',G_ALIGN:'龙门对位',G_DOWN:'侧叉下探',
 G_CLOSE:'合叉入孔',G_TOUCH:'接触托盘',G_PROVE:'承托确认',G_HOIST:'龙门提托',G_CROSS:'横移到接货点',
 G_SET:'落至交接面',G_SEATED:'落稳确认',G_UNWEIGHT:'解除承重',G_OPEN:'侧叉退出',G_RAISE:'龙门提离',G_PARK:'龙门回位',
 ALIGN:'调节叉高',PALLET_SCAN:'核对托位',INSERT:'低位入叉',CONTACT:'接触托底',FORK_PROVE:'承托复核',
 FORK_PICK:'起升离地',FORK_CARRY:'载货驶向门口',INSIDE:'低速进厢',FORK_SET:'降叉落托',
 DEPOSIT_CHECK:'落稳检查',DISENGAGE:'解除承重',CLEAR_DOOR:'低位退叉',FORK_HOME:'装车机复位'
}
function track(rows:Leg[],key:string,t:number,fallback:Point,offset:number){
  let p:Leg|undefined
  for(const row of rows) if(row[0]===key&&t>=row[1]&&(!p||row[1]>p[1]))p=row
  if(!p)return {pos:fallback,label:''}
  const f=blend(t,p[1],p[2])
  return {pos:xyz(-(480+p[4]+(p[7]-p[4])*f)/1000,(p[5]+(p[8]-p[5])*f)/1000,
    (offset-p[3]-(p[6]-p[3])*f)/1000),label:p[9]}
}
const percent=(o:Op,t:number)=>Math.min(1,Math.max(0,(t-o[3])/(o[4]-o[3])))
function pallet(plan:Seat,t:number,frame:PortFrame):PortFrame{
  const r=plan.standard!,i=plan.bay+1
  const [a,b,c]=plan.clocks
  const fa=track(r.fetch,'F'+i,r.reference+8*percent(a,t),xyz(-4.63),r.offset)
  const time=r.reference+8+38*percent(b,t)
  const portal=track(r.present,'G'+i,time,xyz(plan.stock.x,2.41,plan.stock.z),r.offset)
  const jaw=track(r.present,'G'+i+'.J',time,xyz(0,0,-.84),0)
  const stage=track(r.present,r.lot,time,plan.stock,r.offset)
  const clock=t-c[3]
  const fork=track(r.load,'F'+i,clock,fa.pos,r.offset)
  const matter=track(r.load,r.name,clock,stage.pos,r.offset)
  const seated=r.load.find(m=>m[0]===r.name&&m[9]==='FORK_SET')![2]
  const code=frame.step===0?fa.label:frame.step===1?portal.label:fork.label
  const owner=t<b[3]+12?'暂存架':t<b[3]+24?'龙门侧叉':clock<12?'交接面':clock<seated?'装车机货叉':'车厢底板'
  return {...frame,owner,seat:clock>=seated,point:matter.pos,head:portal.pos,jaw:-jaw.pos.z,
    fork:fork.pos,action:frame.action||actions[code]||'等待交接'}
}

/** Two orthogonal sets of pockets. The transfer fork exits before longitudinal
 * powered skates enter. Only the stage times are from the warehouse ledger. */
function dedicated(plan:Seat,t:number,frame:PortFrame):PortFrame{
  const p=plan.load.rig!, src=plan.stock
  const [a,b,c]=plan.clocks
  const u=percent(b,t),v=percent(c,t)
  const engage=blend(u,0,.18),touch=blend(u,.18,.24)
  const lift=.12*blend(u,.24,.36),across=blend(u,.36,.58),drop=blend(u,.58,.75)
  const lower=blend(u,.75,.82),pull=blend(u,.82,1)
  const z=src.z*(1-across),y=(src.y+lift)*(1-drop)
  const side=xyz(src.x,y+p.slot-.025*(1-touch+lower),z-(p.width+.24)*(1-engage+pull))
  const insert=blend(v,0,.19),jack=blend(v,.19,.23),release=blend(v,.655,.70)
  const up=.085*(blend(v,.23,.31)-blend(v,.595,.655))
  const x=src.x+(plan.load.at.x-src.x)*blend(v,.31,.595)
  const park=src.x-p.length-.32
  const skates=xyz(park-.60*(1-blend(percent(a,t),0,.85))+(src.x-park)*insert+
    x-src.x-(plan.load.at.x-park)*blend(v,.70,1),p.slot+up-.023*(1-jack+release))
  const owner=u<.24?'暂存架':u<.75?'横向移载叉':v<.23?'交接面':v<.655?'同步升降滑靴':'车厢底板'
  const action=frame.step===0?'滑靴对位':frame.step===1?(
    u<.18?'横叉入槽':u<.24?'接触底梁':u<.36?'整具提离':u<.58?'侧向移载':u<.75?'落至交接面':u<.82?'承重移交':'横叉退出'):
    v<.19?'纵向滑靴入槽':v<.23?'接触底梁':v<.31?'抬升专具':v<.595?'整具进厢':v<.655?'降至底板':v<.70?'解除承托':'滑靴退出'
  return {...frame,side,skates,owner,point:xyz(x,y+up,z),seat:v>=.655,action:frame.action||action}
}
export function handoffs(plan:Seat){
  const [,b,c]=plan.clocks
  const span=c[4]-c[3]
  const set=plan.standard?.load.find(m=>m[0]===plan.standard?.name&&m[9]==='FORK_SET')
  const anchors=plan.standard?[plan.start,b[3]+12,b[3]+24,c[3]+12,c[3]+set![2]]:
    [plan.start,b[3]+(b[4]-b[3])*.24,b[3]+(b[4]-b[3])*.75,c[3]+span*.23,c[3]+span*.655]
  return anchors.map((entry,i)=>{
    const until=anchors[i+1]??plan.end
    const centre=(entry+until)/2
    return {entry,until,centre,owner:at(plan,centre).owner}
  })
}
export function at(plan:Seat,time:number):PortFrame{
  const t=Math.min(plan.end,Math.max(plan.start,time))
  const [,b,c]=plan.clocks
  const step=t<c[2]?t<b[2]?0:1:2
  const o=plan.clocks[step]
  const frame:PortFrame={point:plan.stock,owner:'',action:t<o[3]?'等待设备':t>=plan.end?'本单元进厢结束':'',
    step,seat:false,stage:o[1],fork:xyz(0),head:xyz(0),jaw:0,skates:xyz(0),side:xyz(0)}
  return plan.standard?pallet(plan,t,frame):dedicated(plan,t,frame)
}
