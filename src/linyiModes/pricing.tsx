import React,{useState,useMemo} from 'react'
import {Arm,Data,Table,yuan,number as fmt,signed} from './schema'
import {Contract} from './contract'

const rounds=['按量结算','逐班补差','统一最低收费']
const choices:Record<string,string>={'single.q25':'单任务低位','single.q50':'原单任务中位','single.q75':'单任务高位','legacy.q50':'旧表中位','all.q50':'近期全样本','single.carrier.q50':'含目标压力价','special25':'专项隔离加价 25%'}
function price(u:number,q:number){
 const base=16000000000n
 return Number((BigInt(u)*BigInt(q)+base/2n)/base)
}
function total(table:Table,change:number|null,rule:number,floor:number){
 const costs=new Map<number,number>()
 const cached=new Map<number,number>()
 let paid=0,losses=0,needed=0,min=0
 for(const t of table.t)if(t[13]!=null){
  const u=t[24]
  let amount=t[15]
  if(change!=null){
   if(!cached.has(u))cached.set(u,price(u,change))
   amount=cached.get(u)!
  }
  costs.set(t[13],(costs.get(t[13])??0)+amount)
  paid+=amount
 }
 let prior=0
 const gaps:number[]=[]
 for(const v of table.b){
  const value=costs.get(v[0])!
  const add=rule===0?0:Math.max(0,(rule===1?v[1]:floor)-value)
  const gain=value+add-v[1]
  const gap=Math.max(0,300000-gain)
  gaps.push(gap)
  prior+=gap
  min+=add
  if(gain<0){losses++;needed-=gain}
 }
 return {paid,min,needed,losses,prior,gaps}
}
export function Pricing({data,a,table}:{data:Data,a:Arm,table:Table}){
 const [q,setQ]=useState<number|null>(null)
 const [wide,setWide]=useState(false)
 const [how,setHow]=useState(1),[all,setAll]=useState(false)
 const [floor,setFloor]=useState(a.risk?.fixedMinimum.sellerMinimum??0)
 const [cut,setCut]=useState(0)
 const [revision,renew]=useState(0)
 const figures=useMemo(()=>total(table,q,how,floor),[q,how,table,floor])
 const f=a.c.account
 if(!f||!a.risk)return <div className="panel"><h2>没有可定价班次</h2><p>本次未触发整车。请选择有委托运输的模式。</p></div>
 const anchor=data.rate[0]/data.rate[1]
 const salary=all?f.fullRoster-f.salary:0
 const balance=a.c.total.net-f.fixed-figures.paid-figures.min-salary-Math.round(a.c.total.net*cut/10000)
 const reset=()=>{setQ(null);setWide(false);setAll(false);setCut(0);setHow(1);setFloor(a.risk!.fixedMinimum.sellerMinimum);renew(x=>x+1)}
 const chk=a.risk.fixedMinimum
 const vendor=a.quote?.alreadyMeets.seller_min_rate_fen
 const ceiling=Math.max(40000,(a.quote?.alreadyMeets.buyer_max_rate_fen??0)+1,(a.quote?.protectedGrid?.maxRate??0)+1)
 return <div className="pricing">
  <div className="grid"><section className="panel">
   <div className="paneltitle"><h2>采购条款</h2><button className="link" onClick={reset}>还原原账</button></div>
   <p className="blurb">保持 {fmt(a.c.n)} 票订单与 {fmt(a.c.used)} 个已用班次不变。改价只重算收支，未发票没有收入。</p>
   <div className="segments choices3">{rounds.map((s,i)=><button key={i} onClick={()=>setHow(i)} aria-pressed={how===i}>{s}</button>)}</div>
   <label>每计费吨价格 <b data-testid="rate">{q==null?fmt(anchor/100,4)+' 元 · 原比例':yuan(q)+' 元'}</b>
    <input aria-label="每计费吨价格" type="range" min={0} max={wide?Math.max(ceiling,(vendor??0)+1):ceiling} step={1} value={q??Math.round(anchor)} onChange={e=>setQ(+e.target.value)}/></label>
   {how===2&&<label>每班最低收费 <b>{yuan(floor)} 元</b><input type="range" aria-label="每班最低收费" min={0} max={Math.max(40000,chk.sellerMinimum,(chk.buyerMaximum??0)+1)} step={1} value={floor} onChange={e=>setFloor(+e.target.value)}/></label>}
   <label>应收折损 <b>{fmt(cut/100,2)}%</b><input type="range" aria-label="应收折损" min={0} max={1000} value={cut} step={1} onChange={e=>setCut(+e.target.value)}/></label>
   <label className="toggle"><input type="checkbox" checked={all} onChange={e=>setAll(e.target.checked)}/>全部 29 个岗位同时排班　<span>增加 {yuan(f.fullRoster-f.salary)} 元</span></label>
   <p className="small">计费吨取订位吨数与方数 × 5/16 的较大者。原比例保留全精度，调整后以分为步长，每票四舍五入到分。</p>
  </section>
  <section className="panel result"><div className="paneltitle"><h2>买方试算结余</h2><span className="pill neutral">当前假设</span></div>
   <strong data-testid="balance" className={'big '+signed(balance)}>{yuan(balance)}<small> 元</small></strong>
   <dl><dt>按量采购</dt><dd>{yuan(figures.paid)} 元</dd><dt>额外支付</dt><dd>{yuan(figures.min)} 元</dd>
    <dt>承运方仍有增量亏损</dt><dd data-testid="losses" className={figures.losses?'neg':''}>{fmt(figures.losses)} 班</dd>
    <dt>仍需补足</dt><dd>{yuan(figures.needed)} 元</dd><dt>原客户合计至少需贡献</dt><dd>{yuan(figures.prior)} 元</dd></dl>
   <p className="small">按每辆车 3,000 元目标逐班反推，不能用盈余班抵亏损班。原有贡献与实际结算未知。</p>
  </section></div>
  {a.scope&&<Contract key={revision} scope={a.scope} gaps={figures.gaps} balance={balance}/>}
  <div className="grid"><section className="panel"><div className="paneltitle"><h2>冻结价格情景</h2><span>均按逐班补差 · 元</span></div>
   <div className="scroll"><table><thead><tr><th>原始条件</th><th>元 / 计费吨</th><th>必要岗位</th><th>全部岗位</th></tr></thead><tbody>
    {Object.entries(a.risk.prices).map(([k,row])=><tr key={k}><td>{choices[k]}</td><td>{k==='special25'?'分类加价':fmt(row.rate[0]/row.rate[1]/100,2)}</td>
    <td className={signed(row.protected)}>{yuan(row.protected)}</td><td className={signed(row.fullStaff)}>{yuan(row.fullStaff)}</td></tr>)}
   </tbody></table></div></section>
   <section className="panel"><h2>原账价格边界</h2><p className="blurb">按净运费全部可结算、仅排必要岗位计算。下列边界不跟随试算变化。</p>
    {a.quote&&<dl><dt>纯按量买方最高吨价</dt><dd>{yuan(a.quote.alreadyMeets.buyer_max_rate_fen)}</dd><dt>纯按量卖方最低吨价</dt><dd>{yuan(a.quote.alreadyMeets.seller_min_rate_fen)}</dd>
    <dt>逐班补差后买方最高吨价</dt><dd>{yuan(a.quote.protectedGrid?.maxRate)}</dd></dl>}
    {vendor!=null&&<button className="link vendor" onClick={()=>{setWide(true);setHow(0);setQ(vendor)}}>代入纯按量卖方最低吨价</button>}
    <p className="blurb">原计费单价不变，统一最低收费{chk.intersects?'可取 '+yuan(chk.sellerMinimum)+' 至 '+yuan(chk.buyerMaximum)+' 元 / 班。':'无双方均可接受的区间。'}</p>
    <p className="small">卖方仅要求每班新增收支不亏。真实合同价、未使用采购权收费和整车毛利仍缺证据。</p>
   </section></div>
 </div>
}
