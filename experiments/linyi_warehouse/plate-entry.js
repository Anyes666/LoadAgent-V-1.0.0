// Stand-alone figure renderer. No enterprise files. The fixture sizes match the synthetic tests.
import {layout,pose} from '../../src/linyiWarehouse/fixture/motion'
import {viewport} from '../../src/linyiWarehouse/fixture/viewport'
import {display} from '../../src/linyiWarehouse/loading/display'
import {prepare,at} from '../../src/linyiWarehouse/loading/plan'
const data=JSON.parse(document.querySelector('#plans').textContent)
const samples={
  BAG:[[280,196,130],7,4], DRUM:[[625,625,965],4,2], LONG:[[2700,150,150],6,3],
  PANEL:[[2400,1200,120],1,1],COIL:[[750,300,750],1,1],ODD:[[1100,800,1000],1,1]
}
function unit(carrier,i) {
  const id='DEMO.'+i
  if(carrier==='PALLET')return {id,carrier,articleMm:[400,300,260],pieces:9,mm:[1200,1000,410],times:{PRESENT:38}}
  const [articleMm,pieces,gridCols]=samples[carrier]
  const spec=data.specs.carriers[carrier]
  const [l,w,h]=articleMm,[L,W,H]=spec.deck_mm,g=spec.gap_mm
  const times={FORM_PRESENT:Math.floor(spec.seconds.load/3)}
  times.FORM_LOAD=spec.seconds.load-times.FORM_PRESENT
  return {id,carrier,pieces,articleMm,mm:[L,W,H+h+spec.cap_mm],gridCols,grossG:spec.tare_g+pieces*10000,
    gridPitchMm:[l+g,w+g],gridOriginMm:[Math.floor((L-Math.ceil(pieces/gridCols)*(l+g)+g)/2),
    Math.floor((W-gridCols*(w+g)+g)/2)],times}
}
function truck(carrier){
  const k=carrier==='PALLET'?3:2
  const units=new Map(),ops=new Map(),trip={id:'DEMO',bay:'DOCK.1',carrier,units:[],placements:[]}
  let x=9450,time=0
  const list=[]
  for(let i=0;i<k;i++){
    const load=unit(carrier,i)
    const [L,W]=load.mm
    x-=L
    if(x<150)throw Error('row too long')
    units.set(load.id,load)
    trip.units.push(load.id)
    trip.placements.push([load.id,x,(2450-W)/2,0])
    x-=50
    for(const [name,s] of Object.entries({POSITION:8,...load.times,...(carrier==='PALLET'?{LOAD:data.loads[i]}:{})})){
      list.push([trip.id,name,time,time,time+s,[]])
      time+=s
    }
  }
  ops.set(trip.id,list)
  return prepare({units,ops,data},trip,trip.units[k-1])
}
const canvas=document.querySelector('canvas')
let chosen='',view,plan
window.show=(v)=>{
  const group=v.area+'-'+v.carrier
  if(group!==chosen){
    if(view)view.dispose()
    chosen=group
    if(v.area==='rig'){
      plan=layout(unit(v.carrier,0),data.specs.carriers[v.carrier])
      view=viewport(canvas,plan)
    }else{
      plan=truck(v.carrier)
      view=display(canvas,data.templates,plan)
    }
    if(!view)throw Error('require GPU')
  }
  if(v.area==='rig'){
    const q=pose(plan,v.step,v.f)
    view.update(q)
    view.reset()
    return [q.support,q.operation]
  }
  const clock=plan.clocks[v.step],q=at(plan,clock[3]+v.f*(clock[4]-clock[3]))
  view.update(q)
  view.reset(v.lens||'跟随')
  return [q.owner,q.action]
}
