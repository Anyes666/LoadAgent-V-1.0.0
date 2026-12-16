import * as T from 'three'
import { finishPlant } from './finish'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { instancedContactShadow, disposeContactShadow } from '../centre3d/contactShadow'
import type { Assets, Pos, Shift, Lot } from './types'
import { point, type Positions } from './playback'

// Millimetres east, south, up in the event log. Three.js metres use X, Z, Y respectively.
export const worldPoint=(p:Pos)=>new T.Vector3(p[0]/1000,p[2]/1000,p[1]/1000)
type Form='box'|'round'|'x'|'y'|'z'|'case'|'roller'|'wood'|'cleat'|'light'|'steel'|'slat'|'mark'|'strip'|'bumper'|'sheet'
type Axle={y:number;z:number;r:number;side:number;x0:number;y0:number}
//
// A wheel and its lug bolts rotate about a shared axle. Index by the actual
// tyre geometry so the rigid and long vehicles cannot disagree on their axles.
// The two lift carts use diagonal roller wheels in the transverse aisle.
function rigWheels(parts:Part[],shift:Shift){
  const hubs=new Map<string,Axle[]>()
  for(const q of parts){
    if(q.shape!=='x'||q.dx<=0)continue
    const cart=q.kind==='cart',fork=q.kind==='fork',truck=q.kind.startsWith('truck_')
    if(!((cart&&q.h===130)||(fork&&q.h>=368&&q.h<=405)||(truck&&q.h>=920)))continue
    const [x0,y0]=cart?shift.geom.cartHome[Number(q.key[1])-1]:[0,fork?shift.geom.homeY:0]
    const axle={y:q.dy,z:q.dz+q.h/2,r:q.h/2,side:cart?Math.sign(q.dy):0,x0,y0}
    const list=hubs.get(q.key)??[]
    list.push(axle);hubs.set(q.key,list)
  }
  for(const q of parts){
    if(q.shape!=='x'||Math.abs(q.dx)<250)continue
    const axle=hubs.get(q.key)?.find(h=>Math.hypot(q.dy-h.y,q.dz+q.h*.5-h.z)<h.r)
    if(axle)q.axle={...axle,side:axle.side*Math.sign(q.dx)}
  }
}
type Part={key:string; axle?:Axle; span?:[number,number]; dx:number;dy:number;dz:number; w:number;d:number;h:number;col:T.Color;shape:Form;kind:string}
type Batch={mesh:T.InstancedMesh; parts:Part[]; ids:string[]; visible:Part[]}
type Shadow=[string,number,number,number,number,number]
type Sample={key:string;center:Pos;size:Pos;origin:Pos;color:number;yaw:number;roll?:number}
const tau=2*Math.PI
const lamp=new Set([0xadf1dd,0x85f9da,0x41ffd0,0x6ed3bc,0x28ebc0])
const metal=new Set([0x7c939f,0xabbcc2,0xcbd5d6,0x829c9e,0x91acae,0x93a8b5,0xa4b6b6,0xafc5cb])
function partsFor(shift:Shift,assets:Assets){
  const fixed:Part[]=[],dynamic:Part[]=[],shadows:Shadow[]=[]
  const tone=new Map<number,T.Color>()
  function add(k:string,x:number,y:number,z:number,w:number,d:number,h:number,c:number,shape:Form='box',kind=''){
    if(!tone.has(c))tone.set(c,new T.Color(c))
    const part:Part={key:k,dx:x,dy:y,dz:z,w,d,h,col:tone.get(c)!,shape,kind}
    if(shape==='cleat'){
      const line=!k&&assets.plan.lines.find(([axis,u,l,r])=>axis==='Y'&&Math.abs(x-u)===415&&l<=y&&y<=r)
      part.span=line?[line[2],line[3]]:[-620,620]
    }
    if(k||shape==='roller'||shape==='cleat')dynamic.push(part)
    else fixed.push(part)
  }
  function assemble(key:string,template:string){
    const blocks=assets.templates[template]
    if(!blocks)throw new Error('缺少机构 '+template)
    for(const [x,y,z,w,d,h,col,q] of blocks){
      let type=q as Form
      if(q==='box'){
        if(lamp.has(col))type='light'
        else if(template==='pallet'&&w>660)type='wood'
        else if((template==='pop'||template==='pad')&&h===17)type='cleat'
        else if(metal.has(col))type='steel'
        else if(['cart','fork','deck','trolley','vacuum','head'].includes(template)&&Math.min(w,d,h)>62&&Math.max(w,d,h)<1210)type='round'
        else if(template.startsWith('truck_')&&Math.min(w,d,h)>240&&w>1400&&d<3000)type='round'
      }
      add(key,x,y,z,w,d,h,col,type,template)
    }
  }
  for(const [x,y,z,w,d,h,col,group] of assets.plant){
    let type:Form='box'
    if(group==='roller')type='roller'
    if(group==='cleat')type='cleat'
    if(lamp.has(col))type='light'
    if(type==='box'&&metal.has(col))type='steel'
    add('',x,y,z,w,d,h,col,type,group)
    if(z===0&&h>=350&&w<700&&d<700)shadows.push(['',x,y,23,w+510,d+510])
    if(group==='stage'&&z===190)shadows.push(['',x,y,23,1700,540])
    if(group==='rail'&&w>140&&z===0&&h>4000) {
      // Reflective bollard panels on the fixed columns.
      for(let i=0;i<2;i++){
        add('',x,y,325+i*245,w+5,d+5,143,0xeaba53)
        add('',x,y,468+i*245,w+5,d+5,70,0x273b45)
      }
    }
  }
  for(const u of shift.lots){
    const id=u.id
    assemble(id,'pallet')
    if(!u.full)assemble(id+'/tray','tray')
    const [d,w,h]=u.article
    for(let j=0;j<u.pieces;j++){
      const key=id+'#'+j
      const c=[0xd19758,0xe5b676,0xe4b06c,0xd5a05d,0xc28851][(j+u.trip+u.rank)%5]
      add(key,0,0,0,w,d,h,c,'case','case')
    }
    assemble('tag'+id,'idTag')
  }
  for(const tr of shift.trips){
    const key=tr.id
    assemble(key,'truck_'+tr.id)
    assemble(key+'.ROLL','trailerRoll')
    add(key+'.SLATS',0,-41,0,2348,61,100,0x9ab0b9,'slat')
    shadows.push([key,0,-tr.box[0]/2-1010,-1071,3870,tr.box[0]+5410])
  }
  for(let i=0;i<2;i++){
    const d='N'+(i+6),c='C'+(i+1),f='F'+(i+1),g='G'+(i+1)
    assemble(c,'deck');assemble(c+'base','cart')
    for(let j=0;j<2;j++)add(c+'ram'+j,0,0,0,60,60,100,0xabbdc1,'z')
    assemble(f,'carriage');assemble(f+'base','fork');assemble(f+'guide','liftGuide')
    assemble(g,'head');assemble(g+'L','left');assemble(g+'R','right')
    assemble(g+'beam','beam'+i);assemble(g+'motor','trolley')
    for(let j=0;j<4;j++)add(g+'wire'+j,0,0,0,20,20,100,0x152d3b,'z','cable')
    assemble(d+'.LOCK','truckLock');assemble(d+'.LIP','level');assemble(d+'.DOOR','shutter')
    add(d+'.CURTAIN',0,0,0,3520,78,100,0x8fa3ae,'slat')
    add(d+'.PLUNGER',0,0,0,162,143,100,0x4a626e,'steel')
    add(d+'.TAIL',0,50,-88,3000,100,88,0x748d97,'steel')
    add(d+'.SCAN',0,0,0,2210,16,12,0x2eeab7,'light')
    shadows.push([c+'base',0,0,27,1280,1530],[f+'base',0,1525,21,1840,2700])
  }
  for(const [k] of assets.plan.tables){
    assemble(k,'pop')
    for(let j=0;j<4;j++)add(k+'ram'+j,0,0,0,60,32,100,0x7c939f,'steel')
  }
  for (const [k,type] of Object.entries({
    TRAY_LIFT:'liftTray',XL:'splL',XR:'splR',PAD:'pad',GRIP:'vacuum',ARM:'pickBridge',
    SLIDE:'pickSlide',SPIN:'rotArm',FILM:'filmRoll',NIP:'filmNip',LABEL:'press',GUIDE:'pressGuide',DWS:'scanner',
  }))assemble(k,type)
  add('DWS2',0,0,0,1360,20,18,0x2ae3b7,'light')
  for(let j=0;j<40;j++)assemble('E'+j,'pallet')
  add('XC',0,0,0,1910,214,117,0xf0a91f)
  for(let j=0;j<2;j++)add('XS'+j,0,0,0,54,136,100,0x576973,'steel')
  for(let j=0;j<4;j++)add('LIFT'+j,0,0,0,74,93,100,0x74949e,'steel')
  add('MAST',0,0,0,112,128,100,0x516873,'steel')
  add('PISTON',0,50,-15,48,100,30,0xb4c4c9,'steel')
  add('WEB',0,0,-117,100,3.6,234,0xd2f3f5,'sheet')
  finishPlant(add,shift)
  rigWheels(dynamic,shift)
  return {fixed,dynamic,shadows}
}

function patterned(type:Form) {
  const canvas=document.createElement('canvas')
  canvas.width=512;canvas.height=512
  const g=canvas.getContext('2d')!
  g.fillStyle='#ffffff';g.fillRect(0,0,512,512)
  // Procedural, stable surface printing. No remote files, randomness or operational data.
  let n=1319
  const seed=()=>((n=Math.imul(n,1664525)+1013904223>>>0)/4294967296)
  if(type==='mark'){
    g.fillStyle='#1c3949';g.fillRect(0,0,512,512)
    g.fillStyle='#ffffff';g.textBaseline='middle';g.textAlign='center'
    g.font='bold 282px Arial';g.fillText('LOADAGENT',256,271,442)
    g.fillStyle='#39d9bf';g.fillRect(0,0,23,512)
  }else if(type==='strip'){
    g.fillStyle='#ffbd42';g.fillRect(0,0,512,512)
    g.fillStyle='#25353d'
    for(let a=-512;a<1024;a+=170){
      g.beginPath();g.moveTo(a,0);g.lineTo(a+84,0);g.lineTo(a-59,512);g.lineTo(a-143,512);g.fill()
    }
  }else if(type==='case'){
    for(let j=0;j<13500;j++){
      g.fillStyle='rgba(72,36,14,'+(seed()*.12)+')'
      g.fillRect(512*seed(),512*seed(),2,1)
    }
    g.strokeStyle='#d1bea7';g.lineWidth=4;g.strokeRect(1,1,510,510)
    g.fillStyle='rgba(145,90,26,.19)'
    g.fillRect(216,0,80,512)
    g.fillStyle='#e6d8c2';g.fillRect(219,0,5,512);g.fillRect(285,0,3,512)
    g.fillStyle='rgba(91,61,28,.42)';g.fillRect(256,0,3,512)
    g.fillStyle='#644c37'
    g.font='bold 44px Arial';g.fillText('↑↑',34,448)
    g.font='bold 17px Arial';g.fillText('L Y   /   D R Y',339,428)
    for(let j=0;j<24;j++)g.fillRect(342+j*4,442,j%3+1,27)
  }else if(type==='roller'){
    g.fillStyle='#657b83';g.fillRect(0,0,22,512);g.fillRect(0,470,512,13)
    g.fillStyle='#ffffff';g.fillRect(24,0,7,512)
  }else if(type==='wood'){
    for(let j=0;j<3100;j++){
      g.fillStyle='rgba(100,60,24,'+(.1*seed())+')'
      g.fillRect(seed()*512,seed()*512,50*seed()+1,2*seed())
    }
    for(let j=0;j<=7;j++){
      g.fillStyle='#977858';g.fillRect(j*73,0,3,512)
      for(let k=0;k<3;k++)g.fillRect(j*73+26,38+213*k,4,4)
    }
  }else{
    for(let j=0;j<32;j++){
      g.fillStyle='#bac7d0';g.fillRect(0,j*16,512,3)
      g.fillStyle='#617784';g.fillRect(0,j*16,512,1)
    }
  }
  const tex=new T.CanvasTexture(canvas)
  tex.colorSpace=T.SRGBColorSpace;tex.anisotropy=4
  return tex
}

// Lightweight materials keep the warehouse interactive on integrated graphics.
function resources(form:Form) {
  const geo: T.BufferGeometry = form==='round'||form==='case'||form==='bumper'?new RoundedBoxGeometry(1,1,1,1,form==='case'?.017:form==='bumper'?.18:.082):
    form==='x'?new T.CylinderGeometry(.5,.5,1,22).rotateZ(Math.PI/2):
    form==='y'||form==='roller'?new T.CylinderGeometry(.5,.5,1,form==='roller'?12:20).rotateX(Math.PI/2):
    form==='z'?new T.CylinderGeometry(.5,.5,1,20):new T.BoxGeometry()
  const pattern=['roller','case','wood','slat','mark','strip'].includes(form)?patterned(form):null
  const polished=['x','y','z','roller','steel','round'].includes(form)
  const mat=form==='sheet'?new T.MeshBasicMaterial({color:0xffffff,opacity:.55,transparent:true,depthWrite:false}):
    form==='light'?new T.MeshBasicMaterial({color:0xffffff}):
    new T.MeshPhongMaterial({map:pattern,specular:polished?0x536670:0x0c1115,shininess:polished?46:9})
  return {geo,mat}
}

function sweep(p:Part,poses:Positions,t:number,base:Pos){
  const roller=p.shape==='roller'||p.kind==='liftTray'&&p.shape==='y'
  for(const row of poses.drives){
    if(roller){
      if(row[3]===row[6]||Math.abs(base[1]+p.dy-row[4])>10||Math.abs(base[2]+p.dz+p.h-row[5])>8)continue
      const x=point(row,t)[0]
      if(Math.abs(x-base[0]-p.dx)<1150)return -2*(x-row[3])/p.w
    }else if(row[4]!==row[7]&&Math.abs(Math.abs(row[3]-base[0]-p.dx)-415)<5&&Math.abs(base[2]+p.dz+p.h-row[5])<1){
      const y=point(row,t)[1]
      if(Math.abs(y-base[1]-p.dy)<1500) return ((y-row[4]+37)%74+74)%74-37
    }
  }
  return 0
}

// Trace the occupied carton footprint, retaining the stepped or incomplete upper tier.
type Contour=number[][]
function perimeter(lot:Lot,last:boolean):Contour{
  const [d,w]=lot.article,cols=Math.floor(1000/w),rows=Math.floor(1200/d)
  const count=last?1+(lot.pieces-1)%(cols*rows):Math.min(lot.pieces,cols*rows)
  const corners:Contour=[]
  for(let i=0;i<count;i++){
    const x=(i%cols-(cols-1)/2)*w,y=(Math.floor(i/cols)-(rows-1)/2)*d
    for(const s of [-1,1])for(const t of [-1,1])corners.push([x+s*(w/2+3),y+t*(d/2+3)])
  }
  corners.sort((a,b)=>a[0]-b[0]||a[1]-b[1])
  const half=(points:Contour)=>{
    const out:Contour=[]
    for(const p of points){
      while(out.length>=2){
        const a=out.at(-2)!,b=out.at(-1)!
        if((b[0]-a[0])*(p[1]-a[1])>(b[1]-a[1])*(p[0]-a[0]))break
        out.pop()
      }
      out.push(p)
    }
    out.pop()
    return out
  }
  return [...half(corners),...half(corners.reverse())]
}

// Six real courses in the scene. Advance the draw range, so completed turns stay on the pallet.
// This mesh approximates surface contact. It is not a solver for film stretch or binding forces.
function wind(lot:Lot){
  const foot=[[-503,-603],[503,-603],[503,603],[-503,603]]
  const lower=perimeter(lot,false),upper=perimeter(lot,true)
  const ox=upper.reduce((s,v)=>s+v[0],0)/upper.length
  const oy=upper.reduce((s,v)=>s+v[1],0)/upper.length
  const seam=Math.atan2(603-oy,503-ox)
  const angles=new Set<number>([0,1])
  for(let j=1;j<48;j++)angles.add(j/48)
  for(const [x,y] of [...foot,...lower,...upper])
    angles.add(((Math.atan2(y-oy,x-ox)-seam+tau)%tau)/tau)
  const phases=[...angles].sort((a,b)=>a-b)
  const top=lot.envelope[2],base=top-lot.article[2]
  const low=236,high=top-117
  const taper=Math.min(90,lot.article[2]*.4)
  const radius=(outline:Contour,dx:number,dy:number)=>{
    let r=Infinity
    for(let i=0;i<outline.length;i++){
      const [x,y]=outline[i],[u,v]=outline[(i+1)%outline.length]
      const den=dx*(v-y)-dy*(u-x)
      if(den>1e-8)r=Math.min(r,((x-ox)*(v-y)-(y-oy)*(u-x))/den)
    }
    if(!Number.isFinite(r)||r<0)throw Error('缠膜轮廓异常 '+lot.id)
    return r
  }
  const profile=phases.map(f=>{
    const a=seam+f*tau,dx=Math.cos(a),dy=Math.sin(a)
    const [board,r1,r2]=[foot,lower,upper].map(p=>radius(p,dx,dy))
    return {f,dx,dy,board,r1,r2}
  })
  const verts:number[]=[],uv:number[]=[],indices:number[]=[],stops:number[]=[]
  // Split the ribbon at changes of contour and at both edges of a web seam.
  const rows=8
  for(let revolution=0;revolution<6;revolution++){
    for(let j=0;j<profile.length;j++){
      const {f,dx,dy,board,r1,r2}=profile[j],turn=revolution+f
      const centre=low+(high-low)*(turn<3?turn:6-turn)/3
      const z0=centre-117,z1=centre+117
      const breaks=[z0,z0+2,150,150+taper,base,base+taper,z1-2,z1]
        .map(z=>Math.max(z0,Math.min(z1,z))).sort((a,b)=>a-b)
      for(let i=0;i<rows;i++){
        const z=breaks[i]
        const clamp=(h:number)=>Math.max(0,Math.min(1,h))
        const radial=board+(r1-board)*clamp((z-150)/taper)+(r2-r1)*clamp((z-base)/taper)+turn*.075
        verts.push(ox+dx*radial,z,oy+dy*radial)
        uv.push(f,(z-z0)/234)
        if(j>0&&i>0){
          const b=verts.length/3-1,a=b-rows
          indices.push(a-1,b-1,b,a-1,b,a)
        }
      }
      if(j>0)stops.push(turn)
    }
  }
  const geo=new T.BufferGeometry()
  geo.setAttribute('position',new T.Float32BufferAttribute(verts,3))
  geo.setAttribute('uv',new T.Float32BufferAttribute(uv,2))
  geo.setIndex(indices);geo.computeVertexNormals()
  return {geo,stops,stride:(rows-1)*6}
}

class Film {
  skins=new Map<string,{mesh:T.Mesh;stops:number[];stride:number}>()
  sleeve:T.MeshPhongMaterial
  constructor(scene:T.Scene,shift:Shift){
    const c=document.createElement('canvas')
    c.width=8;c.height=256
    const ctx=c.getContext('2d')!
    ctx.fillStyle='rgba(206,236,240,.08)';ctx.fillRect(0,0,8,256)
    for(const y of [0,2,6,89,176,244,253,255]){
      ctx.fillStyle=y===0||y===255?'rgba(218,246,250,.38)':'rgba(213,239,248,.13)'
      ctx.fillRect(0,y,8,1)
    }
    const texture=new T.CanvasTexture(c);texture.colorSpace=T.SRGBColorSpace
    texture.anisotropy=4
    this.sleeve=new T.MeshPhongMaterial({map:texture,color:0xddeffc,specular:0xf3fbff,
      shininess:50,transparent:true,depthWrite:false,side:T.DoubleSide})
    for(const lot of shift.lots){
      const {geo,stops,stride}=wind(lot)
      const mesh=new T.Mesh(geo,this.sleeve)
      mesh.scale.setScalar(.001);mesh.visible=false;mesh.name='sleeve '+lot.id
      scene.add(mesh)
      this.skins.set(lot.id,{mesh,stops,stride})
    }
  }
  draw(poses:Positions){
    for(const [key,{mesh,stops,stride}] of this.skins){
      const p=poses.get(key),run=poses.film?.id===key?poses.film:undefined
      mesh.visible=!!p&&(!!run||poses.has('tag'+key))
      if(!p||!mesh.visible)continue
      const fraction=run?run.revolutions:6
      const j=fraction>=6?-1:stops.findIndex(end=>end>fraction+1e-9)
      mesh.geometry.setDrawRange(0,(j<0?stops.length:j)*stride)
      mesh.position.copy(worldPoint(p))
    }
  }
}

export class Bodies {
  batches:Batch[]=[]
  dynamic:Batch[]=[]
  shadow:T.InstancedMesh|null
  shadows:Shadow[]
  film:Film
  shift:Shift
  temp=new T.Matrix4()
  spin=new T.Matrix4()
  dockFrames:Batch[]=[]
  cutFaces:T.InstancedMesh<T.PlaneGeometry,T.MeshBasicMaterial>
  dockPlane=new T.Plane(new T.Vector3(-1,0,0),400)
  sectionPlane=new T.Plane(new T.Vector3(0,1,0),400)
  constructor(scene:T.Scene,shift:Shift,assets:Assets){
    this.shift=shift
    const {fixed,dynamic,shadows}=partsFor(shift,assets)
    this.shadows=shadows
    this.shadow=instancedContactShadow(shadows.length+shift.lots.length,.43)
    if(this.shadow)scene.add(this.shadow)
    this.film=new Film(scene,shift)
    const build=(parts:Part[],moving:boolean,sectionable=false,apron=false)=>{
      const kinds=new Set(parts.map(p=>p.shape))
      for(const form of kinds){
        const group=parts.filter(p=>p.shape===form)
        const {geo,mat}=resources(form)
        if(sectionable)mat.clippingPlanes=[this.sectionPlane]
        if(apron){mat.clippingPlanes=[this.dockPlane];mat.side=T.DoubleSide}
        const mesh=new T.InstancedMesh(geo,mat,group.length)
        mesh.castShadow=form!=='light'&&form!=='cleat'&&form!=='roller'&&form!=='sheet'
        mesh.receiveShadow=form!=='light'
        mesh.name=(moving?'mechanisms:':'facility:')+form
        mesh.frustumCulled=false
        const batch:Batch={mesh,parts:group,ids:[],visible:[]}
        if(apron)this.dockFrames.push(batch)
        if(moving) {
          mesh.instanceMatrix.setUsage(T.DynamicDrawUsage)
          this.dynamic.push(batch)
        }else{
          group.forEach((p,i)=>{
            this.temp.makeScale(p.w*.001,p.h*.001,p.d*.001).setPosition(p.dx*.001,(p.dz+p.h/2)*.001,p.dy*.001)
            mesh.setMatrixAt(i,this.temp);mesh.setColorAt(i,p.col)
          })
        }
        this.batches.push(batch);scene.add(mesh)
      }
    }
    // Section opaque hall partitions and high portals without removing low transfer beds.
    const tall=(p:Part)=>(p.kind==='bay'||p.dz+p.h>640||(p.dy<1200&&p.dy>-500&&p.dz>=0))&&!['xFrame','yFrame','chain','rollerDeck'].includes(p.kind)
    build(fixed.filter(tall),false,true)
    build(fixed.filter(p=>!tall(p)),false)
    // A separate longitudinal cut for the trailer underframe and dock structure.
    // Keep all actuators, the restraint and the original pose matrices intact.
    const frame=(p:Part)=>p.kind.startsWith('truck_')||['level','trailerRoll','shutter'].includes(p.kind)||/\.(TAIL|SLATS|CURTAIN)$/.test(p.key)
    build(dynamic.filter(p=>!frame(p)),true)
    build(dynamic.filter(frame),true,false,true)
    // Solid cut ends for the leveler, beam and trailer floor. This visual layer never
    // replaces a part, support coordinate or contact witness in the event ledger.
    const geo=new T.PlaneGeometry(1,1).rotateY(Math.PI/2)
    this.cutFaces=new T.InstancedMesh(geo,new T.MeshBasicMaterial(),dynamic.filter(frame).length)
    this.cutFaces.name='section: dock structure'
    this.cutFaces.frustumCulled=false;this.cutFaces.visible=false;this.cutFaces.count=0
    scene.add(this.cutFaces)
  }
  cutDock(x?:number){
    this.dockPlane.constant=x??400
    const caps=this.cutFaces
    caps.visible=x!=null
    if(x==null)return
    let n=0
    for(const {mesh,visible} of this.dockFrames)for(let i=0;i<mesh.count;i++){
      const q=visible[i]
      if(!['box','steel','slat'].includes(q.shape))continue
      mesh.getMatrixAt(i,this.temp)
      const a=this.temp.elements
      if(Math.abs(a[12]-x)>=a[0]/2)continue
      a[12]=x
      caps.setMatrixAt(n,this.temp)
      caps.setColorAt(n++,q.col)
    }
    caps.count=n;caps.instanceMatrix.needsUpdate=true
    if(caps.instanceColor)caps.instanceColor.needsUpdate=true
  }
  draw(poses:Positions,t:number,section:boolean){
    const zero:Pos=[0,0,0],matrix=this.temp
    for(const {mesh,parts,ids,visible} of this.dynamic){
      let i=0
      for(const q of parts){
        const at=q.key?poses.get(q.key):zero
        if(!at || (section && q.key.endsWith('.SHELL')))continue
        const a=poses.rotation.get(q.key)??0,s=poses.stretch.get(q.key)
        const sx=s?.[0]??1,sy=s?.[1]??1,sz=s?.[2]??1
        const roller=q.shape==='roller'||q.kind==='liftTray'&&q.shape==='y'
        const spin=roller||q.shape==='cleat'?sweep(q,poses,t,at):0
        const x=q.dx*sx
        let y=q.dy*sy+(roller?0:spin),depth=q.d*sy
        if(q.span){
          // Entry and exit at the sprockets. Never slide a link outside its own guide.
          const lo=Math.max(q.span[0],y-depth/2),hi=Math.min(q.span[1],y+depth/2)
          if(hi<=lo)continue
          y=(lo+hi)/2;depth=hi-lo
        }
        const cos=a?Math.cos(a):1,sin=a?Math.sin(a):0
        const px=at[0]+x*cos-y*sin
        let py=at[1]+x*sin+y*cos,pz=at[2]+(q.dz+q.h*.5)*sz
        matrix.makeScale(q.w*sx*.001,q.h*sz*.001,depth*.001)
        if(a)matrix.premultiply(this.spin.makeRotationY(-a))
        if(roller&&spin)matrix.premultiply(this.spin.makeRotationZ(spin))
        if(q.axle) {
          const h=q.axle
          const angle=(at[1]-h.y0+h.side*(at[0]-h.x0))/h.r
          const dy=q.dy-h.y,dz=q.dz+q.h*.5-h.z
          py=at[1]+h.y+dy*Math.cos(angle)+dz*Math.sin(angle)
          pz=at[2]+h.z+dz*Math.cos(angle)-dy*Math.sin(angle)
          matrix.premultiply(this.spin.makeRotationX(angle))
        }
        matrix.setPosition(px*.001,pz*.001,py*.001)
        mesh.setMatrixAt(i,matrix);mesh.setColorAt(i,q.col)
        visible[i]=q;ids[i++]=q.key
      }
      mesh.count=i
      mesh.instanceMatrix.needsUpdate=true
      if(mesh.instanceColor)mesh.instanceColor.needsUpdate=true
      mesh.boundingSphere=null
    }
    this.film.draw(poses)
    if(this.shadow){
      let n=0
      const ambient=(x:number,y:number,z:number,w:number,d:number)=>{
        this.temp.makeScale(w*.001,1,d*.001).setPosition(x*.001,z*.001,y*.001)
        this.shadow!.setMatrixAt(n++,this.temp)
      }
      for(const [key,x,y,h,w,d] of this.shadows){
        const p=key?poses.get(key):zero
        if(!p)continue
        const off=key.startsWith('F')&&p[1]+y<-480?-11:0
        ambient(p[0]+x,p[1]+y,p[2]+h+off,w,d)
      }
      for(const u of this.shift.lots){
        const p=poses.get(u.id)
        if(p&&p[0]>49500)ambient(p[0],p[1],p[1]<-480?10:24,1740,2020)
      }
      this.shadow.count=n;this.shadow.instanceMatrix.needsUpdate=true
    }
  }
  /** Read back the actual instanced matrices, including their float32 quantisation. */
  inspect(pattern:RegExp):Sample[]{
    const answer:Sample[]=[]
    for(const {mesh,visible} of this.dynamic)for(let i=0;i<mesh.count;i++){
      const q=visible[i]
      if(!q.key||!pattern.test(q.key))continue
      mesh.getMatrixAt(i,this.temp)
      const pos=new T.Vector3().setFromMatrixPosition(this.temp)
      const ext=new T.Vector3().setFromMatrixScale(this.temp)
      const axisY=q.axle?.y??0,axisZ=q.axle?.z??0,mat=this.temp.elements
      const root=new T.Vector3(-q.dx/q.w,(axisZ-q.dz)/q.h-.5,(axisY-q.dy)/q.d).applyMatrix4(this.temp)
      root.y-=axisZ*.001;root.z-=axisY*.001
      const mm=(p:T.Vector3):Pos=>[p.x*1000,p.z*1000,p.y*1000]
      answer.push({key:q.key,center:mm(pos),size:mm(ext),origin:mm(root),color:q.col.getHex(),
        yaw:Math.atan2(mat[2],mat[0]),roll:q.axle?Math.atan2(mat[6],mat[5]):undefined})
    }
    return answer
  }
  pick(ray:T.Raycaster){
    const hit=ray.intersectObjects(this.dynamic.filter(b=>b.mesh.count>0).map(b=>b.mesh),false)
    for(const h of hit){
      if(h.point.x>this.dockPlane.constant&&this.dockFrames.some(b=>b.mesh===h.object))continue
      const key=this.dynamic.find(b=>b.mesh===h.object)?.ids[h.instanceId??-1]
      if(key)return key
    }
  }
  dispose(){
    this.cutFaces.dispose();this.cutFaces.geometry.dispose();this.cutFaces.material.dispose()
    for(const {mesh} of this.batches){
      mesh.dispose()
      mesh.geometry.dispose()
      const mat=mesh.material as T.MeshPhongMaterial
      mat.map?.dispose();mat.dispose()
    }
    if(this.shadow){
      this.shadow.dispose()
      this.shadow.geometry.dispose()
      ;(this.shadow.material as T.Material).dispose()
    }
    disposeContactShadow()
  }
}
