import {Block, amber, dark, steel, teal, ticks, type Paint} from './Solids'
import type {Camera, RigItem, Volume} from './geometry'

const crate: Paint = ['#4469ad','#314e86','#8caeef']
const sack: Paint = ['#d29551','#ac743f','#f3c486']
const panel: Paint = ['#c18b5d','#996745','#f2c897']
const coil: Paint = ['#a2b3bf','#718692','#d1dfe8']

function Label({l,h}: {l:number,h:number}) {
  return <g transform={'translate('+(l*.325)+' '+(h*.25)+') scale('+l*.00035+' '+Math.min(h*.0005,l*.00035)+')'}>
    <rect width="1000" height="800" fill="#f8fdfb" rx="48"/>
    <path d="M125 215h750" stroke="#9cb3bd" strokeWidth="96"/>
    {[118,237,305,501,596,767,865].map((x,i)=>
      <rect key={i} x={x} y="380" width={i===2 ? 125 : 54} height="288" fill="#27434d"/>)}
  </g>
}

function Grid({l,h,count}: {l:number,h:number,count:number}) {
  return <>
    <path d={'M0 0h'+l+'v'+h+'H0Z'} stroke="#28465b" strokeWidth="58" fill="none"/>
    {Array.from({length:count-1},(_,i)=><path key={i}
      d={'M'+(i+1)*l/count+' 0v'+h+'M0 '+(i+1)*h/count+'h'+l}
      stroke="#334e5d" strokeOpacity=".8" strokeWidth="16"/>)}
  </>
}

function Cylinder({g,pos:[x,y,z],mm:[l,w,h]}: Volume & {g:Camera}) {
  // A schematic drum in its retaining cage. The circular cap projects as
  // an ellipse; its centre and both side tangencies use the same basis.
  const diameter = Math.min(l,w)*.9, r = diameter/2
  const [cx,cy] = g.point(x+l/2,y+w/2,z+h)
  const ry = Math.hypot(g.point(r,0,0)[1],g.point(0,r,0)[1])
  const height = g.point(0,0,0)[1]-g.point(0,0,h)[1]
  return <g transform={'translate('+cx+' '+cy+')'}>
    <ellipse cy={height} rx={r} ry={ry} fill="#31599a"/>
    <rect x={-r} width={diameter} height={height} fill="#31599a"/>
    <rect x={-r*.54} width={r*.6} height={height} fill="#5387ca"/>
    {[.22,.71,.95].map(t=><path key={t}
      d={'M'+(-r)+' '+t*height+'a'+r+' '+ry+' 0 0 0 '+diameter+' 0'}
      fill="none" stroke="#c6dce4" strokeWidth={height*.043}/>)}
    <ellipse rx={r} ry={ry} fill="#b9d6f3" stroke="#2f4b79" strokeWidth="32"/>
    <ellipse cx={r*.53} rx={r*.13} ry={ry*.13} fill="#bc6322"/>
  </g>
}

function Roll({g,pos:[x,y,z],mm:[l,w,h]}: Volume & {g:Camera}) {
  const d = Math.min(l,h), r=d/2
  if (g.view==='top') return <g transform={g.plane(x+(l-d)/2,y+w,z,'top')}>
    <rect width={d} height={w} fill={coil[2]}/>
    {[.21,.75].map(k=><rect key={k} y={k*w} width={d} height={w*.05} fill={dark[0]}/>)}
  </g>
  // Express the projection of the cylinder's depth in its own x-z plane.
  // The two tangents to its end circles bound the continuous steel surface.
  const [ux,uy]=g.point(1,0,0)
  const [vx,vy]=g.point(0,w,0)
  const dx=vx/ux, dy=(vy-uy*dx)/g.point(0,0,-1)[1]
  const scale=r/(Math.hypot(dx,dy)||1)
  const a=dy*scale, b=-dx*scale
  return <g transform={g.plane(x+l/2,y,z+r)}>
    <circle cx={dx} cy={dy} r={r} fill={coil[1]}/>
    <polygon points={[[a,b],[a+dx,b+dy],[dx-a,dy-b],[-a,-b]].join(' ')} fill={coil[1]}/>
    {[.76,.24].map(k=><circle key={k} cx={k*dx} cy={k*dy} r={r*.97} fill={coil[1]} stroke={dark[0]} strokeWidth={r*.06}/>)}
    <circle r={r} fill={coil[0]}/>
    {[.98,.83,.65,.46,.25].map(f=><circle key={f} r={f*r}
      fill={f===.25 ? '#344e60' : 'none'} stroke="#556e7c" strokeWidth={d*.039}/>)}
    {[-1,1].map(k=><path key={k} transform={'scale('+k+' 1)'}
      d={'M'+r+' '+r+'v'+(-r*.56)+'l'+(-r*.56)+' '+r*.56+'Z'} fill={amber[0]}/>)}
  </g>
}

function Body({g,carrier,pos,mm}: Volume & {g:Camera,carrier:string}) {
  const [x,y,z] = pos, [l,w,h] = mm
  const top = g.plane(x,y+w,z+h,'top')
  const front = g.plane(x,y,z+h)
  const wrap = (length:number,height:number,fill:string) => [.17,.8].map(f=>
    <rect key={f} x={f*length} width={Math.min(70,length*.044)} height={height} fill={fill}/>)
  if (carrier==='DRUM') return <>
    <Cylinder g={g} pos={pos} mm={mm}/>
    {g.view!=='top' && <g transform={front}><Grid l={l} h={h} count={2}/></g>}
    {g.view==='space' && <g transform={g.plane(x,y+w,z+h,'end')}><Grid l={w} h={h} count={2}/></g>}
    {g.view!=='side' && <g transform={top}><Grid l={l} h={w} count={1}/></g>}
  </>
  if (carrier==='COIL') return <Roll g={g} pos={pos} mm={mm}/>
  if (carrier==='BAG') return <Block g={g} pos={pos} mm={mm} paint={sack}
    front={<><Grid l={l} h={h} count={6}/><Label l={l} h={h}/></>}
    end={<Grid l={w} h={h} count={5}/>}
    top={<Grid l={l} h={w} count={5}/>}/>
  if (carrier==='LONG' || carrier==='PANEL') {
    const long = carrier==='LONG'
    const plies = (length:number) => [1,2,3,4].map(i=>
      <rect key={i} y={h*i/5} width={length} height={h*.035} fill={long?'#32475a':'#9a6339'}/>)
    return <Block g={g} pos={pos} mm={mm} paint={long ? steel : panel}
      end={<>{plies(w)}{long && [1,2,3].map(i=><rect key={i} x={w*i/4} width={w*.025} height={h} fill="#263a4f"/>)}</>}
      front={<>{plies(l)}{wrap(l,h,long?'#edaf4d':'#326b68')}</>}
      top={wrap(l,w,long?'#edaf4d':'#326b68')}/>
  }
  if (carrier==='ODD') return <>
    <Block g={g} pos={[x+l*.05,y+w*.05,z]} mm={[l*.9,w*.9,h*.65]} paint={amber}/>
    <Block g={g} pos={[x+l*.19,y+w*.24,z+h*.65]} mm={[l*.42,w*.56,h*.35]} paint={steel}/>
    {g.view!=='top' && <g transform={front}><Grid l={l} h={h} count={3}/></g>}
    {g.view!=='side' && <g transform={top}><Grid l={l} h={w} count={3}/></g>}
  </>
  const strap = '#a9e2d6'
  return <Block g={g} pos={pos} mm={mm} paint={z>1250 ? crate : teal}
    front={<>
      <path d={'M0 '+h*.57+'h'+l} stroke="#10485c" strokeOpacity=".44" strokeWidth="15"/>
      {wrap(l,h,strap)}
      <Label l={l} h={h}/>
    </>}
    end={<path d={'M0 '+h*.57+'h'+w+'M'+w/2+' 0v'+h} stroke="#0d3959" strokeWidth="17" opacity=".5"/>}
    top={<>
      <rect width={l} height={w*.075} y={w*.4625} fill="#deeee8"/>
      {wrap(l,w,strap)}
    </>}/>
}

export function Cargo({g,unit}: {g:Camera,unit:RigItem}) {
  const {carrier,pos:[x,y,z],mm:[l,w,h]} = unit
  const foot = Math.min(h*.32,150)
  const wood = carrier==='PALLET'
  const slots = (width:number) => [.14,.58].map(f=>
    <rect key={f} x={width*f} y={foot*.33} width={width*.28} height={foot*.52} fill="#26383c"/>)
  return <>
    <Block g={g} pos={unit.pos} mm={[l,w,foot]} paint={wood ? panel : dark}
      front={slots(l)} end={slots(w)}/>
    <Body g={g} carrier={carrier} pos={[x,y,z+foot]} mm={[l,w,h-foot]}/>
  </>
}

export function FarSupports({g,box}: {g:Camera,box:Volume}) {
  const {pos:[x,y,z],mm:[l,w]} = box
  return <>{[x+75,x+l-150].map(v=>
    <Block g={g} key={v} pos={[v,y+w,0]} mm={[75,68,z]} paint={steel}/>)}</>
}

export function Fitting({g,box}: {g:Camera,box:Volume}) {
  const {pos:[x,y,z],mm:[l,w,h]} = box
  if (z===0) return <Block g={g} {...box} paint={amber}
    end={<>
      <rect x="65" y="65" width={w-130} height={h-130} fill="#ffcf75"/>
      <path d={'M80 80L'+(w-80)+' '+(h-80)+'M80 '+(h-80)+'L'+(w-80)+' 80'}
        stroke="#ba671c" strokeWidth="62"/>
      {ticks(w,295,180).map(v=><rect key={v} x={v} y="70" width="24" height={h-140} fill="#d88e36"/>)}
    </>}
    front={<rect x="10" width="24" height={h} fill="#f4bd4b"/>}/>
  // Independent supports are illustrative only. Keep uprights outside the
  // lower pallet and rest the deck on brackets above the 1100 mm limit.
  return <>
    {[x+75,x+l-150].map(v=><g key={v}>
      <Block g={g} pos={[v,y-68,0]} mm={[75,68,z]} paint={dark}/>
      <Block g={g} pos={[v,y-68,z-65]} mm={[75,w+136,65]} paint={steel}/>
    </g>)}
    <Block g={g} {...box} paint={amber}
      front={<path d={'M30 50h'+(l-60)} stroke="#7c480e" strokeWidth="30" strokeDasharray="77 80"/>}/>
  </>
}
