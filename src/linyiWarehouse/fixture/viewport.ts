import * as THREE from 'three'
import {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js'
import type {Layout, Pose} from './motion'
import {workcell} from './workcell'
import {retire} from '../retire'

// Envelope of the active machinery. Include the parked/returning shuttle when
// following the load, even after the carrier itself has stopped.
export function framing(p: Layout, q: Pose) {
  const f = q.fixed*q.fixed*(3-2*q.fixed)
  const blend = (wide: number, close: number) => wide + f*(close-wide)
  const z0 = blend(p.sourceZ-p.width/2-.45, Math.min(q.carrier.z,q.trolley.z)-p.width/2-.08)
  const z1 = blend(p.width/2+.18, Math.max(q.carrier.z,q.trolley.z)+p.width/2+.08)
  const height = blend(p.rail+.24, q.carrier.y+p.height)
  return {
    x: blend(p.sourceX/2,0), y: height/2, z: (z0+z1)/2,
    size: new THREE.Vector3(blend(p.length-p.sourceX+.64,p.length+.38),height,z1-z0),
  }
}

export function viewport(canvas: HTMLCanvasElement, p: Layout) {
  if (!canvas.getContext('webgl2', {antialias: true, alpha: false})) return null
  const renderer = new THREE.WebGLRenderer({canvas,antialias:true})
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFShadowMap
  const scene = new THREE.Scene()
  scene.background = new THREE.Color(0xe6eff0)
  const model = workcell(p)
  scene.add(model.root)
  const key = new THREE.DirectionalLight(0xfff8e8,2.25)
  key.position.set(3,8,4)
  key.castShadow = true
  key.shadow.mapSize.set(1024,1024)
  key.shadow.normalBias = .002
  key.shadow.bias = -.0003
  const reach = Math.max(5,p.move+p.width*.5+.5)
  Object.assign(key.shadow.camera, {left:-reach,right:reach,top:reach,bottom:-reach,near:.3,far:22})
  key.shadow.camera.updateProjectionMatrix()
  const rim = new THREE.DirectionalLight(0xd4edff,1.17)
  rim.position.set(-4,3,-6)
  scene.add(new THREE.HemisphereLight(0xfaffff,0xb4ccda,1.83),key,rim)
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(120,120),
    new THREE.ShadowMaterial({opacity:.21, color:0x2a4554}))
  floor.rotation.x = -Math.PI/2
  floor.receiveShadow = true
  const grid = new THREE.GridHelper(32,64,0x98b5bc,0x98b5bc)
  grid.material.transparent = true
  grid.material.opacity = .27
  grid.position.y = -.001
  scene.add(floor,grid)

  const camera = new THREE.OrthographicCamera(-1,1,1,-1,.02,80)
  const controls = new OrbitControls(camera,canvas)
  controls.minZoom = .48
  controls.maxZoom = 5
  controls.minPolarAngle = .008
  controls.maxPolarAngle = Math.PI*.488
  controls.screenSpacePanning = true
  const centre = new THREE.Vector3()
  const size = new THREE.Vector3(1,1,1)
  let aspect = 1, pending = 0, disposed = false
  function draw() {
    if (pending || disposed) return
    pending = requestAnimationFrame(() => {
      pending = 0
      renderer.render(scene,camera)
    })
  }
  function fit() {
    // Project the box onto the actual screen axes, including the top preset.
    const span = (x: number, y: number) =>
      new THREE.Vector3(x,y,0).applyQuaternion(camera.quaternion).multiply(size).manhattanLength()
    camera.top = .56*Math.max(span(1,0)/aspect,span(0,1))
    camera.bottom = -camera.top
    camera.right = camera.top*aspect
    camera.left = -camera.right
    camera.updateProjectionMatrix()
  }
  function reset(top = false) {
    controls.target.copy(centre)
    camera.position.set(top ? 0 : p.tandem ? 5.6 : 9.5, top ? 16 : 9.6, top ? .15 : 13)
    camera.position.add(centre)
    camera.zoom = 1
    controls.update()
    fit()
    draw()
  }
  function zoom(factor: number) {
    camera.zoom = THREE.MathUtils.clamp(camera.zoom*factor,controls.minZoom,controls.maxZoom)
    camera.updateProjectionMatrix()
    draw()
  }
  function resize() {
    const width = canvas.clientWidth, height = canvas.clientHeight
    if (!(width && height)) return
    aspect = width/height
    renderer.setSize(width,height,false)
    fit()
    draw()
  }
  function update(q: Pose) {
    model.update(q)
    // Move in for the restraint and transfer, preserving manual orbit and zoom.
    const frame = framing(p,q)
    size.copy(frame.size)
    const focus = new THREE.Vector3(frame.x,frame.y,frame.z)
    const delta = focus.clone().sub(centre)
    centre.copy(focus)
    controls.target.add(delta)
    camera.position.add(delta)
    fit()
    draw()
  }
  function orbit() {
    fit()
    draw()
  }
  controls.addEventListener('change',orbit)
  const observer = new ResizeObserver(resize)
  observer.observe(canvas)
  resize()
  reset()
  function dispose() {
    disposed = true
    if (pending) cancelAnimationFrame(pending)
    observer.disconnect()
    controls.removeEventListener('change',orbit)
    controls.dispose()
    const resources = new Set<THREE.Material | THREE.BufferGeometry>()
    scene.traverse(item => {
      if (item instanceof THREE.InstancedMesh) item.dispose()
      if (item instanceof THREE.Mesh || item instanceof THREE.LineSegments) {
        resources.add(item.geometry)
        if (Array.isArray(item.material)) item.material.forEach(mat => resources.add(mat))
        else resources.add(item.material)
      }
    })
    resources.forEach(resource => resource.dispose())
    key.shadow.dispose()
    retire(renderer)
  }
  return {update,reset,zoom,dispose}
}
