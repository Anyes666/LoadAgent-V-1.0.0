import type { Playback } from './playback'
import type { Leg } from './types'
import type { CameraName } from './view'
import { text } from './facts'

export type Cue={
  id:string; label:string; subject:string; view:CameraName; rate:number; from:number; to:number
  devices:string; description:string; steps:{start:number;end:number;title:string;key:string}[]
}
export function catalogue(sim:Playback,preferred?:string) {
  const result:Cue[]=[]
  const {lots,trips}=sim.shift
  const enabled=(id:string,op:string)=>Number.isFinite(sim.instant(id,op))
  const any=(op:string)=>lots.find(l=>enabled(l.id,op))?.id
  // With an explicit lot do not substitute another lot for missing operations.
  const loose=preferred??any('ASSEMBLE')!
  if(preferred&&!enabled(preferred,'ADMIT'))return result
  const lot=lots.find(l=>l.id===(preferred??'S006.1'))!
  const selected=lot.id,truck=trips[lot.trip],q=truck.bay+1
  const slot='G'+q,f='F'+q,m='C'+q,n='N'+(q+5)
  const track=(id:string)=>sim.tracks.get(id)??[]
  const cargo=preferred&&lot.full?loose:loose+'/tray'
  const job=(key:string,step:string)=>sim.index.get(key+'|'+step)
  const ranged=(key:string,start:number,stop:number)=>track(key).filter(row=>row[1]>=start&&row[2]<=stop)
  const operation=(id:string,step:string)=>{
    const op=job(id,step)
    return op?[op[2],op[3]]:[-1,-1]
  }
  const tripJob=(step:string)=>sim.actors.get(truck.id)?.find(o=>o[1]===step&&o[7]===selected)
  function add(id:string,label:string,subject:string,view:CameraName,rate:number,rows:Leg[],devices:string,
               description:string,a?:number,b?:number){
    const path=[...rows].sort((l,r)=>l[1]-r[1])
    const from=a??path[0]?.[1]??-1,to=b??path.at(-1)?.[2]??-1
    if(from<0||!Number.isFinite(from)||to<=from||!path.length)return
    const stepName=(p:Leg,i:number)=>{
      if(p[9]==='FETCH')return p[6]!==p[3]?'沿主通道横移':p[7]===sim.geom.handoff[1]?'驶入交接台下':'出发至主通道'
      if(p[9]==='CARRY')return p[7]===sim.geom.handoff[1]?'低速驶出':p[7]!==p[4]?
        (p[4]===sim.geom.handoff[1]?'载托驶出':'进入分线'):(path[i-1]?.[9]==='WEST_X'?'驶向分线':'沿主通道转运')
      if(p[9]==='EMPTY')return p[6]!==p[3]?'空车沿主道返回':'离开交接位'
      if(p[9]==='SORT')return p[6]!==p[3]?'横向辊送':'纵向链送'
      if(p[9]==='SPLIT_RETAIN')return '余垛保持 · 送底托'
      if(p[9]==='LABEL_INDEX')return '送签对位'
      if(p[9]==='LABEL_RETRACT')return '留签退回'
      if(p[9]==='CUT_FILM')return '夹持断膜'
      if(id==='grip'&&p[10].includes('#'))return '第 '+(Number(p[10].split('#')[1])+1)+' 箱 · '+text(p[9])
      return text(p[9])
    }
    const steps=path.flatMap((l,i)=>{
      const base={start:l[1],end:l[2],title:stepName(l,i),key:l[9]}
      if(l[9]!=='CUT_FILM'||id!=='seal')return [base]
      return [
        {...base,end:l[1]+.7,title:'动夹头合拢'},
        {...base,start:l[1]+.7,end:l[1]+1,title:'夹紧预热'},
        {...base,start:l[1]+1,end:l[1]+1.25,title:'切断并收膜'},
        {...base,start:l[1]+1.25,title:'退夹 · 余膜贴合'},
      ]
    })
    result.push({id,label,subject,view,rate,devices,description,steps,from,to})
  }
  const [arrive,finish]=operation(loose,'ADMIT')
  add('arrival','收货并线',loose,'follow',3,ranged(cargo,arrive,finish),'待检道 → 并线辊床','按待检道队首依次送入，转角双链下降后由横向辊道接管。')
  const [weigh,weighed]=operation(loose,'DWS'),[dx,dy]=sim.geom.receipt
  if(weigh>=0)add('measure','量方称重',loose,'measure',2,[...ranged(cargo,weigh,weighed),
    ['DWS',weigh+3,weighed,dx,dy-600,2600,dx,dy+600,2600,'DWS_SCAN',loose]],
    '待检辊床 → 量检门','辊床送到检测位，货物停稳。扫描头沿货物上方移动，读取本批的构造尺寸和重量。')
  const [feed,accepted]=operation(loose,'FEED')
  add('sort','转角分选',loose,'follow',5,ranged(cargo,feed,accepted),
    '量检门 → 转角移载台 → 分选位','辊道停稳，横向双链顶起货物。下一转角先落到辊床，换向后继续输送。')
  const [divert,diverted]=operation(loose,'CELL')
  add('divert','分流到位',loose,'follow',2,ranged(cargo,divert,diverted),
    cargo===selected&&lot.full?'整托直通 → 交接台':'散箱底盘 → 码托机',
    cargo===selected&&lot.full?'带托来货从直通线进入交接台，跳过分托与逐箱码托。':'待组托的来货底盘经双链和辊道换向，送到吸盘取箱位。')
  const replenish=preferred?(enabled(preferred,'SUPPLY')?preferred:undefined):any('SUPPLY')
  if(replenish){
    const [a,b]=operation(replenish,'SUPPLY')
    add('replenish','整垛补托',replenish,'feed',1,ranged('SPLIT',a,b),'备用托垛 → 分托器','夹臂抬至整垛上方，辊道送入下一垛，夹臂复位。')
  }
  const [issue,issued]=operation(loose,'ISSUE')
  add('supply','分托供盘',loose,'feed',1,[...ranged('SPLIT',issue,issued),
    ...ranged(loose,issue,issued).filter(x=>['CHAIN_UP','MAG_FEED','CHAIN_DOWN'].includes(x[9]))],
    '分托叉 → 双链移载台','侧叉托住上层空托，底托单独送往码托位。只剩末托时，直接送出。')
  const [pack,packed]=operation(loose,'ASSEMBLE')
  const grip=ranged('GRIP',pack,packed)
  add('grip','吸盘码托',loose,'packing',2,grip,'真空吸盘 → 空托盘','从原盘顶层逐箱吸取，抬至过渡高度再横移，落箱后才松开并回程。')
  const [rec,end]=operation(loose,'RECYCLE')
  add('recycle','空盘回流',loose,'cycle',1,[...ranged(cargo,rec,end),...ranged('TRAY_LIFT',rec,end).filter(z=>z[9]==='LIFT_HOME')],
    '回空升降机 → 高架辊道','空底盘先横送到升降机，升到回流层后跨过进料线。升降机空载回落。')
  const [film,wrapped]=operation(loose,'FILM')
  add('wrap','缠膜贴标',loose,'wrapper',2,[...ranged(loose,film,wrapped).filter(z=>z[9]==='ROLLER'),
    ...ranged('FILM',film,wrapped).filter(z=>z[9]!=='RING_STOP'),...ranged('LABEL',film,wrapped)],
    '旋臂缠膜机 → 贴标头','旋臂环绕货物升降，停稳夹膜收尾。贴标头携签压向首箱，压贴结束才回撤。')
  add('seal','夹膜收尾',loose,'seal',.5,ranged('FILM',film,wrapped).filter(v=>v[9]==='CUT_FILM'),
    '供膜辊 → 热夹头','夹口合拢，断膜后余膜贴向托货。薄膜只表达送出和收尾行程，不计算拉力。',wrapped-9,wrapped-5.8)
  add('print','贴标特写',loose,'print',1,ranged('LABEL',film,wrapped),
    '打印头 → 首箱外侧','标签在压头上送出，和压头一起前进。贴在首箱外侧后，压头回缩。')
  const [release,ready]=operation(selected,'RELEASE'),[fetch,stopped]=operation(selected,'CART')
  const car=ranged(m,fetch,stopped)
  const raised=car.find(k=>k[9]==='AGV_PICK')?.[2]??Infinity
  add('pad','潜伏顶升',selected,'handoff',1,[...ranged(selected,release,ready),...car.filter(l=>l[2]<=raised)],
    '交接台 → '+m+' 潜伏车','双链台下降，小车低位驶入两轨间。顶板贴住三块底板，托起后再驶出。')
  add('cart','载货转运',selected,'follow',4,car.filter(k=>k[1]>=raised),m+' 潜伏车 → 龙门线','沿主通道转向指定分线，停稳后保持顶板高度，等待吊具接载。')
  const [pick,stored]=operation(selected,'TRANSFER')
  add('bridge','龙门接货',selected,'bridge',1,ranged(slot,pick,stored),m+' 潜伏车 → '+slot+' 侧叉龙门',
    '小车停稳，吊具下降。两侧叉指合拢并承重后起升，落到固定托架后退叉。')
  const [ret,returned]=operation(selected,'RETURN')
  add('empty','空车复位',selected,'follow',4,ranged(m,ret,returned),m+' 潜伏车 → 待命位',
    '龙门落托并撤离后，顶板回落，小车沿原通道空驶返回。')
  const tr=truck.id,door=ranged(tr,sim.instant(tr,'BACK'),sim.instant(tr,'PREPARE',true))
  add('entry','入场核验',tr,'outbound',3,track(tr).filter(q=>q[9]==='GATE_CHECK'),tr+' → 门岗','合同车或外调车进入待靠区。车货均到位且月台可用时，才进入倒车靠台环节。')
  const prep=operation(tr,'PREPARE')
  const gate=['.LOCK','.DOOR','.LIP','.SCAN'].flatMap(k=>ranged(n+k,prep[0],prep[1]))
  add('door','靠台联锁',tr,'dock',5,[...door,...gate,...ranged(tr+'.ROLL',prep[0],prep[1])],
    tr+' → '+n+' 装车口','倒车完成后锁车，开启厢门和月台门，桥板搭接完成后扫描车厢。',undefined,prep[1])
  const stage=tripJob('POSITION'),take=tripJob('PRESENT'),load=tripJob('LOAD')
  if(stage&&take&&load){
    const forks=ranged(f,load[2],load[3])
    add('landing','龙门出托',selected,'landing',1.5,[...ranged(f,stage[2],stage[3]),...ranged(slot,take[2],take[3])],
      slot+' 侧叉龙门 → 取托位','无人叉车先经过空位并停车，龙门再落托。吊具退出后才能正面进叉。')
    add('fork','无人叉装',selected,'inside',2,forks,f+' 无人叉车 → '+tr+' 车厢',
      '空叉对孔后进叉抬升。车身沿通道中心行驶，滑座侧移到厢内货位。左右方向以进厢方向为准。')
  }
  const secure=operation(tr,'SECURE')
  add('check','离场复核',tr,'dock',8,[...['.SCAN','.LOCK','.LIP','.DOOR'].flatMap(k=>ranged(n+k,secure[0],secure[1])),
    ...ranged(tr+'.ROLL',secure[0],secure[1])],n+' 装车口 → P1 复核','模拟复核通过后关厢、收桥、关门、解锁。未通过的车辆保持锁止。',...secure as [number,number])
  add('exit','随车离场',tr,'outbound',3,track(tr).filter(q=>q[9]==='EXIT'),tr+' → 始发出口','每托保持相对车厢坐标，车辆越过出口时才记录离仓。')
  return result
}
