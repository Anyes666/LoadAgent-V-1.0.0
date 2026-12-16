import * as T from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { Bodies, worldPoint } from './models'
import type { Block, Pos, Shift } from './types'
import type { Playback, Positions } from './playback'

export const cameraNames={
  hall:'全仓', inlet:'量检', packing:'组托', transfer:'转运', dock:'装车', gate:'门岗', follow:'跟随',
}
export type CameraName=keyof typeof cameraNames
export type Mode={key:CameraName; revision:number; top:boolean}
export type ViewState={sim:Playback; time:number; selected:string; mode:Mode; labels:boolean; routes:boolean}
export interface View {
  draw(state:ViewState):void
  zoom(factor:number):void
  dispose():void
}
type Spec={center:Pos; delta:Pos; horizontal:number; vertical:number}
const presets:Record<CameraName,Spec>={
  hall:{center:[36,.6,31],delta:[64,68,95],horizontal:103,vertical:61},
  inlet:{center:[20.8,1,65.5],delta:[22,68,87],horizontal:44,vertical:19},
  packing:{center:[12.7,1.4,20.7],delta:[41,60,90],horizontal:18,vertical:10.6},
  transfer:{center:[35,1,24],delta:[19,74,96],horizontal:51,vertical:26},
  dock:{center:[61,1,1.7],delta:[71,65,87],horizontal:31,vertical:20},
  gate:{center:[63,0,-44],delta:[75,90,40],horizontal:73,vertical:46},
  follow:{center:[12.7,1.5,20.7],delta:[85,54,67],horizontal:13.5,vertical:8.8},
}
function target(state:ViewState,poses:Positions) {
  const {sim,selected:k,time}=state
  const pos=sim.locate(k,time,poses)
  if (pos) return worldPoint(pos).add(new T.Vector3(0,.75,0))
  const u=sim.shift.lots.find(l=>l.id===k)
  const trip=u?sim.shift.trips[u.trip]:sim.shift.trips.find(j=>j.id===k)
  return new T.Vector3(trip?sim.geom.dock[trip.bay]/1000:13,1,trip?2:20.8)
}
function resolveHit(hit?:string) {
  if (!hit) return
  if (hit==='BRIDGE') return 'GRIP'
  if (hit==='PAD'||hit==='FILM'||hit.startsWith('PLT')||hit.startsWith('MAG')) return 'P1'
  if (/^TABLE\d/.test(hit)) return 'F'+hit.at(-1)
  if (/^R\d/.test(hit)) return 'C'+hit.at(-1)
  return hit.replace(/^TAG/,'').replace(/body$/,'').split(/[#/]/)[0]
}
function addRoute(scene:T.Scene, points:number[][],color:number) {
  const geometry=new T.BufferGeometry().setFromPoints(points.map(([x,z])=>new T.Vector3(x,.099,z)))
  const line=new T.Line(geometry,new T.LineDashedMaterial({color,dashSize:.47,gapSize:.24}))
  line.computeLineDistances()
  scene.add(line)
  return line
}
function titlePlane(scene:T.Scene,word:string,x:number,z:number,w:number,d:number,bg:string,ink='#f9ffff',height=.066) {
  const canvas=document.createElement('canvas')
  canvas.width=640
  canvas.height=148
  const ctx=canvas.getContext('2d')!
  ctx.fillStyle=bg
  ctx.fillRect(0,0,640,148)
  ctx.fillStyle=ink
  ctx.font='700 90px "Microsoft YaHei",sans-serif'
  ctx.textAlign='center'
  ctx.textBaseline='middle'
  ctx.fillText(word,320,79,595)
  const map=new T.CanvasTexture(canvas)
  map.colorSpace=T.SRGBColorSpace
  map.anisotropy=4
  const area=new T.Mesh(new T.PlaneGeometry(w,d),new T.MeshBasicMaterial({map,transparent:true}))
  area.rotation.x=-Math.PI/2
  area.position.set(x,height,z)
  scene.add(area)
  return area
}
type Label={node:HTMLButtonElement;position:T.Vector3;code:string;priority:number}

export class HallView implements View {
  scene=new T.Scene()
  camera=new T.OrthographicCamera(-6,6,4,-4,.05,600)
  engine:T.WebGLRenderer
  controls:OrbitControls
  root:HTMLDivElement
  bodies:Bodies
  sun:T.DirectionalLight
  labels:Label[]=[]
  routes:T.Line[]=[]
  state?:ViewState
  observed:ResizeObserver
  poses:Positions=new Map()
  drawing=false
  pick:(k:string)=>void
  last:Mode | undefined
  followAt:T.Vector3 | null=null
  aspect=1
  base=60
  pointer=[-100,-100]
  alive=true
  constructor(root:HTMLDivElement,shift:Shift,blocks:Block[],pick:(k:string)=>void) {
    this.root=root
    this.pick=pick
    const canvas=document.createElement('canvas')
    const context=canvas.getContext('webgl2',{antialias:true,powerPreference:'high-performance',alpha:false})
    if (!context) throw new Error('WebGL2 不可用')
    const renderer=new T.WebGLRenderer({canvas,context,antialias:true,alpha:false,preserveDrawingBuffer:false})
    this.engine=renderer
    renderer.setPixelRatio(Math.min(1.65,window.devicePixelRatio||1))
    renderer.outputColorSpace=T.SRGBColorSpace
    renderer.setClearColor('#dfe8ed')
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
    const sun=new T.DirectionalLight(0xfff4dc,2.12)
    this.sun=sun
    sun.position.set(5,81,53)
    sun.target.position.set(36,0,23)
    sun.castShadow=true
    sun.shadow.mapSize.set(2048,2048)
    sun.shadow.normalBias=.026
    sun.shadow.bias=-.00023
    sun.shadow.radius=2.5
    Object.assign(sun.shadow.camera,{left:-62,right:62,bottom:-64,top:64,near:.2,far:200})
    sun.shadow.camera.updateProjectionMatrix()
    const hemi=new T.HemisphereLight(0xf2f8ff,0xdbe8fa,1.93)
    const fill=new T.DirectionalLight(0xd0eeff,.68)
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
    for (let j=1;j<=7;j++) {
      titlePlane(this.scene,'N 0'+j,4.5+9*j,2.28,3.16,.97,j>5?'#057f78':'#92a5b3')
    }
    for (let i=0;i<6;i++) titlePlane(this.scene,'R 0'+(i+1),7.63+6.8*i,61.8,3.7,1.04,'#8ea5b5')
    titlePlane(this.scene,'来 货 量 检',25,70.5,5.7,1.28,'#287b7b')
    titlePlane(this.scene,'备 用 月 台',34,4.88,5.64,1.22,'#758b99')
    titlePlane(this.scene,'转 运 主 道',39.5,25.88,5.51,1.17,'#72929f')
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
      node.addEventListener('click',()=>this.pick(code==='selected'?this.state!.selected:code))
      root.append(node)
      this.labels.push({node,code,priority,position:new T.Vector3(...point)})
    }
    marker('selected','',[0,0,0],0)
    for (const truck of shift.trips) marker(truck.id,truck.id+' · '+truck.city,[0,0,0],2)
    marker('DWS','入库量检',[13.5,3,68.5],1)
    marker('GRIP','配托工位',[11.4,4.2,20.8],1)
    marker('N6','N6 · N7 装车口',[62,4.3,-3],1)
    marker('C1','转运主道',[39,.4,25.88],3)
    marker('zone','分线暂存',[59,1.5,45],1)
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
    this.base=Math.max(top?spec.vertical*1.32:spec.vertical,(top?spec.horizontal*.92:spec.horizontal)/this.aspect)
    c.left=-this.base*this.aspect/2
    c.right=-c.left
    c.top=this.base/2
    c.bottom=-c.top
    c.updateProjectionMatrix()
  }
  resize() {
    const w=this.root.clientWidth,h=this.root.clientHeight
    if (!w || !h || !this.alive) return
    this.aspect=w/h
    this.engine.setSize(w,h,false)
    this.projection()
    this.update()
  }
  draw(state:ViewState) {
    const {sim,time,mode}=state
    const changed=this.last?.revision!==mode.revision || this.last?.key!==mode.key || this.last?.top!==mode.top
    if (!this.state || this.state.sim!==sim || this.state.time!==time) {
      this.poses=sim.positions(time)
      this.bodies.draw(this.poses)
    }
    this.state=state
    this.drawing=true
    const view=presets[mode.key],tracking=mode.key==='follow'
    const center=tracking?target(state,this.poses):new T.Vector3(...view.center)
    if (mode.key==='dock' && !tracking) {
      const i=sim.shift.trips.findIndex(t=>t.id===state.selected)
      if (i!==-1) center.x=sim.geom.dock[sim.shift.trips[i].bay]/1000-1.2
    }
    if (changed) {
      this.last=mode
      this.camera.zoom=1
      this.projection()
      this.controls.target.copy(center)
      this.camera.position.copy(center).add(mode.top?new T.Vector3(0,128,2.4):new T.Vector3(...view.delta))
      this.controls.update()
    } else if (tracking && this.followAt) {
      this.camera.position.add(center.clone().sub(this.followAt))
      this.controls.target.copy(center)
      this.controls.update()
    }
    this.followAt=tracking?center:null
    for (const line of this.routes) line.visible=state.routes
    this.drawing=false
    this.update()
  }
  update=()=>{
    if (this.drawing||!this.state||!this.alive) return
    this.engine.render(this.scene,this.camera)
    const w=this.root.clientWidth,h=this.root.clientHeight
    const {selected,labels,sim,time}=this.state
    const occupied:Array<[number,number,number]>=[]
    const origin=this.root.getBoundingClientRect()
    const blocked=Array.from(this.root.parentElement!.querySelectorAll('.view-tabs,.inline-tools,.rail,.exception,.target,.docklights'))
      .map(control=>control.getBoundingClientRect())
    const pt=sim.locate(selected,time,this.poses)
    for (const marker of this.labels) {
      const {node,code}=marker
      if (!labels || (code==='selected'&&!pt) || code===selected) {node.hidden=true;continue}
      if (code.startsWith('T')) {
        const rear=this.poses.get(code)
        if (!rear || !['gate','dock','hall'].includes(this.state.mode.key)) {node.hidden=true;continue}
        const truck=sim.shift.trips.find(v=>v.id===code)!
        marker.position.copy(worldPoint([rear[0],rear[1]-truck.box[0]*.62,3400]))
      }
      if (code==='selected' && pt) {
        marker.position.copy(worldPoint(pt)).add(new T.Vector3(0,2.4,0))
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
    const center=s.mode.key==='follow'?target(s,poses):new T.Vector3(...preset.center)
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
      if (k.startsWith('T')||k.startsWith('PLT')) continue
      if (k.includes('#')) {
        const u=sim.shift.lots.find(l=>k.startsWith(l.id+'#'))!
        draw(x,y,u.article[1]-8,u.article[0]-8,'#db9a4b')
      } else if (/^[CF]\d/.test(k)) draw(x,y+(k.startsWith('F')?1150:0),1040,1570,k.startsWith('F')?'#f9ad18':'#028b85')
      else if (/^S\d/.test(k)) draw(x,y,1020,1210,'#965d34')
      else if (k==='GRIP'||k==='P1') draw(x,y,560,560,'#bb4826')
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
