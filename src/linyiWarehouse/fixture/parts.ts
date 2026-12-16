import * as THREE from 'three'
import {RoundedBoxGeometry} from 'three/examples/jsm/geometries/RoundedBoxGeometry.js'

export const metal = {
  frame: 0x145762, dark: 0x143742, painted: 0x0e8490, zinc: 0xabbcc0, light: 0xdbe5e5,
  rubber: 0x243238, yellow: 0xffb81c, orange: 0xe86c21, green: 0x46d4a0,
}
export const signs = [-1, 1]
export const right = Math.PI / 2

export function group(parent: THREE.Object3D, x = 0, y = 0, z = 0) {
  const node = new THREE.Group()
  node.position.set(x, y, z)
  parent.add(node)
  return node
}

// Batch all rigid parts sharing a local coordinate system and geometry. Animated
// joints keep their own group, so seeking in time never reallocates meshes.
type Instance = {matrix: THREE.Matrix4, color: THREE.Color}
export class Parts {
  private batches = new Map<THREE.Group, Map<THREE.BufferGeometry, Instance[]>>()
  private cube = new THREE.BoxGeometry()
  private rounded = new RoundedBoxGeometry(1, 1, 1, 3, .18)
  private rod = new THREE.CylinderGeometry(.5, .5, 1, 32)
  private ring = new THREE.TorusGeometry(.484, .016, 8, 56)
  private finish = new THREE.MeshStandardMaterial({metalness: .23, roughness: .44})

  private add(parent: THREE.Group, geometry: THREE.BufferGeometry, color: number,
    x: number, y: number, z: number, sx: number, sy: number, sz: number, rx: number, ry: number, rz: number) {
    if (!this.batches.has(parent)) this.batches.set(parent, new Map())
    const batch = this.batches.get(parent)!
    if (!batch.has(geometry)) batch.set(geometry, [])
    const matrix = new THREE.Matrix4().compose(new THREE.Vector3(x,y,z),
      new THREE.Quaternion().setFromEuler(new THREE.Euler(rx,ry,rz)), new THREE.Vector3(sx,sy,sz))
    batch.get(geometry)!.push({matrix, color: new THREE.Color(color)})
  }

  box(parent: THREE.Group, color: number, x: number, y: number, z: number,
    sx: number, sy: number, sz: number, rx = 0, ry = 0, rz = 0) {
    this.add(parent, this.cube, color, x,y,z, sx,sy,sz, rx,ry,rz)
  }

  pad(parent: THREE.Group, color: number, x: number, y: number, z: number,
    sx: number, sy: number, sz: number) {
    this.add(parent, this.rounded, color, x,y,z, sx,sy,sz, 0,0,0)
  }

  cylinder(parent: THREE.Group, color: number, x: number, y: number, z: number,
    d: number, h: number, axis: 'x' | 'y' | 'z' = 'y') {
    this.add(parent, this.rod, color, x,y,z, d,h,d, axis === 'z' ? right : 0, 0, axis === 'x' ? right : 0)
  }

  hoop(parent: THREE.Group, color: number, x: number, y: number, z: number,
    d: number, thickness: number, axis: 'y' | 'z') {
    this.add(parent, this.ring, color, x,y,z, d,d,thickness / .032, axis === 'y' ? right : 0,0,0)
  }

  bake() {
    for (const [parent, batch] of this.batches) {
      for (const [geometry, items] of batch) {
        const mesh = new THREE.InstancedMesh(geometry, this.finish, items.length)
        items.forEach(({matrix,color}, i) => {
          mesh.setMatrixAt(i, matrix)
          mesh.setColorAt(i, color)
        })
        mesh.castShadow = mesh.receiveShadow = true
        parent.add(mesh)
      }
    }
    this.batches.clear()
  }
}
