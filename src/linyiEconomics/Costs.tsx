import {useState} from 'react'
import {money,plus,int,hrs,type Data,type Account} from './data'
import {Mark,Pick,Save,Stat,Title,Line,Table} from './common'

export function Costs({f}:{f:Data}){
  const [time,setTime]=useState('all'),[pay,setPay]=useState('salary'),[base,setBase]=useState('topup')
  const {ext,local,delta,strata,attribution}=f.book
  const original=time==='all'&&pay==='salary'&&base==='topup'
  const items=[
    ['备妥等候','readyWait'],['材料与装具','packing'],['委托购位','price'],['班次补差',base],
    ['到场等卸','preWait'],[pay==='salary'?'排班工资':'直接人秒',pay],['交接后等待','postWait'],['交接费','transfer']
  ]
  const amount=(a:Account,k:string)=>k.endsWith('Wait')&&(time==='none'||time==='exclude'&&k==='postWait')?0:a[k]
  const sum=(a:Account)=>items.reduce((n,[,k])=>n+amount(a,k),0)
  const gap=sum(local)-sum(ext)
  const sorted=items.map(([t,k])=>({t,k,v:amount(delta,k)})).sort((a,b)=>b.v-a.v)
  const w=sorted.filter(c=>c.k.endsWith('Wait')).reduce((n,v)=>n+v.v,0)
  const reset=()=>{setTime('all');setBase('topup');setPay('salary')}
  const delays=f.relief.delays
  return <>
    <div className="tools">
      <Pick id="wait" label="货物等待" value={time} set={setTime} options={[['all','三段均计费'],['exclude','交接后免计'],['none','只报时长']]}/>
      <Pick id="base" label="每班车等预算" value={base} set={setBase} options={[['topup','120 元'],['topup60','60 元'],['topup0','0 元']]}/>
      <Pick id="pay" label="始发用工" value={pay} set={setPay} options={[['salary','排班工资'],['paidS','按直接人秒']]}/>
      <button className="ghost" id="reset" disabled={original} onClick={reset}><Mark n={5}/>恢复原账</button>
      <Save f={f} n="06" label="18 种口径"/>
    </div>
    <div className="stats" aria-live="polite">
      <Stat label="直接委托结余 · 元" value={money(ext.net-sum(ext))} hint={'总支出 '+money(sum(ext))} id="ext"/>
      <Stat label="制备后退回委托结余 · 元" value={money(local.net-sum(local))} hint={'总支出 '+money(sum(local))} kind={local.net<sum(local)?'debit':''} id="local"/>
      <Stat label="制备退回多支出 · 元" value={money(gap)} kind="focus" id="diff" hint={original?'原模型的同收入比较':'已切换核算口径，作业时刻不变'}/>
    </div>
    <div className="columns">
      <section>
        <Title side={<Save f={f} n="05" label="原始对照"/>}>新增费用分布</Title>
        <p className="quiet">同一批 {int(ext.n)} 票，净运费均为 {money(ext.net)} 元。条长按当前最大增支项显示。</p>
        <div className="bars">{sorted.map(({t,k,v})=><div className="band" key={k}>
          <span>{t}</span><div className="track"><div className={k.endsWith('Wait')?'bar amber':'bar'} style={{width:100*v/sorted[0].v+'%'}}/></div>
          <b>{money(v)}</b></div>)}</div>
        <div className="sum"><span>货物等待合计增支</span><strong id="waitDiff">{money(w)} 元</strong></div>
      </section>
      <section>
        <Title>哪些货被耽搁了</Title>
        <p className="quiet">有 {int(delays.n)} 票先按自组整车的要求打包、加固、等车，最后仍交回委托。它们都比直接委托晚走。</p>
        <div className="em"><strong>{hrs(delays.sumS/delays.n)}</strong><span>每票平均晚离场</span></div>
        <Line name="一半的票至少晚走" value={hrs(delays.p50)}/>
        <Line name="晚离场时差的第 90 百分位" value={hrs(delays.p90)}/>
        <Line name="其余票中发车更晚 / 更早" value={int(strata.others.slower)+' / '+int(strata.others.faster)}/>
        <Line name="原班次数变化" value={'+'+int(delta.buses)+' 班'}/>
        <Line name="承运方保底生效班数" value={int(ext.binding)+' → '+int(local.binding)}/>
        <p className="note">补差只补购位款未覆盖的部分。上方切换会重新计算补差。此处班数沿用原账 120 元口径。</p>
      </section>
    </div>
    <section><Title>购位费为什么上升</Title>
      <div className="split"><div>
      <p>装具让 3,697 票合计增加 {(strata.prepared.extraG/1e6).toFixed(4)} 吨和 {(strata.prepared.extraV/1e9).toFixed(2)} 立方米。逐票按重量和折算体积取大值，体积影响更大。</p>
      <p className="quiet">将改重量和改体积的两种计算顺序取平均，表中保留半分精度。两项之和等于购位增支。</p></div>
      <div><Line name="皮重引起" value={(attribution.grams2/200).toFixed(3)+' 元'}/><Line name="外廓增加引起" value={(attribution.cube2/200).toFixed(3)+' 元'}/>
      <Line name="购位费增加" value={money(delta.price)+' 元'}/></div></div>
    </section>
    <section><Title>把等待费用还原到票</Title>
      <Table id="waitTable" head={['原账范围','到场等卸','备妥等候','交接后','三段合计']} rows={['prepared','others','all'].map((k,i)=>{
        const a=strata[k]
        return [['已制备','其余票','全体'][i],plus(a.preWait),plus(a.readyWait),plus(a.postWait),plus(a.preWait+a.readyWait+a.postWait)]
      })}/>
      <p className="quiet">入库扫描完成起 48 小时内离场为准时。两组在该开发流都没有超时，等待仍占用时间。真实收费责任尚未确认。</p>
    </section>
  </>
}
