import {useState} from 'react'
import {type Arm,type Trip,type Study,type Side,amount,qty,pct} from './model'
import {type Input,initial,proxies,target,priceName,basisName,evaluate,tally,purchase,priceValue,other} from './settle'

function Choices({values,selected,set,label}:{values:[string,string][];selected:string;set:(v:string)=>void;label:string}){
  return <div className="sv-choices" role="group" aria-label={label}>{values.map(([id,v])=>
    <button key={id} data-choice={id} aria-pressed={id===selected} onClick={()=>set(id)}>{v}</button>)}</div>
}

function Card({label,value,alert=false}:{label:string;value:string;alert?:boolean}){
  return <div className={alert?'sv-alert':''}><small>{label}</small><b>{value}</b></div>
}

function Payment({v,x}:{v:Trip;x:Input}) {
  const r=evaluate(v,x),o=r.operator,g=r.guest
  const [raw,set]=useState(String(r.start/100))
  const p=priceValue(raw),eligible=p!=null&&r.cap>=p&&p>=r.start
  if(!g)return <div className="sv-note" data-payment="none">只有 {r.owner} 组货源，由该方独占整车。无舱位转账，经营方的运费差额是 {amount(r.inc-x.price)}。</div>
  return <div className="sv-payment" data-payment={r.feasible?'possible':'impossible'}>
    <div className="sv-pay-head"><b>{other(r.owner)} 向 {r.owner} 支付的舱位费</b>
     <span className={'sv-tag '+(r.feasible?'':'warn')}>{r.feasible?'存在协商区间':'没有可行交集'}</span></div>
    <div className="sv-metrics">
      <Card label="经营方最低收取" value={amount(r.start)}/><Card label="采购方最多支付" value={r.cap>=0?amount(r.cap):'免费仍不够'}/>
      <Card label="可协商宽度" value={r.feasible?amount(r.cap-r.start):'—'}/>
    </div>
    <p className="sv-sub">经营方要达到 3,000 元毛利，并覆盖自身人时。采购方支付后也须有正贡献。金额按整数分核算，每方至少留下 0.01 元贡献。</p>
    <label className="sv-input">试算舱位费（元）
      <input type="text" inputMode="decimal" data-try-payment value={raw} onChange={e=>set(e.target.value)} aria-invalid={p==null}/>
      <button className="sv-secondary" onClick={()=>set(String(r.start/100))}>取经营方下限</button>
      <button className="sv-secondary" disabled={r.cap<0} onClick={()=>set(String(r.cap/100))}>取采购方上限</button>
    </label>
    {p==null?<p role="alert" className="sv-warn">请输入非负金额，至多两位小数。</p>:
      <div className="sv-payout" aria-live="polite" data-payment-pass={eligible}>
        <div><span>经营人 {r.owner} 运费差额</span><b>{amount(r.inc+p-x.price)}</b></div>
        <div><span>经营人 {r.owner} 扣人时后</span><b>{amount(r.inc+p-x.price-o.costFen)}</b></div>
        <div><span>采购人 {other(r.owner)} 扣人时后</span><b>{amount(r.second-p-g.costFen)}</b></div>
        <div><span>两方合计贡献</span><b>{amount(r.combined)}</b></div>
        <p>{eligible?'该付款额满足账面条件':'该付款额未满足账面条件'}。内部收付相抵，合计不随转账而变化。</p>
      </div>}
  </div>
}

export function Balance({study,arm,trip:v,choose,truck,config:x,configure,sample}:{
  study:Study;arm:Arm;trip:Trip;choose:(id:string)=>void;truck:()=>void;config:Input;configure:(x:Input)=>void;sample:()=>void
}) {
  const [price,update]=useState(String(x.price/100))
  const [tab,change]=useState('internal')
  const [show,filter]=useState('all')
  const r=evaluate(v,x),s=tally(arm,x)
  const selected=Object.entries(study.quotes).find(([,k])=>k===x.price)
  function apply(price:number) {configure({...x,price});update(String(price/100))}
  function priceInput(value:string) {update(value);const val=priceValue(value);if(val!==null)configure({...x,price:val})}
  const amounts=purchase(v,x,study.vehicle)
  const prepaid=s.all.map(q=>({...q,shares:purchase(q.v,x,study.vehicle)}))
  const choices=s.all.filter(q=>show==='all'||(show==='positive'?q.feasible:show==='mixed'?q.v.mixed:q.joint))
  const totalHours=qty(arm.summary.staffS/3600,2)
  const visible=choices.some(q=>q.v.id===v.id)
  const example=x.price===study.quotes.low&&x.mode==='freightFen'
  return <div className="sv-stack" data-account={v.id}>
    <section className="panel sv-pad">
      <header className="sv-card-head"><h2>固定车单，切换结算条件</h2>
        <div className="sv-links"><button className="sv-link" data-example onClick={sample}>查看低价边界例</button>
          <button className="sv-secondary" data-reset onClick={()=>{configure(initial);update(String(initial.price/100));change('internal');filter('all')}}>恢复主核算</button></div></header>
      <div className="sv-formrow">
        <div><small>票侧收入</small><Choices label="票侧收入" selected={x.mode} values={proxies.map(o=>[o.key,o.title])}
          set={q=>configure({...x,mode:q as Input['mode']})}/></div>
        <div><small>混合车经营人</small><Choices label="经营人" selected={x.owner} values={[['A','A 经营'],['B','B 经营']]}
          set={q=>configure({...x,owner:q as Side})}/></div>
        <div><small>整车价格参照</small><Choices label="车费边界" selected={selected?.[0]??''} values={Object.keys(study.quotes).map(q=>[q,priceName[q]])}
          set={q=>apply(study.quotes[q])}/></div>
        <label className="sv-text"><small>每车报价（元）</small><input type="text" inputMode="decimal" data-price value={price}
          aria-invalid={priceValue(price)===null} onChange={e=>priceInput(e.target.value)}/></label>
      </div>
      {priceValue(price)===null&&<p className="sv-warn" role="alert">报价须为非负金额，至多两位小数。下方保留上次有效报价 {amount(x.price)}。</p>}
      <p className="sv-sub">A 表示登记两端与历史批次同名的研究票，B 为其余票。两组仅模拟货权。车费参照来自研究日零时前已发且有价的 27 批，未确认当时可用。{example?'最低价属于其他车型，合计运费也可能含前后端费用，仅展示条件边界。':''}</p>
    </section>
    <div className="sv-pair sv-finpair">
      <section className="panel sv-pad">
        <header className="sv-card-head"><h2>逐车账本</h2><button className="sv-link" onClick={truck}>看货位与装车 →</button></header>
        <div className="sv-fields">
          <select aria-label="车辆范围" data-shared value={show} onChange={e=>{const val=e.target.value;filter(val)
            const first=s.all.find(q=>val==='all'||(val==='positive'?q.feasible:val==='mixed'?q.v.mixed:q.joint))
            if(first)choose(first.v.id)}}>
            <option value="all">全部 {s.all.length} 趟</option><option value="mixed">混合车 {arm.summary.mixed} 趟</option>
            <option value="positive">经营通过 {s.funded.length} 趟</option><option value="joint">联合通过 {s.joint.length} 趟</option>
          </select>
          <select aria-label="账本车次" data-ledger-select disabled={!choices.length} value={visible?v.id:''} onChange={e=>choose(e.target.value)}>
            {!visible&&<option value="" disabled>当前筛选外，另选车次</option>}
            {choices.map(q=><option value={q.v.id} key={q.v.id}>{q.v.id} · {q.v.stop} · {q.v.orders.length} 票</option>)}</select>
        </div>
        {!visible&&<p className="sv-warn">筛选与当前车辆不匹配。下方仍展示 {v.id} 档案。<button className="sv-link" onClick={()=>filter('all')}>查看全部</button></p>}
        <div className="sv-links sv-lead"><b>{v.id} · {v.mixed?'两组同车':r.owner+' 组独占'}</b>
          <span className={'sv-tag '+(v.projection.centered?'':'warn')}>{v.projection.centered?'投影通过':'投影越界'}</span>
          <span className={'sv-tag '+(v.timeS?'':'warn')}>{v.timeS?'全车按时':'同车有迟到'}</span>
          <span className={'sv-tag '+(r.feasible?'':'warn')}>{r.feasible?'经营可协商':'经营未过'}</span></div>
        <div className="sv-scroll">
          <table className="sv-table"><thead><tr>{['货源','票数','申报方数','运费代理','含共摊人时费'].map(k=><th key={k}>{k}</th>)}</tr></thead>
          <tbody>{(['A','B'] as const).map(k=>{const a=v.account[k];return a&&<tr key={k}>
            <td>{k} · {k===r.owner?'经营人':'采购人'}</td><td>{a.n}</td><td>{qty(a.declaredMm3/1e9,3)}</td>
            <td>{amount(a[x.mode])}</td><td title={'共同作业分摊 '+a.allocatedS+' 人秒'}>{amount(a.costFen)}</td></tr>})}</tbody></table>
        </div>
        <div className="sv-metrics">
          <Card label="车辆合计贡献" value={amount(r.combined)} alert={r.combined<=0}/>
          <Card label="可承受最高车费" value={r.maxPrice==null?'免费仍不够':amount(r.maxPrice)}/>
          <Card label="还缺外部收入" value={amount(r.shortfall)} alert={r.shortfall>0}/>
        </div>
        <Payment key={[v.id,x.mode,x.owner,x.price].join('/')} v={v} x={x}/>
      </section>
      <section className="panel sv-pad">
        <header className="sv-card-head"><h2>本批全程收支</h2><span>{arm.name}</span></header>
        <p className="sv-sub">统计当天入样货物直至清场的跨日业务。合并两组，每票收入只记一次，移交收入留在账外。</p>
        <div className="sv-receipt">
          {([['发运票收入',s.income],['车辆费用',-x.price*s.all.length],['已发运人时',-arm.summary.staffS+arm.summary.unshippedS],
            ['未发运人时',-arm.summary.unshippedS],['已列项目余额',s.total]] as [string,number][]).map(([a,b])=>
            <div key={a}><span>{a}</span><b>{amount(b)}</b></div>)}
        </div>
        <p className="sv-sub">工时单价假设为 36 元/人时，计 {totalHours} 人时。未计设备折旧、装具回收、外部处置、货损和超时罚款。实际单车毛利未知。</p>
        <div className="sv-note" data-result-trips={s.joint.length}>
          {s.funded.length} / {s.all.length} 趟车有账面可行区间。加上投影与扫描时效后，{s.joint.length} 趟、{s.jointBills} 票联合通过。
          若不改变车单和成本，全部车次满足经营条件还需至少 {amount(s.need)}。
        </div>
        <p className="sv-sub">毛利目标按每车 {amount(target)} 计算。收入缺口允许按缺口方分别补足，不能用其他车辆的正贡献抵消。</p>
      </section>
    </div>
    <section className="panel sv-pad">
      <header className="sv-card-head"><h2>如果只向外部承运方购买舱位</h2>
        <Choices label="采购视角" selected={tab} values={[['internal','单车试算'],['group','全部车辆']]} set={change}/></header>
      <p className="sv-sub">另设采购情景，同车货源合为一个采购方。用整车费加目标毛利按单项占比分摊，不同计价基准互不叠加。其余舱位能否出售、能否装入、承运人实际成本均未知。</p>
      <div className="sv-scroll"><table className="sv-table">
        <thead><tr>{(tab==='internal'?['计价基准',v.id+' 占比','试算舱位费','采购方贡献','承运方仍需收入']:['计价基准','买方为正车次','涉及票数','再筛投影与时效','涉及票数']).map((label,i)=><th key={i}>{label}</th>)}</tr></thead>
        <tbody>{Object.entries(basisName).map(([key,label])=>{
          const cost=amounts[key],pos=prepaid.filter(q=>q.buyerMax!==null&&q.buyerMax>=q.shares[key])
          const joint=pos.filter(q=>q.v.projection.centered&&q.v.timeS)
          return <tr key={key} data-basis={key}>
            <td>{label}</td>{tab==='internal'?<>
              <td>{pct(cost/(x.price+target))}</td><td>{amount(cost)}</td><td>{amount(r.pool-v.account.staffS-cost)}</td>
              <td>{amount(x.price+target-cost)}</td></>:<>
              <td>{pos.length}</td><td>{pos.reduce((n,q)=>n+q.v.orders.length,0)}</td>
              <td>{joint.length}</td><td>{joint.reduce((n,q)=>n+q.v.orders.length,0)}</td></>}
          </tr>})}</tbody>
      </table></div>
      <p className="sv-sub">{v.id} 的买方报价上限为 {r.buyerMax===null?'零费也无法承担':amount(r.buyerMax)}。表中承运人尚缺金额只计整车费和目标毛利。该试算不计入联合通过。</p>
    </section>
  </div>
}
