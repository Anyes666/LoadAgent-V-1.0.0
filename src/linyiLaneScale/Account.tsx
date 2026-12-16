import {cash,fmt,type Data} from './data'
import {Metric,Note,RouteSelect,Save} from './Common'

export function Account({f,code,route}:{f:Data,code:string,route:(s:string)=>void}){
 const t=f.ledger.totals, offer=t.quote, src=f.ledger.lane[code], x=f.finance.byLane[code]
 const minus=src.preSalaryContributionFen<0
 const costs:[string,number][]=[['逐票购位',src.slotFen],['整班补差',src.topupFen],['交接费',src.transferFen],['等待费',src.waitingFen]]
 const revenue=src.revenueFen
 const scale=Math.max(revenue,costs.reduce((n,q)=>n+q[1],0))
 return <>
 <section className="panel major">
  <div className="row"><h2>全仓 30 天账本 <span>全部本地货委托承运</span></h2><Save f={f} no={10} label="下载购位账"/></div>
  <div className="metrics">
   <Metric title="净运费 · 元" val={cash(t.revenueFen)} note={fmt(t.localTickets,0)+' 票 · '+fmt(t.buses,0)+' 个委托班'}/>
   <Metric title="工资前贡献 · 元" val={cash(t.preSalaryContributionFen)} note="已扣购位、补差、交接、等待"/>
   <Metric title="模拟结余 · 元" id="profit" val={cash(t.profitFen)} note={'统一扣工资 '+cash(t.salaryFen)+' 元'} tone="teal"/>
   <Metric title="不亏损的整分上限 · 元 / 计费吨" val={cash(offer.maximumRateFenPerBillableTonne)} note={'再涨 0.01 元时结余 '+cash(offer.netAtNextFen)+' 元'}/>
  </div>
  <Note>逐票按重量吨与体积除以 3.2 两者取高计价。冻结班单后，每班按明细合计和最低结算取高。
   固定配额仍缺 {t.fixedShort} 班，涉及 {t.fixedTickets} 票。全量履约依赖未获证实的同类运力调剂。</Note>
 </section>
 <div className="columns">
  <section className="panel">
   <div className="row"><h2>各线路工资前贡献</h2><span>点击线路核对 · 元</span></div>
   <div className="comparison">
    {f.network.map(l=>{
     const v=f.ledger.lane[l.code].preSalaryContributionFen
     return <button data-account={l.code} aria-pressed={l.code===code} key={l.code} onClick={()=>route(l.code)}>
      <span>{l.name}</span>
      <i><em style={{width:Math.abs(v)/46000000*74+'%'}} className={v<0?'negative':''}/></i>
      <b className={v<0?'red':''}>{cash(v,true)}</b>
     </button>
    })}
   </div>
  </section>
  <section className="panel">
   <div className="row"><h2>费用拆分</h2><RouteSelect f={f} id="account-route" code={code} set={route}/></div>
   <div className="rail"><div style={{width:revenue/scale*100+'%'}}/><span>净额　{cash(revenue)}</span></div>
   <div className="rail out">{costs.map(([name,v])=><div key={name} style={{width:v/scale*100+'%'}}/>)}</div>
   <dl className="costs">{costs.map(([name,v])=><div key={name}><dt><i/>{name}</dt><dd>−{cash(v)}</dd></div>)}
    <div><dt>工资前贡献</dt><dd id="line-profit" className={minus?'red':'teal'}>{cash(src.preSalaryContributionFen,true)}</dd></div>
   </dl>
   <Note kind={minus?'warm':''}>{minus?'该线尚未覆盖直接支出，平均每票还差 '+cash(x.equivalentMissingPerTicket)+' 元。':
    '该金额可用于覆盖全仓工资与未入账支出。'}
    {x.breakEvenTransfer===null?'即使交接免费，仍有缺口。':'其他项目不变时，每票交接费的保本上限为 '+cash(x.breakEvenTransfer)+' 元。'}</Note>
   <dl className="facts">
    <div><dt>当前运输费率下，单独取消保底</dt><dd>{cash(x.noMinimum,true)}</dd></div>
    <div><dt>单独免去交接后的等待费</dt><dd>{cash(x.noPost,true)}</dd></div>
    <div><dt>工资前保本最高报价 · 元 / 计费吨</dt><dd>{cash(x.quote)}</dd></div>
   </dl>
   <p className="fine">各项均为单独试算，不可叠加。线路承担的共同工资未知。负贡献线路的全部订单仍保留在账内。</p>
   <Save f={f} no={11} label="临界值"/><Save f={f} no={12} label="渠道贡献"/><Save f={f} no={13} label="全网报价"/>
  </section>
 </div></>
}
