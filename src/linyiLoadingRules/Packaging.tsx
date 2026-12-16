import React,{useState} from 'react'
import {cash,change,int,type Data} from './model'
import {Facts,Out,Note,Pick,Table,Readout} from './common'

export function Packaging({f}:{f:Data}){
 const [box,select]=useState('C65'),r=f.books[box],old=f.books.OLD
 const keys:[string,string][]=[['OLD','现有包装'],['C36','36 种原箱'],['C65','65 种原箱']]
 return <>
  <div className="row line"><Pick value={box} onChange={select} id="boxes" options={keys}/><Out f={f} c="02" title="下载包装分账"/></div>
  <Facts items={[['涉及订单',int(r.changed)+' 票','30 天共 41,334 票'],['减少材料费',cash(r.materialSaving),'元 · 剥离附加外包装'],['实际少付购位费',cash(r.cashOnSlot),'元 · 已重算最低结算额'],['合计少支出',<span id="boxGain">{cash(r.gain)}</span>,'元 · 班表工资不变']]}/>
  <div className="split">
   <section className="panel"><h2>购位费有一部分省不下来</h2><p>原班成员和出发时刻不变，逐班核算。明细降价后，低于结算下限的金额会被补回。</p>
   <div className="stepBox">{[['购位明细减少',r.priceDrop],['最低结算补回',r.floorRise],['购位现金节省',r.cashOnSlot]].map(([label,v])=><div key={label}>
      <div className="row"><span>{label}</span><b>{cash(+v)} 元</b></div>
      <div className="meter"><i style={{width:100*(+v)/(r.priceDrop||1)+'%'}}/></div></div>)}</div>
   <p>{r.busesChanged} 班明细变化，其中 {r.absorbed} 班被最低结算额完全抵消。释放 {(r.jobSeconds/3600).toFixed(1)} 人时，保持预约占用和工资。</p>
   </section>
   <section className="panel"><h2>同一批本地订单</h2><p>公司结余 · 元</p>
    <Readout list={[['直接委托',cash(f.sales.profitFen)],['制备后委托',cash(old.profit)],['当前包装方案',<b id="boxProfit">{cash(r.profit)}</b>],['较直接委托',change(r.againstExt)],['购位费不重算时',cash(r.ifNoReprice)]]}/>
    <p>模拟外廓少 {(r.cubeRemovedMm3/1e9).toFixed(2)} m³，皮重少 {(r.grossRemovedG/1000).toFixed(1)} kg。新包装费、破损和加固增支均未知。</p>
   </section>
  </div>
  <Note>原箱假设只涉及单件单具。36 种来自散件，另 29 种来自组合包装。没有证明这些货原来都用托盘，也没有证明可以拆掉原厂防护。原始 13 条托盘线索全部在严格候选之外。</Note>
  <section className="panel"><h2>1,399 票从哪里分流</h2><p>前六类是具备模型配方的 197 票，后五类共 1,202 票保留原处置。每一类的实物批准均未知。</p>
  <Table label="货物处置" head={['类别','原票','件数','重量 kg','体积 m³','建模装具','适用原箱假设']} rows={Object.entries(f.byGate).map(([k,v])=>
    [f.labels[k],v.n,int(v.pieces),int(v.weightG/1000),int(v.declaredMm3/1e9),v.units||'—',k==='L1'&&box!=='OLD'||k==='B1'&&box==='C65'?'本次试算':'—'])}/></section>
 </>
}
