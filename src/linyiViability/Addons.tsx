import {useState} from 'react'
import {Key, Evidence, Span, Visit, pretty, yuan, delta, tone, timer, clock, state, duty, rule, download} from './ledger'

const keys:Key[]=['N2','D2','N1','D1']
const parts:Record<string,string>={ownShipment:'加装票节省',trip:'原车费用变化',otherOrders:'其他票节省',topup:'委托补差变化',salary:'排班工资变化'}
function RiskView({e}:{e:Visit}){
  const [early,change]=useState(0)
  const prior=[e.Bdirect,e.ifOneHour,e.ifTwoHours,e.ifMidnight][early]
  return <article className="subcard">
    <h3>原货等候从何时计费</h3>
    <p>38 票原货在叫车时备好。只改增量等候费，车内方案保持不变。</p>
    <div role="group" aria-label="原货计费起点" className="choices">
      {['叫车时','提前 1 小时','提前 2 小时','当天零时'].map((text,i)=>
        <button key={i} data-early={i} aria-pressed={early===i} onClick={()=>change(i)}>{text}</button>)}
    </div>
    <div className="equation"><span>扣作业后毛利 B*（元）</span>
      <strong id="prior" className={tone(prior-300000)}>{yuan(prior)}</strong></div>
    <p>离 3,000 元目标{prior>=300000?'尚有余量':'还差'} <b>{yuan(Math.abs(prior-300000))} 元</b>。这批原货最多额外等候 {timer(e.maxPriorWaitS)}。</p>
  </article>
}

function VisitRow({events}:{events:Visit[]}){
  const [active,set]=useState(0)
  const e=events[active]
  const steps:[string,number|undefined][]=[['到仓',e.arrived],['入库扫描',e.scan],['备妥',e.ready],['叫车',e.at],['车辆到场',e.arrival],['整车离场',e.exit]]
  return <section className="panel">
    <div className="between"><h2>逐次交接</h2><small>按机会日查看 · 费用单位为元</small></div>
    <div className="visits" role="group" aria-label="机会日">
      {events.map((ev,j)=><button data-day={ev.day} key={ev.day} aria-pressed={j===active} onClick={()=>set(j)}>
        <b>第 {ev.day} 天</b><span className={ev.cause==='ATTACHED'?'gain':'loss'}>{state[ev.cause]}</span></button>)}
    </div>
    <div className="split detail" id="detail">
      <article><h3>第 {e.day} 天 · {state[e.cause]}</h3>
        {e.cause==='NOT_READY'?<p>备妥比叫车晚 {timer(Math.abs(e.lead!))}，本票转回委托，实际模拟离场为 {clock(e.release)}。仍计包装费 {yuan(e.packing!)} 元。</p>
         :e.cause==='NO_DECLARATION'?<p>到叫车时，没有符合条件的可见订单。原批照常发车。</p>
         :<p>货物备妥后等候 {timer(e.lead)} 才叫车，扫描后 {timer(e.scanExit)} 离场。相对原委托{e.shift!>0?'晚':'早'} {timer(Math.abs(e.shift!))}。</p>}
        <div className="timeline">{steps.filter(x=>x[1]!==undefined).sort((a,b)=>a[1]!-b[1]!).map(([label,t])=>
          <div key={label}><span>{label}</span><b>{clock(t)}</b></div>)}</div>
        <dl className="kv">
          <div><dt>原货最小截面利用率</dt><dd>{(e.fill/100).toFixed(2)}%</dd></div>
          <div><dt>剩余纵向净空</dt><dd>{pretty(e.spare)} mm</dd></div>
          <div><dt>运费差 A / 登记代理 B</dt><dd>{yuan(e.A)} / {yuan(e.B)}</dd></div>
          <div><dt>其他班次固定时的加装增益</dt><dd>{e.frozen===undefined?'未加装':delta(e.frozen)}</dd></div>
        </dl>
        <small>预装块截面假设为 2.30 × 2.80 米。净空以固定位置核算，实车形状及加固条件未知。</small>
      </article>
      <RiskView key={active} e={e}/>
    </div>
  </section>
}

export function Addons({f,d,k,choose}:{f:Evidence;d:Span;k:Key;choose:(v:Key)=>void}){
  const book=f.windows[d],p=book.pairs[k],a=book.cases[k],b=book.cases[p.prior],panel=f.sensitive[d].arms[k]
  const [price,set]=useState(0)
  const x=price*a.own,v=p.gain-x,y=p.fixed.noRebatch-x
  const maxBar=Math.max(...Object.values(p.components).map(Math.abs),1)
  const cap=panel.feeCap
  const csv=()=>download('逐次交接_'+d+'天_'+k,
    [['机会日','状态','到仓秒','扫描秒','备妥秒','叫车秒','车辆到场秒','整车离场秒','本仓票离场秒','较委托晚秒','A分','B分','B星分','固定其他班次增益分'],
    ...panel.events.map(e=>[e.day,state[e.cause],e.arrived,e.scan,e.ready,e.at,e.arrival,e.exit,e.release,e.shift,e.A,e.B,e.Bdirect,e.frozen])])
  return <>
    <div className="hero">
      <div className="heroLead"><div>{d==='30'?'30 天':'首日'}相对单发的公司结余变化 · 元</div>
        <strong id="gain" className={p.gain<0?'minus':''}>{delta(p.gain)}</strong>
        <div id="context">{duty(k)} 叫车　/　{rule(k)}</div></div>
      <div className="heroCells">
        <div><span>成功加装</span><strong id="loaded">{a.own} <em>/ {a.trips} 次</em></strong><small>涉及 {p.distinctTemplates} 个订单模板</small></div>
        <div><span>最低单车 B* · 元</span><strong>{yuan(a.minB)}</strong><small>{a.passes} 车达到 3,000 元</small></div>
        <div><span>扫描后超 48 小时</span><strong>{a.late} <em>/ {pretty(a.n)} 票</em></strong><small>本仓发车时效</small></div>
      </div>
    </div>
    <div className="between label"><h2>更换叫车时点或货源范围</h2><small>各组均与同一时点的原货单发比</small></div>
    <div className="cards" role="group" aria-label="加装条件">{keys.map(key=>{
      const diff=book.pairs[key].gain
      return <button key={key} aria-pressed={k===key} data-arm={key} onClick={()=>choose(key)}>
        <span>{duty(key)}<i>{key}</i></span>
        <span>{rule(key)}</span><b className={tone(diff)}>{delta(diff)} <em>元</em></b>
      </button>
    })}</div>
    <div className="split">
      <section className="panel"><div className="between"><h2>差额来自哪里</h2><small>正数代表节省 · 元</small></div>
        <div className="bridge">{Object.entries(parts).map(([term,text])=>{
          const num=p.components[term],width=49*Math.abs(num)/maxBar
          return <div className="line" key={term}><span>{text}</span>
           <div className="axis"><i className={tone(num)} style={{left:(num<0?50-width:50)+'%',width:width+'%'}}/></div>
           <b className={tone(num)}>{delta(num)}</b></div>})}</div>
        <div className="compare"><span>单发结余　<b>{yuan(b.finance.profit)}</b></span><span>加装组结余　<b>{yuan(a.finance.profit)}</b></span></div>
        <p>两组收入相同。另有 {pretty(p.changed.shiftedOthers)} 票改变了离场时间。固定其他班次后，增益为 <b>{delta(p.fixed.noRebatch)} 元</b>。</p>
      </section>
      <section className="panel"><div className="between"><h2>额外收费会改变结果吗</h2><button className="link" onClick={()=>set(0)}>归零</button></div>
        <label className="price" htmlFor="cent">每票加装另付（元）<output id="price">{yuan(price)}</output></label>
        <input type="range" id="cent" value={price} min={0} max={8000} step="1" aria-valuetext={yuan(price)+' 元'} onChange={e=>set(+e.target.value)}/>
        <div className="quick">
          {(cap===null?[1000,2000,5000]:[cap,cap+1,5000]).map(val=><button key={val} data-fee={val} aria-pressed={val===price} onClick={()=>set(val)}>{yuan(val)} 元</button>)}
        </div>
        <dl className="kv" aria-live="polite">
          <div><dt>全仓结余变化</dt><dd id="sim" className={tone(v)}>{delta(v)} 元</dd></div>
          <div><dt>其他班次固定</dt><dd id="fix" className={tone(y)}>{delta(y)} 元</dd></div>
        </dl>
        <p>{cap===null?'未加费用时，全仓增益已经为负。':<>维持正增益，每票最多另付 <b>{yuan(cap)} 元</b>。</>}仅计已加装票，发车与派工不变。数字只反映费用敏感性。</p>
      </section>
    </div>
    <VisitRow events={panel.events}/>
    <section className="panel">
      <div className="between"><h2>按时间核对收支</h2><button className="link" id="export" onClick={csv}>导出逐次交接 ↓</button></div>
      <div className="scroll"><table><thead><tr>{['到货日','本仓票数','加装','委托班变化','本仓票节省','整车节省','委托补差节省','合计（元）'].map(s=><th key={s}>{s}</th>)}</tr></thead>
       <tbody>{panel.periods.map(t=><tr key={t.block}><td>{d==='1'?'首日':((t.block-1)*7+1)+'–'+Math.min(+d,t.block*7)+' 日'}</td>
        <td>{pretty(t.n)}</td><td>{t.attached}</td><td>{t.deltaBuses}</td>
        {[t.local,t.truck,t.topup,t.signed].map((z,i)=><td key={i} className={tone(z)}>{delta(z)}</td>)}</tr>)}</tbody></table></div>
      <p>本仓票按到仓日、原货车按机会日、委托补差按截单日记账。末段含清场。分段结果来自同一次连续回放。</p>
    </section>
    <section className="panel caution">
      <h2>{p.conditional?'符合本次假设，持续经营仍未证成':'本组未同时满足经营条件'}</h2>
      <p>{d==='30'?'同一条原货记录模拟五次。':'首日仅用一条原货记录。'}部门同名仅为筛选条件。{a.n-a.beforeEnd} 票在到货期结束后才离场，实际到点和签收未知。按路程代理，扫描后 48 小时内到点 {pretty(panel.proxyWithin['48'])} 票。</p>
      <p>委托 {pretty(a.external)} 票，合计 {pretty(a.supply.used)} 班。固定配额缺 {a.supply.fixedShort} 班，允许同类调剂后缺 {a.supply.classShort} 班。{pretty(a.supply.needsPrior)} 班仍依赖承运方已有货源贡献。调剂权、实际运价与安全均待核。</p>
      <p>若原委托运费不退，固定其他班次的加装增益为 <b>{delta(p.fixed.nonRefundable)} 元</b>。原货的开封权、加装权和结算项尚无实证。</p>
    </section>
  </>
}
