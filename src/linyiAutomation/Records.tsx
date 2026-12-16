import { useEffect, useState } from 'react'
import { Icon } from './Icons'
import { Badge } from './Inspector'
import { clock,duration,manifest,money,pct,summary,text,waiting,notes } from './facts'
import { diff,fingerprint,saveFile,samples,type Focus } from './columns'
import { simulate } from './simulate'
import type { Playback } from './playback'
import type { Proof,ScenarioCode } from './types'

function Stat({label,value,unit,description}:{label:string;value:string|number;unit?:string;description?:string}) {
  return <div><span>{label}</span><strong>{value}</strong>{unit&&<em>{unit}</em>}{description&&<small>{description}</small>}</div>
}
function Rule({title,body}:{title:string;body:string}) {
  return <div className="rule"><b>{title}</b><p>{body}</p></div>
}
function dump(name:string,rows:unknown[][]) {
  const lines=rows.map(a=>a.map(x=>'"'+String(x??'').replaceAll('"','""')+'"').join(',')).join('\r\n')
  saveFile(name+'.csv','\ufeff'+lines,'text/csv')
}

export function Ledger({sim,focus}:{sim:Playback;focus:Focus}) {
  const [page,setPage]=useState(0),[index,setIndex]=useState(0)
  const [filter,setFilter]=useState(''),[slice,setSlice]=useState(0)
  useEffect(()=>{setFilter('');setSlice(0);setIndex(0)},[sim])
  const s=sim.shift,r=sim.data,totals=summary(r),label=s.cases.find(c=>c.id===r.id)!.label
  const vessels=r.trips.map((row,i)=>{
    const tr=s.trips[i]
    const status=row[8]==='CHECKIN'||row[8]==='BACK'?'待处理':text(row[8])
    const state=row[6]>=0 && row[6]>tr.deadline?'迟交':status
    return {row,tr,state,w:waiting(row,r.cut),plan:manifest(s,tr)}
  })
  const {row,tr,plan}=vessels[index],threshold=s.rules.marginFen
  const title=['车次与等待','逐票时效','资源账','工序与等待']
  const days=(t:number)=>t<0?'—':clock(t)
  const spent=r.holds.reduce((a,h)=>{a[h[0]]=(a[h[0]]||0)+h[3]-h[2];return a},{} as Record<string,number>)
  const vehicles=vessels.reduce((v,t)=>[v[0]+(t.w.truck??0),v[1]+(t.w.cargo??0),v[2]+(t.w.together??0)],[0,0,0])
  const reasons=[...r.ops.map(a=>[a[0],a[1],a[2],a[3],'作业',a[4]||a[7]||'—'] as const),
    ...r.waits.map(a=>[a[0],a[1],a[2],a[3],'等待',a[4]] as const)].sort((a,b)=>a[2]-b[2])
  const term=filter.toLowerCase().trim()
  const opResults=reasons.filter(a=>[a[0],text(a[1]),a[1],a[4],a[5],text(a[5])].join(' ').toLowerCase().includes(term))
  const ticketResults=r.tickets.filter(x=>[x[0],s.trips[x[1]].id,s.trips[x[1]].city,text(x[8]),x[6]?'超时':'',x[7]?'迟交':''].join(' ').toLowerCase().includes(term))
  const keys=['P1','G1','G2','FEEDER','TRAY_LIFT','F1','F2','C1','C2','ARM','FILM','DWS','CELL','PAD','TRUNK','EAST_X','Y1','Y2','N6','N7']
  const rowWait=waiting(row,r.cut)
  const exportSheet=()=>{
    const sets:unknown[][][]=[
      [['车次','网点','终态','到场秒','齐货秒','倒车秒','离仓秒','到站秒','交接秒','车等货秒','货等车秒','齐备后排队秒','等待截尾','计划方占比','计划重占比','差额分','登记毛利分'],
        ...vessels.map(({row:j,tr:t,w,state,plan:p})=>[j[0],t.city,state,...j.slice(1,7).map(x=>x===-1?null:x),w.truck,w.cargo,w.together,w.open,p.volumeFraction,p.weightFraction,j[9],j[10]])],
      [['票','车次','扫描秒','离场秒','签收秒','承诺秒','始发超时','迟交秒','终态'],...ticketResults.map(
        ([key,i,scan,d,h,due,over,late,status])=>[key,s.trips[i].id,scan,d<0?null:d,h<0?null:h,due,over,late,text(status)])],
      [['资源','主体','开始秒','结束秒','占用秒'],...r.holds.map(h=>[...h,h[3]-h[2]])],
      [['主体','工序','开始秒','结束秒','类型','占用或原因'],...opResults.map(a=>[a[0],text(a[1]),a[2],a[3],a[4],text(a[5])])],
    ]
    dump('临沂_'+r.id+'_'+title[page],sets[page])
  }
  return <main className="paper">
    <div className="section-title lead"><div><h1>作业台账</h1><p>{label} · 此处核对整场结果，现场时间轴保持原位。</p></div>
      <button className="line-button" onClick={exportSheet}><Icon name="download" size={16}/>导出{title[page]}</button></div>
    <div className="ledger-stats">
      <Stat label="完成交接" value={totals.signed} unit="/ 40 票" description={'未交接 '+(40-totals.signed)+' 票'}/>
      <Stat label="始发超 48 小时" value={totals.aged} unit="票" description="从入库扫描到离场"/>
      <Stat label="超承诺交接" value={totals.late} unit="票" description="未交接单独列示"/>
      <Stat label="远程复核占用" value={((spent.P1)/3600).toFixed(2)} unit="人时" description="未计合同支付工时"/>
      <Stat label="经营利润" value="待核" description="价格和扣费未确认"/>
    </div>
    <div className="ledger-card">
      <div className="record-head"><div className="record-tabs">{title.map((tab,i)=>
        <button key={tab} aria-pressed={i===page} onClick={()=>{setPage(i);setFilter('');setSlice(0)}}>{tab}</button>)}</div>
        {(page===1||page===3)&&<input aria-label="筛选记录" type="search" value={filter} placeholder="编号、工序或状态"
          onChange={e=>{setFilter(e.target.value);setSlice(0)}}/>}
      </div>
      {page===0&&<>
        <div className="wait-totals"><span>车次累计</span>{['车等货','货等车','齐备后排队'].map((name,i)=>
          <span key={name}>{name} <b>{duration(vehicles[i])}</b></span>)}
          <span>未靠台按 16:00 截尾</span></div>
        <div className="scroll-table"><table>
          <thead><tr>{['车次 / 目的地','终态','车等货','货等车','齐备后排队','离场','交接','计划方占比','追踪'].map(x=><th key={x}>{x}</th>)}</tr></thead>
          <tbody>{vessels.map(({row:j,tr:t,w,state,plan:p},i)=>
            <tr key={t.id} data-active={index===i}>
              <td><button className="entry" onClick={()=>setIndex(i)}>{t.id} · {t.city}</button></td>
              <td><Badge>{state}</Badge></td>
              <td>{duration(w.truck)}</td><td>{duration(w.cargo)}</td><td>{duration(w.together)} {w.open?'*':''}</td>
              <td>{days(j[4])}</td><td>{days(j[6])}</td><td>{pct(p.volumeFraction)}</td>
              <td><button className="link" onClick={()=>focus(t.id,j[3]>=0?j[3]:j[1]>=0?j[1]:t.gate,j[3]>=0?'dock':'gate')}>定位 <Icon name="right" size={14}/></button></td>
            </tr>)}</tbody>
        </table></div>
        <div className="numbers">
          <div><h3>{tr.id} · {tr.city} · {tr.truck}</h3>
            <p>车单 {plan.items.length} 托，完成叉装 {row[7]} 托。计划占重 {pct(plan.weightFraction)}，地板占用 {pct(plan.area)}。</p>
            <p>含托计划 {plan.gross/1000} kg，其中托盘与包装 {plan.wood/1000} kg。每托计入 150 mm 托高。</p>
            <p>按同托箱件等重估计，横向相对中线 {plan.center[0].toFixed(0)} mm，距后门 {plan.center[1].toFixed(0)} mm，离底板 {plan.center[2].toFixed(0)} mm。轴荷、制动和固定能力未验证。</p></div>
          <div><h3>经营与时效</h3>
            <p>毛利目标 {money(threshold)} / 车{row[9]!=null?' · 教学算例':''}</p>
            {['运费减运输费','登记单车毛利'].map((name,i)=>{
              const amount=i===0?row[9]:row[10]
              return <p key={name}>{name}　<b>{money(amount)}</b> {amount!=null?(amount>=threshold?'达到目标':'未达目标'):''}</p>})}
            <p>交接承诺 {clock(tr.deadline)}。{rowWait.open?'* 等待截至关班，未发车不计作按时。':'罚款算法和实际盈利待核。'}</p>
          </div>
        </div></>}
      {page===1&&<>
        <p className="table-note">共 {ticketResults.length} 票。负日表示期初积压的扫描日期。无交接的票不判断迟交。</p>
        <div className="scroll-table"><table>
          <thead><tr>{['原票','车次 / 网点','入库扫描','离场','始发仓时效','交接','承诺','迟交','结果'].map(x=><th key={x}>{x}</th>)}</tr></thead>
          <tbody>{ticketResults.map(([key,i,scan,d,h,due,over,late,status])=>
            <tr key={key}><td><button className="entry" onClick={()=>focus(s.lots.find(u=>u.order===key)!.id,Math.max(0,s.orders.find(o=>o.id===key)!.scan),'follow')}>{key}</button></td>
            <td>{s.trips[i].id} · {s.trips[i].city}</td><td>{clock(scan)}</td><td>{days(d)}</td>
            <td>{over?<Badge>超时</Badge>:d<0?'观察截尾':'限时内'}</td><td>{days(h)}</td>
            <td>{days(due)}</td><td>{duration(late)}</td><td><Badge>{text(status)}</Badge></td></tr>)}</tbody>
        </table></div>
      </>}
      {page===2&&<>
        <p className="table-note">占用可能包括保留与等待，不等于设备净运行。导出可查全部 {r.holds.length} 条保留记录。</p>
        <div className="usage">{keys.map(k=>{
          const rows=r.holds.filter(h=>h[0]===k),first=rows[0]
          const device=k==='ARM'?'GRIP':k
          return <button key={k} onClick={()=>first&&focus(['Y1','Y2','EAST_X','TRUNK','CELL','PAD','FILM'].includes(k)?first[1]:device,
              first[2],k==='TRUNK'?'transfer':'follow')} disabled={!first}>
            <span>{text(k)}</span><i><b style={{width:pct((spent[k]||0)/r.cut)}}/></i>
            <time>{duration(spent[k])}</time>
          </button>
        })}</div>
        <div className="numbers"><div><h3>补托与消耗</h3><p>开班 8 张，备用 32 张。补托 {r.stock.filter(b=>b[2]==='SUPPLY').length} 次，
          领用 {r.stock.filter(b=>b[2]==='ISSUE').length} 张，供托机结余 {r.stock.at(-1)![1]} 张，备用 {r.stock.at(-1)![4]} 张。</p></div>
        <div><h3>作业用量</h3><p>远程复核 {r.ops.filter(o=>o[1]==='REVIEW').length} 次，机械码托 {r.ops.filter(o=>o[1]==='ASSEMBLE').length} 次，
          叉装完成 {totals.loaded} 托。装卸、耗材、等候与运价没有确认单价。</p></div></div>
      </>}
      {page===3&&<>
        <p className="table-note">筛选结果 {opResults.length} 条。只展示每页 40 条，导出包含全部筛选结果。跨工序保留请查看资源账。</p>
        <div className="scroll-table"><table>
          <thead><tr>{['主体','类型','工序','起始','结束','持续','直接占用 / 等待原因'].map(x=><th key={x}>{x}</th>)}</tr></thead>
          <tbody>{opResults.slice(slice*40,(slice+1)*40).map(([actor,op,b,e,what,why],i)=><tr key={i}>
            <td><button className="entry" onClick={()=>focus(actor,b,'follow')}>{actor}</button></td><td>{what}</td>
            <td>{text(op)}</td><td>{clock(b)}</td><td>{clock(e)}</td><td>{duration(e-b)}</td><td>{text(why)}</td></tr>)}</tbody>
        </table></div>
        <div className="pager"><button className="line-button" disabled={slice===0} onClick={()=>setSlice(x=>x-1)}>上一页</button>
          {slice+1} / {Math.max(1,Math.ceil(opResults.length/40))}
          <button className="line-button" disabled={(slice+1)*40>=opResults.length} onClick={()=>setSlice(x=>x+1)}>下一页</button></div>
      </>}
      {(page===1&&!ticketResults.length || page===3&&!opResults.length)&&<p className="empty">没有匹配的记录。<button className="entry" onClick={()=>setFilter('')}>清空筛选</button></p>}
    </div>
  </main>
}

type CompareProps={sim:Playback; proof:Proof; current:string; change:(code:ScenarioCode)=>void}
export function Verification({sim,proof,current,change}:CompareProps) {
  const s=sim.shift
  const [result,setResult]=useState<Record<string,boolean>>({})
  const [running,setRunning]=useState(false)
  const [message,setMessage]=useState('')
  const [failed,setFailed]=useState(false)
  useEffect(()=>{setMessage('')},[sim])
  async function checkAll() {
    setRunning(true);setResult({})
    try {
      const checks:Record<string,boolean>={}
      for(const c of s.cases){
        const r=simulate(s,c.id)
        checks[c.id]=(await fingerprint(r))===proof.digests[c.id]
        setResult({...checks})
      }
    } catch { setMessage('本地环境无法生成摘要。可以载入原生记录单独比较。');setFailed(true) }
    finally {setRunning(false)}
  }
  async function checkFile(file:File) {
    setFailed(false)
    try {
      if(file.size>3*1024**2)throw new Error('file too large')
      const obj=JSON.parse((await file.text()).replace(/^\uFEFF/,''))
      const mismatch=diff(sim.data,obj)
      setFailed(!!mismatch)
      setMessage(mismatch?'发现差异 · '+mismatch+'。请确认选择相同情景和工程版本。':'逐字段一致 · 当前情景的完整业务记录与所选文件相符。')
    } catch { setMessage('无法读取。请选择单个情景的 JSON 业务记录，大小不超过 3 MB。');setFailed(true) }
  }
  const ok=current===proof.digests[sim.data.id]
  return <main className="paper">
    <div className="section-title lead"><div><h1>模型核验</h1><p>同一构造输入，由 AnyLogic 与浏览器各自计算。这里检查内部一致性。</p></div>
      <button className="solid-button" disabled={running} onClick={checkAll}><Icon name="shield"/>{running?'核对中':'重算并核对 9 个情景'}</button></div>
    <div className="proof-grid">
      <article className="ledger-card checks">
        <div className="section-title"><h2>功能情景</h2>
          <span aria-live="polite">{Object.keys(result).length?Object.values(result).filter(Boolean).length+' / 9 一致':'当前 '+sim.data.id}</span></div>
        {s.cases.map(c=>{
          const active=c.id===sim.data.id,known=result[c.id]!==undefined||active&&!!current&&current!=='unsupported'
          const pass=result[c.id]??(active&&ok)
          return <button className={'check-row'+(active?' selected':'')} key={c.id} onClick={()=>change(c.id)}>
            <span><b>{c.label}</b><small>{notes[c.id]}</small></span>
            <span className={pass?'good':known?'error':''}>{pass?'一致':known?'有差异':'待核对'}</span>
          </button>})}
      </article>
      <div className="proof-col">
        <article className="ledger-card facts">
          <h2>当前记录比对</h2><p>浏览器仅内置情景输入、设施和对照摘要。载入本地原生输出，可以定位第一处字段差异。文件只在本地读取。</p>
          <div className="hash"><span>浏览器计算的 SHA-256</span><code>{current==='unsupported'?'不支持摘要':current||'计算中'}</code>
          <span>AnyLogic 对照摘要</span><code>{proof.digests[sim.data.id]}</code></div>
          <label className="upload line-button"><Icon name="upload" size={16}/>载入 {sim.data.id}.json
            <input type="file" aria-label="载入原生记录" accept=".json,application/json" onChange={e=>{
              const file=e.target.files?.[0];e.target.value=''
              if(file) void checkFile(file)
            }}/></label>
          {message&&<p role="status" className={failed?'error':'good'}>{message}</p>}
        </article>
        <article className="ledger-card facts">
          <h2>证据范围</h2>
          <Rule title="教学输入" body="12 条候选线、25 个候选点。启用 8 个目的点，40 票、369 件、46 托。车单固定，计划体积占用仅 3.27% 至 9.72%。"/>
          <Rule title="设备交接" body={'常规班次从原生三维图元回读 '+proof.samples.toLocaleString('zh-CN')+' 个承托样本。文件比对校验本机计算的事件和设备记录。'}/>
          <Rule title="少人化假设" body="自动供托、负压吸具、双链顶升、潜伏车、侧叉龙门和无人叉车执行。P1 负责远程复核。未建模接管、维修、现场绑扎与司机班次。"/>
          <Rule title="不能据此放行" body="只模拟普通箱货，水果与玻璃瓶不进入自动流。未核实包装、轴荷、急刹固定或实际装卸与报价。超时会罚款，金额未知。"/>
          <Rule title="本地个人学习版 8.9.10" body={proof.audit}/>
          <details><summary>查看工程和输入指纹</summary><div className="hash"><span>工程</span><code>{proof.model}</code>
            <span>构造输入</span><code>{proof.fingerprint}</code></div></details>
        </article>
      </div>
    </div>
  </main>
}
