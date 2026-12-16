export const names:Record<string,string>={
  PALLET:'普通托',BAG:'袋装',DRUM:'桶装',LONG:'长条件',PANEL:'板材',COIL:'卷材',ODD:'异形件',
  AUTO:'普通托',FORM:'专用载具',HOLD:'留置',
  FORM_OFF:'未启用专具',FORM_LIMIT:'专具或车厢超限',PRECISION_BLOCK:'旧版坐标误差',SCOPE:'超出货类范围',
  REVIEW:'货性待核',UNRESOLVED:'形态未明',GROUP:'整票成组受限',FILM:'缠膜限位',HANDLING:'设备边界',
  PACKAGING:'包装待核',PLAIN:'箱装假设',DRY:'干货线索',PRECISION:'坐标修正组',CONDITIONAL:'普通候选',
  FRESH:'鲜活线索',FRAGILE:'易碎线索',FOOD:'食品线索',FLUID:'流体线索',CONTENTS:'内装物待核',
  SLOTS:'单元数超限',ROW_LENGTH:'单排长度超限',NO_VEHICLE_SCREEN:'各车型均未通过',
  DECK_LENGTH:'底板长度不足',DECK_WIDTH:'底板宽度不足',UNIT_HEIGHT:'总高受限',PIECE_MASS:'单件超重',
  HEIGHT:'超高',UNIT_WEIGHT:'单元超重',VOLUME:'容量超限',PAYLOAD:'超载',FLOOR_NO_STACK:'单层底面积不足',
}
export const roles:Record<string,string>={
  RFID:'扫描口',REVIEW:'人工复核席',STAGE:'暂存位',BELT:'入料输送线',DWS:'量方称重站',CELL:'码托工位',MAG:'空托机',
  ARM:'吸附机械臂',LIFT:'空盘提升机',WRAP:'缠膜贴标机',PAD:'交接台',AGV:'潜伏搬运车',GANTRY:'龙门移载机',
  TABLE:'专用作业台',TECH:'专具技师',RIG:'专用吊具',SHUTTLE:'重载移载机',DOCK:'装车口',YARD:'调车通道',
  PARK:'候车位',GATE:'门检通道',FORK:'装车设备',INSPECTOR:'固定复核员'
}
export const step:Record<string,string>={
  REGISTER:'登记',SCAN:'入仓扫描',REVIEW:'货性复核',ADMIT:'上料',DWS:'量方称重',FEED:'分拣输送',CELL:'工位对接',
  SUPPLY:'补充空托',ISSUE:'分离供托',ASSEMBLE:'吸取码托',RECYCLE:'空盘回收',FILM:'缠膜贴标',RELEASE:'辊筒接驳',
  CART:'潜伏搬运',TRANSFER:'龙门落位',RETURN:'空车回位',FORM_SETUP:'专具就位',FORM_PICK:'逐件取放',FORM_FIX:'约束固定',
  FORM_TRANSFER:'整具移载',BOOK:'外调确认',INBOUND:'车辆来仓',TRAVEL_IN:'车辆来仓',CHECKIN:'门岗检查',BACK:'倒车靠台',
  PREPARE:'月台准备',POSITION:'叉具定位',PRESENT:'龙门交托',LOAD:'叉装入厢',FORM_PRESENT:'专具交接',FORM_LOAD:'整具进厢',
  SECURE:'固定复核',EXIT:'驶离仓门',ROAD:'在途',UNLOAD:'卸货',RECEIPT:'交接'
}
export const carriers=['PALLET','BAG','DRUM','LONG','PANEL','COIL','ODD']
export const scenarioDetail:Record<string,string>={
  BASE:'半毫米坐标，六类专具，双复核席，时钟 101',
  LEGACY:'沿用旧坐标准入，仅普通托，双复核席，时钟 101',
  BOX:'半毫米坐标，仅普通托，双复核席，时钟 101',
  ONE:'同标准情景，复核席从 2 个减至 1 个',
  C202:'同标准情景，改用第 2 组入仓估计时刻',
  C303:'同标准情景，改用第 3 组入仓估计时刻'
}
export const unitName=(asset:string)=>{
  const [k,i]=asset.split('.')
  return k==='DOCK'?'N'+(5+Number(i)):(roles[k]??k)+(i?' '+i:'')
}
export const txt=(key:string|null|undefined)=>key?names[key]??key:'—'
const pad=(n:number)=>String(Math.floor(n)).padStart(2,'0')
export const day=(s:number)=>'04-'+pad(1+Math.floor(s/86400))
export const hhmmss=(s:number)=>pad((s/3600)%24)+':'+pad(s%3600/60)+':'+pad(s%60)
export const clock=(s:number|null|undefined)=>s==null?'—':day(s)+' '+hhmmss(s)
export const hms=(s:number)=>pad(s/3600)+':'+pad(s%3600/60)+':'+pad(s%60)
export const duration=(s:number|null|undefined)=>{
  if(s==null)return '—'
  const r=Math.round(Math.abs(s))
  return (s<0?'−':'')+(r>=3600?Math.floor(r/3600)+'时'+pad((r%3600)/60)+'分':r>=60?Math.floor(r/60)+'分'+pad(r%60)+'秒':r+'秒')
}
export const number=(n:number,d=0)=>n.toLocaleString('zh-CN',{maximumFractionDigits:d})
export const pct=(f:number|null,d=1)=>f==null?'—':(f*100).toFixed(d)+'%'
export const fen=(value:number|null|undefined)=>value==null?'未知':(value<0?'−':'')+'¥'+(Math.abs(value)/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
export const joinMm=(a:number[])=>a.map(n=>number(n,1)).join(' × ')+' mm'
export const safe=(value:unknown)=>{
  if(value==null)return ''
  const raw=String(value)
  return '"'+(/^\s*[=+@-]/.test(raw)&&typeof value!=='number'?"'":'')+raw.replaceAll('"','""')+'"'
}
export function csv(name:string,rows:unknown[][]){
  const blob=new Blob(['\ufeff'+rows.map(row=>row.map(safe).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'})
  const url=URL.createObjectURL(blob)
  const link=document.createElement('a')
  link.href=url;link.download=name+'.csv';document.body.appendChild(link);link.click();link.remove()
  setTimeout(()=>URL.revokeObjectURL(url),5000)
}
