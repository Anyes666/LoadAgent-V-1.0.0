import type {ReactNode} from 'react'
import type {Camera, Volume} from './geometry'

export type Paint = [string, string, string]
export const steel: Paint = ['#678090','#496173','#a7c0c9']
export const dark: Paint = ['#324c61','#223649','#506879']
export const teal: Paint = ['#138b87','#126768','#57c1b1']
export const amber: Paint = ['#ef9c2b','#bd6419','#ffcb5d']
export const ice: Paint = ['#d5e2e7','#bacbd3','#f6fbfc']

type BlockProps = Volume & {
  g: Camera
  paint: Paint
  front?: ReactNode
  end?: ReactNode
  top?: ReactNode
}

// The local origin of each face is its upper left corner as viewed in the
// drawing. Front is at y, end at x, top at z+h. Omit edge-on faces.
export function Block({g,pos:[x,y,z],mm:[l,w,h],paint,front,end,top}: BlockProps) {
  return <>
    {g.view !== 'top' && <g transform={g.plane(x,y,z+h)}>
      <rect width={l} height={h} fill={paint[0]}/>{front}
    </g>}
    {g.view === 'space' && <g transform={g.plane(x,y+w,z+h,'end')}>
      <rect width={w} height={h} fill={paint[1]}/>{end}
    </g>}
    {g.view !== 'side' && <g transform={g.plane(x,y+w,z+h,'top')}>
      <rect width={l} height={w} fill={paint[2]}/>{top}
    </g>}
  </>
}

export function Outline({g,box,target=false}: {g:Camera,box:Volume,target?:boolean}) {
  const {pos:[x,y,z],mm:[l,w,h]} = box
  const a = g.point(x,y,z), b = g.point(x+l,y,z), c = g.point(x+l,y,z+h)
  const d = g.point(x+l,y+w,z+h), e = g.point(x,y+w,z+h), f = g.point(x,y+w,z)
  const joint = g.point(x,y,z+h)
  const tint = target ? '#bf5a00' : '#1746ba'
  return <g pointerEvents={target?'visiblePainted':'none'} strokeLinejoin="round" fill={tint} fillOpacity={target ? .09 : .035}>
    <polygon points={[a,b,c,d,e,f].join(' ')} stroke="#fff" strokeWidth="3.5" vectorEffect="non-scaling-stroke"/>
    <polygon points={[a,b,c,d,e,f].join(' ')} stroke={tint} strokeWidth="2"
      strokeDasharray={target?'5 3':undefined} vectorEffect="non-scaling-stroke"/>
    {target && g.view==='space' && <path d={'M'+e+'L'+joint+'L'+a+'M'+joint+'L'+c}
      fill="none" stroke={tint} strokeDasharray="3 3" vectorEffect="non-scaling-stroke"/>}
  </g>
}

export function ticks(width: number, pitch: number, margin=0) {
  return Array.from({length:Math.max(0,Math.floor((width-2*margin)/pitch)+1)},(_,i) => i*pitch+margin)
}
