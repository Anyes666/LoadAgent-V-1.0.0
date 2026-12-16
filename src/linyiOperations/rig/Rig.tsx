import {useMemo, useState} from 'react'
import {atSecond, camera, type RigItem, type View} from './geometry'
import {Truck} from './Truck'
import {Cargo, FarSupports, Fitting} from './Cargo'
import {Outline} from './Solids'
import './rig.css'

export type {RigItem} from './geometry'
type Props = {
  mm: number[]
  items: RigItem[]
  second: number
  selected: string
  onSelect: (uid:string) => void
}

const views: [View,string,string][] = [
  ['space','立体','M8 1 15 4.5V12L8 15 1 12V4.5ZM1 4.5 8 8 15 4.5M8 8V15'],
  ['top','俯视','M1 3H15V13H1ZM11.5 3V13M4 6H9V10H4Z'],
  ['side','侧视','M1 11V3H11V11ZM11 6H14L15 8V11H11ZM3 13H5M12 13H14'],
]
const names: Record<string,string> = {
  PALLET:'普通托盘',BAG:'袋装笼',DRUM:'桶架',LONG:'长材架',PANEL:'板材架',COIL:'卷材架',ODD:'异形架',
}

function describe(unit:RigItem) {
  return [unit.id, names[unit.carrier] ?? unit.carrier, unit.pieces+' 件',
    unit.grossG/1000+' kg', unit.mm.join(' × ')+' mm'].join(' · ')
}

// The clock is owned by the page. No timers, camera listeners or WebGL context.
export function Rig({mm,items,second,selected,onSelect}: Props) {
  const [view,setView] = useState<View>('space')
  const [l,w,h] = mm
  const g = useMemo(()=>camera(l,w,h,view),[l,w,h,view])
  const layers = atSecond(w,items,second)
  const count = layers.filter(p=>p.cargo==='placed').length
  const active = layers.find(p=>p.cargo==='target' || p.fitting==='target')
  const chosen = layers.find(p=>p.unit.id===selected)
  const action = active?.fitting==='target' ? (active.unit.frame==='BEAM'?'安装层梁':'安装隔板')
    : active ? (active.unit.pos[2]>0?'上层落位':'进厢落位') : ''
  const focus = active ?? chosen
  const detail = focus && describe(focus.unit)
  const status = focus ? (action || (chosen?.cargo==='placed' ? '已落位' : '待落位'))+' · '+focus.unit.id
    : '车门 → 车头'
  return <div className="ly-rig">
    <div className="ly-rig-tools">
      <div className="ly-rig-meter">已落位 <b>{count}</b><span>/ {items.length}</span></div>
      <div className="ly-rig-views" role="group" aria-label="车厢视角">
        {views.map(([id,label,d])=><button type="button" key={id} aria-pressed={view===id} onClick={()=>setView(id)}>
          <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true">
            <path d={d} stroke="currentColor" strokeWidth="1.35" fill="none" strokeLinejoin="round"/>
          </svg>{label}
        </button>)}
      </div>
    </div>
    <svg className="ly-rig-scene" role="group" aria-label={'车厢装载剖面，'+status}
      viewBox={g.viewBox} preserveAspectRatio="xMidYMid meet">
      <Truck g={g}/>
      <g pointerEvents="none" aria-hidden="true">
        {layers.map(({unit,frame,fitting,cargo})=>{
          if (frame && unit.frame==='BEAM' && fitting==='placed') {
            return <FarSupports key={unit.id} g={g} box={frame}/>
          }
          if (g.view==='side' || cargo!=='placed' || unit.pos[2]!==0) return null
          const [x,y] = unit.pos, [dx,dy] = unit.mm
          return <rect key={unit.id} transform={g.plane(x-35,y+dy+30,0,'top')}
            width={dx+70} height={dy+90} rx="28" fill="#243d4b" opacity=".23"/>
        })}
      </g>
      {layers.map(({unit,index,frame,cargo,fitting})=>{
        if (cargo==='hidden' && fitting==='hidden') return null
        const picked = unit.id===selected
        const aboveChosen = view==='top' && unit.frame==='BEAM' && chosen?.index===index-1
        const title = describe(unit)
        return <g key={unit.id} role="button" className="ly-rig-unit" tabIndex={0}
          aria-pressed={picked} aria-label={title} onClick={()=>onSelect(unit.id)}
          onKeyDown={event=>{
            if (event.key==='Enter' || event.key===' ') {
              event.preventDefault()
              onSelect(unit.id)
            }
          }}>
          <title>{title}</title>
          <g opacity={aboveChosen ? .19 : 1} pointerEvents={aboveChosen ? 'none' : undefined}>
            {frame && fitting==='placed' && <Fitting g={g} box={frame}/>}
            {frame && fitting==='target' && <Outline g={g} box={frame} target/>}
            {cargo==='placed' && <Cargo g={g} unit={unit}/>}
            {cargo==='target' && <Outline g={g} box={unit} target/>}
          </g>
          {picked && cargo==='placed' && <Outline g={g} box={unit}/>}
        </g>
      })}
    </svg>
    <div className="ly-rig-readout">
      <span className={active?'is-working':''} title={detail}>{status}</span>
      <span>厢内 {mm.map(v=>v/1000).join(' × ')} m</span>
    </div>
    <div className="ly-rig-key">
      <span>虚线为作业目标</span>载具与支承示意
    </div>
  </div>
}
