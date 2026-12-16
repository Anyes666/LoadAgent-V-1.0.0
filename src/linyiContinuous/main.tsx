import * as React from 'react'
import {createRoot} from 'react-dom/client'
import './style.css'

type Stats = {arm:string, days:number, total:number, sent:number, handed:number, punctual:number, arrival48:number,
  last:number, trips:number,cut:Record<string,number>,decision:{reasons:Record<string,number>},
  tripStats:Record<'target'|'operated'|'slot'|'floorFill'|'weightFill'|'cubeFill',number>,
  times:Record<string,{median:number}>,sums:{costs_fen:Record<string,number>,net_freight_proxy_fen:number,
    declared_total_proxy_fen:number,listed_cost_fen:number,contribution_fen:number,
    penalty_sensitivity:{p_coefficient:number,u_coefficient:number}}}
type Trip = {stop:string,truck:string,source:string,number:number,reason:string,times:number[],ids:number[],
  cycles:number,units:number,capacity:number[],net:number,total:number,fee:number,cost:number,contribution:number}
type Row = [number,number,number|null,number|null,number,number,number|null,number|null]
type Arm = {summary:Stats,lines:Row[],roster:Trip[]}
type Data = {version:string,ids:string[],base:string[],templates:Record<string,{path:string,hard:boolean,reason:string,stop:string,pieces:number,grams:number,cube:number,carrier:string,sentBefore:boolean}>,days:number[],names:{id:string,name:string}[],arrivals:number[],arms:Record<string,Arm>,
  pressure:Record<number,{padded_mm2:number,floorSupplyUpper_mm2:number,minimumPriceFen:number}>}
const {useState,useMemo,useEffect}=React
const DAY=86400
const n=(x:number)=>x.toLocaleString('zh-CN')
const pct=(x:number)=>(100*x).toFixed(1)+'%'
const pad=(x:number)=>('0'+x).slice(-2)
const tenK=(x:number)=>(x/1e6).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
const yuan=(x:number)=>(x/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
const timestamp=(t:number)=>'第 '+(Math.floor(t/DAY)+1)+' 天  '+pad(Math.floor(t/3600)%24)+':'+pad(Math.floor(t/60)%60)+':'+pad(t%60)
const reason:Record<string,string>={URGENT:'临期或已超时',TARGET:'达到毛利目标',BUY:'购位余额为正',FULL:'达到装载阈值',TIMED:'固定时点',FIFO:'先到先发'}
const label:Record<string,string>={CONTRACT:'合同车',HIRED:'外调车',SLOT:'外购半厢'}
const rules:Record<string,string>={B0:'每小时按已齐货票的到场顺序叫车。',B1:'每 12 小时评审一次，按点组织发车。',B2:'重量、体积或占地任一满 80%，或离期限不超过 6 小时。',B3:'整车达到毛利目标、购位有正余额，或离期限不超过 6 小时。'}
const money:Record<string,string>={transport:'整车采购',external_slot:'外购舱位',freight_wait:'齐货等待',vehicle_wait:'车辆等待',intake_labor:'收货人工',preparation_labor:'制备人工',load_unload_labor:'装车人工',vehicle_check_labor:'验车人工',packing:'包装与装具',external_handover:'外部移交'}
function Logo(){
  return <svg width="34" height="36" viewBox="0 0 34 36" aria-hidden="true">
    <path fill="#00776d" d="M1 9 16.8 0 33 9 26 13 17 8 8 13v10l9 5v8L1 27Z"/>
    <path fill="#0a354b" d="m33 12-7 4v7l-6 3.5V35L33 27ZM11 15l6-3.5 6 3.5-6 3.5Zm0 3 5 3v3.7l-5-3Z"/>
  </svg>
}
function Tabs({values,value,select,title}:{values:string[],value:number,select:(j:number)=>void,title:string}){
 return <div className="tabs" role="group" aria-label={title}>{values.map((s,i)=><button key={s} type="button" aria-pressed={i===value} onClick={()=>select(i)}>{s}</button>)}</div>
}
function count(a:number[],t:number){
 let lo=0,hi=a.length
 while(lo<hi){const mid=(lo+hi)>>1;if(a[mid]<t)lo=mid+1;else hi=mid}
 return lo
}
function events(data:Data,arm:Arm){
 const lines=arm.lines, series=[data.arrivals.slice(0,lines.length),[] as number[],[] as number[],[] as number[],[] as number[],[] as number[]]
 for(const row of lines){
   series[1].push(row[1]);series[2].push(row[0])
   if(row[3]!==null){series[3].push(row[4]);if(row[4]<=row[1]+2*DAY)series[5].push(row[4])}
   else series[4].push(row[4])
 }
 return series.map(v=>v.sort((a,b)=>a-b))
}
function Trend({series,limit,t,cut,seek}:{series:number[][],limit:number,t:number,cut:number,seek:(t:number)=>void}){
 const [over,setOver]=useState<number|null>(null)
 const total=series[0].length,shown=over===null?t:over
 const coord=(m:number)=>64+Math.min(m/limit,1)*730
 const y=(v:number)=>211-191*v/total
 const spec=[{i:0,label:'到场',color:'#44639b'},{i:1,label:'入库扫描',color:'#00897a'},{i:3,label:'发运',color:'#d78728'}]
 const curves=useMemo(()=>[0,1,3].map(i=>{
    const seriesY=Array.from({length:361},(_,j)=>coord(j*limit/360)+','+y(count(series[i],j*limit/360)))
    return 'M'+seriesY.join(' L')
 }),[series,limit])
 const link=(e:React.MouseEvent<SVGSVGElement>)=>{const px=new DOMPoint(e.clientX,e.clientY).matrixTransform(e.currentTarget.getScreenCTM()!.inverse()).x
    return Math.round(limit*Math.max(0,Math.min(1,(px-64)/730)))}
 return <><div className="legend">{spec.map(d=><span key={d.i}><i style={{background:d.color}}/>{d.label} <b>{n(count(series[d.i],shown))}</b></span>)}<small>{over!==null?timestamp(over):'累计票数'}</small></div>
 <svg className="graph" viewBox="0 0 820 248" role="img" aria-label="累计到场、入库扫描和发运曲线。使用下方进度条定位时钟。" onMouseMove={e=>setOver(link(e))} onMouseLeave={()=>setOver(null)} onClick={e=>seek(link(e))}>
   <defs><linearGradient id="sky" x2="0%" y2="100%"><stop stopColor="#678dc4" stopOpacity=".2"/><stop offset="100%" stopColor="#678dc4" stopOpacity=".02"/></linearGradient></defs>
   {[0,1,2,3,4].map(j=><g key={j}><line x1="64" x2="794" y1={y(total*j/4)} y2={y(total*j/4)} stroke="#dfe7eb" strokeDasharray={j?'4 4':''}/><text x="53" textAnchor="end" y={y(total*j/4)+5}>{n(Math.round(total*j/4))}</text></g>)}
   {[0,1,2,3,4,5].map(i=><text key={i} x={coord(i*limit/5)} y="238" textAnchor="middle">{+(i*limit/5/DAY).toFixed(1)} 天</text>)}
   <path d={curves[0]+' V211 H64Z'} fill="url(#sky)"/>
   {limit>cut&&<g><line x1={coord(cut)} x2={coord(cut)} y1="12" y2="211" stroke="#815b23" strokeDasharray="3 5"/><text x={coord(cut)+5} y="42">停收</text></g>}
   {spec.map((s,j)=><path key={j} d={curves[j]} fill="none" stroke={s.color} strokeWidth="2.7" strokeLinejoin="round"/>)}
   <line x1={coord(shown)} x2={coord(shown)} y1="11" y2="211" stroke="#405563" strokeWidth="1.5"/>
   {spec.map(s=><circle key={s.i} cx={coord(shown)} cy={y(count(series[s.i],shown))} r="5" fill={s.color} stroke="#fff" strokeWidth="2"/>)}
 </svg></>
}
function Compare({d,days,arm,select}:{d:Data,days:number,arm:string,select:(s:string)=>void}){
 return <section className="card compare"><div className="heading"><h2>同窗经营对照</h2><small>同一批货 · 含清场 · 金额为万元</small></div>
 <div className="scroll"><table><thead><tr>{['发车规则','发运离场','48 h 内发运','发车次数','整车达标','地板占用','清场结束','已列成本','经营贡献'].map(s=><th key={s}>{s}</th>)}</tr></thead>
 <tbody>{d.names.map(({id,name})=>{const s=d.arms[days+'_'+id].summary
 return <tr key={id} className={id===arm?'chosen':''}><td><button onClick={()=>select(id)}>{id}　{name}</button></td>
 <td>{n(s.sent)}</td><td>{n(s.punctual)}</td><td>{n(s.trips)}</td><td>{s.tripStats.target} / {n(s.tripStats.operated)}</td>
 <td>{pct(s.tripStats.floorFill)}</td><td>{(s.last/DAY).toFixed(1)} 天</td><td>{tenK(s.sums.listed_cost_fen)}</td>
 <td className="loss">{tenK(s.sums.contribution_fen)}</td></tr>})}</tbody></table></div>
 <p>48 小时从模拟入库扫描完成起算，终点为离场。移交不计发运，外购半厢单列买方支出。清场结束按从开班起的总天数计算。</p></section>
}
function Playback({data,arm,go}:{data:Data,arm:Arm,go:(idx:number)=>void}){
 const s=arm.summary,cut=s.days*DAY,last=s.last+1
 const [full,setFull]=useState(false),[t,setT]=useState(cut),[playing,play]=useState(false)
 const [speed,setSpeed]=useState(1)
 const limit=full?last:cut
 const series=useMemo(()=>events(data,arm),[data,arm])
 const [arr,scanned,begun,sent,handed,onTime]=series.map(a=>count(a,t))
 const outside=arr-begun,pending=begun-sent-handed
 const trip=useMemo(()=>count(arm.roster.map(v=>v.times[0]),t)-1,[t,arm])
 useEffect(()=>{if(!playing)return
    const task=window.setInterval(()=>setT(prev=>Math.min(limit,prev+[1800,10800,86400][speed])),120)
    return ()=>window.clearInterval(task)
 },[playing,limit,speed])
 useEffect(()=>{if(t>=limit&&playing)play(false)},[t,playing,limit])
 function seek(value:number){play(false);setT(value)}
 function span(j:number){setFull(!!j);seek(j?last:cut)}
 return <><div className="dashboard">
 <section className="card chart"><div className="heading"><h2>作业进度</h2><Tabs title="观察范围" values={['收货期','含清场']} value={Number(full)} select={span}/></div>
 <Trend series={series} limit={limit} cut={cut} t={t} seek={seek}/>
 <div className="player"><button aria-label={playing?'暂停':'播放'} className="play" onClick={()=>{if(t>=limit)setT(0);play(!playing)}}>{playing?'Ⅱ':'▶'}</button>
 <div><b>{t===cut?'停收截面':t===last?'清场完成':t<cut?'持续收货':'停止收货'}</b><strong>{(t/DAY).toFixed(2)} 天</strong></div>
 <input aria-label="仿真时钟" type="range" min={0} max={limit} value={t} style={{background:'linear-gradient(90deg,#00796d '+100*t/limit+'%,#dfe9ea 0)'}} onChange={e=>seek(+e.target.value)}/>
 <select aria-label="播放步长" value={speed} onChange={e=>setSpeed(+e.target.value)}>{['半小时','3 小时','1 天'].map((x,i)=><option key={x} value={i}>{x} / 步</option>)}</select>
 <button className="text" onClick={()=>seek(limit)}>到末尾</button></div>
 </section>
 <section className="card stock"><div className="heading"><h2>货物去向</h2><span className="smallTag">守恒核对通过</span></div>
 <div className="sum"><strong data-testid="arrived">{n(arr)}</strong> 票已到场</div>
 <div className="stack">{[outside,pending,sent,handed].map((v,i)=><i className={'s'+i} key={i} style={{width:100*v/(arr||1)+'%'}}/>)}</div>
 {['场外等待接货','在仓及装车中','已发运离场','专项与阻断移交'].map((title,i)=>{
 let v=[outside,pending,sent,handed][i]
 return <div className="row" key={i}><i className={'s'+i}/><span>{title}</span><b data-testid={'flow'+i}>{n(v)}</b><small>{pct(v/(arr||1))}</small></div>})}
 <div className="receipt"><span>已发中 48 小时内 <b data-testid="punctual">{n(onTime)}</b> 票</span>
 <button className="text" disabled={trip<0} onClick={()=>go(trip)}>最近叫车 ↗</button></div></section>
 </div></>
}
function Ledger({arm,d,idx,set}:{arm:Arm,d:Data,idx:number,set:(i:number)=>void}){
 const [selected,pick]=useState(0)
 const tr=arm.roster[idx], id=tr.ids[Math.min(selected,tr.ids.length-1)], row=arm.lines[id]
 const [call,arrive,gate,dock,exit]=tr.times
 const move=(to:number)=>{pick(0);set(to)}
 const [start,scan,ready,,,,load,finish]=row
 const slack=scan+2*DAY-exit
 const loss=tr.source==='SLOT'?'买方运费余额':'整车毛利代理'
 return <div className="ledger">
 <section className="card"><div className="heading"><h2>发车台账 · 全程</h2><small>按叫车顺序 · {n(arm.roster.length)} 趟</small></div>
 <div className="pager"><button onClick={()=>move(idx-1)} aria-label="上一车" disabled={!idx}>‹</button>
 <select value={idx} onChange={e=>move(+e.target.value)} aria-label="选择车次">{arm.roster.map((v,i)=><option key={i} value={i}>{'第 '+(i+1)+' 趟　'+v.stop+'　'+v.truck+' · '+label[v.source]}</option>)}</select>
 <button onClick={()=>move(idx+1)} disabled={idx===arm.roster.length-1} aria-label="下一车">›</button></div>
 <div className="description"><b data-testid="reason">{reason[tr.reason]}</b><span>车源 {pad(tr.number)}　{tr.ids.length} 票　{tr.units} 具或列　{tr.cycles} 次装载</span></div>
 <div className="details">{['决定叫车','车辆抵达','入场门检','倒车靠台','离场发运','交接推算'].map((a,i)=><div key={a}><span>{a}</span><b>{tr.times[i]===null?'无时长依据':timestamp(tr.times[i])}</b></div>)}</div>
 <h3>本车整票清单</h3><div className="pills">{tr.ids.map((k,i)=><button key={i} onClick={()=>pick(i)} aria-pressed={k===id}>{d.ids[k]}</button>)}</div>
 <div className="details">{[d.arrivals[id],start,scan,row[5],ready,load,finish,scan+2*DAY].map((v,i)=><div key={i}><span>{['估计到场','开始接货','入库扫描完成','回线或进线','整票齐备','开始装入','装入完成','发车期限'][i]}</span><b>{v===null?'—':timestamp(v)}</b></div>)}</div>
 <p className={slack<0?'loss':'positive'}>离场{slack<0?'超时':'剩余'} {n(Math.abs(slack))} 秒　·　齐货等叫车 {n(call-(ready??call))} 秒</p></section>
 <section className="card"><h2>装载与费用</h2>
 {tr.capacity.map((v,i)=><div className="meter" key={i}><div className="heading"><span>{['地板占用','体积利用','载重利用'][i]}</span><b>{pct(v)}</b></div><div><i style={{width:pct(v)}}/></div></div>)}
 <div className="receipt"><span>到车至靠台 {n(dock-arrive)} 秒</span><span>门检前排队 {n(gate-arrive)} 秒</span></div>
 <dl>{['本车净运费',label[tr.source]+'采购支出',loss,'本车全部已列费用','本车经营贡献'].map((v,i)=><div key={v}><dt>{v}</dt><dd>¥ {yuan([tr.net,tr.fee,tr.net-tr.fee,tr.cost,tr.contribution][i])}</dd></div>)}</dl>
 <p>仅在模拟齐货后叫车。交接时刻使用离场后的历史登记间隔及下卸假设，不能证明签收。整车考核 3,000 元，半厢购买方无法判断卖方整车毛利。</p></section></div>
}
function Accounting({d,arm}:{d:Data,arm:Arm}){
 const [version,toggle]=useState(0),s=arm.summary,account=s.sums,bound=d.pressure[s.days]
 const sorted=Object.entries(account.costs_fen).sort((a,b)=>b[1]-a[1])
 const income=version?account.declared_total_proxy_fen:account.net_freight_proxy_fen,net=income-account.listed_cost_fen
 return <div className="ledger"><section className="card"><div className="heading"><h2>经营贡献</h2><Tabs title="收入口径" values={['净运费','合计运费']} value={version} select={toggle}/></div>
 <div className="formula">{['已离场收入','减去已列成本','罚前贡献'].map((x,i)=><div key={i}><span>{x} / 万元</span><b data-testid={'cash'+i} className={i===2?'loss':''}>{tenK([income,account.listed_cost_fen,net][i])}</b></div>)}</div>
 <h3>已列支出 <small>单位为元</small></h3>
 {sorted.map(([k,v])=><div className="cost" key={k}><span>{money[k]}</span><div><i style={{width:pct(v/sorted[0][1])}}/></div><b>{yuan(v)}</b></div>)}
 <p>含全量接货、阻断和移交的已列费用。按实际模拟离场核算运输收入，未发票不计收入。切换收入口径只影响展示核算，B3 仍使用净运费代理。</p></section>
 <section className="card"><h2>为什么难以盈利</h2>
 <div className="highlight"><span>仅按单层面积推得的运费下界</span><strong>{tenK(bound.minimumPriceFen)} <small>万元</small></strong>
 <p>在现有报价下，即使免去所有其他费用，{n(s.sent)} 票全部发运的余额上限为 <b>{tenK(income-bound.minimumPriceFen)} 万元</b>。</p></div>
 <dl><div><dt>计入间距的装载需求</dt><dd>{n(+(bound.padded_mm2/1e6).toFixed(1))} m²</dd></div>
 <div><dt>收货期运力面积上界</dt><dd>{n(+(bound.floorSupplyUpper_mm2/1e6).toFixed(1))} m²</dd></div>
 <div><dt>已发超时票</dt><dd>{n(account.penalty_sensitivity.p_coefficient)}</dd></div>
 <div><dt>超时后移交票</dt><dd>{n(account.penalty_sensitivity.u_coefficient)}</dd></div></dl>
 <p>下界按全池最低单位面积单价推算，放宽车源数量、目的点、到货和作业时钟。该条件只对本装具及采购假设成立。移交后责任、实际罚金、企业扣费与最终利润均未知。</p></section></div>
}
const routeNames:Record<string,string>={ORDINARY:'普通承运',SPECIAL:'专具承运',BLOCKED:'阻断',EXTERNAL:'外部评估'}
const reasons:Record<string,string>={SINGLETON_SCREEN:'当前摆放规则下，单票未过任何车型',ISOLATE:'风险隔离',GENERIC:'品名不足以证明货形',PACKAGING:'包装条件待核',OTHER_BAG:'其他袋装形态',SHAPE:'货形待核',FORM_LIMIT:'专具限制',HEAVY:'重件条件待核',AMBIGUOUS:'品类歧义',GROUP:'成组规则待核',OVERSIZE:'超出尺寸',WHOLE:'整票限制',PALLET_WORD:'托盘线索不足',FILM:'缠膜条件',DENSITY:'密度异常',HANDLING:'搬运条件待核',STOCK:'装具供应限制',CASE_WORD:'箱型线索不足'}
function Trace({d,arm,go}:{d:Data,arm:Arm,go:(i:number)=>void}){
 const [path,filter]=useState('ALL'),[q,search]=useState(''),[idx,set]=useState(0)
 const matches=useMemo(()=>arm.lines.map((_,i)=>i).filter(i=>{
   const t=d.templates[d.base[i]]
   return (path==='ALL'||path===t.path||(path==='OLD'&&!t.sentBefore&&i<1399)||(path==='MISS'&&t.reason==='SINGLETON_SCREEN'&&i<1399))&&
    (d.ids[i].includes(q.trim().toUpperCase())||d.base[i].includes(q.trim().toUpperCase()))
 }),[arm,d,path,q])
 const i=matches[idx], row=arm.lines[i], b=d.templates[d.base[i]]
 return <section className="card trace"><div className="heading"><h2>逐票追溯</h2><small>首日票保留开发编号。后续到货通过模板编号关联到首日。</small></div>
 <div className="pager"><select aria-label="处置路径" value={path} onChange={e=>{filter(e.target.value);set(0)}}>
 {Object.entries({ALL:'全部路径',OLD:'首日原未发 940 票',MISS:'首日转外评 5 票',...routeNames}).map(([k,s])=><option value={k} key={k}>{s}</option>)}</select>
 <input aria-label="检索票号" placeholder="订单或模板编号" value={q} onChange={e=>{search(e.target.value);set(0)}}/>
 <span data-testid="matches">{matches.length?n(idx+1):0} / {n(matches.length)}</span>
 <button disabled={!idx} aria-label="上一票" onClick={()=>set(idx-1)}>‹</button>
 <button disabled={idx+1>=matches.length} aria-label="下一票" onClick={()=>set(idx+1)}>›</button></div>
 {b?<><div className="description"><b data-testid="order">{d.ids[i]}　·　{routeNames[b.path]}</b>
 <span>模板 {d.base[i]}　{b.stop}　{n(b.pieces)} 件　{n(b.grams/1000)} kg　{n(b.cube/1e9)} m³</span></div>
 <div className="ledger"><article><h3>从到场到离开本仓</h3>
 <div className="details">{[d.arrivals[i],row[0],row[1],row[1]+2*DAY,row[5],row[2],row[3]===null?null:arm.roster[row[3]].times[0],row[4]].map((t,j)=>
 <div key={j}><span>{['估计到场','开始接货','扫描完成','发车期限',row[3]===null?'开始外移':'回线或进线','整票齐备','叫车',row[3]===null?'移交完成':'离场发运'][j]}</span><b>{t===null?'未进入':timestamp(t)}</b></div>)}</div></article>
 <article><h3>处置依据</h3><dl><div><dt>首日旧仿真</dt><dd>{b.sentBefore?'有发运记录':'未发运'}</dd></div>
 <div><dt>装具或包装</dt><dd>{b.carrier||'未确认'}</dd></div>
 <div><dt>场外等待</dt><dd>{n(row[0]-d.arrivals[i])} 秒</dd></div>
 <div><dt>{row[3]===null?'移交原因':'扫描至离场'}</dt><dd>{row[3]===null?(reasons[b.reason]||b.reason):n(row[4]-row[1])+' 秒'}</dd></div></dl>
 {row[3]===null?<p>本票保留在分母内。已计接货与移交预算，未计运输收入，移交后的履约和罚款责任未知。</p>:<button className="text" onClick={()=>go(row[3]!)}>查看第 {row[3]+1} 趟装车记录 ↗</button>}</article>
 </div></>:<p>没有匹配订单，请调整路径或编号。</p>}</section>
}
function App({d}:{d:Data}){
 const [page,tab]=useState(0),[di,day]=useState(2),[choice,rule]=useState(3),[idx,set]=useState(0)
 const days=d.days[di], code=d.names[choice].id, key=days+'_'+code, current=d.arms[key], s=current.summary
 const jump=(i:number)=>{set(i);tab(1)}
 const setRule=(i:number)=>{set(0);rule(i)}
 return <><header><div className="wrap top"><div className="brand"><Logo/>Load<span>Agent</span></div>
 <nav aria-label="页面">{['经营回放','发车台账','成本核算','逐票追溯'].map((x,i)=><button key={x} aria-current={i===page?'page':undefined} onClick={()=>tab(i)}>{x}</button>)}</nav>
 <div className="status"><i/> AnyLogic 原生记录已核对</div></div></header>
 <main className="wrap"><div className="toolbar"><div><h1>临沂仓配经营仿真</h1><p>12 条专线　/　25 个候选网点　/　24 个有票网点</p></div>
 <div className="options"><Tabs title="连续收货天数" values={d.days.map(x=>x+' 天')} value={di} select={i=>{set(0);day(i)}}/>
 <select aria-label="发车规则" value={choice} onChange={e=>setRule(+e.target.value)}>{d.names.map((r,i)=><option key={r.id} value={i}>{r.id}　{r.name}</option>)}</select></div></div>
 <div className="note"><b>经营验收未通过</b><span>{rules[code]}</span><span>按规则叫车 {n(s.trips)} 次，其中临期或超时触发 {n(s.decision.reasons.URGENT||0)} 次</span></div>
 <div className="metrics">{[
   ['到货总量',n(s.total),'票','停收时场外 '+n(s.cut.outside)+' 票'],
   ['含清场发运',n(s.sent),'票','占全部到货 '+pct(s.sent/s.total)],
   ['扫描后 48 小时内发运',n(s.punctual),'票','按到场起算仅 '+n(s.arrival48)+' 票'],
   ['罚前经营贡献',tenK(s.sums.contribution_fen),'万元','净运费口径 · 含清场']
 ].map(([title,x,u,sub],i)=><div key={i}><span>{title}</span><div><strong className={i===3?'loss':''} data-testid={'metric'+i}>{x}</strong>{u}</div><small>{sub}</small></div>)}</div>
 {page===0?<><Playback key={key} data={d} arm={current} go={jump}/><Compare d={d} days={days} arm={code} select={id=>setRule(d.names.findIndex(x=>x.id===id))}/></>:
 page===1?<Ledger key={key} arm={current} d={d} idx={idx} set={set}/>:page===2?<Accounting arm={current} d={d}/>:<Trace key={key} d={d} arm={current} go={jump}/>}
 <footer>LY-CONT-1.0　·　首日企业原票及补全字段，后续为模拟到货。金额按假设核算。仅作研究回放，无实际放行或优化。</footer>
 </main></>
}
async function load(){
 const block=document.getElementById('bundle')!
 const raw=Uint8Array.from(atob(block.textContent!.trim()),x=>x.charCodeAt(0))
 const data=await new Response(new Blob([raw]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
 const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',data)),x=>x.toString(16).padStart(2,'0')).join('')
 if(hash!==block.dataset.sha)throw Error('输入数据校验失败')
 const d:Data=JSON.parse(new TextDecoder().decode(data))
 if(Object.keys(d.arms).length!==12)throw Error('记录不完整')
 createRoot(document.getElementById('root')!).render(<App d={d}/>)
}
load().catch(()=>{document.getElementById('root')!.textContent='读取失败，请用新版 Chrome 或 Edge 打开完整离线文件。'})
