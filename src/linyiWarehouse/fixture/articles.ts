import {Group} from 'three'
import type {Layout} from './motion'
import {group, metal as m, Parts, right, signs} from './parts'

// The six appearances are illustrative packaging inside articleMm. In particular
// a coil has a closed end, as its actual core size is unknown.
export function article(parts: Parts, parent: Group, p: Layout, i: number) {
  const node = group(parent)
  const {l,w,h} = p
  const box = parts.box.bind(parts, node)
  const cyl = parts.cylinder.bind(parts, node)
  if (p.kind === 'BAG') {
    parts.pad(node, i % 2 ? 0xd69556 : 0xe3b070, 0,.4935*h,0, l,.987*h,w)
    for (const s of signs) {
      parts.pad(node, 0xffdb9f, 0,.5*h,s*w*.485, .8*l,h*.075,w*.03)
      parts.pad(node, 0x9d5c35, s*.485*l,.5*h,0, .03*l,h*.04,w*.73)
    }
    box(0xf9e6bf,0,h*.992,0,.41*l,.01*h,.3*w)
    for (const a of [-.1,-.04,.02,.08]) box(0x915c37,l*a,h*.9985,0,l*.02,h*.003,.19*w)
  } else if (p.kind === 'DRUM') {
    cyl(i % 2 ? 0x307bc0 : 0x2564a2, 0,.5*h,0, .96*l,h*.98)
    for (const y of [.023,.31,.69,.967]) cyl(m.zinc, 0,y*h,0, l,.046*h)
    cyl(m.light,0,.992*h,0, .94*l,.004*h)
    cyl(m.dark,-.26*l,.997*h,.11*w,.109*l,.006*h)
    cyl(m.orange,.29*l,.997*h,-.15*w,.085*l,.006*h)
    cyl(0xe2efed,0,h*.49,0,.964*l,h*.13)
    cyl(m.yellow,0,h*.412,0,.964*l,h*.022)
  } else if (p.long) {
    for (const y of [.235,.765]) for (const z of [-.25,.25]) {
      box(y < .5 ? 0x607582 : 0x95a7b3, 0,h*y,z*w,l,.47*h,.46*w)
      for (const s of signs) box(m.rubber, s*.4995*l,h*y,z*w,.001*l,.31*h,.31*w)
    }
    for (const x of [-.46,-.25,0,.25,.46]) box(Math.abs(x) > .4 ? m.orange : m.dark,
      x*l,.5*h,0,.018*l,h,w)
  } else if (p.kind === 'PANEL') {
    box(0x83654d,0,h*.003,0,.994*l,.006*h,.992*w)
    for (let j = 0; j < 6; j++) {
      box(j === 5 ? 0xdca768 : 0xc78b50, 0,h*(j+.5)/6,0, .994*l,.157*h,.992*w)
    }
    for (const a of signs) for (const b of signs) {
      box(m.dark, a*.46*l,h*.5,b*.455*w,.08*l,h,.09*w)
    }
    for (const s of signs) box(0x336b76,s*.27*l,h*.5,0,.012*l,h,w)
  } else if (p.coil) {
    cyl(0x788f9c,0,h*.5,0, l,w*.96,'z')
    for (const s of signs) {
      cyl(m.light,0,h*.5,s*.483*w,.989*l,w*.019,'z')
      for (const r of [.16,.3,.39,.51,.63,.71,.78,.85,.92,.983]) {
        parts.hoop(node, r === .16 ? m.dark : m.zinc, 0,h*.5,s*.49*w, l*r,.02*w,'z')
      }
      parts.hoop(node,m.frame,0,h*.5,s*.49*w,l,.02*w,'z')
    }
  } else {
    box(0x40545d,0,.058*h,0,l,.116*h,w)
    parts.pad(node, 0xcb6432, -.16*l,.45*h,0,.59*l,.69*h,.79*w)
    cyl(m.zinc,-.16*l,.52*h,0,.45*l,.86*w,'z')
    cyl(m.dark,-.16*l,.52*h,0,.28*l,.9*w,'z')
    box(0xd79855,.28*l,.31*h,0,.35*l,.41*h,.78*w)
    for (const s of signs) {
      for (const a of signs) box(m.zinc, s*.468*l,.55*h,a*.46*w,.064*l,.9*h,.08*w)
      box(m.frame,0,.95*h,s*.458*w,l,.1*h,.084*w)
      box(m.frame,s*.465*l,.95*h,0,.07*l,.1*h,.89*w)
      box(m.zinc,0,.48*h,s*.475*w,l,.09*h,.05*w)
    }
  }
  // The shoe projects only into the reserved gap. Both pickup and release occur
  // with its underside resting on the recessed platform, before the hooks move.
  const feet = group(node)
  feet.name = 'shoes'
  if (p.coil) feet.rotation.y = -right
  const depth = p.coil ? l : w
  for (const x of p.shoeCentres) {
    const color = p.coil || p.long ? m.orange : m.painted
    parts.box(feet,color,x,-p.shoe/2,0,p.shoeWidth,p.shoe,depth+2*p.lug)
    for (const s of signs) {
      parts.box(feet,color,x,.5*p.latch,s*(depth/2 + .1*p.lug), p.shoeWidth,p.latch,.2*p.lug)
      parts.box(feet,m.yellow,x,1.25*p.latch,s*(depth/2 + .5*p.lug), p.shoeWidth,.5*p.latch,p.lug)
    }
  }
  return node
}

// The pair of jaws travels sideways under the lip of the detachable shoes.
// For coil stock the two lifting lines are parallel to the circular end faces.
export function spreader(parts: Parts, parent: Group, p: Layout) {
  const node = group(parent)
  if (p.coil) node.rotation.y = -right
  const length = p.coil ? p.w : p.l, depth = p.coil ? p.l : p.w
  const body = Math.max(.12, length * .91)
  parts.box(node, m.frame,0,p.head,0,body,.105,.103)
  parts.box(node, m.painted,0,p.head+.057,0,body,.018,.135)
  const jaws = signs.map(s => {
    const bar = group(node)
    const half = depth/2
    const reach = half + p.lug + p.jaw/2
    for (const x of p.shoeCentres) {
      const color = p.long || p.coil ? m.orange : m.yellow
      const wide = p.shoeWidth*.88
      parts.box(node,m.zinc,x,p.head,0,wide,.058,2*(reach+p.open+p.jaw))
      parts.box(bar,m.frame,x,p.head,s*reach,wide,.083,.05)
      parts.box(bar,color,x,(p.head+p.latch)/2,s*reach,wide,p.head-p.latch,p.jaw)
      parts.box(bar,m.dark,x,p.latch*.75,s*(half+.6*p.lug+p.jaw/2),wide,.5*p.latch,.8*p.lug+p.jaw)
      if (p.kind === 'ODD' || p.kind === 'BAG') {
        parts.pad(bar,m.rubber,x,p.h*.48,s*(half+p.lug/2),wide*1.36,.24*p.h,p.lug)
      }
    }
    if (p.kind === 'DRUM') {
      // Split arc touches the two barrel hoops. Short spacers join it to the jaw.
      for (const x of p.shoeCentres) {
        const dz = half - Math.sqrt(half**2 - x**2)
        parts.box(bar,m.frame,x,.5*p.h,s*(half + (p.lug-dz)/2),.045*p.l,.1*p.h,dz+p.lug)
      }
      for (let k = -10; k <= 10; k++) {
        const angle = k*.073
        const r = half + .5*p.lug
        parts.box(bar,m.yellow,r*Math.sin(angle),.5*p.h,s*r*Math.cos(angle),
          .075*r,p.h*.44,p.lug,0,s*angle)
      }
    }
    return bar
  })
  return {node,jaws}
}
