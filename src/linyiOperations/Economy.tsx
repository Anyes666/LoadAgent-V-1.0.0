import {useState} from 'react'
import {type Study,type Arm,type Dict,money,num,pct,hours} from './model'
import {Title,Arrow,Toggle,List} from './ui'

function readFen(raw:string) {
  if(!/^\d{1,7}(?:\.\d{1,2})?$/.test(raw))return null
  const [i,f='']=raw.split('.')
  return Number(i)*100+Number((f+'00').slice(0,2))
}

export function Economy({study,arm,vehicle}:{study:Study;arm:Arm;vehicle:(x:string)=>void}){
  const [quote,input]=useState('')
  const [basis,choose]=useState('合计运费')
  const [order,sort]=useState('按收入从高到低')
  const primary=basis==='合计运费'
  const col=primary?'freightFen':'netFreightFen'
  const room=primary?'grossRoomFen':'netRoomFen'
  const s=arm.summary
  const Q=readFen(quote)
  const history=study.history
  const all=[...arm.trips].sort((a,b)=>order==='按车次'?a.id.localeCompare(b.id):b[col]-a[col])
  const possible=arm.trips.filter(t=>t[room]>=(Q??0)).length
  const bounds=arm.diagnostics.bounds
  const labels:Dict<string>={network:'全网放宽',point:'同交接点',family:'同点同族',mix:'同点有限混装'}
  return <div className="economy">
    <div className="split">
      <section className="panel">
        <Title action={<Toggle options={['合计运费','净运费']} value={basis} onChange={choose} label="归属收入代理"/>}>单车 3,000 元门槛</Title>
        <div className="pad">
          <p className="caption">只归集实际模拟装车的 {s.shipped} 票。未发货物的运费不分给其他车。</p>
          <div className="load-grid"><div><span>{basis}代理</span><b>{money(s.commercial.attached[col])}</b></div>
            <div><span>零车费上界达标</span><b>{primary?s.commercial.grossZeroQuoteCount:s.commercial.netZeroQuoteCount} / {s.trips} 车</b></div>
            <div><span>企业单车毛利</span><b>缺少对应记录</b></div></div>
          <div className="quotation">
            <label>试填统一车费（元 / 车）<input inputMode="decimal" aria-label="统一车费" value={quote} onChange={e=>input(e.target.value)} placeholder="未取得真实报价"/></label>
            <div aria-live="polite">{quote&&Q===null?'请输入非负金额，最多 7 位整数和 2 位小数。':Q===null?'暂不计算模拟毛利。':
              <>按{basis}减车费试算，<b>{possible} / {s.trips}</b> 车达到门槛，合计差额 <b>{money(s.commercial.attached[col]-Q*s.trips)}</b>。</>}</div>
          </div>
          <p className="caption">报价只影响本地试算，切换情景即清空。净运费等于合计扣现返、欠返、送货费、结算外转费，逐票登记可核对。实际收款和收入归属未知。过 48 小时有处罚，金额与算法未知。以上均未计实际工资、设备、耗材、退接和罚款。</p>
        </div>
      </section>
      <section className="panel">
        <Title action={<small className="tag">必要条件</small>}>最少用车与收入上界</Title>
        <div className="pad">
          <div className="scroll"><table className="compact">
            <thead><tr><th>分组</th><th>车次下界</th><th>金额上界¹</th><th>加票数后²</th><th>最低收入缺口</th></tr></thead>
            <tbody>{Object.entries(bounds).map(([k,x])=><tr key={k}><th>{labels[k]}</th><td>{x.minVehicles}</td><td>{x[col].maxAtZero}</td><td>{x[col].ticketCountBound}</td><td>{money(x[col].deficitFen)}</td></tr>)}</tbody>
          </table></div>
          <p className="caption">每车最多 7 个搬运单元，普通托和上层托均占名额。¹ 每组收入除以 3,000 元向下取整。² 每车最多归集 7 票，收入再按高额票数收紧。均按组求和，忽略车费、时窗和外廓等条件，表示达标车次上界。</p>
          <p className="explain">即使允许同点的普通托和袋装笼混装，最大一组{basis}也只有 <b>{money(bounds.mix[col].maxGroupFen)}</b>。需核实同一辆干线车是否还承运样本外货物及其收入归属。</p>
        </div>
      </section>
    </div>
    <section className="panel lower">
      <Title action={<Toggle options={['按收入从高到低','按车次']} value={order} onChange={sort} label="明细排序"/>}>模拟车次明细</Title>
      <div className="scroll prices" tabIndex={0} aria-label="每车收入测算">
        <table><thead><tr><th>车次 / 去向</th><th>车长</th><th>票数</th><th>合计运费</th><th>净运费</th><th>可承受车费上限</th><th>减假设车费</th><th>报表单车毛利</th></tr></thead>
          <tbody>{all.map(x=><tr key={x.id}><th><Arrow onClick={()=>vehicle(x.id)}>{x.id} · {x.stop}</Arrow></th>
            <td>{x.vehicle}</td><td>{x.ticketCount}</td><td>{money(x.freightFen)}</td><td>{money(x.netFreightFen)}</td><td className={x[room]<0?'loss':''}>{money(x[room])}</td>
            <td>{Q==null?'未试算':money(x[col]-Q)}</td><td>未知</td></tr>)}</tbody>
        </table>
      </div>
      <div className="hint">可承受车费上限等于所选代理收入减 3,000 元，负数表示即使车费为零也有缺口。点击车次查看装车顺序。</div>
    </section>
    <div className="split lower"><section className="panel"><Title>人工投入</Title>
      <div className="pad"><List items={[
        ['总服务人时',num(arm.labor.personS/3600,2)],['其中退接或留置',hours(arm.labor.byDisposition.HELD.personS)],
        ['假设时薪',money(study.laborFenH)],['示例服务工资',money(arm.labor.illustrationFen)],
        ['实际工资 / 设备费','未知'],['等待费 / 罚款','未知']
      ]}/><p className="caption">按岗位提供服务的实际仿真秒数折算，不含空闲、班次、加班或设备费用。货等车与车辆在场时间不能相加计费。</p></div></section>
      <section className="panel"><Title>历史登记对照</Title><div className="pad">
        <p>{history.n} 个历史车批中，{history.priced} 批有车费。总运费减车费达到门槛的有 {history.gross.pass_n} 批，运费减车费为 {history.freight.pass_n} 批，按报表单车毛利为 {history.gross.profit_pass_n} 批。</p>
        <p>总运费减车费与报表单车毛利仅 {history.gross.exact} 批金额相同，判定不同占 {pct((history.gross.cross.pass_fail+history.gross.cross.fail_pass)/history.gross.n)}。其中同名候选目的点的 {history.matched.priced} 批可比记录，三种口径达标数依次为 {history.matched.gross.pass_n}、{history.matched.freight.pass_n}、{history.matched.gross.profit_pass_n}。历史车批与模拟车次之间缺少可靠的对应键。</p>
      </div></section>
    </div>
  </div>
}
