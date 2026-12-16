import type { Geometry, Leg, Lot, Operation, Pos, Result, Shift } from './types'

const never=Infinity
export const point=(p:Leg,t:number):Pos=>{
  const f=Math.min(1,(t-p[1])/(p[2]-p[1]))
  return [p[3]+(p[6]-p[3])*f,p[4]+(p[7]-p[4])*f,p[5]+(p[8]-p[5])*f]
}
function localBox(u:Lot,j:number,base:Pos):Pos {
  const [d,w,h]=u.article,nx=Math.floor(1000/w),ny=Math.floor(1200/d)
  return [base[0]+(j%nx)*w-Math.floor(w*(nx-1)/2),
    base[1]+(Math.floor(j/nx)%ny)*d-Math.floor(d*(ny-1)/2),
    base[2]+150+h*Math.floor(j/(nx*ny))]
}
export type Positions=Map<string,Pos>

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
  constructor(shift:Shift, data:Result) {
    this.shift=shift
    this.data=data
    this.geom=shift.geom
    const times=new Set<number>([0,data.cut,data.ends])
    for (const p of data.legs) {
      if (!this.tracks.has(p[0])) this.tracks.set(p[0],[])
      this.tracks.get(p[0])!.push(p)
    }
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
  positions(t:number):Positions {
    const {geom:g,shift}=this, poses:Positions=new Map()
    const place=(k:string,p?:Pos)=>{ if (p) poses.set(k,p) }
    let n=shift.sec.emptyLot,replaced=0,pad=g.deck,film=g.conveyor
    for (const x of this.data.stock) if (x[0]<=t) {
      n=x[1]
      if (x[2]==='SUPPLY') replaced++
    }
    for (let i=0;i<n;i++) place('PLT'+i,[g.pack[0],18500,g.conveyor+150*i])
    for (let i=replaced;i<4;i++) place('MAG'+i,this.at('MAG'+i,t,[[10750,14100,15600,17100][i],18500,g.conveyor]))
    for (const tr of shift.trips) if (t<this.instant(tr.id,'EXIT',true)) place(tr.id,this.at(tr.id,t))
    for (let i=0;i<2;i++) {
      const c='C'+(i+1),f='F'+(i+1)
      const car=this.at(c,t,[...g.cartHome[i],g.deck])!,fork=this.at(f,t,[g.dock[i],g.homeY,0])!
      place(c,car)
      place(c+'body',[car[0],car[1],0])
      place(f,fork)
      place(f+'body',[g.dock[i],fork[1],0])
    }
    const grip=this.at('GRIP',t,[...g.feed,2650])!
    place('P1',this.at('P1',t,[...g.filmPost,0]))
    place('GRIP',grip)
    place('BRIDGE',[grip[0],20810,3440])
    for (const u of shift.lots) {
      const tr=shift.trips[u.trip]
      if (t<u.at || t>=this.instant(tr.id,'EXIT',true)) continue
      const k=u.id,p=this.leg(k,t),pallet=p?point(p,t):undefined
      const tray=!u.full && t<this.instant(k,'ASSEMBLE',true)?this.at(k+'/tray',t):undefined
      if (!pallet && !tray) continue
      place(k,pallet)
      place(k+'/tray',tray)
      if (pallet && (u.full || t>=this.instant(k,'FILM',true))) place('TAG'+k,pallet)
      if (p && t<p[2]) {
        if (p[9]==='BUFFER_IN') place('R'+(tr.bay+1),pallet)
        if (['BUFFER_OUT','LIFT_TABLE'].includes(p[9])) place('TABLE'+(tr.bay+1),pallet)
        if (p[9]==='OUTFEED') pad=g.conveyor
        if (p[9]==='LOWER_PAD') pad=pallet![2]
        if (p[9]==='WRAP') film+=Math.abs(Math.sin(t/11))*765
      }
      for (let j=0;j<u.pieces;j++) {
        const name=k+'#'+j,move=this.leg(name,t)
        if (move && t<move[2]) place(name,point(move,t))
        else if (!u.full && !move && tray) place(name,localBox(u,u.pieces-1-j,tray))
        else if (pallet) place(name,localBox(u,j,pallet))
      }
    }
    place('PAD',[...g.handoff,pad])
    place('FILM',[g.wrap[0],21750,film])
    return poses
  }
  // A selected truck stays traceable while its cargo has yet to arrive at the bay.
  locate(k:string,t:number,poses:Positions): Pos | undefined {
    const key=k==='ARM'?'GRIP':k==='P2'?'F1':k==='P3'?'F2':k
    const object=poses.get(key)??poses.get(key+'/tray')
    if (key.startsWith('T')) {
      const tr=this.shift.trips.find(j=>j.id===key)
      if (!tr) return
      const loading=this.actors.get(k)?.find(op=>op[1]==='LOAD' && op[2]<=t && t<op[3])
      if (loading) return poses.get('F'+(tr.bay+1))
      if (object) return [object[0],object[1]-tr.box[0]/2,1000]
      if (t>=this.instant(k,'EXIT',true)) return
      const first=tr.units.map(v=>this.shift.lots[v].id).find(id=>poses.has(id)||poses.has(id+'/tray'))
      if (first) return this.locate(first,t,poses)
    }
    if (key==='DWS') return [...this.geom.receipt,800]
    if (key==='N6'||key==='N7') return [this.geom.dock[key==='N6'?0:1],500,1000]
    return object
  }
}
