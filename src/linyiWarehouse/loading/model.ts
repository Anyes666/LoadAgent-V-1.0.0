import {Group, InstancedMesh, Mesh, BoxGeometry, MeshStandardMaterial} from 'three'
import {group, metal as m, Parts, signs} from '../fixture/parts'
import {platform} from '../fixture/deck'
import {article} from '../fixture/articles'
import {runnerPads} from '../fixture/motion'
import type {Load,PortFrame,Seat} from './plan'

type Piece=[number,number,number,number,number,number,number,string]
type Models=Record<string,Piece[]>
// Native mm axes are across, away from trailer, and up. Convert the bottom z
// origin to a centre once, using the same local axes for the truck and forks.
function template(parts:Parts,root:Group,source:Piece[]) {
  const n=group(root)
  for(const [a,b,h,w,l,d,c,kind] of source){
    const x=-b*.001,y=(h+d/2)*.001,z=-a*.001
    if(kind==='box')parts.box(n,c,x,y,z,l*.001,d*.001,w*.001)
    else if(kind==='x')parts.cylinder(n,c,x,y,z,l*.001,w*.001,'z')
    else if(kind==='y')parts.cylinder(n,c,x,y,z,w*.001,l*.001,'x')
    else if(kind==='z')parts.cylinder(n,c,x,y,z,w*.001,d*.001)
    else throw Error('未知车体构件')
  }
  return n
}

function makeLoad(parts:Parts,root:Group,models:Models,load:Load) {
  const item=group(root),p=load.rig
  item.name='unit'
  if(p){
    const deck=platform(parts,item,p,false)
    deck.base.position.y=0
    deck.tighten(1)
    p.stations.forEach(({to},i)=>article(parts,item,p,i).position.set(to.x,p.base,to.z))
  }else{
    template(parts,item,models.pallet)
    const {articleMm:[d,w,h],pieces}=load.unit
    const cols=Math.floor(1000/w),rows=Math.floor(1200/d)
    for(let j=0;j<pieces;j++){
      const x=((rows-1)*.5-Math.floor(j/cols))*d*.001
      const z=((cols-1)*.5-j%cols)*w*.001
      const unit=group(item,x,.15,z)
      const a=d*.001,b=h*.001,c=w*.001
      parts.box(unit,j%2?0xbd8149:0xd19859,0,b/2,0,a-.004,b-.003,c-.003)
      parts.box(unit,0xe9b879,0,b-.001,0,a-.004,.002,Math.min(.045,c*.11))
      parts.box(unit,0xe9b879,0,b/2,0,a-.002,b-.003,Math.min(.045,c*.11))
      parts.box(unit,0xfaf1d5,-a*.16,b*.56,c*.5-.001,a*.31,b*.29,.002)
      for(let i=0;i<5;i++)parts.box(unit,m.dark,a*(-.26+i*.04),b*.565,c*.5-.0002,a*.017,b*.15,.0004)
    }
    const veil=new Mesh(new BoxGeometry(1.199,h*.001,.999),new MeshStandardMaterial({
      color:0xbdd9dc,roughness:.32,transparent:true,opacity:.105,depthWrite:false}))
    veil.position.y=.15+h/2000
    item.add(veil)
  }
  item.position.copy(load.at)
  return item
}

function portal(parts:Parts,root:Group,models:Models,s:Seat){
  const g=s.stock
  for(const dir of signs){
    const end=dir>0?(s.bay?4.28:4.60):(s.bay?-4.70:-4.38)
    for(const sign of signs) {
      const x=s.landing+2.3*sign
      parts.box(root,m.frame,x,2.42,g.z+end,.16,4.84,.16)
      parts.box(root,m.yellow,x,.36,g.z+end,.205,.72,.205)
      parts.box(root,m.dark,x,.03,g.z+end,.34,.06,.326)
    }
    parts.box(root,m.frame,g.x,4.875,g.z+end,4.76,.07,.18)
    parts.box(root,m.zinc,g.x,4.92,g.z+end,4.76,.02,.09)
    parts.box(root,m.painted,g.x+dir*.495,.205,g.z,.115,.03,1.1)
    for(const edge of signs) parts.box(root,m.dark,g.x+dir*.495,.095,g.z+edge*.415,.115,.19,.115)
  }
  template(parts,root,models['beam'+s.bay]).position.set(g.x,4.93,g.z)
  const hoist=template(parts,root,models.trolley),head=template(parts,root,models.head)
  const left=template(parts,root,models.left),right=template(parts,root,models.right)
  const wire=group(root)
  for(const a of signs)for(const b of signs)parts.cylinder(wire,m.dark,.112*a,.5,.34*b,.012,1)
  const base=template(parts,root,models.fork),fork=template(parts,root,models.carriage)
  const guide=template(parts,root,models.liftGuide)
  base.name='machine';fork.name='fork'
  return (f:PortFrame)=>{
    const {x,y,z}=f.head
    hoist.position.set(x,5.29,z)
    head.position.copy(f.head)
    left.position.set(x,y,z+f.jaw)
    right.position.set(x,y,z-f.jaw)
    wire.position.set(x,y+2.01,z)
    wire.scale.y=5.29-(y+2.01)
    base.position.set(f.fork.x,0,0)
    fork.position.copy(f.fork)
    guide.position.copy(f.fork)
  }
}

function tooling(parts:Parts,root:Group,s:Seat){
  const p=s.load.rig!,src=s.stock,L=p.length,W=p.width
  const wheels=group(root),upper=group(root)
  const fork=group(root),chassis=group(root)
  fork.name='lateral';upper.name='skates'
  const legs:Group[]=[]
  for(const sign of signs){
    const station=group(root,src.x+L*.44*sign,0,src.z)
    parts.box(station,m.frame,0,p.rest-.051,0,.082*L,.07,W)
    for(const [a,b] of runnerPads)parts.box(station,m.rubber,0,p.rest-.008,W*(a+b)/2,.082*L,.016,W*(b-a))
    for(const n of signs)parts.box(station,m.dark,0,(p.rest-.086)/2,n*.37*W,.075*L,p.rest-.086,.124)
    // Each removable skate has an undercarriage that stays on the floor.
    const z=sign*.26*W
    parts.box(wheels,m.dark,0,.027,z,L-.11,.022,.122*W)
    parts.box(upper,m.frame,0,-.014,z,L-.064,.022,.129*W)
    parts.box(upper,m.yellow,0,-.0015,z,L-.066,.003,.124*W)
    const n=Math.ceil(L/.39)
    for(let i=0;i<=n;i++){
      const x=(L-.18)*(i/n-.5)
      for(const j of signs)parts.cylinder(wheels,m.rubber,x,.022,z+j*.069*W,.044,.013*W,'z')
      const leg=group(wheels,x,.038,z);legs.push(leg)
      parts.box(leg,m.zinc,0,.5,0,.07,1,.073*W)
    }
    const cx=sign*L*.22
    parts.box(fork,m.yellow,cx,-.021,-.07,L*.086,.042,W+.14)
    parts.box(fork,m.frame,cx,.33,-.5*W-.13,L*.086,.69,.12)
    parts.box(chassis,m.dark,cx,.50,-.5*W-.225,L*.095,1,.067)
    parts.box(chassis,m.light,cx,.52,-.5*W-.238,L*.058,1.04,.062)
    parts.cylinder(chassis,m.green,cx,1.09,-.5*W-.23,.079,.098)
    for(const j of signs){
      parts.cylinder(chassis,m.rubber,cx,.096,-.5*W-.42+j*.15,.192,L*.049,'x')
      parts.cylinder(chassis,m.zinc,cx,.096,-.5*W-.42+j*.15,.084,L*.051,'x')
    }
  }
  parts.box(chassis,m.painted,0,.245,-W*.5-.451,L*.63,.181,.432)
  parts.box(chassis,m.dark,0,.336,-W*.5-.46,L*.54,.048,.439)
  parts.box(chassis,m.yellow,0,.448,-W*.5-.463,L*.33,.187,.416)
  return (f:PortFrame)=>{
    wheels.position.x=f.skates.x
    upper.position.copy(f.skates)
    for(const leg of legs)leg.scale.y=f.skates.y-.025-.038
    fork.position.copy(f.side)
    chassis.position.set(f.side.x,0,f.side.z)
  }
}
export function loadingModel(models:Models,s:Seat){
  const root=new Group(),parts=new Parts()
  template(parts,root,models.truck_T02)
  template(parts,root,models.level)
  template(parts,root,models.trailerRoll).position.y=2.90
  parts.box(root,0x819faa,-9.24,-.633,0,17.52,.934,17)
  parts.box(root,0xa5b8c2,-9.24,-.136,0,17.52,.06,17)
  parts.box(root,0xd9e4e7,-9.45,-.053,0,16.96,.106,17)
  parts.box(root,m.zinc,-.733,-.044,0,.474,.088,3)
  for(const a of signs){
    parts.box(root,0xe1eaed,-.725,-.053,5*a,.49,.106,7)
    parts.box(root,m.rubber,-.407,-.506,a*1.354,.146,.548,.234)
    parts.box(root,m.yellow,-.33,-.348,a*1.354,.008,.088,.234)
    parts.box(root,m.painted,-8.22,.001,a*1.48,15.12,.002,.046)
    parts.box(root,m.yellow,-.571,-.006,a*1.79,.156,.012,.127)
    parts.box(root,m.zinc,.005,1.45,1.238*a,.035,2.9,.035)
    parts.box(root,m.frame,9.592,1.45,1.24*a,.041,2.9,.04)
    parts.box(root,0xcddade,4.8,2.896,1.24*a,9.6,.029,.025)
    for(let i=0;i<9;i++){
      parts.box(root,m.yellow,-.687-i*.34,.002,a*1.56,.213,.004,.075,0,a*.39)
      parts.box(root,0x99aeb3,1+i,.001,a*1.082,.013,.002,.22)
      parts.box(root,0x68999a,1+i,.75,-1.262,.018,1.05,.012)
    }
  }
  const side=new Mesh(new BoxGeometry(9.55,2.67,.011),new MeshStandardMaterial({
    color:0x72babc,opacity:.13,transparent:true,depthWrite:false}))
  side.position.set(4.79,1.55,-1.257)
  root.add(side)
  const update=s.standard?portal(parts,root,models,s):tooling(parts,root,s)
  const cargos=s.group.slice(0,s.seq+1).map(it=>makeLoad(parts,root,models,it))
  parts.bake()
  const active=cargos.at(-1)!
  return {root,cargos,update(q:PortFrame){active.position.copy(q.point);update(q)}}
}

export function disposeModel(root:Group){
  const used=new Set<{dispose():void}>()
  root.traverse(node=>{
    if(node instanceof InstancedMesh)node.dispose()
    if(node instanceof Mesh){
      used.add(node.geometry)
      for(const m of [node.material].flat())used.add(m)
    }
  })
  for(const resource of used)resource.dispose()
}
