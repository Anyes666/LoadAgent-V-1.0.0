import {useState} from 'react'
import {type Study,type Arm,carrier,clock,delta,hours,num,pct,money,names} from './model'
import {Title,Toggle,Meter,Arrow,List} from './ui'

function Matrix({study,arm,pick}:{study:Study;arm:Arm;pick:(id:string)=>void}) {
  const [sort,set]=useState('扫描起算')
  const base=sort==='扫描起算'?'S':'A'
  return <section className="panel matrix">
    <Title action={<Toggle options={['扫描起算','到场起算']} value={sort} onChange={set} label="切换 48 小时起算时刻"/>}>12 个情景对照</Title>
    <div className="scroll" tabIndex={0} aria-label="十二个情景的发货结果">
      <table><thead><tr><th>情景</th><th>出仓票</th><th className="barhead">48 小时内出仓</th><th>72 小时已发</th><th>车次</th><th>外廓装载率</th></tr></thead>
        <tbody>{Object.values(study.arms).map(({summary:s},i)=>{
          const active=s.id===arm.sc.id
          return <tr key={s.id} className={(active?'chosen ':'')+([1,6,11].includes(i)?'cutline':'')} onClick={()=>pick(s.id)}>
            <th scope="row"><button data-choose={s.id} aria-pressed={active}><i/>{s.name}<small>{s.id}</small></button></th>
            <td>{s.shipped}</td>
            <td><span className="mini-bar"><Meter fraction={s.deadline[base].onTime/Math.max(...Object.values(study.arms).map(x=>x.summary.shipped))}/>{s.deadline[base].onTime}</span></td>
            <td>{s.snapshots[2].shipped}</td><td>{s.trips}</td><td>{pct(s.measures.outerShare,2)}</td>
          </tr>
        })}</tbody>
      </table>
    </div>
    <div className="hint">各行均保留 1,399 票。横条统一按本组最大出仓票数缩放。装载率用含载具、隔板及层梁的外廓总体积除以对应车厢总容积。</div>
  </section>
}

function Contrast({study,arm}:{study:Study;arm:Arm}) {
  const {summary:s,pair}=arm
  if(!pair)return <><h3>旧版复现</h3><p>完整结果及事件时刻与旧版 BASE 一致。旧版有 {num(s.untrackedOverflow||0)} 票进入未限容的溢出区。</p></>
  const b=study.arms[pair.control].summary
  const difference=s.deadline.S.onTime-b.deadline.S.onTime
  const dur=pair.leadDeltaS/pair.common
  const first=Object.entries(pair.stageDeltaS).sort((a,b)=>Math.abs(b[1])-Math.abs(a[1]))[0]
  return <>
    <div className="paired"><span>与「{b.name}」相比</span><b>{delta(difference)}{difference!==0?' 票':''}</b></div>
    <p className="caption">按扫描起算，共同出仓 {pair.common} 票中，{pair.S.gained} 票转为按时，{pair.S.lost} 票转为迟发。{(pair.added+pair.removed)>0&&<>本情景另增 {pair.added} 票、减少 {pair.removed} 票出仓，比较时需区分样本变化。</>}</p>
    <div className="ordinal"><span>提前 <b>{pair.earlier}</b></span><span>不变 <b>{pair.equal}</b></span><span>推迟 <b>{pair.later}</b></span></div>
    <div className="wide-track"><i style={{width:pct(pair.earlier/pair.common)}}/><i style={{width:pct(pair.equal/pair.common)}}/><i style={{flex:1}}/></div>
    <p className="caption">{dur===0?'共同票从到场到离场的平均时长相同。':'共同票从到场到离场平均'+(dur>0?'增加':'减少')+hours(Math.round(Math.abs(dur)))+'。'}
       {first?.[1]!==0&&<>变化最大的环节为「{names[first[0]]}」，合计{first[1]>0?'增加':'减少'} {num(Math.abs(first[1])/3600,1)} 票小时。</>}</p>
  </>
}

function Focus({study,arm,open}:{study:Study;arm:Arm;open:(page:string)=>void}){
  const x=arm.summary
  return <section className="panel emphasis">
    <Title action={<small className="tag">{x.id}</small>}>48 小时的两种口径</Title>
    <div className="pad">
      {(['S','A'] as const).map((k,i)=>{
        const v=x.deadline[k]
        return <div className="dual" key={k}>
          <div><span>{i?'估计到场':'模拟入库扫描'}起算</span><strong>{v.onTime}<small> / {x.n} 票</small></strong></div>
          <div className="deadline"><i style={{width:pct(v.onTime/x.n,4)}}/><i style={{width:pct(v.late/x.n,4)}}/></div>
          <div className="legend"><span>按时 {v.onTime}</span><span>迟发 {v.late}</span><span>未正常发运 {x.uncredited}</span></div>
        </div>
      })}
      <p className="explain">{x.changedByClock>0?<>有 <b>{x.changedByClock} 票</b>因扫描前等待而改变判定。全体从到场到扫描平均用时 {hours(Math.round(x.scanLag.mean))}。</>:'本场景两种起算口径下的按时票数相同。'} 退接不计运输完成。</p>
      <Contrast study={study} arm={arm}/>
      <div className="links"><Arrow onClick={()=>open('warehouse')}>追踪每票等待</Arrow><Arrow onClick={()=>open('ledger')}>核对经营约束</Arrow></div>
    </div>
  </section>
}
function Weight({arm}:{arm:Arm}){
  const x=arm.summary
  const m=arm.diagnostics.mass
  return <section className="panel">
    <Title action={<span className="unit">重量单位为 kg</span>}>载具附重与装载</Title>
    <div className="pad">
      <div className="load-grid">
        {([['登记货重','netG'],['载具皮重','tareG'],['层梁与隔板','mountG']] as const).map(([name,k])=>
          <div key={k}><span>{name}</span><b>{num(x.measures[k]/1000,1)}</b></div>)}
      </div>
      <p className="caption">共 {x.units} 具。{x.aboveNet} 票的假设载具皮重高于登记货重，箱内固定、急刹稳定性和载具强度未实测。</p>
      {m.ALL?<details><summary>展开七类载具与重量敏感性</summary>
        <div className="scroll"><table className="compact"><thead><tr><th>载具</th><th>票数</th><th>货重</th><th>假设皮重</th><th>重于货物</th></tr></thead><tbody>
        {Object.entries(m).sort(([a],[b])=>Number(a==='ALL')-Number(b==='ALL')).map(([k,v])=><tr key={k}><th>{carrier[k]??'合计'}</th><td>{v.tickets}</td><td>{num(v.netG/1000,1)}</td><td>{num(v.centralG/1000,1)}</td><td>{v.heavyCentral} 票</td></tr>)}
        </tbody></table></div>
        <p className="caption">专具皮重全随底面积变化、半数固定、全部固定时，附重高于货重的分别有 {m.ALL.heavyMin}、{m.ALL.heavyCentral}、{m.ALL.heavyFixed} 票。普通托盘皮重不变。</p>
      </details>:<p>此情景沿用原皮重，面积计重从 SCALE 起启用。</p>}
    </div>
  </section>
}
export function Compare({study,arm,pick,open}:{study:Study;arm:Arm;pick:(id:string)=>void;open:(s:string)=>void}){
  const x=arm.summary
  return <>
    <div className="compare-grid"><Matrix study={study} arm={arm} pick={pick}/><Focus study={study} arm={arm} open={open}/></div>
    <div className="split lower"><Weight arm={arm}/>
      <section className="panel"><Title action={<Arrow onClick={()=>open('truck')}>查看车次</Arrow>}>车辆与时效</Title>
        <div className="pad"><List items={[
          ['单票车 / 全部车次',x.vehicles.single+' / '+x.trips],['末车离场',clock(x.lastExit)],
          ['车等货合计',hours(x.vehicles.truckWaitS.sum)],['货等车合计',hours(x.vehicles.cargoWaitS.sum)],
          ['等月台合计',hours(x.vehicles.dockQueueS.sum)],['齐货后的货等车中位数',hours(Math.round(x.vehicles.cargoWaitS.p50))],
          ['出仓票合计登记运费',money(x.commercial.attached.freightFen)],['每车目标必要条件通过',x.commercial.grossZeroQuoteCount+' / '+x.trips]
        ]}/></div>
      </section>
    </div>
  </>
}
