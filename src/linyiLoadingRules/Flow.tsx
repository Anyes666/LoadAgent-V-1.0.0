import React,{useState} from 'react'
import {cash,int,labels,mm,type Data} from './model'
import {Facts,Fields,Note,Out,Pick,Table} from './common'

export function Flow({f}:{f:Data}){
 const [scope,set]=useState('STANDARD'),[rule,mode]=useState('P')
 const a=f.limits.filter(q=>q.scope===scope&&q.mode===rule)
 const k=f.focus
 const sum=(vals:number[])=>vals.reduce((x,y)=>x+y,0)
 const n=sum(a.map(q=>q.floorZero))
 const wide=scope==='STANDARD'
 const options=['P','D60','D120','T120','C36','C65']
 return <>
  <div className="selectors">
   <Pick id="scope" value={scope} onChange={set} options={[['STRICT','严格 197 种'],['STANDARD','放宽至 640 种']]}/>
   <Fields id="rule" label="条件" options={options.map(x=>[x,labels[x]])} value={rule} onChange={mode}/>
   <Out f={f} c="06" title="下载跨日上界"/>
  </div>
  <Facts items={[['检查的票',int(a[0].tickets),'30 天扩展流的对应货物'],['同点扫描起点',int(a[0].windows),'每个起点取 170,540 秒'],['未排除的车型窗口',<span id="remaining">{n}</span>,'要求作业后保本'],['作业后也留三千',sum(a.map(z=>z.floorTarget)),'更严格口径下的剩余行']]}/>
  <section className="panel">
   <h2>先排除在有利条件下仍算不过账的组合</h2>
   <p>同点从每个扫描秒开始，48 小时减去响应、门检和固定工序。忽略额外排队与查验，尽可能多给可退金额。金额是分别计算的上界，彼此可能来自不同时间窗。</p>
   <Table label="场景上界" head={['车型','合同费 / 元','毛利 A 上界','公司增量上界','作业后上界','保本余行','三千余行']} rows={a.map(r=>[mm(r.length),cash(r.fee),cash(r.bestA),cash(r.bestCash),cash(r.bestStar),r.floorZero,r.floorTarget])}/>
   <p>{wide?'额外假定 443 种信息不全的常规货已通过声明。隔离及专项处理单仍排除。':'只看 197 种严格模板，包括它们在扩展流中同日的重复抽样。'}</p>
  </section>
  <Note>每行同时要求毛利 A 至少 3,000 元，扣作业后非负，且相对原委托严格省钱。未排除只表示数学上仍要复核。扫描时间、货票和车次相互重叠，不能相加成发车数量。</Note>
  {wide?<section className="panel">
    <div className="row"><h2>{k.point} · 剩余的机会有多集中</h2><Out f={f} c="07" title="下载同点复核"/></div>
    <p>共 {k.pointClocks} 个不同扫描起点，分布在 {k.sourceDays.length} 个模拟日。每柱为一天的起点数。相同数据多次抽到相同模板。</p>
    <div className="days" aria-label="30 天起点分布">{Array.from({length:30},(_,i)=>{
      const d=k.dailyCounts[String(i+1)]||0
      return <div key={i} title={'第 '+(i+1)+' 天，'+d+' 个起点'}><b>{d||''}</b><i style={{height:d*3.6+2+'px'}}/><span>{i+1}</span></div>
    })}</div>
    <Table label="单点复核" head={['车型','原余行','每日首票','原班通知锁定','原班离场锁定','统一平转上界','去掉净额最高模板']} rows={k.rows.filter(v=>v.mode===rule).map(z=>
     [mm(z.mm),z.opportunities,z.first_base,z.call_base,z.exit_base,z.window_rotated,z.without1Only_base])}/>
    <p>各列分别加条件。若每个原始模板仅出现一次，全点 {k.templates} 票净额共 {cash(k.net)} 元。净额最高三种均用假设专架，仍需额外核验。</p>
   </section>:<section className="panel"><h2>严格货源下没有通过的时间窗</h2>
   <p>即使保留所有重复抽样，仍不足以同时支持固定报价、作业后保本和毛利三千。部分舱位与底货加装须另记责任，不由本表判断。</p></section>}
 </>
}
