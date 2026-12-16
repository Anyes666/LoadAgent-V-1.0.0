import * as React from 'react'
import {createRoot} from 'react-dom/client'
import './style.css'

type Num=Record<string,number>
type Rate={group:string,position:string,mechanism:string,level:string,rate:number[],totalFen:number,rosterBalanceFen:number,directBalanceFen:number}
type Cell=[number,number,number,number,number,number,number]
type Leg={stop:string,beforeUnits:number,dropUnits:number,drop:number[],aboardG:number,projection:Num,serviceS:number,complete:number,arrivalProxy:number,pairs:number}
type Trip={ids:number[],call:number,arrival:number,gate:number,dock:number,exit:number,cells:Cell[],mass:number,area:number,cube:number,
  legs:Leg[],cycles:number,vehicle_cost_fen:number,net_margin_fen:number,gross_margin_fen:number,net_after_direct_fen:number,gross_after_direct_fen:number,token_free_s:number}
type Line=[number,number,number,number,number,number,number,string,number,number,number,...number[]]
type Stats={id:string,days:number,n:number,own:number,bought:number,ticks:number,last:number,scan48:number,arrival48:number,
  trips:{self_trips:number,net_margin_fen:Num},account:{finances:Num,totals:Num,prices:Rate[],boundaries:Record<string,Record<string,Num>>,times:Record<string,Num>},
  work:{pools:Record<string,Num>},evidence:{withheldSpecialCount:number,withoutSpecialIncomeFen:number,surcharge:Num},business:{sourceTemplates:number,measures:Record<string,Num>}}
type Arm={s:Stats,label:string,times:Line[],loads:Trip[],recipes:[string,number][][]}
type AuditItem={counts:Num,uniqueSourceOrders:number,additionalPerTicketFen:number}
type Proof={proof:Record<string,Record<string,{lowerFen:number,certified:boolean}>>,sampled:Record<string,Record<string,Num>>}
type Supplier={supply:{orders:number,paidFen:number,budgetFen:number,profiles:Record<string,Record<string,{tests:Record<string,Num>}>>},flex:Record<string,Num>}
type Audit={cases:Record<string,AuditItem>,contrasts:Record<string,Record<string,{full:{costChangeFen:Num,netChangeFen:number,fullPayrollNetChangeFen:number}}>>}
type Data={version:string,arms:Record<string,Arm>,arrivals:number[],refs:number[],repeat:{count:number},guard:Record<string,Record<string,Num>>,
 metadata:{stop:string,pieces:number,weightG:number,declaredMm3:number,risk:string,hard:boolean,requiresDeclaration:boolean,
   extra:boolean,hasForm:boolean,method:string,joint:string,trial:boolean,candidate:boolean}[],
 revision:number,current:Record<string,Record<string,Proof>>,correctAudit:Audit,carrier:Record<string,Supplier>,
 geometry:{trips:Record<string,Num[]>,samples:Record<string,Num>},corrected:Record<string,Num>,inventory:{counts:Num},
 relaxed:Record<string,Record<string,{netFreightFen:Num}>>,
 proof:{windows:Record<string,{purchase:Proof}>},audit:{cases:Record<string,AuditItem>,contrasts:Record<string,{full:{costChangeFen:Num,netChangeFen:number}}>}}
type Setting={d:Data,day:number,arm:Arm,go:(page:number,idx?:number,mode?:string)=>void}
const {useState,useMemo,useEffect}=React
const DAY=86400
const names:Record<string,string>={ID:'严格准入',COND:'假设补证',EXT:'直接外购',OUT:'全量外购',SQ:'同线方底',RECT:'同线原底',ONE:'同点方底'}
const isNew=(code:string)=>['EXT','ID','COND'].includes(code)
const form:Record<string,string>={LOOSE:'原箱码放',BUNDLE:'组合包装',SKID:'底托',FRAME:'加强底座',FORM:'假设专具',SHAPE:'形态待核',RISK:'隔离',LIMIT:'超出包装参数'}
const kind:Record<string,string>={NORMAL:'普通委托',DIRECT:'整车直卸',RISK:'隔离委托',SPECIAL:'专项委托',FALLBACK:'备货后委托'}
const jobs:Record<string,string>={UNLOAD:'接货卸车',SCAN:'入库扫描',REVIEW:'初审',DWS:'自动量检',PUT:'移至复核区',EXAM:'专项复核',
 REJOIN:'转入备货区',REPACK:'复量与整备',BUILD:'匹配底座',BIND:'固定与复核',PUTAWAY:'移至集货位',HANDOFF:'外部移交'}
const n=(v:number,k=0)=>v.toLocaleString('zh-CN',{minimumFractionDigits:k,maximumFractionDigits:k})
const money=(f:number)=>n(f/100,2)
const deduction=(f:number)=>f?'− '+money(f):'0.00'
const wan=(f:number)=>n(f/1e6,2)
const hm=(t:number)=>[Math.floor(t/3600)%24,Math.floor(t/60)%60,t%60].map(v=>String(v).padStart(2,'0')).join(':')
const stamp=(t:number)=>'第'+(Math.floor(t/DAY)+1)+'天 '+hm(t)
function span(t:number){return t>=3600?n(t/3600,2)+' 小时':t>=60?Math.floor(t/60)+' 分 '+t%60+' 秒':t+' 秒'}
const pct=(v:number)=>n(v*100,2)+'%'
const at=(d:Data,day:number,id:string)=>d.arms[day+'_'+id]
const colors=['#00796f','#3275ae','#b06021','#796baf','#3a6676']
function Mark(){return <svg viewBox="0 0 40 44" width="33" height="37" fill="none" aria-hidden="true"><path d="M20 1 38 11 20 21 2 11Z" fill="#068679"/><path d="M2 14 18 23V43L2 34Z" fill="#075269"/><path d="M22 23 38 14V34L22 43Z" fill="#06776b"/><path d="M9 10 25 19M9 21V30L14 33" stroke="#fff" strokeWidth="2.4"/></svg>}
function Icon({name}:{name:string}){
 const paths:Record<string,string>={经营核算:'M3 3v18h18 M7 16v-3m5 3V9m5 7V5',
 旧车复盘:'M3 5h12v12H3zM15 9h4l3 4v4h-7M5 19a2 2 0 1 0 4 0a2 2 0 0 0-4 0M16 19a2 2 0 1 0 4 0a2 2 0 0 0-4 0',
 承运核算:'M3 7h18M5 7v12h14V7M8 12h8M8 16h4M6 3h12l3 4H3z',
 作业回放:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 6v6l4 2',
 核验依据:'M12 2 3 6v6c0 4 5 9 9 10 4-1 9-6 9-10V6zM8 12l3 3 5-6',
 arrow:'M4 12h16m-6-6 6 6-6 6',info:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 11v5M12 7v.2',
 play:'M7 4v16l12-8Z',pause:'M8 5v14M16 5v14'}
 return <svg width="19" height="19" viewBox="0 0 24 24" stroke="currentColor" fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]}/></svg>
}
function Hero({title,sub,children}:{title:string,sub:string,children?:React.ReactNode}){
 return <div className="heading"><div><h1>{title}</h1><p>{sub}</p></div>{children}</div>
}
function Summary({items}:{items:[string,React.ReactNode,string][]}){return <div className="kpis">{items.map(([k,v,h],i)=>
 <div className="kpi" key={k}><span>{k}</span><strong data-testid={'kpi'+i}>{v}</strong><small>{h}</small></div>)}</div>}
function Note({children}:{children:React.ReactNode}){
 return <aside className="note"><Icon name="info"/><div>{children}</div></aside>
}
function Row({k,v,strong=false}:{k:string,v:React.ReactNode,strong?:boolean}){return <div className={'line'+(strong?' strong':'')}><span>{k}</span><b>{v}</b></div>}
function Tabs({options,value,set,label}:{options:string[],value:number,set:(i:number)=>void,label:string}){
 return <div role="group" className="tabs" aria-label={label}>{options.map((x,i)=><button key={x} aria-pressed={value===i} onClick={()=>set(i)}>{x}</button>)}</div>
}
function Picker({value,set,opts,label}:{value:string,set:(k:string)=>void,opts:Record<string,string>,label:string}){
 return <label>{label}<select aria-label={label} value={value} onChange={e=>set(e.target.value)}>{Object.entries(opts).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
}
function findRate(s:Stats,source:string,mode:string,position:string,level='q50'){
 const r=s.account.prices.find(x=>x.group===source&&x.mechanism===mode&&x.position===position&&x.level===level)
 if(!r)throw Error('未登记情景')
 return r
}
const mechanisms={billable:'重泡取大',tonne:'按重量',m3:'按体积'}
const sources={single:'单批任务 · 14 批',all:'全部有价 · 27 批',single_matched:'同名点 · 10 批',legacy:'旧登记 · 986 批'}
const positions={purchase:'登记车费分摊',carrier_requirement:'加承运方毛利目标'}
const units:Record<string,string>={tonne:'吨',m3:'立方米',billable:'计费吨'}
function Economics({d,day,arm,go}:Setting){
 const [source,sourceSet]=useState('single'),[mode,modeSet]=useState('billable'),[pos,posSet]=useState('purchase')
 const [labor,setLabor]=useState(0)
 const s=arm.s,a=s.account,f=a.finances
 const pay=(v:Stats,r:Rate)=>labor===0?r.rosterBalanceFen:labor===1?r.directBalanceFen:r.rosterBalanceFen+v.account.finances.netFullRosterFen-v.account.finances.netRosterFen
 const val=(v:Stats)=>pay(v,findRate(v,source,mode,pos))
 const active=findRate(s,source,mode,pos)
 const price=active.rate[0]/active.rate[1],total=pay(s,active)
 const updated=isNew(s.id),contrast=updated?(s.id==='COND'?'COND':'ID'):'SQ',base=updated?'EXT':'OUT'
 const current=val(at(d,day,contrast).s),buy=val(at(d,day,base).s)
 const wage=[f.rosterFen,f.laborFen,f.allRolesFen][labor]
 const preset=source==='single'&&mode==='billable'&&pos==='purchase'&&labor===0
 const list=Object.values(d.arms).filter(x=>x.s.days===day&&isNew(x.s.id)===updated)
 const proof=updated?d.current[day][contrast]:d.proof.windows[day].purchase
 const lower=proof.proof[mode][['netRosterFen','netDirectFen','netFullRosterFen'][labor]]
 const data=[['单批车费','single','purchase'],['同名点车费','single_matched','purchase'],['全部有价批','all','purchase'],['加卖方目标','single','carrier_requirement']]
     .map(([name,src,position])=>({name,value:pay(s,findRate(s,src,mode,position))}))
 const lo=Math.min(0,...data.map(x=>x.value)),hi=Math.max(0,...data.map(x=>x.value))
 const x=(v:number)=>8+84*(v-lo)/(hi-lo||1)
 return <>
  <Hero title={updated?'临沂零担经营校准':'修正前的经营对照'} sub={!updated?'旧口径漏拦了部分货物形态线索。保留原始结果用于复核。':(day===1?'首日使用企业原票。':'首日为企业原票，之后整票重采样。')+({ID:'缺少补充申报的票仅计委托。',EXT:'不备货组车，直接购买服务。',COND:'假设身份补证通过，形态限制保留。'}[s.id]??'')+'金额含清场，按全额履约计算。'}>
   <span className="warning"><i/>{updated?'外购履约待证':'已撤回整车结论'}</span>
  </Hero>
  <Summary items={[
   ['到货需求 · 票',n(s.n),n(s.own)+' 票整车 · '+n(s.bought)+' 票委托'],
   ['扫描后 48 小时内发车',pct(s.scan48/s.n),'从到场起算 '+n(s.arrival48)+' 票达标'],
   updated?['自组整车 · 趟',s.trips.self_trips,'无整车可核验 3,000 元目标']:
    ['净运费减车费达标 · 趟',s.own?s.business.measures.net_margin_fen.meet+' / '+s.trips.self_trips:'不适用',s.own?'扣已列直接成本后 '+s.business.measures.net_after_direct_fen.meet+' 趟达到 3,000 元':'本情景无整车发运'],
   ['全仓余额 · 万元',<em className={total<0?'loss':''}>{wan(total)}</em>,preset?'净运费口径 · 启用岗位满班':'费用试算 · 时刻与配载固定']]}/>
  <div className="grid">
   <section className="card compare">
    <div className="bar"><h2>同一批货的经营对照</h2><small>单位为元</small></div>
    <div className="mainStat"><span>{names[contrast]}比{names[base]}{current>buy?'多':'少'}结余</span><b data-testid="difference">{money(Math.abs(current-buy))}</b></div>
    <div className="scroll"><table><thead><tr><th>作业方式</th><th>整车票数</th><th>委托票数</th><th>全仓余额</th></tr></thead>
     <tbody>{list.map(z=><tr key={z.s.id} className={s.id===z.s.id?'chosen':''}>
      <td><button aria-label={'核算'+names[z.s.id]} onClick={()=>go(0,undefined,z.s.id)}>{names[z.s.id]}<Icon name="arrow"/></button></td>
      <td>{n(z.s.own)}</td><td>{n(z.s.bought)}</td><td className={val(z.s)<0?'loss':''}>{money(val(z.s))}</td></tr>)}</tbody></table></div>
    <div className="costTitle"><h3>哪些费率会改变盈亏？</h3><small>万元 · {mechanisms[mode as keyof typeof mechanisms]}</small></div>
    <div className="graph">{data.map(({name,value})=><div className="graphRow" key={name}><span>{name}</span>
     <div className="scale"><i style={{left:x(0)+'%'}}/><b className={value<0?'negative':''} style={{left:x(Math.min(value,0))+'%',width:Math.max(0.35,Math.abs(x(value)-x(0)))+'%'}}/></div>
     <strong className={value<0?'loss':''}>{wan(value)}</strong></div>)}</div>
    <Note>固定排程下，若“{names[contrast]}”余额为正，按当前人工和计价方式采用任一统一非负单价，“{names[base]}”至少多结余 <b>{money(lower.lowerFen)} 元</b>。分线路和阶梯报价另议。</Note>
   </section>
   <section className="card invoice">
    <div className="bar"><h2>{names[s.id]}收支</h2><button className="link" disabled={preset} onClick={()=>{modeSet('billable');posSet('purchase');sourceSet('single');setLabor(0)}}>恢复主账</button></div>
    <div className="fields"><Picker label="车费样本" opts={sources} value={source} set={sourceSet}/><Picker label="外购计价" opts={mechanisms} value={mode} set={modeSet}/></div>
    <div className="fields"><Picker label="费率依据" opts={positions} value={pos} set={posSet}/><Picker label="人工" opts={{0:'启用岗位满班',1:'仅直接工时',2:'全部岗位满班'}} value={''+labor} set={k=>setLabor(+k)}/></div>
    <p className="quiet">中位数 {money(price)} 元/{units[mode]} · 非实际报价</p>
    <Row k="全履约净运费" v={money(a.totals.net)}/><Row k="外购服务" v={deduction(active.totalFen)}/>
    <Row k="合同整车及外调" v={deduction(f.directVehicleFen)}/>
    <Row k="仓内人工" v={deduction(wage)}/>
    <Row k="委托移交" v={deduction(a.totals.transfer)}/>
    <Row k="底座及包装" v={deduction(a.totals.pack)}/>
    <Row k="车货等待" v={deduction(a.totals.freightWait+a.totals.vehicleWait)}/>
    <Row k="逐站卸货及停靠" v={deduction(a.totals.destination+a.totals.stopTime)}/>
    <Row k="已列成本后余额" strong v={<em data-testid="balance" className={total<0?'loss':''}>{money(total)}</em>}/>
    <p className="quiet">全额列收以承运方按约发运、客户全额结算为前提。未计设备折旧、场租及未定罚款。</p>
   </section>
  </div>
  <div className="slim"><span>此页试算只改变买方价格和人工口径。其他页按主账核算。委托发车时间仍需承运方配合。</span><button className="link" onClick={()=>go(updated?4:1)}>{updated?'查承运方费用下界':'查看整车作业'} <Icon name="arrow"/></button></div>
 </>
}

function Truck({d,day,go}:Setting){
 const arm=at(d,day,'SQ')
 const [trip,setTrip]=useState(0),[stage,setStage]=useState(0),[piece,setPiece]=useState<number|null>(null)
 const t=arm.loads[trip],leg=t.legs[stage],left=leg?.beforeUnits||0
 const stepNames=['整车离仓',...t.legs.map(x=>x.stop.slice(-3)+' 卸毕')]
 const last=stage?t.legs[stage-1].complete:t.exit
 const cg=leg?.projection
 const meter=(k:string,q:number)=><div><span>{k}</span><strong>{pct(q)}</strong><div className="meter"><i style={{width:100*q+'%'}}/></div></div>
 const selected=piece===null?null:t.cells[piece], ticket=selected&&d.metadata[d.refs[selected[0]]]
 const correction=d.geometry.trips[day+'_SQ'][trip]
 return <>
  <Hero title="原整车方案复盘" sub="保留旧仿真坐标，按剩余货物重算质心。此方案未通过修正后的货物准入检查。">
   <Picker label="整车车次" value={String(trip)} set={v=>{setTrip(+v);setStage(0);setPiece(null)}}
      opts={Object.fromEntries(arm.loads.map((v,i)=>[i,'第 '+(i+1)+' 趟  ·  '+stamp(v.exit)]))}/>
  </Hero>
  <div className="caution" data-testid="blocked">本车 {correction.missingDeclaration} 票均缺补充申报，其中 {correction.blockedShape} 票还有特殊形态线索。修正后该车未发出。</div>
  <section className="card plan">
   <div className="bar"><h2>{t.ids.length} 票 · {t.cells.length} 个单元 · {t.legs.length} 站</h2>
    <Tabs options={stepNames} label="卸货进度" value={stage} set={v=>{setStage(v);setPiece(null)}}/></div>
   <div className="truckHead"><span>{stage?'卸毕时间代理':'仿真离场'}　{stamp(last)}</span><b data-testid="units">剩余 {left} / {t.cells.length} 个单元</b><span>{leg?'下一站　'+leg.stop:'全车卸毕'}</span></div>
   <div className="deckScroll"><svg role="group" aria-label="货厢俯视图" className="deck" viewBox="-1160 -470 20100 3480">
    <rect x="-118" y="-125" width="17760" height="2700" rx="110" fill="#aabac1"/>
    <rect width="17500" height="2450" rx="16" fill="#edf2f3"/>
    <path d="M-40 0v2450M17500 -60v2570" stroke="#536d79" strokeWidth="88"/>
    <path d="M-90 60l-750 -340M-90 2390l-750 340" stroke="#8198a1" strokeWidth="66" strokeLinecap="round"/>
    <path d="M17630 125h430l410 365v1470l-410 365h-430Z" fill="#dae5e8" stroke="#8da4ac" strokeWidth="45"/>
    <path d="M18120 580v1290" stroke="#82979d" strokeWidth="115" strokeLinecap="round"/>
    <text x="-620" y="1280" fill="#627983" textAnchor="middle" fontSize="260">后门</text>
    <text x="8750" y="-258" fontSize="225" textAnchor="middle" fill="#5d7079">17.5 m × 2.45 m　·　假设内廓</text>
    {t.cells.map(([ord,x,y,dx,dy],i)=>{
      const stop=t.legs.findIndex(z=>z.drop.includes(ord))
      const visible=stop>=stage
      return <g key={i} role="button" tabIndex={0} aria-pressed={piece===i} aria-label={'货位'+(i+1)+' '+(visible?'在车':'已卸')} onClick={()=>setPiece(i)}
         onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();setPiece(i)}}}>
        <rect x={x+14} y={y+14} width={dx-28} height={dy-28} rx="50" fill={visible?colors[stop]:'#dce5e7'}
           stroke={piece===i?'#172e3b':'#ffffff'} strokeWidth={piece===i?65:18}/>
        <path d={`M${x+120} ${y+128}h${dx-240}m0 ${dy-256}h-${dx-240}`} stroke={visible?'#ffffff62':'#c2d2d6'} strokeWidth="36"/>
        <text pointerEvents="none" x={x+dx/2} y={y+dy/2+90} textAnchor="middle" fontSize="295" fontWeight="600" fill={visible?'white':'#687f89'}>{String(i+1).padStart(2,'0')}</text>
      </g>
    })}
    {cg&&<g transform={`translate(${cg.xMm} ${cg.yMm})`} pointerEvents="none">
     <circle r="195" fill="white" stroke="#092f40" strokeWidth="42"/><path d="M-275 0h550M0 -275v550" stroke="#092f40" strokeWidth="32"/><circle r="69" fill="#ffd06b"/></g>}
    <text x="8750" y="2935" fontSize="235" textAnchor="middle" fill="#5c727d">{cg?'当前质心投影　距后门 '+n(cg.xMm/1000,3)+' m　·　横向偏移 '+n(cg.dyMm,1)+' mm':'已清空'}</text>
   </svg></div>
   <div className="legend">{t.legs.map((u,j)=><button aria-label={'定位'+u.stop} key={u.stop} onClick={()=>{setStage(j);setPiece(null)}}><i style={{background:colors[j]}}/>{u.stop} · {u.dropUnits} 个</button>)}
    <small>点选货位可追溯至原票</small></div>
   {selected&&ticket&&<div className="slim ticket"><span><b>货位 {piece!+1}　{ticket.stop}</b>　{selected[3]} × {selected[4]} × {selected[5]} mm　毛重 {n(selected[6]/1000,2)} kg　所属整票共 {ticket.pieces} 件 · {ticket.hasForm?'缺申报，形态待核':'缺申报'}</span>
    <button className="link" onClick={()=>go(2,selected[0],'SQ')}>查这票的作业时间 <Icon name="arrow"/></button></div>}
   <div className="util">{meter('发车载重率',t.mass/40000000)}{meter('外廓装载率',t.cube/128625000000)}{meter('地板占用率',t.area/(17500*2450))}</div>
  </section>
  <div className="grid truckGrid">
   <section className="card"><h2>按站卸货与原位复核</h2><div className="scroll"><table>
     <thead><tr><th>交接点</th><th>卸下</th><th>到站前吨位</th><th>作业时长</th><th>横偏 mm</th></tr></thead>
     <tbody>{t.legs.map((g,i)=><tr key={i} className={stage===i?'chosen':''}><td><button onClick={()=>{setStage(i);setPiece(null)}}>{g.stop}</button></td><td>{g.dropUnits}</td><td>{n(g.aboardG/1e6,3)} t</td><td>{span(g.serviceS)}</td><td>{n(g.projection.dyMm,1)}</td></tr>)}</tbody>
    </table></div>
    <Note>卸毕时刻由登记间隔和作业时长推算。发车至末站卸毕约 {span(t.legs.at(-1)!.complete-t.exit)}。48 小时后可以再次采购运力。原车返回时间未知。</Note>
   </section>
   <section className="card"><div className="bar"><h2>逐车核算</h2><small>目标 3,000 元</small></div>
     <Row k="净运费合计" v={money(t.net_margin_fen+t.vehicle_cost_fen)}/><Row k="整车采购" v={money(t.vehicle_cost_fen)}/>
     <Row k="净运费减车费" strong v={<em data-testid="truckMargin">{money(t.net_margin_fen)}</em>}/>
     <Row k="再扣已列直接成本" v={<em className={t.net_after_direct_fen<300000?'loss':''} data-testid="truckDirect">{money(t.net_after_direct_fen)}</em>}/>
     <Row k="合计运费减车费" v={money(t.gross_margin_fen)}/><Row k="合计运费再扣已列直接成本" v={money(t.gross_after_direct_fen)}/>
     <p className="quiet">按净运费减车费计算，距 3,000 元目标仅余 {money(t.net_margin_fen-300000)} 元。企业毛利扣项和实车安全均待核。</p></section>
  </div>
 </>
}

function Replay({d,arm,day,focus,switchTo}:{d:Data,arm:Arm,day:number,focus:number,switchTo:(i:number)=>void}){
 const [who,select]=useState(Math.min(focus,arm.s.n-1)),[go,set]=useState(false)
 const [speed,rate]=useState(3600)
 const [time,seek]=useState(arm.times[who][1])
 const max=useMemo(()=>arm.times.reduce((a,v)=>Math.max(a,v[5]),0),[arm])
 const t=arm.times[who],meta=d.metadata[d.refs[who]],trip=arm.loads[t[6]]
 const jump=(x:number)=>{set(false);seek(Math.min(max,Math.max(0,x)))}
 const choose=(i:number)=>{select(i);jump(arm.times[i][1])}
 useEffect(()=>{
   if(!go)return
   const start=performance.now(),base=time
   const timer=window.setInterval(()=>{
     const here=base+Math.floor((performance.now()-start)*speed/1000)
     seek(Math.min(here,max));if(here>=max)set(false)
   },125)
   return ()=>window.clearInterval(timer)
 },[go,speed,max])
 const totals=[0,0,0,0,0,0,0]
 arm.times.forEach((v,i)=>{
   if(d.arrivals[i]>time)return
   const j=time<v[11]?0:time<v[0]?1:time<v[1]?2:time<v[3]?3:time<v[4]?4:time<v[5]?5:6
   totals[j]++
 })
 const count=totals.reduce((a,b)=>a+b,0)
 const points:[string,number,string][]=[['到场',d.arrivals[who],'进入收货队列']]
 arm.recipes[t[10]].forEach(([key,duration],i)=>{
   const start=Number(t[11+i])
   if(start>=0)points.push([jobs[key],start+duration,hm(start)+' 起 · '+span(duration)])
 })
 if(trip)points.push(['叫车',trip.call,'通过账面门槛'],['到车',trip.arrival,'车源响应'],['靠台',trip.dock,'开始靠台及装车'])
 points.push([trip?'整车离场':'委托班次发车',t[4],trip?'本仓模拟':'外部服务假设'],[trip?'末端卸毕代理':'到站代理',t[5],'无签收凭证'])
 const current=points.filter(x=>x[1]<=time).length-1
 return <>
  <Hero title="仓配作业回放" sub={isNew(arm.s.id)?'同一时刻，每票只落入一种状态。点选工序可定位到事件。发车后的到站时间为事后估算。':'沿用修正前的作业记录，可对照货物准入变化。发车后的到站时间为事后估算。'}>
   <span className="id">AnyLogic 8.9.10 PLE　·　{n(arm.s.ticks)} 个事件时刻</span>
  </Hero>
  <div className="grid flow">
   <div>
    <section className="card controls">
     <div className="bar"><div><small>模拟时刻</small><h2 className="clock" data-testid="clock">{stamp(time)}</h2></div>
      <div className="playcontrols"><button className="play" aria-label={go?'暂停回放':'开始回放'} onClick={()=>{if(time>=max)seek(0);set(!go)}}><Icon name={go?'pause':'play'}/></button>
      <select value={speed} aria-label="回放速度" onChange={e=>rate(+e.target.value)}>{[60,600,3600,21600,86400].map(s=><option value={s} key={s}>{s} ×</option>)}</select></div>
     </div>
     <input type="range" min={0} max={max} aria-label="回放时刻" value={time} onChange={e=>jump(+e.target.value)}/>
     <div className="shortcuts">{[['开局',0],['收货截止',day*DAY],['末票发车',arm.s.last],['全部到站代理',max]].map(([name,sec])=><button key={name} onClick={()=>jump(+sec)}>{name}</button>)}</div>
    </section>
    <section className="card stages">
     <div className="bar"><h2>全仓票流</h2><strong data-testid="arrived">{n(count)} / {n(arm.s.n)} 票已到场</strong></div>
     <div className="stack">{totals.map((value,i)=><i key={i} style={{background:['#c48b3d','#879eae','#5189b8','#4c6e98','#7975b7','#43a995','#006b64'][i],width:100*value/arm.s.n+'%'}}/>)}</div>
     {['卸货前等候','卸货至扫描完成前','复核与备货','齐货至退出本仓','已移交待外部发车','已发车在途','到站或卸毕代理'].map((label,i)=>
      <div className="line" key={i}><span><i style={{background:['#c48b3d','#879eae','#5189b8','#4c6e98','#7975b7','#43a995','#006b64'][i]}}/>{label}</span><b data-testid={'stage'+i}>{n(totals[i])}</b></div>)}
     <Row strong k="累计模拟发车" v={<em data-testid="departed">{n(totals[5]+totals[6])} 票</em>}/>
     <Note>模拟发车与到达分开计数。已退出本仓但尚未发车的委托票，仍计入 48 小时等待。</Note>
    </section>
   </div>
   <section className="card">
    <div className="bar"><h2>逐票时间线</h2><small>{meta.stop} · {kind[t[7]]}</small></div>
    <div className="orderPick"><button aria-label="上一票" disabled={!who} onClick={()=>choose(who-1)}>‹</button>
     <form onSubmit={e=>{e.preventDefault();const box=e.currentTarget.elements.namedItem('serial') as HTMLInputElement
       if(box.valueAsNumber>0&&box.valueAsNumber<=arm.s.n)choose(box.valueAsNumber-1)}}>
      <input key={who} name="serial" type="number" required step={1} aria-label="到货序号" min={1} max={arm.s.n} defaultValue={who+1}/>
      <button type="submit">定位</button></form>
     <button aria-label="下一票" disabled={who===arm.s.n-1} onClick={()=>choose(who+1)}>›</button>
    </div>
    <div className="shortcuts">{['DIRECT','FALLBACK','RISK','SPECIAL','NORMAL'].map(code=>{
     const i=arm.times.findIndex(v=>v[7]===code)
     return i<0?null:<button key={code} onClick={()=>choose(i)}>{kind[code]}</button>
    })}</div>
    <div className="spec"><strong data-testid="order">到货序号 {who+1}</strong>　{meta.pieces} 件 · {n(meta.weightG/1000,2)} kg · {n(meta.declaredMm3/1e9,2)} m³
     <p>扫描至发车 {span(t[4]-t[0])}　到场至发车 {span(t[4]-d.arrivals[who])}</p>
     <p data-testid="gate">联合筛查 · {form[meta.method]}{meta.hasForm?' · 有特殊形态线索':''}{meta.extra?' · 待补申报':''}{meta.candidate&&!meta.extra?' · 可评审整车':''}</p>
    </div>
    {trip&&<button className="link twin" onClick={()=>switchTo(who)}>查看严格准入下的这票货 <Icon name="arrow"/></button>}
    <div className="timeline">{points.map(([label,sec,note],i)=><button key={i} className={i===current?'active':i<current?'past':''} title={note} onClick={()=>jump(sec)}>
      <i/><span>{label}<small>{note}</small></span><time>{stamp(sec)}</time></button>)}</div>
    <Row k="本票净运费" v={money(t[8])+' 元'}/><Row k="直接费用分摊" v={money(t[9])+' 元'}/>
    <p className="quiet">整车公共费用按装载毛重分摊。外部发车与到站均依赖服务假设。</p>
   </section>
  </div>
 </>
}
function Evidence({day,d,go}:Setting){
 const s=at(d,day,'SQ').s, f=s.account.finances
 const branch=d.audit.cases[day+'_SQ'], swap=d.audit.contrasts[day].full
 const proof=d.proof.windows[day].purchase
 const defs:Record<string,string>={labor:'满班人工',transport:'采购运输',transfer:'委托移交',pack:'底座包装',vehicleWait:'车等货',freightWait:'货等车',destination:'卸货人工',stopTime:'站点停靠'}
 const signed=(v:number)=>(v>0?'+':'')+money(v)
 return <>
  <Hero title="校准证据与适用边界" sub="始终对照同线方底和全量外购。两者使用同一到货流和峰日配置。"><span className="warning"><i/>暂不进入优化</span></Hero>
  <div className="grid equal">
   <section className="card"><div className="bar"><h2>整车过线对全仓的影响</h2><small>同线方底减全量外购 · 元</small></div>
    <Row k="先备货再转回委托" v={n(branch.counts.preparedReferred)+' / '+n(branch.counts.prepared)+' 票'}/>
    {Object.entries(swap.costChangeFen).map(([k,val])=><Row key={k} k={defs[k]+'变化'} v={signed(val)}/>)}
    <Row strong k="全仓余额变化" v={<em className="loss" data-testid="costChange">{signed(swap.netChangeFen)}</em>}/>
    <Note>固定两套排程，按重量、体积或逐票取大收取统一费率。{proof.sampled.purchase.rosterBalanceFen.n} 个采购报价组合中，同线方底余额为正且比外购多的有 {proof.sampled.purchase.rosterBalanceFen.bPositiveAndLarger} 个。报价组合互有重叠。</Note>
   </section>
   <section className="card"><h2>委托服务的证据缺口</h2>
    <Row k="同线方底的假设委托量" v={n(s.bought)+' 票'}/><Row k="隔离与专项委托" v={n(s.evidence.withheldSpecialCount)+' 票'}/>
    <Row k="仅当全部履约，主账余款" v={money(f.netRosterFen)+' 元'}/>
    <Row k="保留支出，撤回隔离与专项收入" v={<em className="loss">{money(s.evidence.withoutSpecialIncomeFen)} 元</em>}/>
    <div className="costTitle"><h3>如果专项服务另收费</h3><small>万元</small></div>
    {Object.entries(s.evidence.surcharge).map(([k,value])=><Row key={k} k={k==='0'?'按统一费率':'专项采购加价 '+k+'%'} v={<em className={value<0?'loss':''}>{wan(value)}</em>}/>)}
    <Note>假定全额结算、容量足够且服务合格，才计算委托收入。真实资质、车内安排、专用车费和签收均待核。保留成本的测算用于观察收入风险。</Note>
   </section>
   <section className="card"><h2>哪些结果可以复用？</h2>
    <p>首日逐票核过 1,399 票。跨日来自同一条重采样路径。每个模板每天最多一次进入整车候选池，其他到货仍完整核算。</p>
    <p>所选窗口的整车只涉及 {s.business.sourceTemplates} 个原始模板。其中 3 个存在形态冲突，全部缺申报。修正后整车结论已撤回。真实车厢和轴荷未核实。</p>
    <Row k="装车前审核岗位" v={s.work.pools.REVIEW.limit+' 个'}/><Row k="重点复核岗位" v={s.work.pools.EXPERT.limit+' 个'}/>
    <Row k="隔离处理岗位" v={s.work.pools.ISOTECH.limit+' 个'}/><Row k="到场至扫描第 95 百分位" v={span(s.account.times.preScan.p95)}/>
    <button className="link" onClick={()=>go(2,0,'SQ')}>定位作业时间 <Icon name="arrow"/></button>
   </section>
   <section className="card"><h2>从订单到结论</h2>
    <p>首日 790 票走标准流程，432 票隔离，177 票走专项流程。专项中 37 票假设有专用载具，和 790 票合计构成 827 票单票试装通过样本。其中 593 票需要补充申报。实物仍待核验。</p>
    <p>限定每张模板一次和同点直发，在单票试装通过池及五档合同车假设下，净运费减车费至多 1,654.55 元。同线重货组受 13 米合同车地板面积约束，17.5 米算例的适用性待核。</p>
    <p>首日 4 个 AnyLogic 情景已在独立工作区重放。逐票事件与时钟一致。没有独立企业留出样本。</p>
    <p className="quiet">每票罚款金额及扣款规则未知。模型按扫描后 48 小时计时，明确区分发车、到站和签收。</p>
   </section>
  </div>
 </>
}

function Partner({arm,day,d,go}:Setting){
 const [flex,setFlex]=useState(0),[split,setSplit]=useState(0),[goal,setGoal]=useState(0),[limit,setLimit]=useState(0)
 const code=arm.s.id,key=day+'_'+code
 const z=d.carrier[key],size=limit?'to13':'all',pricing=goal?'target':'cost'
 const budget=z.supply.budgetFen,paid=z.supply.paidFen
 const amounts=(a:number,b:number)=>{
    const fixed=z.supply.profiles[size][pricing].tests[b?'segregated':'departure']
    const free=z.flex[size+(b?'_segregated':'_mixed')]
    return a?{n:free.vehiclesAtLeast,fee:free[pricing+'FloorFen']}:{n:fixed.vehiclesAtLeast,fee:fixed.salesFloorFen}
 }
 const active=amounts(flex,split),lack=active.fee-budget,over=lack>0
 const max=Math.max(budget,paid,active.fee)
 const chart=[['主账外购支出',paid],['买方可付上限',budget],['承运方收入下界',active.fee]] as const
 return <>
  <Hero title="谁来承担班次成本？" sub="假定承运方只运本批货，按目录整车计费。保留买方其他支出，并要求至少留 0.01 元。">
   <span className={over?'warning':'warning mild'} data-testid="verdict"><i/>{over?'最低需求已超预算':'尚不能排除，需检验排程'}</span>
  </Hero>
  <div className="grid sides">
   <section className="card sideOptions">
    <div className="bar"><h2>承运服务假设</h2><small>{n(z.supply.orders)} 票委托</small></div>
    <h3>允许的发车时间</h3><Tabs label="发车时间" options={['按原时刻','48 小时内自定']} value={flex} set={setFlex}/>
    <h3>同线货物分组</h3><Tabs label="分组规则" options={['宽松合并','三类分运']} value={split} set={setSplit}/>
    <h3>外购方车型</h3><Tabs label="外购方车型" options={['五种候选车','仅 13 米及以下']} value={limit} set={setLimit}/>
    <h3>承运方单车收入要求</h3><Tabs label="卖方目标" options={['只收回车费','另加 3,000 元']} value={goal} set={setGoal}/>
    <p className="quiet">3,000 元是本企业目标，承运方目标未核实。宽松合并只用于算下界。三类分运将普通、专项、隔离分开。</p>
   </section>
   <section className="card">
    <div className="bar"><h2>{names[code]} · 双方资金对照</h2><small>单位为元</small></div>
    <div className={'mainStat '+(over?'shortfall':'')}><span>{over?'至少缺少的资金':'买方上限高出下界'}</span><b data-testid="gap">{money(Math.abs(lack))}</b></div>
    <div className="waterline">{chart.map(([label,value],i)=><div key={label}>
      <div className="bar"><span>{label}</span><b data-testid={'side'+i}>{money(value)}</b></div>
      <div className="meter"><i style={{width:(100*value/max)+'%',background:i===2&&over?'#bb5a36':i===1?'#527493':'#058177'}}/></div>
    </div>)}</div>
    <Row k="所需车次下界" v={<span data-testid="tripsFloor">{n(active.n)} 车次</span>}/>
    <Row k="买方保持正余额的支付上限" v={money(budget)}/>
    <Row k="承运方所需收入下界" v={<em className={over?'loss':''}>{money(active.fee)}</em>}/>
    <Note>{flex?'允许承运方在仓库移交完成至入库扫描后 48 小时之间发车。按互不重叠的服务时段验证车次下界。没有生成新排程。':'每个非空线路和发车时刻组合至少需要一个车次。重量或体积超出单车能力时还要增加车次。'}</Note>
   </section>
  </div>
  <div className="slim"><span>未计其他客户。真实承运人可能共用班车，剩余舱位、资质和成本待核。下界不含逐件几何、装卸和销售费用。</span><button className="link" onClick={()=>go(3)}>核对货物准入 <Icon name="arrow"/></button></div>
 </>
}

function Correction({arm,day,d,go}:Setting){
 const s=arm.s,c=d.corrected,trial=d.relaxed.trial
 const cases=d.correctAudit.cases[day+'_'+s.id]
 const swap=s.id==='EXT'?null:d.correctAudit.contrasts[day][s.id].full
 const h=s.account.totals
 const track=[['首日原票',c.all.n],['按形态联合筛查后可单票试装',c.all.trial],
              ['符合本轮重货整车条件',c.conditional.n],['无额外身份申报触发',c.restricted.n]]
 const peak=(k:string)=>money(trial[k].netFreightFen.bestMarginUpperFen)
 const idx=arm.times.findIndex(t=>t[7]==='FALLBACK')
 return <>
  <Hero title="货物准入与经营边界" sub="上排按首日原票核对，下排使用当前收货窗口及启用岗位满班口径。">
    <span className="warning"><i/>未通过联合验收</span>
  </Hero>
  <div className="grid equal">
   <section className="card">
    <div className="bar"><h2>从原票到整车候选</h2><small>首日 · 票</small></div>
    {track.map(([k,v])=><Row key={k} k={String(k)} v={n(Number(v))}/>)}
    <p>首日 640 票标准、327 票专项、432 票隔离。专项中 37 票沿用旧版假设专具，和 640 票合计构成 677 票有条件的单票试装样本。</p>
    <p>联合检查使 150 票从标准转入专项。原 31 票重货里有 11 票出现特殊形态线索，剩余 20 票里有 19 票缺补充申报。</p>
    <button className="link" onClick={()=>go(1)}>复核原来的装车方案 <Icon name="arrow"/></button>
   </section>
   <section className="card">
    <div className="bar"><h2>只增加可堆层数有用吗？</h2><small>净运费减车费上界 · 元</small></div>
    <Row k="单层落地" v={peak('one')}/><Row k="地板面积放宽为两倍" v={peak('double')}/>
    <Row k="去除地板限制" v={<span data-testid="unlimited">{peak('unlimited')}</span>} strong/>
    <Row k="再去除全部新增装具重方" v={peak('bare')}/>
    <Note>固定首日 677 个单票试装模板，每票至多使用一次。同线、五种合同车，用可分割货量求上界。去掉装具只是极端算例，不能据此装车。实车、承压、轴荷和系固仍待核验。</Note>
   </section>
   <section className="card">
    <div className="bar"><h2>仓内等待和移交</h2><small>{names[s.id]}</small></div>
    <Row k="备货后转委托 / 备货" v={<span data-testid="preparation">{s.id==='EXT'?'0 / 0':n(cases.counts.preparedReferred)+' / '+n(cases.counts.prepared)} 票</span>}/>
    <Row k="到场至入库扫描 · 第 95 百分位" v={span(s.account.times.preScan.p95)}/>
    <Row k="扫描至发车 · 第 95 百分位" v={span(s.account.times.scanToExit.p95)}/>
    <Row k="截止前已发车" v={n(h.departedInHorizon)+' 票'}/>
    <Row k="截止前预计到站" v={n(h.proxyInHorizon)+' 票'}/>
    <Row k="截止前尚未模拟到站的净运费" v={money(h.net-h.netAtProxyInHorizon)+' 元'}/>
    <p>模型按扫描完成后 48 小时计时。截止后继续清场，发车、预计到站与实际收款分别核算。超时罚金标准未知。</p>
    <button className="link" onClick={()=>go(2,Math.max(0,idx))}>{idx<0?'查首票作业':'查备货后委托'} <Icon name="arrow"/></button>
   </section>
   <section className="card">
    <div className="bar"><h2>承运与用工的不确定性</h2><small>单位为元</small></div>
    <Row k="隔离与专项委托" v={n(s.evidence.withheldSpecialCount)+' 票'}/>
    <Row k="主账结余" v={money(s.account.finances.netRosterFen)}/>
    <Row k="隔离与专项采购加价 25%" v={<em className={s.evidence.surcharge['25']<0?'loss':''} data-testid="premium">{money(s.evidence.surcharge['25'])}</em>}/>
    <Row k="保留支出，撤回两类待证收入" v={money(s.evidence.withoutSpecialIncomeFen)}/>
    {swap&&<>
      <Row k="相对直接外购的结余变化" v={<em className={swap.netChangeFen<0?'loss':''} data-testid="costChange">{money(swap.netChangeFen)}</em>}/>
      <Row k="按全部岗位付薪后的结余变化" v={<em className={swap.fullPayrollNetChangeFen<0?'loss':''} data-testid="uniform">{money(swap.fullPayrollNetChangeFen)}</em>}/>
    </>}
    <Note>外购服务能否履约和费率均未核实。两种人工口径都保留。没有独立企业留出样本。</Note>
   </section>
  </div>
 </>
}

function App({d}:{d:Data}){
 const [page,setPage]=useState(0),[day,setDay]=useState(1),[mode,setMode]=useState('ID'),[focus,setFocus]=useState(0)
 const pages=['经营核算','旧车复盘','作业回放','核验依据','承运核算'],days=[1,7,14,30]
 const arm=at(d,day,mode)
 const go=(next:number,i?:number,scenario?:string)=>{
   if(i!==undefined)setFocus(i)
   if(scenario)setMode(scenario)
   else if(next===1)setMode('SQ')
   else if(next===4&&!isNew(mode))setMode('ID')
   setPage(next)
   if(page!==next)window.scrollTo({top:0})
 }
 const context={d,day,arm,go}
 return <><header><div className="head">
   <div className="brand"><Mark/><b>Load<span>Agent</span></b></div>
   <nav>{[0,4,2,3,1].map(i=><button key={pages[i]} aria-current={i===page?'page':undefined} onClick={()=>go(i)}><Icon name={pages[i]}/>{pages[i]}</button>)}</nav>
   <div className="stamp"><i/>离线研究版</div></div>
 </header>
 <main><div className="toolbar"><div className="picker">{page===1?<strong>修正前　/　同线方底</strong>:<>
 {page!==4&&<Tabs label="筛查版本" options={['联合筛查','修正前']} value={isNew(mode)?0:1} set={i=>{setMode(i?'SQ':'ID');setFocus(0)}}/>}
 <Picker value={mode} label="查看情景" set={v=>{setFocus(0);setMode(v)}} opts={Object.fromEntries(Object.entries(names).filter(([k])=>!!at(d,day,k)&&isNew(k)===isNew(mode)))}/></>}</div>
 <Tabs label="需求窗口" options={['首日','7 天','14 天','30 天']} value={days.indexOf(day)}
   set={i=>{if(!at(d,days[i],mode))setMode('SQ');setDay(days[i]);setFocus(0)}}/></div>
 {page===0?<Economics key={isNew(mode)?'D2':'D1'} {...context}/>:page===1?<Truck key={day} {...context}/>:page===2?
 <Replay key={day+mode+focus} d={d} day={day} arm={arm} focus={focus} switchTo={i=>go(2,i,'ID')}/>:page===4?<Partner {...context}/>:
 isNew(mode)?<Correction {...context}/>:<Evidence {...context}/>}
 <footer><span>{d.version}　·　临沂　/　12 条候选专线　·　25 个候选点</span><span>企业原票与补全字段　·　仿真结果仅供研究</span></footer></main></>
}
async function load(){
 const block=document.getElementById('bundle')!
 const raw=Uint8Array.from(atob(block.textContent!.trim()),x=>x.charCodeAt(0))
 const data=await new Response(new Blob([raw]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
 const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',data)),x=>x.toString(16).padStart(2,'0')).join('')
 if(hash!==block.dataset.sha)throw Error('输入数据校验失败')
 const d:Data=JSON.parse(new TextDecoder().decode(data))
 if(d.revision!==2||Object.keys(d.arms).length!==25||d.arrivals.length!==41334)throw Error('记录不完整')
 createRoot(document.getElementById('root')!).render(<App d={d}/>)
}
load().catch(()=>{document.getElementById('root')!.textContent='读取失败，请用新版 Chrome 或 Edge 打开完整离线文件。'})
