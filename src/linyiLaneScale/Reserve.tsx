import {SharedRate} from './SharedRate'
import {useState} from 'react'
import {cash,pct,expected,keyEq,type Data} from './data'
import {Note,Select,Save,Metric} from './Common'

const refunds=[0,50,70,100]
export function Reserve({f}:{f:Data}){
 const [retained,hold]=useState(0)
 const [offered,offer]=useState('')
 const [mode,setMode]=useState('SHARED')
 const [refundPct,refund]=useState(100)
 const [noticeLagS,notify]=useState(0)
 const [extraEachEndS,extra]=useState(0)
 const [p,prob]=useState(9000)
 const state={mode,refundPct,noticeLagS,extraEachEndS}
 const row=f.reserved.grid.find(r=>keyEq(state,r))!
 const sim=f.finance.patterns.find(r=>keyEq(state,r))!
 const fail=f.reserved.failure.find(x=>x.refundPct===refundPct&&x.noticeLagS===noticeLagS&&x.mode===mode)!
 const amt=expected(row,p)
 const base=f.parity
 const cashBreak=base.cashCost-retained
 const valid=/^\d{1,7}(\.\d{1,2})?$/.test(offered)
 const change=valid?Math.round(Number(offered)*100)-cashBreak:null
 const delta=amt==null?'—':Math.abs(amt)>0&&Math.abs(amt)<1?(amt>0?'正，低于 1 分':'负，不足 1 分'):cash(amt,true)
 return <>
  <section className="panel major">
   <div className="row"><h2>原有底货值得自运吗 <span>H09 · 二连线</span></h2><Save f={f} no={15} label="下载分界表"/></div>
   <p>同一批 38 票，34.72 吨、95.55 方。按 17.5 米改签，双方同责、我方保留净收入 12,000 元。该底货的改配权与实车装入均未确认。</p>
   <div className="quote">
    <Select id="deduct" name="第三方报价范围" value={retained} act={v=>hold(+v)}
     items={[[0,'全包 · 无另付'],[base.residual,'另付历史差额 '+cash(base.residual)+' 元']]}/>
    <label className="select"><span>假设外包报价 · 元 / 批</span>
     <input id="offer" maxLength={10} inputMode="decimal" placeholder="输入报价试算" value={offered}
     aria-invalid={offered!==''&&!valid} onChange={e=>offer(e.target.value)}/></label>
    <Metric title="外包打平报价 · 元 / 批" val={cash(cashBreak)} id="parity"
     note="高于此价，自运少花钱"/>
    <Metric title="自运相对外包的差额 · 元" id="change" val={cash(change,true)} tone={change===null?'':change>=0?'teal':'red'}
     note={change===null?(offered?'请填非负金额，最多两位小数':'没有企业报价，保留空值'):change===0?'两种方式打平':change>0?'自运少花钱':'自运多花钱'}/>
   </div>
   <Note>模型自运车费 {cash(base.price)} 元，加差额 {cash(base.residual)} 元及其他增支 {cash(base.cashCost-base.price-base.residual)} 元。
   若要求扣作业后留 3,000 元，车费最高 {cash(base.feeMaxWorked)} 元。单次自运给公司贡献 {cash(base.addedCash)} 元。</Note>
  </section>
  <div className="columns risk">
   <section className="panel">
    <h2>已有底货，再加一票呢</h2>
    <p>五次沿用同一批底货，每次提前留一票本地货。对照为底货单发、本地货原班委托。</p>
    <div className="rcontrols">
     <Select name="失败后补购" id="mode" value={mode} act={setMode} items={[[ 'SHARED','后续班剩余舱位'],['SOLO','另付整班保底']]}/>
     <Select name="退款比例" id="refund" value={refundPct} act={v=>refund(+v)} items={refunds.map(k=>[k,k+'%'])}/>
     <Select name="失败通知比叫车晚" id="lag" value={noticeLagS} act={v=>notify(+v)} items={[0,4,24,36].map(k=>[k*3600,k===0?'即时获知':k+' 小时'])}/>
     <Select name="成功时两端各增加" id="extra" value={extraEachEndS} act={v=>extra(+v)} items={[0,90,300].map(k=>[k,k+' 秒'])}/>
    </div>
    <label className="prob"><span>每次预留成功概率 <strong>{pct(p)}</strong></span>
     <input id="prob" type="range" min={0} max={10000} step={1} value={p} onChange={e=>prob(+e.target.value)}/></label>
    <div className="presets">{[5000,8000,9000,9500,10000].map(k=>
     <button key={k} aria-pressed={p===k} onClick={()=>prob(k)}>{k/100}%</button>)}</div>
    <p className="fine">概率是试算输入。五次均由同一历史批次扩展，无法用它们推断现实成功率。退款按每次可退金额向下取分。</p>
   </section>
   <section className="panel">
    <div className="row"><h2>相对原安排的经营变化</h2><span>五次合计 · 元</span></div>
    <div className="pair" aria-live="polite">
     <Metric title="期望增量" val={delta} id="expected" tone={amt==null?'':amt>0?'teal':'red'}
      note={amt==null?'有缺班或超时，不能估计':amt>0?'有条件增益':amt===0?'打平':'有条件减益'}/>
     <Metric title="合计期望为正所需成功率" id="prob-threshold" val={pct(row.strictBps)}
      note={row.failureFen===null?'失败分支不完整':row.strictBps===null?'即使全部成功也无增益':sim.allPositiveBps===null?'无法使每次期望都为正':'逐次均为正需 '+pct(sim.allPositiveBps)}/>
    </div>
    <dl className="facts">
     <div><dt>五次全成功</dt><dd id="all-success">{cash(row.successFen,true)}</dd></div>
     <div><dt>恰有一次失败</dt><dd id="one-fail">{row.oneWorstFen==null?'—':cash(row.oneWorstFen,true)+' 至 '+cash(row.oneBestFen,true)}</dd></div>
     <div><dt>五次全失败</dt><dd id="all-fail">{cash(row.failureFen,true)}</dd></div>
     <div><dt>失败后超时 / 班表内缺班</dt><dd id="missing">{row.late} / {row.missing} 票</dd></div>
    </dl>
    <Note kind={row.failureFen===null?'warm':''}>{mode==='SHARED'?'可补进 '+fail.originalStatic+' 个原班，另有 '+fail.conditionalStatic+' 次依赖调剂。':'另开保底账单不能证明承运人有空车。'}
    {row.failureFen===null?'失败分支涉及超时或缺班，未推定罚款金额。':'仅核静态余量和时钟，实际资源未知。'}</Note>
    <Save f={f} no={16} label="全部敏感性"/><Save f={f} no={19} label="补购明细"/>
   </section>
  </div>
  <SharedRate f={f}/>
 </>
}
