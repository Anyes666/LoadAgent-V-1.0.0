import {carrier,role} from '../model'
import {handoff, type Cycle, type Load} from './loading'

function Fork({x,lift,loose}:{x:number;lift:number;loose:boolean}) {
  return <g transform={'translate('+x+' 111)'}>
    <path d="M-57 -9V-22Q-57 -28 -50 -28H-34L-25 -16H-7V-7H-57Z" fill="#cf8212"/>
    <path d="M-56 -22Q-56 -27 -50 -27H-34V-16H-56Z" fill="#ffc752"/>
    <path d="M-55 -11H-5V-6H-55Z" fill="#304a60"/>
    <path d="M-44 -27L-39 -51Q-38 -54 -34 -54H-12L-9 -17M-15 -53L-16 -16"
      stroke="#34586a" strokeWidth="3" fill="none"/>
    <path d="M-40 -28L-36 -51H-18V-28Z" fill="#aacee0" opacity=".7"/>
    <path d="M-44 -53H-10M-34 -32V-24H-27" fill="none" stroke="#2c4659" strokeWidth="4"/>
    <rect x="-40" y="-59" width="5" height="4" rx="1" fill="#ffad21"/>
    <path d="M-33 -22H-11V-12H-28Z" fill="#ffb637"/>
    <rect x="-8" y="-74" width="6" height="67" rx="1" fill="#26475c"/>
    <path d="M-5 -69V-21" stroke="#94b0bc" strokeWidth="1.5"/>
    {[-45,-15].map(cx=><g key={cx} transform={'translate('+cx+' -8)'}>
      <circle r="8" fill="#1e3446"/><circle r="4.5" fill="#839da8"/><circle r="2.4" fill="#e7eef0"/>
    </g>)}
    <g transform={'translate(0 '+(-lift)+')'}>
      <path d={loose?'M-3 -30H1V-11H41L45 -8H-3Z':'M-3 -30H1V-8H41L45 -5H-3Z'} fill="#243e54"/>
      <rect x="-7" y="-31" width="8" height="12" rx="1" fill="#f4af30"/>
    </g>
  </g>
}

export function Handoff({item,cycle,at}:{item:Load;cycle:Cycle;at:number}) {
  const {stage,cargoX,lift,forkX,forkLift,height,bottomMm,dockHeight} = handoff(item,cycle,at)
  const {unit,order} = item
  const tote = unit.carrier==='TOTE', loose = unit.carrier==='LOOSE'
  const label = carrier[unit.carrier] ?? unit.carrier
  const source = cycle.present[5].map(k=>k.split('.')[0]).find(k=>['DOLLY','SHUTTLE','GANTRY'].includes(k))
  const color = order.side==='A'?'#007b70':'#3768b0'
  const name = loose ? '第 '+(cycle.index+1)+' / '+unit.pieces+' 箱' : label
  return <div className="slt-transfer" data-fork-stage={stage} data-base-mm={cycle.baseMm}
    data-box-bottom-mm={loose ? bottomMm : undefined}>
    <div className="slt-line"><h3>叉装剖面示意</h3><strong>{item.index+1} 号位 · {stage}</strong></div>
    <svg viewBox="0 0 384 149" role="img" aria-label={name+'，'+stage+'，同一横向货位直进'}>
      <path d="M220 110V13H384V110Z" fill="#e3edf2"/>
      {Array.from({length:8},(_,i)=><rect key={i} x={227+21*i} y="14" width="3" height="97" fill="#ccdde5"/>)}
      <path d="M220 111V12H384M220 27H384" fill="none" stroke="#91aebd" strokeWidth="2"/>
      <path d="M0 111H214V124H0Z" fill="#93aab5"/>
      <path d="M220 111H384V124H220Z" fill="#38576c"/>
      <path d="M210 111H225M0 112H210" stroke="#45687a" strokeWidth="2"/>
      <path d="M202 111H230" stroke="#7291a1" strokeWidth="3"/>
      {Array.from({length:6},(_,i)=><circle key={i} cx={140+9*i} cy="116" r="4" fill="#456579"/>)}
      <path d="M215 32V19H228" stroke="#d58e10" strokeWidth="4" fill="none"/>
      <rect x="305" width="50" y={loose ? 103-unit.pieces*height-3 : 39}
        height={loose ? unit.pieces*height+10 : 71} fill="none" stroke="#698697" strokeWidth="1.4" strokeDasharray="4 3"/>
      <path d="M306 113H354" stroke="#ffbc44" strokeWidth="3"/>
      {loose && <>
        <rect x="137" y={111-dockHeight} width="50" height={dockHeight} fill="#7a929e"/>
        <rect x="305" y="103" width="50" height="8" fill="#425c72"/>
        {item.cycles.slice(0,cycle.index).map(c=>
          <g key={c.index} transform={'translate(307 '+(103-(c.index+1)*height)+')'} data-support-box={c.index+1}>
            <rect width="46" height={height} fill={color}/>
            <rect width="46" height="1" fill="#e1f5ee"/>
            <text x="23" y={height/2+4} textAnchor="middle" fontSize="12" fill="white">{c.index+1}</text>
          </g>)}
      </>}
      <g transform={'translate('+cargoX+' '+(111-lift)+')'}>
        {!loose && <path d="M0 -9H46V0H42V-8H4V0H0Z" fill="#7a929e"/>}
        <rect y={-8-height} width="46" height={height} rx={loose?0:2} fill={color}/>
        {!loose && Array.from({length:tote ? unit.pieces : 1},(_,i)=>
          <rect key={i} y={-8-height+i*height/unit.pieces} width="46" height="2.5" fill="#dcecf0"/>)}
        <path d={'M7 -8v-'+height+'M39 -8v-'+height} stroke="#e1f5ee" strokeOpacity=".68" strokeWidth="3"/>
        <text x="23" y={-8-height/2+4} textAnchor="middle" fontSize={loose?12:15}
          fill="white" fontWeight="700">{loose ? cycle.index+1 : order.side}</text>
      </g>
      <Fork x={forkX} lift={forkLift} loose={loose}/>
      <g fill="#3b586b" fontSize="13" textAnchor="middle">
        <text x="161" y="142">交接位</text>
        <text x="220" y="142">车门</text>
        <text x="330" y="142">目标位</text>
      </g>
    </svg>
    <div className="slt-transfer-meta">
      <span>{name} · {loose?'落位上方 ':'举升 '}{unit.liftMm} mm</span>
      <span>{source?role[source]+'交接':'沿 X 轴直进'}</span>
    </div>
    {loose && <p>箱底距厢底约 {Math.round(bottomMm)} mm，落位高度 {cycle.baseMm} mm。{cycle.index
      ? '下方 '+cycle.index+' 箱留在原位承托。' : '首箱由 20 mm 底垫承托。'}箱号按本列从下往上计。</p>}
    <p>工序起止取自 AnyLogic PLE。抬升、直进、落放、抽离与回位为分段示意，距离及接触面已缩放。未验证实际承托与抽叉间隙、设备扫掠或动力学。</p>
  </div>
}
