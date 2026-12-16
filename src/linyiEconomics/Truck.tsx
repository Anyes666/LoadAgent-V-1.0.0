import {useState} from 'react'
import {type Data,met,money,int,hrs} from './data'
import {Title,Save,Choice,Pick,Line,Table} from './common'

const reasons:Record<string,string>={
  NOT_READY:'到次日 04 时仍有货未齐',ALREADY_STARTED:'原班已开始交接',LATE:'预计发车超过 48 小时',
  MASS:'含具重量超过额载',CUBE:'含具容积超过车厢容积',SPAN:'整组按单列摆放时超长',GEOMETRY:'固定摆放或重心未通过'
}

export function Truck({f}:{f:Data}){
  const [idx,select]=useState(4),[id,group]=useState(f.fleet[4].best),[percent,set]=useState(100)
  const truck=f.fleet[idx],x=f.batches[id-1],valid=x.states[idx]==='OK'
  const change=(i:number)=>{select(i);group(f.fleet[i].best)}
  const days=f.batches.filter(z=>z.day===x.day)
  const refund=Math.floor(x.refunded*percent/100)
  const fair=valid?refund+x.avoided-x.ownChange:0
  const saving=fair-truck.fee
  const gap=valid?Math.max(0,truck.fee-x.avoided+x.ownChange+1):0
  return <>
    <div className="tools">
      <Choice id="fleet" label="车型" value={idx} set={change} items={f.fleet.map(t=>met(t.length))}/>
      <Pick label="到货日" id="day" value={String(x.day)} options={Array.from({length:30},(_,i)=>[String(i+1),'第 '+(i+1)+' 天'])} set={day=>group(f.batches.find(t=>t.day===Number(day))!.id)}/>
      <Pick label="目的点与组号" id="point" value={String(id)} options={days.map(t=>[String(t.id),t.point+'  ·  #'+t.id])} set={k=>group(Number(k))}/>
      <button className="ghost" onClick={()=>{group(truck.best);set(100)}} id="best">查看差额最小组</button>
      <Save f={f} n="11" label="逐组核账"/>
    </div>
    <div className="ticket"><span>{met(truck.length)}合同车　/　{truck.kg/1000} 吨　/　{truck.volume} m³</span>
      <span>固定报价 <b>{money(truck.fee)} 元</b></span>
      <span>640 组中 {truck.valid} 组通过初检</span></div>
    <div className="columns">
      <section>
        <Title side={<span className="chip">{id===truck.best?'全退时差额最小组':'第 '+id+' 组'}</span>}>改发一辆整车</Title>
        <p className="quiet">同日同点的已制备货物全部一起走。假定有车有月台，固定原班其他票与工资。每次只改这一组。</p>
        <Line name={x.point+' · '+x.tickets+' 票'} value={'净额 '+money(x.net)+' 元'}/>
        <Line name="含具载重 / 占容" value={(x.g/1e6).toFixed(3)+' t / '+(x.v/1e9).toFixed(3)+' m³'}/>
        <Line name="含间隔所需单列长度 / 可用" value={(x.span/1000).toFixed(2)+' / '+((truck.length-300)/1000).toFixed(2)+' m'}/>
        <div className="loadline" aria-hidden="true"><div className={x.span>truck.length-300?'excess':''} style={{width:Math.min(100,x.span/(truck.length-300)*100)+'%'}}/></div>
        <Line name="涉及原班 / 能撤空" value={x.bills+' / '+x.empty+' 班'}/>
        <Line name="购位款 / 整班重结最多可退" value={money(x.purchase)+' / '+money(x.refunded)+' 元'}/>
        <label className="range"><span>原班实退比例 <b>{percent}%</b></span>
        <input aria-label="实退比例" disabled={!valid} type="range" id="refund" min="0" max="100" step="1" value={percent} onChange={e=>set(Number(e.target.value))}/></label>
        <p className="quiet">退款以原班整体重算可省金额为上限，按分向下取整。实际退款条款未知。</p>
      </section>
      <section aria-live="polite">
        {valid?<><Title>交回委托与自组整车的差额</Title>
          <div className="em minus"><strong id="extra">{money(Math.abs(saving))} 元</strong><span>{saving<0?'改发整车多支出':saving>0?'改发整车少支出':'两者持平'}</span></div>
          <Line name="可退原班费用" id="actual" value={money(refund)}/>
          <Line name="省掉原交接与两段货等" value={money(x.avoided)}/>
          <Line name="扣除整车新增作业及等待" value={money(x.ownChange)}/>
          <Line name="能与委托持平的整车价" id="capFee" value={fair<0?'零车费仍不够':money(fair)}/>
          <Line name="以当前车费省一分钱需退款" value={money(gap)}/>
          <Line name="净运费减整车费" value={money(x.net-truck.fee)}/>
          <Line name="再扣直接作业后的金额" value={money(x.net-truck.fee-x.workAudit)}/>
          <p className="note">平均每票{(x.deltaTime<0?'早走 ':x.deltaTime>0?'晚走 ':'时间不变 ')+hrs(Math.abs(x.deltaTime)/x.tickets)}。逐车金额假设没有额外历史扣费，实际登记毛利未知。</p>
        </>:<><Title>这组货先停在检查环节</Title><div className="block" id="blocked">{reasons[x.states[idx]]}</div>
          <p>保留全组 {x.tickets} 票，原班照常履约。该组合不计节省金额，也不会把超限货物拆给其他车。</p>
          <button className="ghost" id="resetBlocked" onClick={()=>group(truck.best)}>回到通过检查的示例</button></>}
      </section>
    </div>
    <section>
      <Title side={<Save f={f} n="09" label="运价分界"/>}>只看运价，需要多少货</Title>
      <p>每票取重量吨和体积除以 3.2 的较大值，再相加得到计费吨。按每计费吨约 229.06 元估算，等价点仅比较购位款与整车费。</p>
      <Table id="rates" head={['合同车型','整车费','等价计费吨','单层计费吨上界','单层购位上界','距整车费还差']} rows={f.fleet.map(t=>[
        met(t.length),money(t.fee),Number(t.threshold).toFixed(3),Number(t.maxQ).toFixed(3),money(t.upper),money(t.fee-t.upper)])}/>
      <p className="quiet">单层上界允许 197 个严格模板任意重复，只按含具底面积限制。等价吨按连续价格计算，实际逐票取整。以上均不构成装车方案。</p>
    </section>
    <section><Title>为什么不能把每票退款相加</Title>
      <div className="split">{f.refund.map(t=><div key={t.bus}><h3>原班 {t.bus} · 共 {int(t.count)} 票</h3>
        <p>分开撤，分别省 {money(t.solo[0])} 和 {money(t.solo[1])} 元。按整班合撤可省 <b>{money(t.combined)} 元</b>。</p>
        <p className="quiet">{t.count===2?'整班撤空，假设能退回整班固定费用。':'剩余货物仍要承担班次最低费用。'}</p></div>)}</div>
    </section>
  </>
}
