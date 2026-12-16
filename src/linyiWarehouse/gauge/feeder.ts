import {Playback} from '../../linyiAutomation/playback'
import type {Assets,Leg,Operation,Result,Balance} from '../../linyiAutomation/types'
export type Feeder={fill:Operation,rail:Leg[],roller:Leg,last:Leg}

/** Compose only the isolated presentation clock. The event ledger stays immutable.
 * The magnified station shows the active stack or an incoming one. The booking
 * balance for the whole warehouse is separate. Never create an idle spare stack. */
export function withFeeder(source:Playback,building:Assets,feeder:Feeder,ordinal:number){
  const s=source.shift, data=source.data, lot=s.lots[0].id
  const count=s.sec.emptyLot-ordinal%s.sec.emptyLot
  const fill=ordinal>0&&count===s.sec.emptyLot
  const duration=fill?s.sec.supply:0
  const cut=source.instant(lot,'ISSUE')
  if(ordinal<0||!Number.isInteger(ordinal)||!Number.isFinite(cut)||s.sec.emptyLot!==8||
    feeder.fill[3]-feeder.fill[2]!==s.sec.supply||feeder.last[2]-feeder.last[1]!==21)
    throw Error('供托轨迹与时钟不符')
  const shift={...s,geom:{...s.geom,sparePallets:0},sec:{...s.sec,emptyLot:count}}
  const adapt=(leg:Leg)=>{
    const row=leg.slice() as Leg
    if(row[1]<cut&&row[2]>cut)throw Error('分离供托时仍有运动穿过工序边界')
    if(row[1]>=cut){row[1]+=duration;row[2]+=duration}
    return row
  }
  const legs=data.legs.filter(m=>!(count===1&&m[0]==='SPLIT')&&
    !(/^E\d+$/.test(m[0])&&Number(m[0].slice(1))>=count)).map(adapt)
  const drives=data.drives.map(adapt)
  const stock=data.stock.map(item=>{
    const r=item.slice() as Balance
    if(r[0]>=cut)r[0]+=duration
    r[1]=r[2]==='OPEN'?(fill?0:count):count-1
    r[4]=fill&&r[2]==='OPEN'?8:0
    return r
  })
  if(count===1){
    const last=feeder.last.slice() as Leg
    last[1]=cut;last[2]=cut+21;last[10]=lot
    legs.unshift(last)
  }
  if(fill){
    const insert=(leg:Leg)=>{
      const row=leg.slice() as Leg
      row[1]+=cut-feeder.fill[2];row[2]+=cut-feeder.fill[2]
      if(row[0]==='MAG1')row[0]='MAG0'
      if(row[0]==='SPLIT')row[10]=lot
      if(row[10]==='MAG1')row[10]='MAG0'
      return row
    }
    const x=s.geom.magFirst+s.geom.magPitch,y=s.geom.magY,z=s.geom.conveyor
    legs.unshift(['MAG0',0,cut,x,y,z,x,y,z,'MAG_WAIT','FEEDER'],...feeder.rail.map(insert))
    drives.push(insert(feeder.roller))
    stock.splice(1,0,[cut+duration,8,'SUPPLY',lot,0])
  }
  const ops=data.ops.map(item=>{
    const r=item.slice() as Operation
    if(r[2]>=cut){r[2]+=duration;r[3]+=duration}
    return r
  })
  if(fill)ops.push([lot,'SUPPLY',cut,cut+duration,'SUPPLY_RAIL',-1,0,'AUTO_REPLENISH'])
  const projected:Result={...data,ops,legs,stock,drives}
  return new Playback(shift,projected,building.plan)
}
