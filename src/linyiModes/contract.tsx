import React,{useMemo,useState} from 'react'
import {Arm,number as fmt,signed,yuan} from './schema'

const geo=[['STOP','同点'],['LINE','同线'],['NET','全网']]
const classes=[['CLASS_SIZE','同类同档'],['CLASS','同类不限档'],['SIZE','同档不限类'],['OPEN','不限类档']]
const cost=(gaps:number[],floor:number)=>gaps.reduce((acc,gap)=>acc+Math.max(0,gap-floor),0)

function minimum(gaps:number[],available:number){
 if(available<=cost(gaps,300000))return null
 let left=-1,right=300000
 while(right-left>1){
  const g=Math.floor((left+right)/2)
  if(available>cost(gaps,g))right=g
  else left=g
 }
 return right
}

type Props={scope:NonNullable<Arm['scope']>,gaps:number[],balance:number}
export function Contract({scope,gaps,balance}:Props){
 const [area,setArea]=useState('STOP_CLASS_SIZE')
 const [base,setBase]=useState(300000)
 const group=scope.groups[area]
 const lower=useMemo(()=>minimum(gaps,balance),[gaps,balance])
 const pay=cost(gaps,base)
 const net=balance-pay
 return <div className="grid contracts">
  <section className="panel">
   <div className="paneltitle"><h2>采购权能否覆盖原班单</h2><span>选择额度范围 · 数字为缺口班次</span></div>
   <div className="entitlements">
    <div aria-hidden="true"/>{classes.map(([key,text])=><span key={key}>{text}</span>)}
    {geo.map(([areaKey,text])=><React.Fragment key={areaKey}>
     <b>{text}</b>{classes.map(([classKey,caption])=>{
      const id=areaKey+'_'+classKey
      const n=scope.groups[id].denied
      return <button data-testid={'scope-'+id} key={id} aria-label={text+' · '+caption+'，缺 '+n+' 班'}
       aria-pressed={id===area} onClick={()=>setArea(id)} className={n?'lacks':'fits'}>{fmt(n)}</button>
     })}
    </React.Fragment>)}
   </div>
   <div className="scope-summary" aria-live="polite"><b data-testid="scope-short">
     {fmt(group.denied)} 班 · {fmt(group.tickets)} 票</b>
    <span>{group.denied?'涉及 '+group.stops+' 个点、'+group.dates+' 个截单日':'额度足额，逐点有车仍待核实'}</span></div>
   <p className="small">每个截单窗与每天同时扣减采购额度。共享额度不改变同一班车的交接点、货类和档位，也不增加可用车辆。沿用原班单全部获接的假设试算收支，缺班对应的票没有从账中删除。</p>
  </section>
  <section className="panel">
   <div className="paneltitle"><h2>再补到每车 3,000 元</h2><span>假设买方承担</span></div>
   <label>原车已有毛利保证额 <b>{yuan(base)} 元</b>
    <input aria-label="原车已有毛利保证额" type="range" min={0} max={300000} value={base} step={1}
      onChange={e=>setBase(+e.target.value)}/></label>
   <div className="threshold"><span>买方结余为正所需保证额</span>
    <b data-testid="scope-floor">{lower==null?'0 至 3,000 元内无解':yuan(lower)+' 元'}</b>
    <button className="link" disabled={lower==null} onClick={()=>{if(lower!=null)setBase(lower)}}>代入临界值</button></div>
   <dl><dt>还需逐班支付</dt><dd>{yuan(pay)} 元</dd>
    <dt>补足后买方结余</dt><dd className={signed(net)} data-testid="scope-balance">{yuan(net)} 元</dd></dl>
   <p className="small">先补足新增成本，再补到整车目标。保证额取 0 至 3,000 元，原车即使超出目标也不抵新增亏损。两种毛利均按保证额计算，新增付款全额计入。闲置权与跨池服务额外费用未扣，原车毛利未知。</p>
  </section>
 </div>
}
