import type { Assets, Geometry, Leg, Lot, Operation, Pos, Result, Shift } from './types'

const never=Infinity
export function ramp(x:number) {
  if (x<=0||x>=1) return x<=0?0:1
  if (x<.15) return x*x/.255
  if (x>.85) return 1-(1-x)*(1-x)/.255
  return (x-.075)/.85
}
export const point=(p:Leg,t:number):Pos=>{
  const f=ramp((t-p[1])/(p[2]-p[1]))
  return [p[3]+(p[6]-p[3])*f,p[4]+(p[7]-p[4])*f,p[5]+(p[8]-p[5])*f]
}
function localBox(u:Lot,j:number,base:Pos):Pos {
  const [d,w,h]=u.article,nx=Math.floor(1000/w),ny=Math.floor(1200/d)
  return [base[0]+(j%nx)*w-Math.floor(w*(nx-1)/2),
    base[1]+(Math.floor(j/nx)%ny)*d-Math.floor(d*(ny-1)/2),
    base[2]+150+h*Math.floor(j/(nx*ny))]
}
export class Positions extends Map<string,Pos> {
  rotation=new Map<string,number>()
  stretch=new Map<string,Pos>()
  drives:Leg[]=[]
  film?:{id:string;top:number;revolutions:number}
}

/** Samples an arbitrary moment. No dependency on playback order or display frame rate. */
export class Playback {
  shift: Shift
  data: Result
  geom: Geometry
  tracks=new Map<string,Leg[]>()
  index=new Map<string,Operation>()
  actors=new Map<string,Operation[]>()
  owner=new Map<string,Operation>()
  instants:number[]
  tables:Assets['plan']['tables']
  constructor(shift:Shift, data:Result, plan?:Assets['plan']) {
    this.shift=shift
    this.data=data
    this.geom=shift.geom
    const times=new Set<number>([0,data.cut,data.ends])
    for (const p of data.legs) {
      if (!this.tracks.has(p[0])) this.tracks.set(p[0],[])
      this.tracks.get(p[0])!.push(p)
    }
    this.tables=plan?.tables??[...this.tracks.keys()].filter(k=>/^L\d+\./.test(k)).map(k=>{
      const [x,y]=k.slice(1).split('.').map(Number)
      return [k,x,y,this.geom.conveyor]
    })
    for (const op of data.ops) {
      const k=op[0]
      this.index.set(k+'|'+op[1],op)
      if (!this.actors.has(k)) this.actors.set(k,[])
      this.actors.get(k)!.push(op)
      if (op[1]==='LOAD') this.owner.set(op[7],op)
      times.add(op[2])
      times.add(op[3])
    }
    this.instants=[...times].sort((a,b)=>a-b)
  }
  instant(k:string,action:string,end=false) { return this.index.get(k+'|'+action)?.[end?3:2]??never }
  leg(k:string,t:number) {
    const path=this.tracks.get(k)
    if (!path || t<path[0][1]) return undefined
    let a=0,b=path.length
    while (a+1<b) {
      const j=(a+b)>>1
      if (path[j][1]<=t) a=j
      else b=j
    }
    return path[a]
  }
  at(k:string,t:number,def?:Pos) {
    const p=this.leg(k,t)
    return p?point(p,t):def
  }
  active(k:string,t:number) {
    const p=this.leg(k,t)
    return p&&t<p[2]?p:undefined
  }
  positions(t:number):Positions {
    const {geom:g,shift}=this, poses=new Positions()
    const place=(k:string,p?:Pos)=>{if(p)poses.set(k,p)}
    const stretch=(k:string,x:number,y:number,z:number,h:number)=>{
      if(h>.01){place(k,[x,y,z]);poses.stretch.set(k,[1,1,h/100])}
    }
    // Each pop-up, along with its pre-position and empty return, has its own actuator track.
    for (const [id,x,y,z] of this.tables) {
      const hub=this.at(id,t,[x,y,z])!
      place(id,hub)
      for(let j=0;j<4;j++)stretch(id+'ram'+j,hub[0]+(j%2?415:-415),hub[1]+(j<2?-545:545),314,hub[2]-454)
    }
    for(const d of this.data.drives)if(d[1]<=t&&t<d[2]) poses.drives.push(d)
    const pad=this.at('PAD',t,[...g.handoff,g.chain])!
    place('PAD',pad)
    for(let j=0;j<4;j++)stretch('LIFT'+j,pad[0]+(j%2?415:-415),pad[1]+(j<2?-560:560),128,pad[2]-268)
    place('TRAY_LIFT',this.at('TRAY_LIFT',t,[...g.returns,g.conveyor]))
    const issued=this.data.stock.filter(p=>p[0]<=t&&p[2]==='ISSUE').length
    for(let j=issued;j<shift.sec.emptyLot+g.sparePallets;j++){
      const index=Math.floor(j/8)
      const b=this.at('MAG'+index,t,[g.magFirst+index*g.magPitch,g.magY,g.conveyor])!
      place('E'+j,this.at('E'+j,t,[b[0],b[1],b[2]+(j%8)*150]))
    }
    const [gap,gy,gz]=this.at('SPLIT',t,[g.jawOut,g.magY,g.conveyor+150-g.pocket])!
    place('XL',[g.magFirst-gap,gy,gz]);place('XR',[g.magFirst+gap,gy,gz])
    place('XC',[g.magFirst,gy,2200])
    for (let j=0;j<2;j++)stretch('XS'+j,g.magFirst+(j?gap:-gap),gy,gz+318,2200-gz-318)
    const grip=this.at('GRIP',t,[...g.feed,2640])!
    place('GRIP',grip);place('ARM',[grip[0],g.pack[1],3505]);place('SLIDE',[grip[0],grip[1],3824])
    stretch('MAST',grip[0],grip[1],grip[2]+221,3825-grip[2]-221)
    const [turns,,high]=this.at('FILM',t,[0,0,g.conveyor+236])!
    const angle=turns*Math.PI/500
    place('FILM',[...g.wrap,high]);place('SPIN',[...g.wrap,2750])
    poses.rotation.set('FILM',angle);poses.rotation.set('SPIN',angle)
    const ring=this.active('FILM',t),cut=ring?.[9]==='CUT_FILM'?t-ring[1]:-1
    const closed=cut<0?0:ramp(cut/.7)-ramp((cut-1.25)/.75)
    const cos=Math.cos(angle),sin=Math.sin(angle),jaw=790+24*closed
    place('NIP',[g.wrap[0]+228*cos-jaw*sin,g.wrap[1]+228*sin+jaw*cos,high])
    poses.rotation.set('NIP',angle)
    if(ring&&['FILM_UP','FILM_DOWN','CUT_FILM','RING_STOP'].includes(ring[9])) {
      const u=shift.lots.find(k=>k.id===ring[10])!
      const rev=ring[9]==='FILM_UP'||ring[9]==='FILM_DOWN'?
        (turns-ring[3])/1000+(ring[9]==='FILM_UP'?0:3):6
      poses.film={id:u.id,top:ring[9]==='FILM_UP'?high:g.conveyor+u.envelope[2]-117,revolutions:rev}
      // The free film span reaches the exposed tangent of the bottom carton layer.
      // The nip closes before the free tail winds onto the load.
      if(ring[9]!=='RING_STOP'){
        const sx=244*cos-814*sin,sy=244*sin+814*cos
        const [d,w]=u.article,cols=Math.floor(1000/w),rows=Math.floor(1200/d)
        let best=-Infinity,tx=0,ty=0
        const cover=1-ramp((high-g.conveyor-267)/80)
        const capacity=cols*rows,tailCount=1+(u.pieces-1)%capacity
        const lastBase=g.conveyor+150+Math.floor((u.pieces-1)/capacity)*u.article[2]
        const neck=ramp((high-lastBase-117)/Math.max(1,u.article[2]-234))
        for(let j=-1;j<Math.min(u.pieces,cols*rows);j++){
          if(j<0&&cover<1e-7)continue
          const [cx,cy]=j<0?[0,0]:localBox(u,j,[0,0,0])
          for(const i of [-1,1])for(const h of [-1,1]){
            let x=j<0?i*503*cover-Math.floor((cols-1)*w/2)*(1-cover):cx+i*(w/2+3),y=j<0?h*603*cover-Math.floor((rows-1)*d/2)*(1-cover):cy+h*(d/2+3)
            if(j>=tailCount&&u.pieces>capacity) {
              x=x*(1-neck)-Math.floor((cols-1)*w/2)*neck
              y=y*(1-neck)-Math.floor((rows-1)*d/2)*neck
            }
            const dx=x-sx,dy=y-sy
            const turn=Math.atan2(sy*dx-sx*dy,-sx*dx-sy*dy)
            if(turn>best){best=turn;tx=x;ty=y}
          }
        }
        const lead=ring[9]==='FILM_UP'?ramp((t-ring[1])/.65):1
        const tail=cut<0?0:ramp(cut-1)
        const dx=tx-sx,dy=ty-sy,length=(lead-tail)*Math.hypot(dx,dy)
        if(length>=.01) {
          place('WEB',[g.wrap[0]+sx+(lead+tail)*dx/2,g.wrap[1]+sy+(lead+tail)*dy/2,high])
          poses.rotation.set('WEB',Math.atan2(dy,dx));poses.stretch.set('WEB',[length/100,1,1])
        }
      }
    }
    const label=this.at('LABEL',t,[g.wrap[0],g.wrap[1]-1180,740])!
    place('LABEL',label);place('GUIDE',[label[0],19367,label[2]])
    place('PISTON',[label[0],19460,label[2]])
    poses.stretch.set('PISTON',[1,(label[1]-19460-142)/100,1])
    for (const u of shift.lots) {
      const from=this.instant(u.id,'DWS')+3,end=this.instant(u.id,'DWS',true)
      if(t<from||t>=end)continue
      const y=g.receipt[1]-600+1200*ramp((t-from)/(end-from))
      place('DWS',[g.receipt[0],y,2600]);place('DWS2',[g.receipt[0],y,g.conveyor+2+u.envelope[2]])
    }
    for (const tr of shift.trips) {
      const p=this.at(tr.id,t)
      if (!p||t>=this.instant(tr.id,'EXIT',true))continue
      place(tr.id,p)
      place(tr.id+'.SHELL',p)
      const movement=this.active(tr.id,t)
      if(movement?.[9]==='BACK')place(tr.id+'.BACKING',p)
      if(movement?.[9]==='GATE_CHECK')place('N'+(tr.bay+6)+'.ARRIVING',[p[0],g.waitingY,0])
      if(movement?.[9]==='EXIT')place('N'+(tr.bay+6)+'.DISPATCH',[p[0],g.gateY,0])
      const z=this.at(tr.id+'.ROLL',t,[0,0,0])![2]
      place(tr.id+'.ROLL',[p[0],p[1],z])
      stretch(tr.id+'.SLATS',p[0],p[1],z+88,tr.door[1]-z)
    }
    for (let i=0;i<2;i++) {
      const c='C'+(i+1),f='F'+(i+1),cr='G'+(i+1),d='N'+(i+6),x=g.dock[i]
      const car=this.at(c,t,[...g.cartHome[i],g.cartLow])!,fork=this.at(f,t,[x,g.homeY,0])!
      place(c,car);place(c+'base',[car[0],car[1],0])
      for(let j=0;j<2;j++)stretch(c+'ram'+j,car[0]+300*j-150,car[1],140,car[2]-170)
      place(f,fork);place(f+'base',[x,fork[1],0]);place(f+'guide',[x,fork[1],fork[2]])
      const head=this.at(cr,t,[g.slot[i],g.portalY,g.cranePark])!
      const jaw=this.at(cr+'.J',t,[g.jawOut,0,0])![0]
      place(cr,head);place(cr+'beam',[g.slot[i],head[1],g.longBeam]);place(cr+'motor',[head[0],head[1],g.headBeam])
      place(cr+'L',[head[0]-jaw,head[1],head[2]]);place(cr+'R',[head[0]+jaw,head[1],head[2]])
      for(let j=0;j<4;j++)stretch(cr+'wire'+j,head[0]+(j%2?340:-340),head[1]+(j<2?-112:112),
        head[2]+2010,g.headBeam-head[2]-2010)
      const door=this.at(d+'.DOOR',t,[x,0,0])!
      place(d+'.DOOR',door);stretch(d+'.CURTAIN',x,0,door[2]+162,3268-door[2])
      const dog=this.at(d+'.LOCK',t,[x,-650,-1050])!
      place(d+'.LOCK',dog);stretch(d+'.PLUNGER',x,-650,-1088,dog[2]+1058)
      const lip=this.at(d+'.LIP',t,[x,0,0])!
      place(d+'.LIP',lip)
      // Lamps follow port ownership. Blue-green indicates latched equipment, never permission to drive.
      const blocked=shift.trips.some(u=>u.bay===i&&u.id===shift.cases.find(v=>v.id===this.data.id)?.safety&&t>=this.instant(u.id,'SECURE',true))
      const lamp=blocked?'FAULT':dog[2]===-520&&lip[1]===-g.truckGap?'DOCKED':dog[2]>-1050?'BUSY':''
      if(lamp)place(d+'.'+lamp,[x,0,0])
      if(lip[1]<-.001){
        place(d+'.TAIL',[x,496+lip[1],0])
        poses.stretch.set(d+'.TAIL',[1,-lip[1]/100,1])
      }
      if(this.active(d+'.SCAN',t))place(d+'.SCAN',this.at(d+'.SCAN',t))
    }
    for (const u of shift.lots) {
      const tr=shift.trips[u.trip]
      if (t<u.at || t>=this.instant(tr.id,'EXIT',true)) continue
      const k=u.id,pallet=this.at(k,t)
      const tray=!u.full && t<this.instant(k,'RECYCLE',true)-7?this.at(k+'/tray',t):undefined
      if (!pallet && !tray) continue
      place(k,pallet);place(k+'/tray',tray)
      const finish=this.instant(k,'FILM',true)
      if(pallet&&(u.full||t>=finish-8)){
        const [x,y,z]=localBox(u,0,pallet)
        const ty=y-u.article[0]/2,printing=!u.full&&t<finish-3
        place('tag'+k,printing?[label[0],Math.min(ty,label[1]+1),label[2]]:[x,ty,z+Math.floor(u.article[2]/2)])
        poses.stretch.set('tag'+k,[printing?Math.max(.001,ramp(t-finish+8)):1,.1,1])
      }
      for (let j=0;j<u.pieces;j++) {
        const name=k+'#'+j,move=this.leg(name,t)
        if (move && t<move[2]) place(name,point(move,t))
        else if (!u.full && !move && tray) place(name,localBox(u,u.pieces-1-j,tray))
        else if (pallet) place(name,localBox(u,j,pallet))
      }
    }
    return poses
  }
  // A selected truck stays traceable while its cargo has yet to arrive at the bay.
  locate(k:string,t:number,poses:Positions): Pos | undefined {
    const key=k==='ARM'?'GRIP':k
    const object=poses.get(key)??poses.get(key+'/tray')
    if (/^T\d\d$/.test(key)) {
      const tr=this.shift.trips.find(j=>j.id===key)
      if (!tr) return
      const loading=this.actors.get(k)?.find(op=>op[1]==='LOAD' && op[2]<=t && t<op[3])
      if (loading) return poses.get('F'+(tr.bay+1))
      if (object) return [object[0],object[1]-tr.box[0]/2,1000]
      if (t>=this.instant(k,'EXIT',true)) return
      const first=tr.units.map(v=>this.shift.lots[v].id).find(id=>poses.has(id)||poses.has(id+'/tray'))
      if (first) return this.locate(first,t,poses)
    }
    if(key==='P1')return [...this.geom.operatorDesk,1200]
    if(key==='SPLIT')return [this.geom.magFirst,this.geom.magY,880]
    if(key==='LABEL'||key==='FILM')return [...this.geom.wrap,1000]
    if (key==='DWS') return [...this.geom.receipt,800]
    if (key==='N6'||key==='N7') return [this.geom.dock[key==='N6'?0:1],500,1000]
    return object
  }
}
