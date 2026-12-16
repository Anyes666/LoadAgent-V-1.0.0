import { useMemo, useState } from 'react'
import { action, carrier, clock, hours, qty, role, type Arm, type Item, type Op, type Order, type Study, type Trip, type Unit } from './model'
import { schedule } from './rig/loading'
import './Cargo.css'

const groups:Record<string,string> = {
  REMAINDER:'其余未分明', GENERIC:'宽泛品名', SPECIAL:'专门处理', BULK_BAG:'大袋线索',
  PALLET_WORD:'托字线索', CASE_WORD:'箱字线索', OTHER_BAG:'其他包袋', OUTSIDE:'原未解析组外',
}
const reasons:Record<string,string> = {
  ...groups, ISOLATE:'风险隔离', UNRESOLVED:'搬运件未明', SHAPE:'形态需专核', AMBIGUOUS:'含义有歧义',
  NO_CUE:'缺正向线索', REFERENCE:'历史依据不足', DENSITY:'密度超界', SUBGRAM:'分件精度不足',
  HEAVY:'单件超重', OVERSIZE:'外廓超限', STOCK:'单批装具不足', WHOLE:'整票装车未过',
  SIGNAL:'原风险拦截', SCOPE:'范围待核', REVIEW:'防损待核', PACKAGING:'箱托含义待核', FORM:'专具待核',
  FORM_LIMIT:'专具受限', ROUND:'精度待核', ENVELOPE:'标准托不适用', HANDLING:'抓取待核',
  FILM:'缠膜行程待核', BALANCE:'支承待核', GROUP:'整票暂存待核', PRECISION:'坐标口径差异',
}
const cues:Record<string,string> = {
  COMPACT:'紧凑件候选', TEXTILE:'织物候选', CASE:'干品候选', SHAPE:'特殊形态', AMBIGUOUS:'含义有歧义', OTHER:'线索不足',
}
const risks:Record<string,string> = {
  FOOD_COLD:'食用或温控', LIQUID:'液体密封', FRAGILE:'易损或禁压', CHEMICAL:'内容物或压力',
  POWER:'动力或余能', BULK_BAG:'袋包承载', MISSING:'缺失申报',
}
const refs:Record<string,string> = {
  IN_RANGE_BOTH:'件均重、件均方均在同名历史区间', OUTSIDE_EITHER:'件均重或件均方超出同名历史区间',
  LOW_SUPPORT:'同名历史样本不足', NO_REFERENCE:'无同名历史参照', INVALID_CURRENT:'当前登记量不可比',
}
const cases = ['BRIDGE','TRACE','CHECK','GENERIC','STRETCH']
const route = (a:Arm, b:Order) => b.reason ?? a.units[b.unitIds[0]].carrier
const title = (k:string) => carrier[k] ?? reasons[k] ?? k
const flow = (b:Order) => b.reason === 'ISOLATE' ? 'iso' : b.reason ? 'wait' : 'sent'
const kg = (g:number) => qty(g/1000,3)+' kg'
const volume = (v:number) => qty(v/1e9,9)+' m³'
const pageSize = 10
type Props = {study:Study; arm:Arm; id:string; select:(id:string)=>void; openTrip:(id:string)=>void}
type Filters = {all:boolean; group:string; result:string; search:string; flow:string}
const clear = (all:boolean):Filters => ({all, group:'', result:'', search:'', flow:''})

function counts(rows:Order[], classify:(b:Order)=>string) {
  const totals = new Map<string,number>()
  for (const row of rows) {
    const key = classify(row)
    totals.set(key,(totals.get(key) ?? 0)+1)
  }
  return [...totals].sort((a,b)=>b[1]-a[1])
}

export function Cargo({study,arm,id,select,openTrip}:Props) {
  const {items} = study
  const subset = useMemo(()=>arm.orders.filter(b=>items[b.id].oldReason==='UNRESOLVED'),[items,arm])
  const [filter,setFilter] = useState(()=>clear(items[id]?.oldReason!=='UNRESOLVED' && !!items[id]))
  const scope = filter.all ? arm.orders : subset
  const groupOf = (b:Order)=>items[b.id].group
  const resultOf = (b:Order)=>route(arm,b)
  function match(f:Filters) {
    const query = f.search.trim().toUpperCase()
    return (f.all ? arm.orders : subset).filter(b=>
      (!f.group || groupOf(b)===f.group) && (!f.result || resultOf(b)===f.result)
      && (!f.flow || flow(b)===f.flow) && b.id.toUpperCase().includes(query))
  }
  const rows = match(filter)
  const index = Math.max(0,rows.findIndex(b=>b.id===id))
  const start = Math.floor(index/pageSize)*pageSize
  const selected = rows[index]
  function change(next:Filters) {
    setFilter(next)
    const nextRows = match(next)
    if (nextRows.length && !nextRows.some(b=>b.id===id)) select(nextRows[0].id)
  }
  const ops = useMemo(()=>{
    const byOwner = new Map<string,Op[]>()
    for (const op of arm.ops) {
      const list = byOwner.get(op[0])
      if (list) list.push(op)
      else byOwner.set(op[0],[op])
    }
    return byOwner
  },[arm])
  const options = scope.filter(b=>(!filter.group || groupOf(b)===filter.group) && (!filter.flow || flow(b)===filter.flow))
  return <section className="cg" data-cargo={arm.id} aria-label="货物分流与逐票追踪">
    <header className="panel cg-overview">
      <div>
        <h2>货物复量与分流</h2>
        <div className="cg-switch" aria-label="追踪范围" role="group">
          {[false,true].map(all=><button key={String(all)} aria-pressed={filter.all===all} onClick={()=>change(clear(all))}>
            {all?'全日 '+qty(arm.orders.length):'原未解析 '+qty(subset.length)} 票
          </button>)}
        </div>
      </div>
      <div className="cg-flows">
        {[['sent','装车离场'],['wait','待核移交'],['iso','隔离移交']].map(([k,label])=>{
          const n = scope.filter(b=>flow(b)===k).length
          return <button key={k} data-flow={k} aria-pressed={filter.flow===k}
            onClick={()=>change({...filter,result:'',flow:filter.flow===k?'':k})}>
            <span>{label}</span><strong>{qty(n)}</strong>
            <span className="cg-meter"><i style={{width:(100*n/scope.length)+'%'}}/></span>
          </button>
        })}
      </div>
    </header>
    <div className="cg-grid">
      <aside className="panel cg-index" id="cargo-index" aria-label="选票">
        <div className="cg-row">
          <strong aria-live="polite">{qty(rows.length)} 票匹配</strong>
          <button className="cg-link" onClick={()=>change(clear(filter.all))}>清空筛选</button>
        </div>
        <input type="search" aria-label="搜索研究票键" placeholder="搜索研究票键" value={filter.search}
          onChange={e=>change({...filter,search:e.target.value})}/>
        <div className="cg-filters">
          <select value={filter.group} aria-label="原线索分组" onChange={e=>change({...filter,group:e.target.value,result:''})}>
            <option value="">原线索 · 全部</option>
            {counts(scope,groupOf).map(([k,n])=><option key={k} value={k}>{groups[k]} · {n}</option>)}
          </select>
          <select value={filter.result} aria-label="装具或拒绝原因" onChange={e=>change({...filter,result:e.target.value})}>
            <option value="">装具或拒绝原因</option>
            {counts(options,resultOf).map(([k,n])=><option key={k} value={k}>{title(k)} · {n}</option>)}
          </select>
        </div>
        <nav aria-label="研究票列表" className="cg-list">
          {rows.slice(start,start+pageSize).map(b=><button key={b.id} data-cargo-ticket={b.id} data-flow={flow(b)}
            aria-current={selected.id===b.id?'true':undefined} onClick={()=>{
              select(b.id)
              if (window.matchMedia('(max-width: 860px)').matches) document.getElementById('cargo-detail')?.focus()
            }}>
            <span className="cg-row"><b>{b.id}</b><span className="cg-tag">{title(resultOf(b))}</span></span>
            <small>{groups[groupOf(b)]} · {qty(b.pieces)} 件 · {kg(b.weightG)}</small>
          </button>)}
        </nav>
        {rows.length>0 && <div className="cg-row cg-pager">
          <button disabled={!start} onClick={()=>select(rows[start-pageSize].id)}>上一页</button>
          <span>{start/pageSize+1} / {Math.ceil(rows.length/pageSize)}</span>
          <button disabled={start+pageSize>=rows.length} onClick={()=>select(rows[start+pageSize].id)}>下一页</button>
        </div>}
      </aside>
      <div id="cargo-detail" tabIndex={-1}>
        {selected ? <Detail key={selected.id} study={study} arm={arm} bill={selected} operations={ops} openTrip={openTrip}/>
          : <div className="panel cg-empty">当前范围内没有匹配票。可清空筛选或切换到全日范围。</div>}
      </div>
    </div>
  </section>
}

function Detail({study,arm,bill:b,operations,openTrip}:Pick<Props,'study'|'arm'|'openTrip'> & {bill:Order; operations:Map<string,Op[]>}) {
  const item = study.items[b.id]
  const trip = arm.trips.find(t=>t.id===b.trip)
  const steps = operations.get(b.id) ?? []
  const branch = cases.includes(arm.id) ? arm.id : 'CHECK'
  const marks:[string,number|null][] = [
    ['估计到场',b.scan],['收货准入',b.inAt],['开始扫描',b.scanStart],['分流判定',b.decision],
    [b.zone==='ISO'?'入隔离区':'入待核区',b.hold],['核实完成',b.assessed],
    ['移交确认',b.confirm],['申请预留',b.queueAt],['整票预留',b.reserved],[b.reentry?'完成回线':'完成交料',b.reentry?b.zoneOut:b.kind==='HOLD'?null:b.inOut],
    ['整票齐货',b.ready],['关单',trip?.close??null],['末具交出',b.floorOut],['仓门离场',b.exit],['责任移交',b.handed],
  ]
  return <article className="cg-detail" data-cargo-detail={b.id} data-flow={flow(b)}>
    <div className="panel cg-card">
      <div className="cg-row cg-heading">
        <h2>{b.id} <span className="cg-tag">{title(route(arm,b))}</span></h2>
        <span>货源 {b.side} · {b.lane} / {b.stop}</span>
        {trip && <button className="cg-go" data-cargo-trip={trip.id} onClick={()=>openTrip(trip.id)}>查看车厢 {trip.id} →</button>}
      </div>
      <div className="cg-stats">
        <span>登记件数<b>{qty(b.pieces)} 件</b></span><span>登记重量<b>{kg(b.weightG)}</b></span>
        <span>申报体积<b>{volume(b.declaredMm3)}</b></span><span>整票密度<b>{qty(b.weightG*1e6/b.declaredMm3,1)} kg/m³</b></span>
      </div>
      <p>原模型 · {item.oldReason?title(item.oldReason):item.oldKind==='AUTO'?'自动线':'专具线'}　/　{groups[item.group]} · {cues[item.hint]}　/　{refs[item.ref]}</p>
      <div className="cg-cases">
        {cases.map(k=>{
          const a = study.arms[k], row = a.orders.find(v=>v.id===b.id)!
          return <div key={k} data-cargo-case={k} data-flow={flow(row)} aria-current={branch===k?'true':undefined}>
            <span>{a.name}</span><b>{title(route(a,row))}</b>
            <small>{row.reason?(row.hard?'隔离移交':'待核移交'):row.unitIds.length+' 具 · '+row.trip}</small>
          </div>
        })}
      </div>
      <p className="cg-note">{branch!==arm.id && arm.name+'沿用条件复量的货物规则，上表车次属于各对照情景。'}
        <Decision item={item} bill={b} branch={branch}/></p>
      <details><summary>五种货物条件与装具限值</summary>
        <p>新仓参照保留原未解析票。窄口径仅对非宽泛、未拦截的其余未分明票，要求紧凑件、织物或干品线索及两项同名历史参照均通过。条件复量扩大至该组无歧义、无特殊形态的其他候选。宽泛名补证另假设原未解析组内符合条件的宽泛名已补证。长形条件将条件复量的新增等效件改成 2∶1∶1。</p>
        <p>新增件按登记数均分重量与体积，等效尺寸按 5 mm 模数向上取整。假设密度为 30 至 2,500 kg/m³。至多 8 件的小票依次检查周转箱与原封散件，其余检查组托。整票须能同车。</p>
        <p>周转箱内径 550 × 350 × 310 mm，限 25 kg，一件一箱，最多 4 层。原封散件保留垫层和固定余量，单件限 25 kg、最长边 650 mm，整列限 75 kg、3 层。复核组托底面 1,200 × 1,000 mm，限高 2,100 mm、净载 900 kg、4 层，单件限 450 kg。</p>
      </details>
    </div>
    <div className="panel cg-card">
      <div className="cg-row cg-heading"><h3>整票作业链</h3>
        <b className={'cg-tag'+(b.timeS===false?' cg-late':'')}>{b.exit!=null?'扫描至离场 '+hours(b.leadS)+(b.timeS?' · 48 h 内':' · 超 48 h'):'外部责任移交 · 未发运'}</b>
      </div>
      <ol className="cg-marks">{marks.map(([label,t])=>t==null?null:<li key={label}>{label}<b>{clock(t)}</b></li>)}</ol>
      <p>到场至扫描 {hours(b.scanStart-b.scan)}　·　{b.handed!=null?'扫描至移交 '+hours(b.handed-b.scanStart):'到场至离场 '+hours(b.leadA)}　·　票与装具直接工时 {qty(b.staffS)} 人秒</p>
      <details open={!trip}><summary>收货与{trip?'交料':'责任移交'} · {steps.length} 项作业</summary>
        <Ops rows={steps}/></details>
    </div>
    {trip && <UnitView arm={arm} bill={b} trip={trip} operations={operations}/>}
    <a className="cg-return" href="#cargo-index">返回选票 ↑</a>
  </article>
}

function Decision({item,bill,branch}:{item:Item;bill:Order;branch:string}) {
  const flags = [...(item.hard?['原有硬拦截']:[]),...item.redFlags.map(k=>risks[k])]
  if (flags.length) return <>触发{flags.join('、')}，五种条件均拦截。风险词只提示核实方向，移交后不计正常发运。</>
  if (bill.reason) return <>未命中风险拦截，仍因「{title(bill.reason)}」转待核，未生成装具。线索与历史参照无法证明实物适运。</>
  if (bill.kind!=='NEW') return <>沿用原模型的{bill.kind==='FORM'?'专具':'自动组托'}方案。未命中风险拦截，仍需现场验证适运性。</>
  return <>未命中风险拦截。{item.generic?'假设宽泛名已补证，':'假设人工复量确认普通干货，'}按{branch==='STRETCH'?'长形':'等边'}等效件回线。尺寸来自模型构造，不能据此放行实货。</>
}

function UnitView({arm,bill,trip,operations}:{arm:Arm;bill:Order;trip:Trip;operations:Map<string,Op[]>}) {
  const [index,setIndex] = useState(0)
  const u = arm.units[bill.unitIds[index]]
  const sequence = trip.units.indexOf(u.id)
  const movement = useMemo(()=>schedule(arm,trip),[arm,trip])?.items[sequence]
  if (!movement || movement.unit.id!==u.id) return <p role="alert">未找到完整的进厢交接记录。</p>
  const steps = [...(operations.get(u.id)??[]),...movement.cycles.flatMap(c=>[c.position,c.present,c.load])]
  const n = bill.unitIds.length
  return <div className="panel cg-card" data-cargo-unit={u.id}>
    <div className="cg-row cg-heading">
      <h3>{u.carrier==='LOOSE'?'逐箱交接':'逐具交接'} · {carrier[u.carrier]}</h3>
      <div className="cg-pager">
        <button disabled={index===0} onClick={()=>setIndex(index-1)}>上一具</button>
        <select aria-label="选择搬运单元" value={index} onChange={e=>setIndex(Number(e.target.value))}>
          {bill.unitIds.map((key,i)=><option key={key} value={i}>第 {i+1} / {n} 具</option>)}
        </select>
        <button disabled={index===n-1} onClick={()=>setIndex(index+1)}>下一具</button>
      </div>
    </div>
    <div className="cg-unit">
      <Envelope unit={u}/>
      <div>
        <strong>{u.id}　·　第 {u.first}{u.last===u.first?'':'–'+u.last} 件　·　车内第 {sequence+1} 个货位</strong>
        <dl>
          <dt>含具外廓</dt><dd>{u.mm.join(' × ')} mm</dd>
          {u.articleMm?.length>0 && <><dt>单件假设</dt><dd>{u.articleMm.join(' × ')} mm</dd></>}
          {u.grid && <><dt>底层与层数</dt><dd>每层至多 {u.grid[0]} × {u.grid[1]} 件，共 {u.grid[2]} 层</dd></>}
          {u.carrier==='LOOSE' && <><dt>分次入厢</dt><dd data-cargo-boxes={u.pieces}>{u.pieces} 箱分 {u.pieces} 次，自下向上放置</dd></>}
          <dt>抬升高度</dt><dd>{u.liftMm} mm</dd>
          <dt>含具重量</dt><dd>{kg(u.grossG)}（净重 {kg(u.netG)}，皮重 {kg(u.tareG)}）</dd>
        </dl>
      </div>
    </div>
    <Ops rows={steps} loose={u.carrier==='LOOSE'?u.first:undefined}/>
  </div>
}

function Envelope({unit}:{unit:Unit}) {
  const [l,w,h] = unit.mm
  const scale = Math.min(178/((l+w)*.86),112/(h+(l+w)*.36))
  const x = l*.86*scale, y = w*.86*scale, z = h*scale, a = l*.36*scale, b = w*.36*scale
  const layers = (unit.carrier==='TOTE'||unit.carrier==='LOOSE') ? unit.grid?.[2] ?? 1 : 1
  return <figure>
    <svg viewBox="0 0 220 140" aria-hidden="true">
      <g transform={`translate(${(220-x-y)/2+y} ${(140-z-a-b)/2})`} stroke="#226d70" strokeLinejoin="round">
        <path d={`M0 0 L${x} ${a} l${-y} ${b} L${-y} ${b} Z`} fill="#d4eee9"/>
        <path d={`M${-y} ${b} l${x} ${a} v${z} l${-x} ${-a} Z`} fill="#85c9bb"/>
        <path d={`M${x} ${a} l${-y} ${b} v${z} l${y} ${-b} Z`} fill="#429a91"/>
        {Array.from({length:layers-1},(_,i)=><path key={i}
          d={`M${-y} ${b+(i+1)*z/layers} l${x} ${a} l${y} ${-b}`} fill="none" strokeDasharray="4 3"/>)}
        <path d={`M${-y} ${b+z+5} l${x} ${a} l${y} ${-b}`} fill="none" stroke="#77999c" strokeDasharray="2 2"/>
      </g>
    </svg>
    <figcaption>含具外廓示意 · 长 × 宽 × 高</figcaption>
  </figure>
}

function Ops({rows,loose}:{rows:Op[];loose?:number}) {
  const firstLoad = loose===undefined?-1:rows.findIndex(r=>r[1]==='POSITION')
  return <div className="cg-scroll" tabIndex={0} role="region" aria-label="作业时刻与资源明细">
    <table><thead><tr><th>作业</th><th>开始</th><th>完成</th><th>排队</th><th>作业耗时</th><th>设备与岗位</th></tr></thead>
      <tbody>{rows.map(([owner,name,q,s,e,assets],index)=><tr key={owner+name+s} data-cargo-op={name}>
        <th scope="row">{loose!==undefined && index>=firstLoad && firstLoad>=0 && <span>第 {loose+Math.floor((index-firstLoad)/3)} 箱 · </span>}{action[name]??name}</th><td>{clock(s)}</td><td>{clock(e)}</td>
        <td>{qty(s-q)} s</td><td><b>{qty(e-s)} s</b></td>
        <td>{assets.map(asset=>{const [k,n]=asset.split('.');return (role[k]??k)+' '+n}).join('、')||'—'}</td>
      </tr>)}</tbody>
    </table>
  </div>
}
