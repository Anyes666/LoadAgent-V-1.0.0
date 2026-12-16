import {useState} from 'react'
import {cash,type Data} from './data'
import {Save,Select,Note} from './Common'

function where(q:number){return Math.min(100,Math.max(0,(q-20500)/60))+'%'}

export function SharedRate({f}:{f:Data}){
 const c=f.joint.conditions
 const [base,choose]=useState(0)
 const [hand,fee]=useState(0)
 const [pool,setPool]=useState('local' as 'local'|'combined')
 const [entry,change]=useState('')
 const x=c.targets.find(t=>t.transfer===hand&&t.retained===base)!
 const floor=x.rate
 const cap=c[pool].maximumRateFenPerBillableTonne
 const pair=x[pool]
 const valid=/^\d{1,6}(\.\d{1,2})?$/.test(entry)
 const price=valid?Math.round(Number(entry)*100):null
 const ok=price!==null&&price>=floor&&price<=cap
 const first=price===null?'':price>=floor?'底货自运确定更省':'底货自运未必更省'
 const second=price===null?'':price<=cap?'所选账本不亏':'所选账本会亏'
 return <section className="panel joined">
  <div className="row"><h2>若第三方按同一单价承运，两个条件能同时满足吗</h2><Save f={f} no={26} label="四种费用口径"/></div>
  <p>单独看底货自运，假设其外包费按 38 票逐票计费，与本地购位共用一个单价。底货外包无额外保底，本地委托仍各班保底。这里不加装，也不沿用上方的整批报价。</p>
  <div className="quote">
   <Select id="leftover" name="底货另付差额" value={base} act={v=>choose(+v)} items={[[0,'无另付'],[53720,'另付 537.20 元']]}/>
   <Select id="handling" name="底货另付交接" value={hand} act={v=>fee(+v)} items={[[0,'已含'],[2000,'每票另付 20 元']]}/>
   <Select id="joint-ledger" name="要求不亏的业务范围" value={pool} act={v=>setPool(v==='local'?'local':'combined')}
    items={[['local','本地全部委托'],['combined','本地委托与底货自运']]}/>
   <label className="select"><span>共用单价 · 元 / 计费吨</span>
    <input id="unit-quote" inputMode="decimal" maxLength={9} value={entry} placeholder="输入单价试算"
     aria-invalid={entry!==''&&!valid} onChange={e=>change(e.target.value)}/></label>
  </div>
  <div className="rates">
   <div className="bands">
    <div className="row"><strong>同重同方各类账单下自运均更省</strong><b id="lower">≥ {cash(floor)}</b></div>
    <div className="band"><i style={{left:where(floor),right:0}}/>{price!==null&&price>=20500&&price<=26500&&<em style={{left:where(price)}}/>}</div>
    <div className="row"><strong>所选账本不亏</strong><b id="upper">≤ {cash(cap)}</b></div>
    <div className="band low"><i style={{left:0,width:where(cap)}}/>{price!==null&&price>=20500&&price<=26500&&<em style={{left:where(price)}}/>}</div>
    <div className="bandaxis">{[205,220,235,250,265].map(v=><span key={v}>{v}</span>)}</div>
   </div>
   <div className="metric">
    <span>同时成立的单价 · 元 / 计费吨</span>
    <b id="common" className={pair?'teal':'red'}>{pair?cash(pair[0])+' 至 '+cash(pair[1]):'无交集'}</b>
    <small>按整分报价。低于自运界限 0.01 元时，至少一种合计重方相同的账单会让自运多花 {cash(-x.counter.ownSaving)} 元。</small>
   </div>
  </div>
  <div aria-live="polite">
   <Note kind={price!=null&&!ok?'warm':''}><span id="trial">{price===null?(entry?'请填非负单价，最多两位小数':'单价待试算'):first+'，'+second}</span>。图示区间为 205 至 265 元。上下界均含等号，仅适用于本节的合计重量、体积与计费假设。实际逐票数据可能让自运在更低单价就省钱。</Note>
  </div>
 </section>
}
