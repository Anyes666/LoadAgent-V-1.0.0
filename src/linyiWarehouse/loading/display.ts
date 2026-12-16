import * as THREE from 'three'
import {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js'
import {disposeModel,loadingModel} from './model'
import {retire} from '../retire'
import type {Seat,PortFrame} from './plan'

export type Lens='跟随'|'全景'|'俯视'|'门端'|'底架'
export function display(canvas:HTMLCanvasElement,models:any,plan:Seat){
  if(!canvas.getContext('webgl2',{antialias:true,alpha:false}))return null
  const renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:false})
  renderer.setPixelRatio(Math.min(window.devicePixelRatio,2))
  renderer.shadowMap.enabled=true
  renderer.shadowMap.type=THREE.PCFShadowMap
  const scene=new THREE.Scene()
  scene.background=new THREE.Color(0xe4ecee)
  const model=loadingModel(models,plan)
  scene.add(model.root)
  const light=new THREE.DirectionalLight(0xfff2dc,2.4)
  light.position.set(-2,23,12)
  light.castShadow=true
  light.shadow.mapSize.set(2048,1024)
  Object.assign(light.shadow.camera,{left:-18,right:18,top:10,bottom:-10,near:.1,far:45})
  light.shadow.camera.updateProjectionMatrix()
  light.shadow.normalBias=.006;light.shadow.bias=-.00012
  const fill=new THREE.DirectionalLight(0xd6f6ff,1.18)
  fill.position.set(7,8,-9)
  scene.add(light,fill,new THREE.HemisphereLight(0xfcffff,0xc8d8e4,1.60))
  const ground=new THREE.Mesh(new THREE.PlaneGeometry(150,120),new THREE.MeshStandardMaterial({
    color:0xbbc9d0,roughness:1}))
  ground.receiveShadow=true
  ground.rotation.x=-Math.PI/2
  ground.position.y=-1.10
  const grid=new THREE.GridHelper(60,60,0x8ea5b6,0xa0b7c4)
  grid.position.y=-1.095
  scene.add(ground,grid)
  const camera=new THREE.OrthographicCamera(-1,1,1,-1,.01,120)
  const controls=new OrbitControls(camera,canvas)
  controls.minZoom=.5
  controls.maxZoom=6
  controls.minPolarAngle=.012
  controls.maxPolarAngle=Math.PI*.492
  const target=new THREE.Vector3(),look=new THREE.Vector3()
  let lens:Lens='跟随',queued=0,stopped=false,aspect=1,frame:PortFrame|undefined
  const full=plan.standard?28:Math.max(20,15+2*plan.load.unit.mm[0]*.001)
  function draw(){
    if(queued||stopped)return
    queued=requestAnimationFrame(()=>{queued=0;renderer.render(scene,camera)})
  }
  function fit(){
    const m=frame?.point??plan.stock
    const L=plan.load.unit.mm[0]/1000,H=plan.load.unit.mm[2]/1000
    let width=full,height=plan.standard?11:8
    target.set(plan.standard?-.5:1,.8,0)
    if(lens==='门端'){width=13;height=6;target.set(0,.78,0)}
    if(lens==='底架'){
      width=3.7
      height=1.52
      target.set(m.x-L*(plan.standard ? .16 : .43),m.y+.22,m.z)
    }
    if(lens==='跟随'){
      width=Math.max(L*1.38+2,8.3)
      height=Math.max(H+.33*L+2.24,plan.standard?5.22:4)
      target.set(m.x-(plan.standard ? .84 : 0),m.y+Math.max(.62,H*.52),m.z)
    }
    camera.top=.5*Math.max(width/aspect,height)
    camera.bottom=-camera.top
    camera.right=aspect*camera.top
    camera.left=-camera.right
    camera.updateProjectionMatrix()
  }
  function reset(mode:Lens=lens){
    lens=mode
    fit()
    look.copy(target)
    controls.target.copy(target)
    const pos:[number,number,number]=lens==='俯视'?[0,34,.22]:lens==='门端'?[-14,7,10]:
        lens==='全景'?[4,14,31]:lens==='底架'?(plan.standard ? [8,1.55,14] : [-14,2.5,5.45]):[-7,10,18]
    camera.position.set(...pos).add(look)
    camera.zoom=1
    controls.update()
    draw()
  }
  function resize(){
    if(!canvas.clientWidth||!canvas.clientHeight)return
    aspect=canvas.clientWidth/canvas.clientHeight
    renderer.setSize(canvas.clientWidth,canvas.clientHeight,false)
    fit();draw()
  }
  function update(q:PortFrame){
    frame=q
    model.update(q)
    fit()
    const delta=target.clone().sub(look)
    controls.target.add(delta)
    camera.position.add(delta)
    look.copy(target)
    draw()
  }
  controls.addEventListener('change',draw)
  const observer=new ResizeObserver(resize)
  observer.observe(canvas)
  resize()
  reset()
  return {update,reset,dispose(){
    stopped=true
    observer.disconnect()
    if(queued)cancelAnimationFrame(queued)
    controls.removeEventListener('change',draw);controls.dispose()
    disposeModel(model.root)
    grid.dispose();ground.geometry.dispose();ground.material.dispose();light.shadow.dispose()
    retire(renderer)
  }}
}
