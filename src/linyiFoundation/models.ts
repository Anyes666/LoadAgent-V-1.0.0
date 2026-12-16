import * as T from 'three'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { instancedContactShadow, disposeContactShadow } from '../centre3d/contactShadow'
import type { Block, Pos, Shift } from './types'
import type { Positions } from './playback'

// One metre per Three.js unit, X east, Y up, Z south. Origins match the native ledger.
type Kind='box'|'round'|'wheel'|'pole'
type Element={key:string; shape:Kind; dx:number; dy:number; dz:number; w:number; d:number; h:number; color:number}
type Batch={mesh:T.InstancedMesh; parts:Element[]; ids:string[]}
type Shadow=[string,number,number,number,number,number]
export const worldPoint=(p:Pos)=>new T.Vector3(p[0]/1000,p[2]/1000,p[1]/1000)
const steel=0x415c71, night=0x243949, rubber=0x1e2e3d, white=0xf4f7fb, amber=0xf69b27, teal=0x008d87
const gray=0xaebfca, dark=0x223950, glass=0x225469
const paint:Record<number,number>={
  0xd5dee2:0xecf0f1,0x788893:0x869ba8,0x91a3ad:0xb8c6cb,0xbfdacf:0xd8eae4,0xc2d0da:0xd5e0e6,
  0x819daa:0x8baab6,0x97adbb:0xb4c5ce,0xce8234:0xc2814c,0x174d6a:0x395569,0xc5d1d7:0xdbe4e8,
  0x369189:0x35968c,0x426074:0x496575,0xb0bfc8:0xc8d5de,0x117d76:0x087e79,0x8aadaa:0x83b9b1,
}
function partsFor(shift:Shift,building:Block[]) {
  const fixed:Element[]=[],parts:Element[]=[],shadows:Shadow[]=[]
  const add=(key:string,dx:number,dy:number,dz:number,w:number,d:number,h:number,color:number,shape:Kind='box')=>{
    ;(key?parts:fixed).push({key,dx,dy,dz,w,d,h,color,shape})
  }
  for (const [x,y,z,w,d,h,col,group] of building) {
    const deck=group==='rack'&&w>2100
    add('',x,y,z,w,d,h,deck?0x99aebc:(paint[col]??col))
    if (deck) {
      for (const side of [-1,1]) add('',x+side*1057,y,z,54,d,112,0xd28d47)
    }
    if (group==='door' && h===3030) {
      for (let i=-1;i<2;i++) add('',x+i*970,y+(y===0?-104:104),1730,710,48,300,0x536d81)
    }
    if (group==='stage' && h===37) {
      for (let j=-2;j<3;j++) add('',x+j*196,y,z+h,94,1020,6,0x92a9b5)
    }
  }
  // Roller ribs and painted marks make motion and rack orientation readable at close range.
  for (const [x,y,z,w,d,h,,group] of building) {
    if (group!=='belt' || h!==12) continue
    const north=d>w
    for (let j=220;j<Math.max(d,w);j+=355) {
      const u=j-Math.max(d,w)/2
      add('',x+(north?0:u),y+(north?u:0),z+h,north?w-32:53,north?53:d-32,5,0xc1d4d6)
    }
  }
  for (const x of shift.geom.dock) {
    add('',x,-655,-28,3100,1230,25,0x526c78)
    for (let j=-3;j<=3;j++) add('',x+j*390,1425,29,190,135,7,0xffbe48)
  }
  for (const u of shift.lots) {
    const k=u.id
    add(k,0,0,0,1000,1200,20,0x906337)
    for (const side of [-436,0,436]) add(k,side,0,20,side===0?96:128,1200,95,0xb0793e)
    add(k,0,0,115,1000,1200,35,0xd7a269)
    if (!u.full) {
      add(k+'/tray',0,0,0,1040,1240,143,0x4c7087,'round')
      add(k+'/tray',0,0,143,1040,1240,7,0x90acbb)
    }
    const [d,w,h]=u.article
    for (let j=0;j<u.pieces;j++) {
      const id=k+'#'+j
      const color=[0xc7843f,0xe0a255,0xe8b36d,0xc99050][(u.rank+j)%4]
      add(id,0,0,0,w-5,d-5,h,color)
      add(id,0,0,h-3,34,d-4,4,0xf9d7a0)
      add(id,0,d/2-2,h-67,34,4,67,0xf3c890)
      add(id,w*.23,d/2-1,h*.35,80,4,62,0xfff7df)
    }
    add('TAG'+k,0,602,230,236,12,174,white)
    add('TAG'+k,0,611,266,159,8,39,steel)
    add('TAG'+k,0,611,353,206,9,31,u.trip%2?0x4483b0:teal)
    shadows.push([k,0,0,-8,1530,1720])
  }
  for (let i=0;i<8;i++) add('PLT'+i,0,0,0,1000,1200,137,0xd9a16b)
  for (let i=0;i<4;i++) for (let j=0;j<8;j++) add('MAG'+i,0,0,150*j,1000,1200,137,0xc28e58)
  for (let b=1;b<=2;b++) {
    const c='C'+b,body=c+'body', f='F'+b, frame=f+'body'
    add(body,0,0,46,750,1240,119,teal,'round')
    for (const m of [-1,1]) {
      add(body,0,607*m,78,625,56,75,0x42f5cd)
      for (const j of [-1,1]) add(body,m*327,370*j,0,108,135,135,rubber,'wheel')
    }
    add(c,0,0,-173,490,550,137,night)
    add(c,0,0,-42,760,980,42,0x238a8c)
    add(c,0,0,-5,390,260,6,0xdaeeeb)
    shadows.push([body,0,0,47,1230,1870])
    // The carriage can side-shift, the mast and chassis stay on the lane centre.
    for (const m of [-1,1]) {
      add(f,m*230,44,67,125,1132,48,0x324d61)
      add(frame,m*500,732,90,132,137,2190,steel)
      add(frame,m*551,2100,950,78,97,1160,steel)
      add(frame,m*533,1140,955,70,88,1170,night)
      add(frame,m*589,1630,581,64,1160,137,amber)
      for (const [y,diam] of [[1040,535],[2200,485]]) {
        add(frame,m*613,y,0,235,diam,diam,rubber,'wheel')
        add(frame,m*723,y,diam*.23,31,diam*.54,diam*.54,0x8c9eac,'wheel')
        add(frame,m*738,y,diam*.355,23,diam*.29,diam*.29,0x2a4051,'wheel')
      }
    }
    add(f,0,639,66,790,78,728,0x3d556b)
    add(frame,0,1610,224,1230,1760,466,amber,'round')
    add(frame,0,2135,683,1280,736,469,0xee9527,'round')
    add(frame,0,2510,751,785,25,157,night)
    add(frame,0,1100,555,970,214,430,night)
    add(frame,0,1660,708,565,560,693,night,'round')
    add(frame,0,1470,1010,406,352,478,teal,'round')
    add(frame,0,1390,1485,293,282,262,0xdb9e66,'round')
    add(frame,0,1390,1695,340,360,130,amber,'pole')
    add(frame,0,1480,2110,1390,1460,110,0xffb031,'round')
    for (const dx of [-330,-110,110,330]) add(frame,dx,1480,2215,78,1140,12,0xf09c22)
    add(frame,0,2000,2220,190,190,110,0xe96230,'pole')
    shadows.push([frame,0,1620,40,2130,2510])
    for (const dy of [-560,560]) add('R'+b,0,dy,-44,1030,72,44,steel)
    add('TABLE'+b,0,0,-62,1040,1210,62,0x50818e)
  }

  for (const tr of shift.trips) {
    const [l,w]=tr.box, id=tr.id, tone=tr.bay?0x2b739f:0x0c8984
    add(id,0,-l/2,-220,w,l,220,0x899ba8)
    add(id,0,-l/2,-8,w-62,l-60,8,0xb2c0c7)
    for (let z=850;z<l;z+=1200) add(id,0,-z,-2,w-100,12,3,0x718795)
    add(id,0,-l,-115,w,119,2060,0xd0e1e6)
    add(id,0,-l-1450,-672,2320,2540,2670,tone,'round')
    add(id,0,-l-1460,1975,2290,2410,180,0xf8fbff,'round')
    add(id,0,-l-2740,620,2160,93,1010,glass,'round')
    add(id,0,-l-2750,-586,2230,120,251,rubber)
    add(id,0,-l-2747,-227,1370,125,528,steel)
    for (let j=0;j<4;j++) add(id,0,-l-2813,-160+100*j,1170,21,24,0x99abb7)
    for (const m of [-1,1]) {
      add(id,m*(w/2+41),-l/2,0,82,l,440,0xe5ebee)
      add(id,m*(w/2+41),-l/2,438,91,l,90,tone)
      add(id,m*1165,-l-1950,650,58,1140,920,glass)
      add(id,m*1194,-l-1490,331,23,372,74,white)
      add(id,m*901,-l-2780,-205,323,109,206,0xffedbc)
      add(id,m*1261,-l-2600,828,138,197,395,rubber,'round')
      add(id,m*1060,-48,-155,256,106,118,0xb94127)
      for (const y of [-l-1500,-1280,-2380,...(l>=12000?[-3480,-l+1050]:[])]) {
        add(id,m*1012,y,-1100,333,941,941,rubber,'wheel')
        add(id,m*1174,y,-877,68,500,500,gray,'wheel')
        add(id,m*1209,y,-771,41,282,282,steel,'wheel')
      }
    }
    shadows.push([id,0,-(l+2710)/2,-1060,4530,(l+3900)*1.21])
  }
  for (const m of [-1,1]) {
    add('P1',m*114,0,0,177,252,706,dark,'round')
    add('P1',m*113,46,0,183,304,154,rubber,'round')
    add('P1',m*202,10,777,73,168,413,steel,'round')
    add('PAD',m*448,0,-64,86,1460,64,teal)
  }
  add('P1',0,0,694,417,347,652,0xf6a91a,'round')
  add('P1',0,0,875,427,362,79,0xffecb5)
  add('P1',0,0,1330,298,297,295,0xdeac7e,'round')
  add('P1',0,0,1565,373,375,157,amber,'pole')
  shadows.push(['P1',0,0,47,790,700])
  add('GRIP',0,0,0,218,190,98,0xe97926,'round')
  add('GRIP',0,0,95,122,104,2470,steel)
  add('BRIDGE',0,0,0,421,2620,160,amber)
  add('BRIDGE',0,0,153,246,401,149,steel)
  add('FILM',0,0,0,261,203,351,white,'pole')
  return {fixed,parts,shadows}
}

export class Bodies {
  scene:T.Scene
  batches:Batch[]=[]
  dynamic:Batch[]=[]
  shadows:Shadow[]
  shadow:T.InstancedMesh|null
  temp=new T.Matrix4()
  constructor(scene:T.Scene,shift:Shift,building:Block[]) {
    this.scene=scene
    const {fixed,parts,shadows}=partsFor(shift,building)
    this.shadows=shadows
    this.shadow=instancedContactShadow(shadows.length,.37)
    if (this.shadow) scene.add(this.shadow)
    const build=(source:Element[],moving:boolean,shape:Kind)=>{
      const pieces=source.filter(q=>q.shape===shape)
      if (!pieces.length) return
      const geo=shape==='round'?new RoundedBoxGeometry(1,1,1,2,.09):
        shape==='wheel'?new T.CylinderGeometry(.5,.5,1,24).rotateZ(Math.PI/2):
        shape==='pole'?new T.CylinderGeometry(.5,.5,1,20):new T.BoxGeometry()
      const material=new T.MeshLambertMaterial({color:0xffffff})
      const mesh=new T.InstancedMesh(geo,material,pieces.length)
      mesh.castShadow=true
      mesh.receiveShadow=true
      mesh.frustumCulled=false
      if (moving) mesh.instanceMatrix.setUsage(T.DynamicDrawUsage)
      const ids:string[]=[]
      pieces.forEach((p,i)=>{
        mesh.setColorAt(i,new T.Color(p.color))
        ids.push(p.key)
        this.transform(mesh,i,p,[0,0,0])
      })
      mesh.instanceMatrix.needsUpdate=true
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate=true
      mesh.name=(moving?'cargo-':'facility-')+shape
      const batch={mesh,parts:pieces,ids}
      this.batches.push(batch)
      if (moving) this.dynamic.push(batch)
      scene.add(mesh)
    }
    build(fixed,false,'box')
    for (const type of ['box','round','wheel','pole'] as const) build(parts,true,type)
  }
  transform(mesh:T.InstancedMesh,index:number,e:Element,pos:Pos) {
    this.temp.makeScale(e.w/1000,e.h/1000,e.d/1000)
      .setPosition((pos[0]+e.dx)/1000,(pos[2]+e.dz+e.h/2)/1000,(pos[1]+e.dy)/1000)
    mesh.setMatrixAt(index,this.temp)
  }
  draw(poses:Positions) {
    const col=new T.Color()
    for (const layer of this.dynamic) {
      let n=0
      for (const q of layer.parts) {
        const pos=poses.get(q.key)
        if (!pos) continue
        this.transform(layer.mesh,n,q,pos)
        if (layer.ids[n]!==q.key) layer.ids[n]=q.key
        layer.mesh.setColorAt(n++,col.setHex(q.color))
      }
      layer.mesh.count=n
      layer.mesh.instanceMatrix.needsUpdate=true
      if (layer.mesh.instanceColor) layer.mesh.instanceColor.needsUpdate=true
      layer.mesh.boundingSphere=null
    }
    if (this.shadow) {
      let n=0
      for (const [key,x,y,h,w,d] of this.shadows) {
        const p=poses.get(key)
        if (!p) continue
        this.shadow.setMatrixAt(n++,this.temp.makeScale(w/1000,1,d/1000)
          .setPosition((p[0]+x)/1000,(p[2]+h)/1000,(p[1]+y)/1000))
      }
      this.shadow.count=n
      this.shadow.instanceMatrix.needsUpdate=true
    }
  }
  pick(ray:T.Raycaster) {
    const hit=ray.intersectObjects(this.dynamic.map(b=>b.mesh),false)[0]
    if (hit?.instanceId==null) return
    return this.dynamic.find(b=>b.mesh===hit.object)?.ids[hit.instanceId]
  }
  dispose() {
    for (const {mesh} of this.batches) {
      mesh.dispose()
      mesh.geometry.dispose()
      ;(mesh.material as T.Material).dispose()
    }
    if (this.shadow) {
      this.shadow.dispose()
      this.shadow.geometry.dispose()
      ;(this.shadow.material as T.Material).dispose()
    }
    disposeContactShadow()
  }
}
