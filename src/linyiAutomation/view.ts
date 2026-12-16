import * as T from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { Bodies, worldPoint } from './models'
import { dress } from './dress'
import type { Assets, Block, Pos, Shift } from './types'
import { Positions, type Playback } from './playback'

export const cameraNames={
  hall:'全仓',inlet:'量检',packing:'组托',transfer:'转运',bridge:'龙门',dock:'装车',gate:'门岗',follow:'跟随',
  feed:'分托',cycle:'回空',wrapper:'缠膜',handoff:'顶升',landing:'落托位',tines:'叉孔',inside:'进厢',sort:'分选',outbound:'场外',measure:'量检门',print:'贴标',seal:'夹膜',joint:'车尾',
}
export type CameraName=keyof typeof cameraNames
export type Mode={key:CameraName; revision:number; top:boolean}
export type ViewState={sim:Playback; time:number; selected:string; mode:Mode; labels:boolean; routes:boolean; section:boolean; trackKey?:string}
export interface View {
  draw(state:ViewState):void
  zoom(factor:number):void
  dispose():void
}
type Spec={center:Pos; delta:Pos; horizontal:number; vertical:number}
const presets:Record<CameraName,Spec>={
  hall:{center:[36,.5,35.25],delta:[.29,1.69,.99],horizontal:108,vertical:96},
  inlet:{center:[22.2,1,65.8],delta:[-.4,1.5,1],horizontal:49,vertical:19},
  packing:{center:[11.3,1.74,20.8],delta:[.55,.49,1],horizontal:8.6,vertical:6.18},
  transfer:{center:[39,1,25],delta:[.05,1.76,1],horizontal:55,vertical:24},
  handoff:{center:[20,.765,22.65],delta:[.91,.37,1],horizontal:5.91,vertical:3.81},
  bridge:{center:[62.65,2.38,9.2],delta:[.33,.49,1],horizontal:9.6,vertical:7.36},
  landing:{center:[56.99,1.75,9.68],delta:[-.47,.44,1],horizontal:9.55,vertical:6.74},
  tines:{center:[60,.39,9],delta:[1,.104,.24],horizontal:2.29,vertical:1.33},
  inside:{center:[58.5,1,1],delta:[1,.58,-.31],horizontal:8.74,vertical:5.22},
  joint:{center:[67.5,-.33,-.53],delta:[1,.16,-.155],horizontal:3.17,vertical:2.05},
  dock:{center:[62.1,1,2],delta:[1,.8,.45],horizontal:29,vertical:20},
  gate:{center:[63,.5,-31],delta:[-.35,1.89,.34],horizontal:73,vertical:69},
  outbound:{center:[63,1,-10],delta:[1.1,.71,.64],horizontal:26,vertical:17.5},
  feed:{center:[12.65,1.1,19.29],delta:[-.93,.39,-.47],horizontal:6.53,vertical:4.49},
  sort:{center:[11.8,.65,14.19],delta:[.29,2,1],horizontal:22,vertical:9},
  cycle:{center:[5.37,1.77,20.8],delta:[-.26,.46,1],horizontal:9.77,vertical:5.97},
  wrapper:{center:[16.2,1.46,20.7],delta:[-.57,.52,1],horizontal:6.45,vertical:4.7},
  measure:{center:[13.5,1.5,68.5],delta:[-.59,.58,-1],horizontal:6.9,vertical:5.2},
  seal:{center:[16.29,.754,21.52],delta:[1,.4,.7],horizontal:2.12,vertical:1.24},
  print:{center:[16,.78,19.90],delta:[-1,1.22,-.25],horizontal:2.72,vertical:1.94},
  follow:{center:[12.7,1.5,20.7],delta:[.73,.57,1],horizontal:9.6,vertical:6.38},
}
function target(state:ViewState,poses:Positions) {
  const {sim,selected,time}=state,k=state.trackKey??selected
  const pos=sim.locate(k,time,poses)
  if (pos) return worldPoint(pos).add(new T.Vector3(0,.75,0))
  const u=sim.shift.lots.find(l=>l.id===k)
  const trip=u?sim.shift.trips[u.trip]:sim.shift.trips.find(j=>j.id===k)
  if(u){
    const path=sim.tracks.get(u.full?k:k+'/tray')
    if(time<u.at&&path?.length)return worldPoint([path[0][3],path[0][4],path[0][5]+700])
    if(trip&&time>=sim.instant(trip.id,'EXIT',true))return new T.Vector3(sim.geom.dock[trip.bay]/1000,1,-29)
  }
  return new T.Vector3(trip?sim.geom.dock[trip.bay]/1000:13,1,trip?2:20.8)
}
// Use the same target for WebGL and plan view. Follow the chassis through the entire dock crossing.
function frameCenter(state:ViewState,poses:Positions) {
  const {sim,selected,time,mode}=state
  const lot=sim.shift.lots.find(l=>l.id===selected)
  const trip=lot?sim.shift.trips[lot.trip]:sim.shift.trips.find(j=>j.id===selected)
  const bay=trip?.bay??(selected.endsWith('2')||selected==='N7'?1:0)
  const center=new T.Vector3(...presets[mode.key].center)
  if(mode.key==='follow')return target(state,poses)
  if(mode.key==='tines'){
    const focus=sim.locate(selected,time,poses)
    if(focus)center.copy(worldPoint(focus)).add(new T.Vector3(0,.22,0))
  }
  if(mode.key==='bridge'||mode.key==='landing'){
    center.x+=9*(bay-(mode.key==='bridge'?1:0))
    if(lot)center.z+=lot.slot[1]/1000-9
  }
  if(mode.key==='inside'){
    const p=poses.get('F'+(bay+1))!
    center.set(sim.geom.dock[bay]/1000,1.01,p[1]/1000+.7)
  }
  if(mode.key==='outbound'&&trip){
    const rear=sim.at(trip.id,time)
    if(rear)center.set(rear[0]/1000,.8,(rear[1]-trip.box[0]/2-1200)/1000)
  }
  if(mode.key==='joint')center.x=sim.geom.dock[bay]/1000
  if(mode.key==='dock'){
    center.x=sim.geom.dock[bay]/1000
    if(trip&&sim.active(trip.id,time)?.[9]==='BACK'){
      center.z=2+(sim.at(trip.id,time)![1]+sim.geom.truckGap)/1000
    }
  }
  return center
}
function resolveHit(hit?:string) {
  if(!hit)return
  if(/^(ARM|SLIDE|MAST)/.test(hit))return 'GRIP'
  if(/^(GUIDE|PISTON|LABEL|SPIN|WEB|NIP)/.test(hit))return 'FILM'
  if(/^(E\d|X[CLRS])/.test(hit))return 'SPLIT'
  if(/^(LIFT|PAD)/.test(hit))return 'PAD'
  if(hit.startsWith('DWS'))return 'DWS'
  if(/^([CFG][12]|N[67]|T\d\d)/.test(hit))return hit.match(/^([CFG][12]|N[67]|T\d\d)/)![0]
  return hit.replace(/^tag/,'').split(/[#/]/)[0]
}
function addRoute(scene:T.Scene, points:number[][],color:number) {
  const geometry=new T.BufferGeometry().setFromPoints(points.map(([x,z])=>new T.Vector3(x,.099,z)))
  const line=new T.Line(geometry,new T.LineDashedMaterial({color,dashSize:.47,gapSize:.24}))
  line.computeLineDistances()
  scene.add(line)
  return line
}
type Label={node:HTMLButtonElement;position:T.Vector3;code:string;priority:number}

export class HallView implements View {
  scene=new T.Scene()
  camera=new T.PerspectiveCamera(32,1,.04,550)
  engine:T.WebGLRenderer
  controls:OrbitControls
  root:HTMLDivElement
  bodies:Bodies
  sun:T.DirectionalLight
  labels:Label[]=[]
  routes:T.Line[]=[]
  state?:ViewState
  observed:ResizeObserver
  poses:Positions=new Positions()
  drawing=false
  pick:(k:string)=>void
  last:Mode | undefined
  followAt:T.Vector3 | null=null
  aspect=1
  base=60
  pointer=[-100,-100]
  alive=true
  constructor(root:HTMLDivElement,shift:Shift,blocks:Assets,pick:(k:string)=>void) {
    this.root=root
    this.pick=pick
    const canvas=document.createElement('canvas')
    const context=canvas.getContext('webgl2',{antialias:true,powerPreference:'high-performance',alpha:false})
    if (!context) throw new Error('WebGL2 不可用')
    const renderer=new T.WebGLRenderer({canvas,context,antialias:true,alpha:false,preserveDrawingBuffer:false})
    this.engine=renderer
    renderer.setPixelRatio(Math.max(1.25,Math.min(1.7,window.devicePixelRatio||1)))
    renderer.outputColorSpace=T.SRGBColorSpace
    renderer.setClearColor('#dfe8ed')
    renderer.localClippingEnabled=true
    renderer.shadowMap.enabled=true
    renderer.shadowMap.type=T.PCFShadowMap
    const el=renderer.domElement
    el.className='model-canvas'
    el.dataset.mode='3d'
    el.setAttribute('aria-label','三维作业场。拖动旋转，滚轮缩放，单击可追踪设备或托批')
    root.append(el)
    const controls=new OrbitControls(this.camera,el)
    this.controls=controls
    controls.enableDamping=false
    controls.zoomSpeed=1.15
    controls.panSpeed=1
    controls.minZoom=.45
    controls.maxZoom=16
    controls.minPolarAngle=.018
    controls.maxPolarAngle=Math.PI*.482
    controls.addEventListener('change',this.update)
    const sun=new T.DirectionalLight(0xfff1dc,1.93)
    this.sun=sun
    sun.position.set(16,39,35)
    sun.target.position.set(36,0,23)
    sun.castShadow=true
    sun.shadow.mapSize.set(2048,2048)
    sun.shadow.normalBias=.004
    sun.shadow.bias=-.00007
    sun.shadow.radius=2.5
    Object.assign(sun.shadow.camera,{left:-62,right:62,bottom:-64,top:64,near:.2,far:200})
    sun.shadow.camera.updateProjectionMatrix()
    const hemi=new T.HemisphereLight(0xf0f6ff,0xc6d8e3,1.73)
    const fill=new T.DirectionalLight(0xbfdfff,.63)
    fill.position.set(40,24,-65)
    this.scene.add(sun,sun.target,hemi,fill)
    const ground=new T.Mesh(new T.PlaneGeometry(640,640),new T.MeshBasicMaterial({color:0xe0eaf0}))
    ground.position.set(34,-1.42,30)
    ground.rotation.x=-Math.PI/2
    this.scene.add(ground)
    const grid=new T.GridHelper(260,104,0xaec2cd,0xc8d9e2)
    grid.position.set(36,-1.408,31)
    this.scene.add(grid)
    this.bodies=new Bodies(this.scene,shift,blocks)
    dress(this.scene,shift)
    const scope=el as HTMLCanvasElement & {readComponents?:(keys:string[])=>unknown;readFilm?:(id:string)=>unknown}
    // Inspect the submitted index range, independent of the playback revolutions.
    scope.readFilm=id=>{
      const skin=this.bodies.film.skins.get(id)
      if(!skin)return null
      const geo=skin.mesh.geometry,index=geo.getIndex()!,v=geo.getAttribute('position')
      const n=skin.mesh.visible?geo.drawRange.count:0
      let bottom=Infinity,top=-Infinity
      for(let j=0;j<n;j++){
        const z=v.getY(index.getX(j))
        bottom=Math.min(z,bottom);top=Math.max(z,top)
      }
      return {n,total:index.count,bottom:n?bottom:null,top:n?top:null}
    }
    scope.readComponents=keys=>{
      const escaped=keys.map(k=>k.replace(/[^A-Za-z0-9_]/g,u=>'\\'+u))
      return this.bodies.inspect(new RegExp('^('+escaped.join('|')+')$'))
    }
    this.routes=[
      addRoute(this.scene,[[22.6,28.6],[22.6,25.88],[20,25.88],[20,22.25],[20,25.88],[52,25.88],[52,9]],0x027567),
      addRoute(this.scene,[[52,25.88],[61,25.88],[61,9]],0x066fa3),
      addRoute(this.scene,[[52,25.88],[52,64.2]],0x058676),
      addRoute(this.scene,[[61,25.88],[61,64.2]],0x16699e),
    ]
    const marker=(code:string,text:string,point:Pos,priority=3)=>{
      const node=document.createElement('button')
      node.type='button'
      node.className='pin'
      node.dataset.code=code
      node.textContent=text
      node.hidden=true
      // Keep the wheel usable directly above clickable equipment and pallet labels.
      node.addEventListener('wheel',event=>{
        event.preventDefault()
        el.dispatchEvent(new WheelEvent('wheel',{deltaY:event.deltaY,deltaX:event.deltaX,
          deltaMode:event.deltaMode,clientX:event.clientX,clientY:event.clientY,ctrlKey:event.ctrlKey,cancelable:true}))
      },{passive:false})
      node.addEventListener('click',()=>this.pick(code==='selected'?this.state!.selected:code))
      root.append(node)
      this.labels.push({node,code,priority,position:new T.Vector3(...point)})
    }
    marker('selected','',[0,0,0],0)
    for (const truck of shift.trips) marker(truck.id,truck.id+' · '+truck.city,[0,0,0],2)
    marker('DWS','入库量检',[13.5,3,68.5],1)
    marker('GRIP','配托工位',[11.4,4.2,20.8],1)
    marker('N6','N6 · N7 装车口',[62,4.3,-3],1)
    marker('aisle','转运主道',[39,.4,25.88],3)
    marker('zone','分线暂存',[59,1.5,45],1)
    for(let i=1;i<=2;i++){
      marker('G'+i,'G'+i+'  侧叉龙门',[0,0,0],2)
      marker('C'+i,'C'+i+'  顶升车',[0,0,0],2)
      marker('F'+i,'F'+i+'  无人叉车',[0,0,0],2)
    }
    marker('shelf','预留货架',[25,5.5,49],3)
    el.addEventListener('pointerdown',this.down)
    el.addEventListener('pointerup',this.up)
    this.observed=new ResizeObserver(()=>this.resize())
    this.observed.observe(root)
    this.resize()
  }
  down=(e:PointerEvent)=>{this.pointer=[e.clientX,e.clientY]}
  up=(e:PointerEvent)=>{
    if (Math.hypot(e.clientX-this.pointer[0],e.clientY-this.pointer[1])>4 || e.button!==0) return
    const r=this.engine.domElement.getBoundingClientRect()
    const ray=new T.Raycaster()
    ray.setFromCamera(new T.Vector2(2*(e.clientX-r.left)/r.width-1,1-2*(e.clientY-r.top)/r.height),this.camera)
    const result=resolveHit(this.bodies.pick(ray))
    if (result) this.pick(result)
  }
  projection() {
    const c=this.camera,spec=presets[this.last?.key??'hall']
    const top=this.last?.top
    this.base=Math.max(top?spec.vertical*1.26:spec.vertical,(top?spec.horizontal*.95:spec.horizontal)/this.aspect)
    c.aspect=this.aspect
    c.fov=top?16:32
    c.far=top?1100:575
    c.updateProjectionMatrix()
  }
  resize() {
    const w=this.root.clientWidth,h=this.root.clientHeight
    if (!w || !h || !this.alive) return
    const old=this.base
    this.aspect=w/h
    this.engine.setSize(w,h,false)
    this.projection()
    if(this.last)this.camera.position.sub(this.controls.target).multiplyScalar(this.base/old).add(this.controls.target)
    this.update()
  }
  draw(state:ViewState) {
    const {sim,time,mode}=state
    const changed=this.last?.revision!==mode.revision || this.last?.key!==mode.key || this.last?.top!==mode.top
    if (!this.state || this.state.sim!==sim || this.state.time!==time || this.state.section!==state.section) {
      this.poses=sim.positions(time)
      this.bodies.draw(this.poses,time,state.section)
    }
    this.state=state
    this.drawing=true
    const view=presets[mode.key],tracking=['follow','tines','inside','outbound','dock'].includes(mode.key)
    const center=frameCenter(state,this.poses)
    if (changed) {
      this.last=mode
      this.camera.zoom=1
      this.projection()
      this.controls.target.copy(center)
      const delta=(mode.top?new T.Vector3(0,1,.001):new T.Vector3(...view.delta)).normalize()
      const radius=this.base/(2*Math.tan(T.MathUtils.degToRad(this.camera.fov*.5)))
      this.camera.position.copy(center).addScaledVector(delta,radius)
      this.controls.minDistance=Math.max(.36,radius*.05)
      this.controls.maxDistance=mode.top?820:260
      this.controls.update()
    } else if (tracking && this.followAt) {
      this.camera.position.add(center.clone().sub(this.followAt))
      this.controls.target.add(center.clone().sub(this.followAt))
      this.controls.update()
    }
    this.followAt=tracking?center:null
    for (const line of this.routes) line.visible=state.routes
    this.drawing=false
    this.update()
  }
  update=()=>{
    if (this.drawing||!this.state||!this.alive) return
    const d=this.controls.getDistance(),span=Math.min(86,Math.max(4,d*.61/this.camera.zoom))
    const sun=this.sun,origin3=this.controls.target
    // Only slice fixed foreground structure. No clipping of cargo, carriers or the supporting floor.
    const key=this.state.mode.key
    const distances:Partial<Record<CameraName,number>>={inside:1.62,tines:1.24,follow:2.25,dock:3.12,joint:1.61,print:.88,seal:1.01,measure:2.47}
    const depth=this.state.mode.top?undefined:distances[key]
    const direction=this.camera.getWorldDirection(new T.Vector3())
    const pivot=origin3.clone().addScaledVector(direction,-(depth??400))
    const longitudinal=key==='joint'&&this.state.section&&!this.state.mode.top&&direction.x<-.55
    this.bodies.cutDock(longitudinal?origin3.x+.161:undefined)
    // A vertical longitudinal section preserves the far wall and avoids triangular cut posts.
    if((key==='inside'||key==='joint')&&!this.state.mode.top&&direction.x<-.55){
      this.bodies.sectionPlane.set(new T.Vector3(-1,0,0),origin3.x+(longitudinal ? .161 : 1.41))
    }else this.bodies.sectionPlane.setFromNormalAndCoplanarPoint(direction,pivot)
    sun.target.position.copy(origin3)
    sun.position.copy(origin3).add(new T.Vector3(-24,58,22))
    Object.assign(sun.shadow.camera,{left:-span,right:span,bottom:-span,top:span,near:.1,far:190})
    sun.shadow.normalBias=span*.00057
    sun.shadow.camera.updateProjectionMatrix()
    this.engine.render(this.scene,this.camera)
    const w=this.root.clientWidth,h=this.root.clientHeight
    const {selected,labels,sim,time}=this.state
    const occupied:Array<[number,number,number]>=[]
    const origin=this.root.getBoundingClientRect()
    const blocked=Array.from(this.root.parentElement!.querySelectorAll('.view-tabs,.inline-tools,.rail,.exception,.target,.docklights,.fork-inset'))
      .map(control=>control.getBoundingClientRect())
    const pt=sim.locate(selected,time,this.poses)
    for (const marker of this.labels) {
      const {node,code}=marker
      if(['print','seal','joint'].includes(this.state.mode.key)){node.hidden=true;continue}
      if (!labels || (code==='selected'&&!pt) || code===selected) {node.hidden=true;continue}
      if(/^[CFG][12]$/.test(code)){
        const p=this.poses.get(code)
        if(!p||this.state.mode.key==='hall'||this.state.mode.key==='tines'){node.hidden=true;continue}
        const crane=code.startsWith('G'),fork=code.startsWith('F')
        marker.position.copy(worldPoint([p[0],p[1]+(fork?1490:0),crane?5750:fork?2260:p[2]+155]))
      }
      if (code.startsWith('T')) {
        const rear=this.poses.get(code)
        if (!rear || !['gate','dock','hall'].includes(this.state.mode.key)) {node.hidden=true;continue}
        const truck=sim.shift.trips.find(v=>v.id===code)!
        marker.position.copy(worldPoint([rear[0],rear[1]-truck.box[0]*.62,3400]))
      }
      if (code==='selected' && pt) {
        marker.position.copy(worldPoint(pt)).add(new T.Vector3(0,selected.startsWith('S0')?1.01:2.4,0))
        const tr=sim.shift.trips.find(r=>r.id===selected)
        node.textContent=tr?selected+' · '+tr.city:selected
      }
      const projected=marker.position.clone().project(this.camera)
      const x=(projected.x+1)*w/2,y=(1-projected.y)*h/2
      const half=(node.textContent?.length??4)*5.7+18
      const off=x<half || x>w-half-9 || y<43 || y>h-34 || projected.z>1 || projected.z< -1
      const collision=occupied.some(([a,b,width])=>Math.abs(y-b)<39 && Math.abs(x-a)<width+half)
      const obscured=blocked.some(b=>b.left-origin.left<x+half && b.right-origin.left>x-half &&
        b.top-origin.top<y+7 && b.bottom-origin.top>y-32)
      node.hidden=off || collision || obscured || (marker.priority>2 && w<600)
      if (!node.hidden) {
        occupied.push([x,y,half])
        node.style.transform='translate('+x.toFixed(2)+'px,'+y.toFixed(2)+'px) translate(-50%,-100%)'
      }
    }
    const north=this.root.parentElement?.querySelector<HTMLElement>('.north')
    if (north) north.style.setProperty('--angle',this.controls.getAzimuthalAngle()+'rad')
    const el=this.engine.domElement
    el.dataset.at=String(time)
    el.dataset.objects=String(this.poses.size)
    el.dataset.zoom=this.camera.zoom.toFixed(3)
    el.dataset.radius=d.toFixed(5)
    el.dataset.azimuth=this.controls.getAzimuthalAngle().toFixed(6)
    el.dataset.view=this.state.mode.key
  }
  zoom(factor:number) {
    this.camera.zoom=T.MathUtils.clamp(this.camera.zoom*factor,.45,16)
    this.camera.updateProjectionMatrix()
    this.update()
  }
  dispose() {
    this.alive=false
    this.observed.disconnect()
    this.controls.removeEventListener('change',this.update)
    this.controls.dispose()
    this.engine.domElement.removeEventListener('pointerdown',this.down)
    this.engine.domElement.removeEventListener('pointerup',this.up)
    this.bodies.dispose()
    this.scene.traverse(obj=>{
      if ((obj instanceof T.Mesh||obj instanceof T.Line||obj instanceof T.LineSegments) && !(obj instanceof T.InstancedMesh)) {
        obj.geometry.dispose()
        const all=Array.isArray(obj.material)?obj.material:[obj.material]
        all.forEach(mat=>{mat.map?.dispose();mat.dispose()})
      }
    })
    this.sun.shadow.dispose()
    this.engine.dispose()
    this.engine.forceContextLoss()
    this.root.replaceChildren()
  }
}

/** Optional orthographic plan for machines without an accelerated WebGL2 context. */
export class FlatView implements View {
  canvas=document.createElement('canvas')
  context:CanvasRenderingContext2D
  root:HTMLDivElement
  state?:ViewState
  obs:ResizeObserver
  blocks:Block[]
  magnify=1
  constructor(root:HTMLDivElement,blocks:Block[]) {
    this.root=root
    this.blocks=blocks
    this.canvas.className='model-canvas'
    this.canvas.dataset.mode='2d'
    this.canvas.setAttribute('aria-label','平面作业图，使用与三维视图相同的作业记录')
    this.context=this.canvas.getContext('2d')!
    root.append(this.canvas)
    this.obs=new ResizeObserver(()=>{if (this.state) this.draw(this.state)})
    this.obs.observe(root)
  }
  draw(s:ViewState) {
    if (s.mode.revision!==this.state?.mode.revision) this.magnify=1
    this.state=s
    const {sim,time}=s,w=this.root.clientWidth,h=this.root.clientHeight
    const poses=sim.positions(time),preset=presets[s.mode.key]
    const center=frameCenter(s,poses)
    const z=Math.min(w/(preset.horizontal*.94),h/(preset.vertical*1.38))*this.magnify
    const c=this.context
    this.canvas.width=w*2
    this.canvas.height=h*2
    this.canvas.dataset.at=String(time)
    this.canvas.dataset.view=s.mode.key
    this.canvas.dataset.zoom=this.magnify.toFixed(3)
    this.canvas.dataset.objects=String(poses.size)
    c.scale(2,2)
    c.fillStyle='#dce8ed'
    c.fillRect(0,0,w,h)
    c.translate(w/2-z*center.x,h/2-z*center.z)
    const draw=(x:number,y:number,dx:number,dy:number,color:string)=>{
      c.fillStyle=color
      c.fillRect((x-dx/2)*z/1000,(y-dy/2)*z/1000,dx*z/1000,dy*z/1000)
    }
    for (const [x,y,,dx,dy,,col] of this.blocks) draw(x,y,dx,dy,'#'+col.toString(16).padStart(6,'0'))
    if (s.routes) {
      c.beginPath()
      c.moveTo(z*20,z*22.25)
      c.lineTo(z*20,z*25.88)
      c.lineTo(z*61,z*25.88)
      c.lineTo(z*61,z*9)
      c.setLineDash([4,3])
      c.strokeStyle='#007367'
      c.stroke()
      c.setLineDash([])
    }
    for (const tr of sim.shift.trips) {
      const p=poses.get(tr.id)
      if (p) {
        draw(p[0],p[1]-tr.box[0]/2,2600,tr.box[0],'#7895a6')
        draw(p[0],p[1]-tr.box[0]-1450,2300,2700,'#087c77')
      }
    }
    for (const [k,[x,y]] of poses) {
      if (k.startsWith('T')||k.startsWith('tag')) continue
      if (k.includes('#')) {
        const u=sim.shift.lots.find(l=>k.startsWith(l.id+'#'))!
        draw(x,y,u.article[1]-8,u.article[0]-8,'#db9a4b')
      } else if (/^[CF]\d$/.test(k)) draw(x,y+(k.startsWith('F')?1150:0),1040,1570,k.startsWith('F')?'#f9ad18':'#028b85')
      else if (/^S\d/.test(k)) draw(x,y,1020,1210,'#965d34')
      else if (/^G[12][LR]$/.test(k))draw(x,y,95,700,'#a8511d')
      else if (/^G[12]$/.test(k))draw(x,y,1810,140,'#bb4826')
      else if (k==='GRIP'||k==='P1') draw(x,y,560,560,'#bb4826')
      else if (/^E\d+$/.test(k))draw(x,y,1000,1200,'#a17952')
    }
    if (s.labels) {
      for(const tr of sim.shift.trips) {
        const where=poses.get(tr.id)
        if(!where || tr.id===s.selected) continue
        c.fillStyle='#044741'
        c.font='bold 12px Microsoft YaHei'
        c.fillText(tr.id,where[0]*z/1000-14,where[1]*z/1000+15)
      }
      const p=sim.locate(s.selected,time,poses)
      if (p) {
        c.fillStyle='#044741';c.font='bold 15px Microsoft YaHei'
        c.fillText(s.selected,p[0]*z/1000-15,p[1]*z/1000-13)
      }
    }
  }
  zoom(factor:number) {
    this.magnify=Math.max(.5,Math.min(this.magnify*factor,8))
    if (this.state) this.draw(this.state)
  }
  dispose(){this.obs.disconnect();this.canvas.remove()}
}
