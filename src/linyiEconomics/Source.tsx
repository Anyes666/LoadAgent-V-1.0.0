import {useState} from 'react'
import {type Data,int,money} from './data'
import {Choice,Line,Save,Table,Title} from './common'

const names=['全部开发样本','部门在发车表出现','同部门且同目的点','再限单任务批次','再限合同车','与历史 H09 同向']
const kinds=['合计','原箱逐件','组合包装','标准底托','加强底座']
const groups=['严格候选','待实物声明','待确认身份','待确认内容与包装','专家通道','隔离通道']
export function Source({f}:{f:Data}){
  const [sel,toggle]=useState(0)
  const rows=f.source.ladder.map(q=>sel?q.strict:q.total)
  const max=rows[0].tickets
  const single=f.prep.loose[0]
  const waiver=f.relief.variants.find(x=>x.group==='loose_one'&&x.stages==='repack')!
  return <>
    <div className="columns">
      <section>
        <Title side={<Choice label="货源筛选范围" id="auth" value={sel} set={toggle} items={['全部','严格候选']}/>}>能在哪些档案里找到对应关系</Title>
        <div className="bars evidence">{rows.map((q,i)=><div className="band" key={i}>
          <span>{names[i]}</span><div className="track"><div className="bar" style={{width:100*q.tickets/max+'%'}}/></div>
          <b data-scope={i}>{int(q.tickets)} 票</b></div>)}</div>
        <p className="note">改配权限未知 {int(rows[0].unknown)} 票。单任务合同方向只涉及 {f.source.contractDays} 个发车日。匹配历史部门和网点，不能证明这些货在同仓或企业有权改配。</p>
        <Save f={f} n="01" label="证据层级"/>
      </section>
      <section>
        <Title>1,399 票分别缺什么</Title>
        {f.source.groups.map((r,i)=><Line key={i} name={groups[i]} value={r.tickets+' 票'}/>)}
        <p className="quiet">前四项合计 640 票。补证情景仅用于计算容量和费用边界。另 759 票继续保留在全公司账中。</p>
        <p className="quiet">开发票净额已经扣过结算外转费。356 票有该项记录，与模拟购位可能重合的金额最多 {money(f.source.ladder[0].total.overlap)} 元，暂不加回收入。</p>
      </section>
    </div>
    <section>
      <Title>哪些作业消耗了运费</Title>
      <p>只对严格候选 197 个模板各计一次。最低作业负担包括材料、始发共同工时、制备、两端装卸、货等车和停时，尚未扣整车及每车固定作业费。</p>
      <Table id="materials" head={['包装类型','票','具','净运费','材料','增量制备人工','最低变动负担','负担不低于净额的票']} rows={
        f.prep.categories.map((q,i)=>[kinds[i],q.tickets,q.units,money(q.net),money(q.packing),money(q.extra),money(q.total),q.atRisk])}/>
      <p className="note">{single.tickets} 张单件原箱票净额 {money(single.net)} 元，最低变动负担 {money(single.total)} 元。即使免掉材料与复包人工，仍有 {waiver.remaining} 票负担不低于净额。实物检查与固定要求继续保留。</p>
    </section>
  </>
}
