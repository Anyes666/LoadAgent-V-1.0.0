export type RigItem = {
  id: string
  carrier: string
  mm: number[]
  pos: number[]
  pieces: number
  grossG: number
  loadStart: number
  loadEnd: number
  frame?: 'BEAM' | 'PARTITION'
  frameStart?: number
  frameEnd?: number
}

export type View = 'space' | 'top' | 'side'
export type Volume = {pos: number[], mm: number[]}
export type Phase = 'hidden' | 'target' | 'placed'

function phase(second: number, from?: number, to?: number): Phase {
  if (from == null || to == null || !(from < to) || !(second >= from)) return 'hidden'
  return second < to ? 'target' : 'placed'
}

// LY-OPS-1.0. Each frame belongs to the following unit, even while the
// forklift is being positioned. Nothing here interpolates a motion path.
export function atSecond(width: number, items: RigItem[], second: number) {
  let previousPlaced = false
  return items.map((unit, index) => {
    const [x,y,z] = unit.pos
    const prev = items[index-1]
    const framed = phase(second, unit.frameStart, unit.frameEnd)
    let frame: Volume | undefined
    if (unit.frame === 'PARTITION') {
      frame = {pos:[x+unit.mm[0]+50,(width-1400)/2,0],mm:[50,1400,1600]}
    }
    if (unit.frame === 'BEAM' && prev && previousPlaced &&
      z === 1350 && prev.pos[2] === 0 && prev.pos[0] === x && prev.pos[1] === y &&
      prev.mm[2] <= 1100 && [prev,unit].every(p => p.mm[0] === 1200 && p.mm[1] === 1000)) {
      frame = {pos:[x,y,1250],mm:[1200,1000,100]}
    }
    // Never paint elevated cargo without the installed deck beneath it.
    const fitting: Phase = frame ? framed : 'hidden'
    const ready = z === 0 ? !unit.frame || fitting === 'placed'
      : unit.frame === 'BEAM' && fitting === 'placed'
    const cargo: Phase = ready ? phase(second, unit.loadStart, unit.loadEnd) : 'hidden'
    previousPlaced = cargo === 'placed'
    return {unit, index, frame, fitting, cargo}
  })
}

export const road = -1220
export const dock = 1650
export const cab = 1920

// One orthographic basis, measured in mm, for truck, fixtures and cargo.
// +x from door towards cab, +y towards far wall, +z above load floor.
export function camera(L: number, W: number, H: number, view: View) {
  const space = view === 'space'
  const yaw = space ? Math.min(.54, .28 + (L-6800)/40000) : 0
  const elevation = space ? yaw+.04 : view === 'top' ? Math.PI/2 : 0
  const cos = Math.cos(yaw), sin = Math.sin(yaw)
  const s = Math.sin(elevation), c = view === 'top' ? 0 : Math.cos(elevation)
  function point(x: number, y: number, z: number) {
    return [cos*x-sin*y, -sin*s*x-cos*s*y-c*z]
  }
  function plane(x: number, y: number, z: number, face: 'front' | 'end' | 'top' = 'front') {
    const basis = face === 'top' ? [cos,-sin*s,sin,cos*s]
      : face === 'end' ? [sin,cos*s,0,c] : [cos,-sin*s,0,c]
    return 'matrix('+[...basis,...point(x,y,z)].join(' ')+')'
  }
  const left = point(-dock,W+260,0)[0]-240
  const right = point(L+cab,-160,0)[0]+240
  const top = point(L+cab,W+100,H)[1]-220
  const bottom = point(-dock,-260,road)[1]+220
  return {view,L,W,H,point,plane,viewBox:[left,top,right-left,bottom-top].join(' ')}
}
export type Camera = ReturnType<typeof camera>
