import {Group} from 'three'
import {runnerPads, type Layout} from './motion'
import {group, metal as m, Parts, right, signs} from './parts'

type Motion = (t: number) => void
const extend = (t: number) => Math.max(.0001, Math.min(1, t))

// The article base is y=0 in a slot. Pads and detachable shoes interleave
// without overlapping. The steel substrate underneath supports both.
function mat(parts: Parts, slot: Group, p: Layout) {
  const frame = group(slot)
  if (p.coil) frame.rotation.y = -right
  const span = p.coil ? p.w : p.l, depth = p.coil ? p.l : p.w
  let left = -span/2
  for (const x of [...p.shoeCentres, (span+p.shoeWidth)/2]) {
    const edge = x - p.shoeWidth/2
    parts.box(frame,m.rubber,(left+edge)/2,-p.shoe/2,0,edge-left,p.shoe,depth)
    left = x + p.shoeWidth/2
  }
}

function cradle(parts: Parts, slot: Group, p: Layout) {
  const {h,l,w} = p
  if (p.coil) {
    // Three tangent saddles leave the two lifting strips clear.
    for (const s of signs) {
      for (const z of [-.41,0,.41]) {
        const a = .72, r = l/2, d = r*.14
        const x = (r+d/2)*Math.sin(a), y = r - (r+d/2)*Math.cos(a)
        parts.box(slot,m.painted,s*x,y,z*w,.33*r,d,.13*w,0,0,s*a)
        parts.box(slot,m.frame,s*x,y/2,z*w,.18*r,y,.13*w)
      }
      parts.box(slot,m.zinc,0,.15*h-p.shoe/2,s*(w/2+.012),.31*l,.3*h+p.shoe,.024)
    }
  } else if (p.kind === 'DRUM') {
    const d = Math.min(.016,l*.022)
    for (let i = 0; i < 36; i++) {
      const a = i*Math.PI/18
      parts.box(slot,m.painted,(l+d)/2*Math.sin(a),.035*h,(l+d)/2*Math.cos(a),
        .087*l,.07*h,d,0,a)
    }
  } else if (p.kind !== 'BAG') {
    const stop = Math.min(.02, .7*p.lug + .009)
    for (const s of signs) {
      parts.box(slot,m.painted,s*(l+stop)/2,.15*h-p.shoe/2,0,stop,.3*h+p.shoe,.8*w)
      for (const j of signs) {
        parts.box(slot,p.long ? m.frame : m.orange,j*.48*l,.24*h-p.shoe/2,s*(w+stop)/2,
          l*.035,.48*h+p.shoe,stop)
      }
    }
  }
}

// Paired guides extend from the deck, then draw each tie across the crown.
// This is a visual subdivision of FORM_FIX, not a simulated tension calculation.
function tie(parts: Parts, slot: Group, p: Layout, x: number, angle: number, width: number, depth: number): Motion {
  const frame = group(slot,x)
  frame.rotation.y = angle
  const d = Math.min(.009, p.lug*.8)
  const anchor = p.kind === 'DRUM' ? .07*p.h : -p.shoe
  const risers = group(frame,0,anchor)
  const side = p.coil ? p.h/2 : p.h + (angle > 0 ? d : 0)
  const bars: Group[] = []
  const count = p.coil ? 24 : 1
  for (const s of signs) {
    parts.box(risers,m.orange,0,(side-anchor)/2,s*(depth+d)/2,width,side-anchor,d)
    if (p.coil) {
      for (let i = 0; i < count; i++) {
        const a = (i+.5)*right/count
        const r = (depth + d)/2
        const half = r*Math.tan(.5*right/count)
        const band = group(frame,0,side+r*Math.sin(a)-half*Math.cos(a),s*(r*Math.cos(a)+half*Math.sin(a)))
        band.rotation.x = -s*a
        parts.box(band,m.orange,0,half,0,width,2*half,d)
        bars.push(band)
      }
    } else {
      const leaf = group(frame,0,side+d/2,s*(depth/2+d))
      parts.box(leaf,m.orange,0,0,-s*(depth/2+d)/2,width,d,depth/2+d)
      bars.push(leaf)
    }
  }
  const latch = group(frame,0,(p.coil ? p.h : side)+d)
  if (p.kind !== 'DRUM' && (p.kind !== 'ODD' || angle > 0)) {
    const thick = p.h+p.cap-latch.position.y
    parts.box(latch,m.dark,0,.32*thick,0,width*1.32,.64*thick,Math.min(.13,depth*.23))
    parts.box(latch,m.yellow,0,.82*thick,0,width*.89,.36*thick,Math.min(.095,depth*.15))
  }
  return progress => {
    const t = extend(progress/.9)
    risers.scale.y = extend(t*2)
    latch.visible = progress > .9
    latch.scale.y = extend((progress-.9)*10)
    bars.forEach((bar,i) => {
      const q = extend((t*2-1)*count - i%count)
      bar.visible = q > .0001
      if (p.coil) bar.scale.y = q
      else bar.scale.z = q
    })
  }
}

function cage(parts: Parts, deck: Group, p: Layout): Motion {
  const {length:L, width:W, h, cap, shoe} = p
  const thick = p.kind === 'BAG' ? .026 : .015
  const height = h + cap - (p.kind === 'BAG' ? thick*.64+.006 : thick*.5)
  const x = (L-thick)/2, z = (W-thick)/2
  const bars = p.kind === 'BAG' ? 10 : 3
  for (const s of signs) {
    for (const j of signs) {
      parts.box(deck,m.frame,s*x,(height-shoe)/2,j*z,thick,height+shoe,thick)
    }
    for (let i=1; i < bars; i++) {
      parts.box(deck,m.zinc,s*x,(height-shoe)/2,z*(2*i/bars-1),.008,height+shoe,.008)
      parts.box(deck,m.zinc,x*(2*i/bars-1),(height-shoe)/2,s*z,.008,height+shoe,.008)
    }
    for (let i=1; i<=bars; i++) {
      const d = i === bars ? thick : .007
      parts.box(deck,i===bars ? m.frame : m.zinc,s*x,height*i/bars,0,d,d,2*z)
      parts.box(deck,i===bars ? m.frame : m.zinc,0,height*i/bars,s*z,2*x,d,d)
    }
  }
  const net = group(deck,-x,height+thick*.64)
  if (p.kind === 'BAG') for (let i=0; i<=10; i++) {
    parts.box(net,m.painted,x,0,z*(i*.2-1),2*x,.009,.009)
    parts.box(net,i===10 ? m.yellow : m.painted,2*x*i/10,0,0,i===10 ? .026 : .009,.012,2*z)
  }
  return t => {net.scale.x = extend(t)}
}

export function platform(parts: Parts, root: Group, p: Layout, feed: boolean) {
  const base = group(root,feed ? p.sourceX : 0,p.rest,feed ? p.sourceZ : 0)
  const top = group(base,0,p.base)
  const {length:L, width:W, base:H, slot, shoe} = p
  const ties: Motion[] = []
  const tint = feed ? m.zinc : m.frame
  const skin = H-shoe-slot
  parts.box(base,tint,0,slot+(skin-.01)/2,0,L,skin-.01,W-.012)
  parts.box(base,feed ? 0xb6c3c8 : 0x739099,0,H-shoe-.005,0,L,.01,W)
  for (const k of [-.44,0,.44]) {
    for (const [a,b] of runnerPads) {
      parts.box(base,feed ? m.zinc : m.dark,L*k,slot/2,(a+b)*W/2,.091*L,slot,(b-a)*W)
    }
  }
  for (const s of signs) {
    for (const x of [-.44,0,.44]) {
      parts.box(base,feed ? m.dark : m.yellow,x*L,slot/2,s*W*.493,L*.061,slot*.57,.01)
    }
    for (let i=0; i<8; i++) {
      parts.cylinder(base,m.light,(i-3.5)*L*.124,slot+skin/2,s*(W/2-.0045),.019,.009,'z')
    }
  }
  for (const {to} of p.stations) {
    const cell = group(top,to.x,0,to.z)
    mat(parts,cell,p)
    if (feed && !p.coil) continue
    cradle(parts,cell,p)
    if (feed) continue
    const {l,w,kind} = p
    if (kind === 'DRUM') {
      for (const s of signs) ties.push(tie(parts,cell,p,0,s*right/2,l*.051,l))
    } else if (kind === 'COIL') {
      ties.push(tie(parts,cell,p,0,right,.12*w,l))
    } else if (kind !== 'BAG') {
      const offset = p.long ? .25 : kind === 'PANEL' ? .18 : .115
      for (const s of signs) ties.push(tie(parts,cell,p,s*offset*l,0,Math.min(.063,.078*l),w))
      if (kind === 'ODD') ties.push(tie(parts,cell,p,0,right,.068*w,l))
    }
  }
  if (!feed && (p.kind === 'BAG' || p.kind === 'DRUM')) ties.push(cage(parts,top,p))
  return {base, tighten: (t: number) => ties.forEach(move => move(t))}
}
