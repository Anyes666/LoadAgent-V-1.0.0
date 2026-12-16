import {useState} from 'react'
import {cash,fmt,val,type Code,type Data} from './data'
import {Metric,Note,Save,Select,RouteSelect,Icon} from './Common'

const poolOptions:[Code,string][]=[
 ['S1','严格 · 每日首份'],['S','严格 · 含全部副本'],['B1','补证 · 每日首份'],['B','补证 · 含全部副本']]
function Days({f,place,pool,needed}:{f:Data,place:string,pool:Code,needed:number}){
 const data=f.daily.filter(x=>x.location===place)
 const [day,set]=useState(0)
 const last=data[day]
 const values=data.map(r=>r[pool+'Net'])
 const high=Math.max(...values,needed)*1.08
 const top=100-100*needed/high
 return <div className="history">
  <div className="row"><h3>30 天到货净额 <span>元 / 日</span></h3>
   <div className="inspect"><button aria-label="上一天" disabled={day===0} onClick={()=>set(day-1)}><Icon name="arrow"/></button><span className="detail" aria-live="polite">第 {day+1} 天　{last[pool]} 票　<b>{cash(values[day])} 元</b></span><button aria-label="下一天" disabled={day===29} onClick={()=>set(day+1)}><Icon name="arrow"/></button></div>
  </div>
  <div className="plot">
    <div className="limit" style={{top:top+'%'}}><span>日均门槛 {cash(needed)}</span></div>
    {values.map((v,i)=><button key={i} className="column" tabIndex={-1} aria-pressed={day===i}
      title={'第 '+(i+1)+' 天 · '+cash(v)+' 元'} aria-label={'第 '+(i+1)+' 天，'+cash(v)+' 元'}
      onPointerEnter={()=>set(i)} onFocus={()=>set(i)} onClick={()=>set(i)}>
     <i className={v>=needed?'above':''} style={{height:Math.max(0,100*v/high)+'%'}}/>
     <small>{[0,4,9,14,19,24,29].includes(i)?i+1:''}</small>
    </button>)}
  </div>
  <div className="legend"><span><i/>到货净额</span><span><i/>高于日均要求</span><span>第 1 天来自开发样本，其余日期为同源扩展</span></div>
 </div>
}
export function Supply({f,code,route}:{f:Data,code:string,route:(k:string)=>void}){
 const [point,setPoint]=useState('')
 const [mm,setMm]=useState(17500)
 const [days,setDays]=useState(1)
 const [pool,setPool]=useState<Code>('S1')
 const line=f.network.find(x=>x.code===code)!
 const joint=f.joint.lines.find(x=>x.code===code)!
 const multi=line.points.length>1
 const place=line.points.includes(point)?point:multi?code:line.points[0]
 const change=(next:string)=>{setPoint('');route(next)}
 const loc=f.locations.find(x=>x.location===place)!, group=loc[pool]
 const t=f.matrix.find(x=>x.location===place&&x.length===mm&&x.pool===pool)!
 const k=t.cadence.find(x=>x.days===days)!
 const cap=f.capacity.find(x=>x.location===place&&x.length===mm&&x.pool===pool[0]&&x.mode==='P')!
 const range=f.screens.find(x=>x.location===place&&x.pool===pool&&x.length===mm&&x.clock==='FLEX')!
 const strict=pool.startsWith('S')
 const leader=strict&&mm===17500&&(place==='L11'||place==='L11-P02')
 const upper=leader?f.integral.focus.upper:cap.net
 const avg=group.net/30
 const per=(t.fee+300000)/days
 const empty=group.initial===0
 const peak=Math.max(...f.network.map(n=>f.locations.find(x=>x.location===n.code)![pool].net/30))
 const needed=(t.fee+300000)/days
 const gross=t.fee+300000
 const reason=loc.samples===0?'开发日没有匹配记录':empty?'这一货源层没有样本':!cap.fit?'单票已不满足所选车型必要条件':
    upper<gross?'车内空间或载重限制先于收入门槛':range.supplyMax<gross?'同一时窗内净运费不足':'整票、成本及时钟条件未同时通过'
 const options=multi?[[code,'全线合计 · 放宽'] as [string,string],...line.points.map((k):[string,string]=>[k,k+' · 直达'])]:
   [[place,place+' · 直达'] as [string,string]]
 return <>
  <div className="tools" data-filter>
    <RouteSelect f={f} id="route" code={code} set={change}/>
    <Select name="目的点范围" id="point" value={place} items={options} act={setPoint}/>
    <Select name="可调货源假设" id="pool" value={pool} items={poolOptions} act={x=>setPool(x as Code)}/>
    <Select name="合同车型" id="truck" value={mm} items={f.tariffs.map(t=>[t.length,t.length/1000+' 米'])} act={x=>setMm(+x)}/>
    <Select name="固定班距" id="cadence" value={days} items={[[1,'每日一班'],[2,'隔日一班'],[7,'每周一班']]} act={x=>setDays(+x)}/>
    <button className="round" title="恢复默认筛选" aria-label="恢复默认筛选"
     onClick={()=>{change('L07');setMm(17500);setPool('S1');setDays(1)}}><Icon name="reset"/></button>
  </div>
  <div className="layout">
   <section className="panel list">
    <div className="row"><h2>12 条专线</h2><span>日均净额 · 元</span></div>
    <div className="lanes">
     {f.network.map(n=>{
       const x=f.locations.find(t=>t.location===n.code)![pool]
       return <button key={n.code} data-lane={n.code} aria-pressed={code===n.code} onClick={()=>change(n.code)}>
        <span><small>{n.code}</small>{n.name}</span><b>{fmt(x.net/3000,0)}</b>
        <i style={{width:(94*x.net/30/peak)+'%'}}/></button>
     })}
    </div>
    <Save f={f} no={1} label="导出 12 线主口径"/>
   </section>
   <section className="panel result">
    <div className="row"><h2 id="selection">{line.name} <span>{place===code?'多点合计':place}　·　{mm/1000} 米</span></h2>
     <span className="state">{empty?'无样本':'未通过'}</span></div>
    <div className="metrics">
     <Metric title="日均可见净额 · 元" id="avg" val={empty?'—':cash(avg)}
       note={empty?'未补造订单':'日均 '+fmt(group.flow/30)+' 票 · '+group.active+' 天有货'}/>
     <Metric title="日均净额门槛 · 元" id="needed" val={cash(per)}
       note={'每班需 '+cash(gross)+' 元'}/>
     <Metric title="同构日均需求 · 票" id="mix" val={val(k.needAverageOrders)}
       note={empty?'缺少原始货谱':'每班至少 '+t.mix.meanRounded+' 票当量'}/>
     <Metric title="至少需要车辆 · 台" id="fleet" val={empty?'—':k.fleetMinimum??'—'}
       note={empty?'无样本不推算':(place===code?'取本线最短路时':'按往返代理')+' · 全网同档 2 台'}/>
    </div>
    <Note kind={empty?'':'warm'}><strong id="reason">{reason}。</strong>
     {empty?'保留候选点，无法推断实际业务量。':place===code?'当前将各目的点合并，且忽略转站时间与成本。切换到单点查看直接发车。':
      '每班净额至少覆盖 '+cash(t.fee)+' 元假设车费和 3,000 元毛利，还要比原委托省钱。'}</Note>
    {!empty&&<Days key={place+pool} f={f} place={place} pool={pool} needed={needed}/>}
    <div className="evidence">
     <div><span>含装具需求 · 吨 / 方</span><b>{val(t.mix.needGross,1e6)} / {val(t.mix.needCube,1e9)}</b>
      <small>按开发日货谱等比例放大至每班门槛</small></div>
     <div><span>同窗可见净额峰值 · 元</span><b id="peak">{empty?'—':cash(range.supplyMax)}</b>
      <small>共 {range.windows} 个扫描起点 · 未扣装车作业</small></div>
     <div><span>任意复制的毛利上界 · 元</span><b id="ceiling">{empty||!cap.fit?'—':cash(upper-t.fee)}</b>
      <small>固定朝向单层 · 上界未必能达到</small></div>
    </div>
    <details><summary>查看来源、时限与推算依据</summary>
     <p>开发日全量 {loc.samples} 票。选中层有 {group.initial} 张模板，30 天共 {group.flow} 票。
      {strict?'严格层使用已有装载准入标签。':'补证层另含物性、身份或包装待核的常规货。'}
      {pool.endsWith('1')?'同到货日每模板只留首次。':'同日重抽副本会重复计入。'}均未证明可自由改配。</p>
     <p>日均门槛等于每班净额门槛除以班距。周班不会豁免扫描后 48 小时离场，早到票仍须另行履约。
       同构推算假定货物结构与开发日相同。任意复制放开了这一比例，允许只出现其中某些货类。毛利上界只看净额减车费。实际装载、固定、采购授权和到站签收均待核。</p>
     <p>另按全线严格首份、五种车型统一检查。原扫描窗口按同点取最高值，单为达到每车毛利要求，
       {joint.limitedACharge<0?'即使免车费也还差 '+cash(-joint.limitedACharge)+' 元。':'车费上界为 '+cash(joint.limitedACharge)+' 元。'}
       放开货量并假设同线可集中后，{joint.unrestrictedACharge<0?'即使免车费也还差 '+cash(-joint.unrestrictedACharge)+' 元。':
       '再要求作业不亏、公司多留至少一分，车费上界为 '+cash(joint.unrestrictedCombined)+' 元。'}低于上界仍须逐车验证。</p>
     <Save f={f} no={25} label="全线车费边界"/>
     <Save f={f} no={4} label="货量门槛表"/><Save f={f} no={5} label="周转表"/><Save f={f} no={8} label="时钟表"/>
    </details>
   </section>
  </div>
 </>
}
