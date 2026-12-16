import {memo, useMemo, useState} from 'react'
import {Truck as Chassis} from '../../linyiOperations/rig/Truck'
import {Cargo} from '../../linyiOperations/rig/Cargo'
import {camera, type Camera, type View} from '../../linyiOperations/rig/geometry'
import {Block, dark, type Paint} from '../../linyiOperations/rig/Solids'
import {carrier} from '../model'
import {padMm, vehicle, type Load} from './loading'

const views:[View,string,string][] = [
  ['space','立体','M2 5 9 1.6 16 5V13L9 16.4 2 13ZM2 5 9 8.5 16 5M9 8.5V16.4'],
  ['top','俯视','M1 4H17V14H1ZM12 4V14M4 7H9V11H4Z'],
  ['side','侧视','M1 12V4H11V12ZM11 7H15L17 10V12H11ZM3 15H5M13 15H15'],
]
const paint:Record<string,Paint> = {
  A:['#007b70','#005851','#52b9ab'], B:['#3768b0','#234e8e','#7aa8e2'],
}
const wood:Paint = ['#c6945a','#9a6840','#e5bb82']

function Box({item,g,loaded}:{item:Load;g:Camera;loaded:number}) {
  const {unit,order,pos,cycles} = item
  const [x,y,z] = pos, [l,w,h] = unit.mm
  const palette = paint[order.side]
  const pallet = unit.carrier==='SKID'||unit.carrier==='PALLET'
  const tote = unit.carrier==='TOTE'
  if (unit.carrier==='LOOSE') {
    const [a,b] = unit.articleMm
    return <>
      <Block g={g} pos={pos} mm={[l,w,padMm]} paint={dark}/>
      {cycles.slice(0,loaded).map(c=>
        <Block key={c.index} g={g} pos={[x+padMm,y+padMm,c.baseMm]} mm={unit.articleMm} paint={palette}
          front={<rect width={a} height="18" fill="#dcecf0"/>}
          end={<rect width={b} height="18" fill="#b9ced8"/>}
          top={<rect y={b*.45} width={a} height={b*.1} fill="#e1f5ee"/>}/>)}
    </>
  }
  if (!pallet && !tote) {
    return <>
      <Cargo g={g} unit={{...unit,pos,loadStart:cycles[0].load[3],loadEnd:item.end}}/>
      {g.view!=='side' && <rect transform={g.plane(x,y+w,z+h,'top')}
        width={l} height={w*.18} fill={palette[0]}/>}
      {g.view!=='top' && <rect transform={g.plane(x,y,z+h)} width={l} height={h*.14} fill={palette[0]}/>}
    </>
  }
  const foot = pallet ? 150 : 0
  const body = h-foot
  const slots = (a:number) => pallet && [.14,.58].map(f=>
    <rect key={f} x={a*f} width={a*.28} y="49" height="72" fill="#213846"/>)
  const layers = unit.grid?.[2] ?? 1
  const face = (a:number) => <>
    {Array.from({length:layers},(_,i)=>
      <rect key={i} y={body*i/layers} width={a} height={tote?40:14} fill={palette[1]}/>)}
    {[.13,.83].map(f=><rect key={f} width={a*.045} x={f*a} height={body} fill="#ebf7f7" opacity=".68"/>)}
    <rect x={a*.36} width={a*.28} y={body*.32} height={Math.min(body*.34,245)} rx="11" fill="#f6fafa"/>
    {[0,1,2,3].map(i=><rect key={i} x={a*(.398+i*.058)} width={a*(i===1?.042:.022)}
      y={body*.32+Math.min(body*.047,33)} height={Math.min(body*.23,172)} fill="#253e52"/>)}
  </>
  return <>
    {foot>0 && <Block g={g} pos={pos} mm={[l,w,foot]} paint={wood}
      front={slots(l)} end={slots(w)}/>}
    <Block g={g} pos={[x,y,z+foot]} mm={[l,w,body]} paint={palette} front={face(l)} end={face(w)}
      top={<>
        <rect width={l} height={w} fill="none" stroke={palette[1]} strokeWidth="18"/>
        <rect y={w*.46} height={w*.08} width={l} fill={palette[0]}/>
        {[.13,.83].map(f=><rect key={f} x={f*l} width={l*.045} height={w} fill="#f0fafa" opacity=".78"/>)}
        {tote && <rect x={l*.07} y={w*.08} width={l*.86} height={w*.84} fill="none" stroke={palette[0]} strokeWidth="23"/>}
      </>}/>
  </>
}

// The hull highlights the selected recorded envelope, including a far-side
// unit hidden by the near row in a side elevation.
function Highlight({item,g,done}:{item:Load;g:Camera;done:boolean}) {
  const [x,y,z]=item.pos, [l,w,h]=item.unit.mm
  const hull = [[x,y,z],[x+l,y,z],[x+l,y,z+h],[x+l,y+w,z+h],[x,y+w,z+h],[x,y+w,z]]
    .map(([a,b,c])=>g.point(a,b,c)).join(' ')
  return <g pointerEvents="none" strokeLinejoin="round">
    <polygon points={hull} fill="none" stroke="#fff" strokeWidth="4" vectorEffect="non-scaling-stroke"/>
    <polygon points={hull} fill="#f6a621" fillOpacity=".13" stroke="#aa5302"
      strokeDasharray={done?undefined:'5 3'} strokeWidth="2.3" vectorEffect="non-scaling-stroke"/>
  </g>
}

type Props = {items:Load[]; count:number; partial:number; picked:number; select:(i:number)=>void}

export const LoadScene = memo(function LoadScene({items,count,partial,picked,select}:Props) {
  const [view,setView] = useState<View>('space')
  const g = useMemo(()=>camera(vehicle.length,vehicle.width,vehicle.height,view),[view])
  const order = useMemo(()=>[...items].sort((a,b)=>b.pos[0]-a.pos[0] || b.pos[1]-a.pos[1]),[items])
  const focus = items[picked]
  return <>
    <div className="slt-line slt-views">
      <h3>车厢货位 <span>{count} / {items.length} 位装完{partial>0 && ' · 下一位已装 '+partial+' 箱'}</span></h3>
      <div className="slt-tabs" role="group" aria-label="车厢视角">
        {views.map(([v,name,path])=><button key={v} type="button" data-view={v} aria-pressed={view===v}
          onClick={()=>setView(v)}>
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 18 18">
            <path d={path} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round"/>
          </svg>{name}
        </button>)}
      </div>
    </div>
    <div className="slt-scene" data-loaded={count} data-camera={view}>
      <svg viewBox={g.viewBox} role="group" aria-label="地板货位，方向键切换单元">
        <Chassis g={g}/>
        {order.map(item=>{
          const {unit,pos:[x,y],index,order} = item, [l,w,h] = unit.mm
          const selected = index===picked, done = index<count
          const loaded = done ? item.cycles.length : index===count ? partial : 0
          const title = [index+1+' 号位',order.side+' 组',unit.id,carrier[unit.carrier],
            done?'已装入':loaded?'已装 '+loaded+' 箱':'目标位'].join(' · ')
          return <g key={unit.id} data-slot={index} role="button" aria-label={title} aria-pressed={selected}
            data-boxes-loaded={unit.carrier==='LOOSE'?loaded:undefined}
            tabIndex={selected?0:-1} onClick={()=>select(index)} onKeyDown={e=>{
              if (e.key===' ' || e.key==='Enter') { e.preventDefault();select(index);return }
              const dir = {ArrowLeft:-1,ArrowUp:-1,ArrowRight:1,ArrowDown:1}[e.key]
              if (!dir) return
              e.preventDefault()
              const next = (index+dir+items.length)%items.length
              select(next)
              e.currentTarget.ownerSVGElement?.querySelector<SVGGElement>('[data-slot="'+next+'"]')?.focus()
            }}>
            <title>{title}</title>
            {!done && <rect
              transform={g.view==='side' ? g.plane(x,y,h) : g.plane(x,y+w,0,'top')}
              width={l} height={g.view==='side'?h:w} fill="#f6fbff" fillOpacity=".42"
              stroke="#415f72" strokeDasharray="3 3" strokeWidth="1.1" vectorEffect="non-scaling-stroke"/>}
            {loaded>0 && <Box g={g} item={item} loaded={loaded}/>}
          </g>
        })}
        <Highlight g={g} item={focus} done={picked<count}/>
      </svg>
      <div className="slt-legend" aria-hidden="true">
        <span><i/>A 组</span><span><i/>B 组</span><span><i/>选中</span><span><i/>待装</span>
      </div>
      <div className="slt-axis">车门 X = 0 <span/> 车头</div>
    </div>
  </>
})
