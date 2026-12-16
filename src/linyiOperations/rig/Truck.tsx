import {memo} from 'react'
import {cab, dock, road, type Camera} from './geometry'
import {Block, dark, steel, teal, ice, ticks} from './Solids'

function Yard({g}: {g:Camera}) {
  const {L,W} = g
  return <g transform={g.plane(0,0,road,'top')}>
    <path d={ticks(60000,1000).map(v=>'M'+(v-30000)+' -30000v60000M-30000 '+(v-30000)+'h60000').join('')}
      stroke="#d7e4e6" strokeWidth=".85" vectorEffect="non-scaling-stroke"/>
    {[-W-390,340].map(v=><g key={v}>
      <path d={'M-2500 '+v+'h'+(L+6200)} stroke="#fff" strokeWidth="80"/>
      <path d={'M-2500 '+(v+120)+'h'+(L+6200)} stroke="#cdc791" strokeWidth="30" strokeDasharray="550 270"/>
    </g>)}
    {g.view !== 'top' && [200,120,40,0].map(v=>
      <rect key={v} x={-dock-v} y={-W-v+50} width={dock+L+cab+v*2} height={W+v*2+120}
        rx="380" fill="#183448" opacity=".068"/>)}
  </g>
}

function Wheel({x}: {x:number}) {
  return <g transform={'translate('+x+' 746)'}>
    <path d="M-590 0a590 590 0 0 1 1180 0" fill="#243949" stroke="#536978" strokeWidth="40"/>
    <circle r="474" fill="#1d3040"/>
    <circle r="406" fill="none" stroke="#314453" strokeWidth="27"/>
    <circle r="272" fill="#b7cbd0"/>
    <circle r="207" fill="#667d88"/>
    <circle r="102" fill="#e5eff0"/>
    {ticks(315,45).map(a=><circle key={a} transform={'rotate('+a+')'} cy="155" r="29" fill="#243949"/>)}
  </g>
}

function Chassis({g}: {g:Camera}) {
  const {L,W,H} = g
  const height = Math.min(H-120,2400)
  const axles = L>12500 ? [1140,2260,3380] : [1190,2310]
  return <>
    <Block g={g} pos={[0,100,-610]} mm={[L+cab-180,W-200,430]} paint={dark}/>
    {g.view!=='top' && <g transform={g.plane(0,0,0)}>
      <rect x="80" y="180" width="400" height="450" fill="#708692" rx="35"/>
      <rect x="22" y="305" width="360" height="115" fill="#df5441" rx="25"/>
      <rect x="22" y="454" width="360" height="72" fill="#f2aa42" rx="14"/>
      <rect x={L-2050} y="300" width="1550" height="600" rx="120" fill="#95adb5"/>
      {[-1850,-830].map(q=><rect key={q} x={L+q} y="300" width="90" height="600" fill="#526575"/>)}
      {[510,785].map(v=><rect key={v} x={axles.at(-1)!+680} y={v} width={L-axles.at(-1)!-2940} height="145" rx="26" fill="#6a8591"/>)}
      {axles.map(x=><Wheel key={x} x={x}/>)}
    </g>}
    <Block g={g} pos={[L+175,70,-300]} mm={[cab-175,W-140,height+300]} paint={teal}
      top={<>
        <rect x="120" y="150" width="980" height={W-440} fill="#72cfc0" rx="100"/>
        <rect x={cab-590} y="50" width="350" height={W-240} fill="#274b5e" rx="45"/>
        <path d={'M'+(cab-505)+' 80v'+(W-300)} stroke="#628996" strokeWidth="52"/>
      </>}
      front={<g transform={'scale(1 '+((height+300)/2700)+')'}>
        <path d="M70 405Q70 245 235 245H1250L1680 955V1280H70Z" fill="#105c62"/>
        <path d="M145 420Q145 332 250 332H1210L1600 978V1190H145Z" fill="#203f52"/>
        <path d="M153 428Q153 340 251 340H1198L1300 512L153 978Z" fill="#477285"/>
        <path d="M1055 296V1200" stroke="#105c62" strokeWidth="67"/>
        <path d="M1450 1300L1620 930V700" stroke="#1e3849" strokeWidth="55" fill="none"/>
        <rect x="1490" y="625" width="218" height="375" rx="62" fill="#244656"/>
        <path d="M0 1630H410L810 1370H1110L705 1680H0Z" fill="#6cdbc1"/>
        <rect x="160" y="1390" width="193" height="62" rx="25" fill="#124d55"/>
        <path d="M0 2090H1745V2460H0Z" fill="#096969"/>
        <path d="M1515 2290H1745V2500H1515Z" fill="#ffe4a1"/>
        <rect x="0" y="2520" width="1745" height="180" fill="#304a5b"/>
      </g>}/>
    {g.view!=='top' && <g transform={g.plane(0,0,0)}><Wheel x={L+1020}/></g>}
  </>
}

function Platform({g}: {g:Camera}) {
  const w = g.W+480
  return <>
    <Block g={g} pos={[-dock,-240,road]} mm={[dock-120,w,-road-35]} paint={steel}
      front={<>
        <rect width={dock-120} height="225" fill="#283f51"/>
        {ticks(dock-120,380,195).map(x=><path key={x} d={'M'+x+' 0h180l-165 225h-180Z'} fill="#ffc857"/>)}
        {[245,1080].map(x=><rect key={x} x={x} y="320" width="175" height="675" fill="#576f7a"/>)}
      </>}
      top={<>
        <rect width="65" height={w} x={dock-340} fill="#f9b344"/>
        {ticks(w,360,180).map(y=><path key={y} d={'M0 '+y+'h'+(dock-120)} stroke="#92abb4" strokeWidth="14"/>)}
      </>}/>
    <Block g={g} pos={[-1100,160,-55]} mm={[1100,g.W-320,55]} paint={dark}
      top={<>
        {ticks(1100,120,60).map(x=><rect x={x} y="10" key={x} width="23" height={g.W-340} fill="#728e9b"/>)}
        <path d={'M190 '+((g.W-320)/2)+'h645m-232 -205l237 205 -237 205'}
          stroke="#fff" fill="none" strokeWidth="75" strokeLinejoin="round"/>
      </>}/>
  </>
}

function Walls({g}: {g:Camera}) {
  const {L,W,H} = g
  const ribs = ticks(L,445,210)
  const strip = <rect width={L} height="92" fill="#429b9a"/>
  return <>
    <Block g={g} pos={[L,0,0]} mm={[90,W,H]} paint={steel}
      end={<>
        <rect width={W} height={H} fill="#b6c9cf"/>
        {ticks(W,410,150).map(x=><rect key={x} x={x} width="45" height={H} fill="#9bb3bd"/>)}
        {[130,H-340].map(y=><rect key={y} width={W} height="100" y={y} fill="#78919f"/>)}
      </>}/>
    <Block g={g} pos={[0,W,0]} mm={[L,85,H]} paint={ice}
      front={<>
        {ribs.map(x=><g key={x}>
          <rect x={x} width="36" height={H} fill="#bcd0d6"/>
          <rect x={x+36} width="24" height={H} fill="#e9f3f5"/>
        </g>)}
        {strip}
        {[H*.44,H-180].map(y=><g key={y}>
          <rect y={y} width={L} height="88" fill="#93aeb9"/>
          <path d={'M25 '+(y+44)+'h'+(L-50)} strokeWidth="29" stroke="#698594" strokeDasharray="52 91"/>
        </g>)}
      </>}/>
    {/* Far leaf swung clear of the aperture. Near wall and leaf are cut away. */}
    <Block g={g} pos={[-W/2,W,0]} mm={[W/2,75,H]} paint={steel}
      front={<>
        <rect x="58" y="65" width={W/2-116} height={H-130} fill="#ecf4f5"/>
        {[240,W/2-300].map(x=><g key={x}>
          <rect x={x} y="50" width="75" height={H-100} fill="#7e98a5"/>
          <rect x={x} y={H*.57} width="240" height="80" fill="#425e71"/>
        </g>)}
        {[180,H/2,H-300].map(y=><rect key={y} x={W/2-146} y={y} width="146" height="115" fill="#425e71"/>)}
      </>}/>
  </>
}

export const Truck = memo(function Truck({g}: {g:Camera}) {
  const {L,W} = g
  return <g aria-hidden="true" pointerEvents="none">
    {g.view!=='side' && <Yard g={g}/>}
    <Chassis g={g}/>
    <Platform g={g}/>
    <Block g={g} pos={[0,0,-212]} mm={[L,W,212]} paint={dark}
      front={<>
        <rect width={L} height="48" fill="#7693a3"/>
        {ticks(L,815,220).map(x=><g key={x}>
          <rect x={x} y="90" width="210" height="60" rx="10" fill="#efb355"/>
          <rect x={x+210} y="90" width="190" height="60" fill="#d8ebef"/>
        </g>)}
      </>}
      top={<>
        <rect width={L} height={W} fill="#9fb7bf"/>
        {ticks(L,500,0).map(x=><rect key={x} x={x} width="10" height={W} fill="#889fa9"/>)}
        {ticks(W,295,205).map(y=><rect key={y} y={y} width={L} height="13" fill="#b8cdd3"/>)}
        <path d={'M0 '+W/2+'h'+L} stroke="#eafafa" strokeWidth="50" strokeDasharray="280 160"/>
        <path d={'M0 100h'+L+'M0 '+(W-100)+'h'+L} stroke="#e9f2f5" strokeWidth="37"/>
        <path d={'M0 '+W+'h'+L} stroke="#298688" strokeWidth="110"/>
      </>}/>
    <Walls g={g}/>
    {g.view==='side' && <path d={'M-32000 '+(-road)+'h64000'} stroke="#c0d3d7" strokeWidth="32"/>}
  </g>
})
