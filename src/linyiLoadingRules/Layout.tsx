import React,{useState} from 'react'
import {cash,change,int,labels,mm,states,time,type Data,type Pack,type Pillar} from './model'
import {Fields,Icon,Note,Out,Readout,Table} from './common'

function footprint(p:Pillar[],n:number){
 return p.slice(0,n).reduce((a,i)=>a+i[6].length,0)
}

function Rail({plan,w,l,step,set,cg}:{plan:Pillar[],w:number,l:number,step:number,set:(v:number)=>void,cg:number[]}){
 const scale=920/l,h=w*scale
 const selection=plan[step-1]
 const [zoom,scaleUp]=useState(false)
 const y=51
 const placed=plan.slice(0,step)
 const goal=step===plan.length
 const rows=[...new Set(plan.map(p=>p[4]))]
 return <div className="floor">
   <div className="blueprint"><span>后门　⟶　整柱入厢</span><button className="zoom" id="zoom" aria-pressed={zoom} onClick={()=>scaleUp(!zoom)}>{zoom?'还原全图':'放大俯视图'} · m</button><span>车头</span></div>
   <div className={zoom?'view zoomed':'view'} tabIndex={0} role="region" aria-label="车厢视图，放大后可左右滚动"><svg className="plan" viewBox={`0 0 1040 ${h+98}`} aria-label={'货厢俯视，已放置 '+step+' 柱'} role="img">
    <defs><pattern id="grid" width={500*scale} height={500*scale} x="52" y={y} patternUnits="userSpaceOnUse">
     <path d={`M0 ${500*scale}V0H${500*scale}`} fill="none" stroke="#ccdcda" strokeWidth="1.2"/></pattern></defs>
    <rect x="52" y={y} width="920" height={h} fill="url(#grid)"/>
    <path d={`M53 ${y}H972v${h}H53`} stroke="#324e54" strokeWidth="6" fill="none"/>
    <path d={`M979 ${y+18}h24q18 0 18 18v${h-72}q0 18-18 18h-24Z`} fill="#d4e4e1" stroke="#76908f" strokeWidth="2"/>
    <path d={`M49 ${y}l-28 20m28 ${h-20}l-28-20`} fill="none" strokeWidth="4" stroke="#476768"/>
    {Array.from({length:Math.floor(l/1000)+1},(_,i)=><g key={i} transform={`translate(${52+i*1000*scale},${y})`}>
      <path d="M0 -5V-15" stroke="#557678" strokeWidth="1.4"/><text textAnchor="middle" y="-22">{i}</text>
    </g>)}
    <path d={`M52 ${y+h/2}H972`} strokeDasharray="8 5" stroke="#618786"/>
    {rows.map(k=>{
      const x=plan.find(p=>p[4]===k)!
      return <text key={k} x={52+(x[0]+x[2]/2)*scale} y={y+h+31} textAnchor="middle" fill="#425f60">{k}</text>
    })}
    {plan.map(([a,b,dx,dy,row,ticket,layers,bad,edge],i)=>{
       const x=52+a*scale,yy=y+b*scale,ww=dx*scale,hh=dy*scale
       const flag=bad+edge>0,empty=i>=step,sel=i===step-1
       return <g key={i} onClick={()=>set(i+1)} className="pallet">
       <title>第 {i+1} 柱 · 货票 {ticket} · {layers.length} 层 · {flag?'有倾覆提示':'无倾覆超界或临界'}</title>
       <rect x={x} y={yy} width={ww} height={hh} rx="3" strokeDasharray={empty?'4 3':undefined}
        fill={empty?'#f0f5f5':flag?'#ffe0af':'#a6dcd2'} stroke={sel?'#052d3f':empty?'#8da6a6':flag?'#bb7420':'#258275'} strokeWidth={sel?3.8:1.45}/>
       {!empty&&<><text x={x+ww/2} y={yy+hh/2+5.7} textAnchor="middle" fill={flag?'#743f0c':'#0c4e49'}>{i+1}</text>
       {layers.length>1&&<path d={`M${x+4} ${yy+4}h${ww-8}m0 3h-${ww-8}`} stroke="#1b4249" strokeWidth="1.6"/>}</>}</g>
    })}
    {goal&&cg.length===5&&<g transform={`translate(${52+cg[3]*scale/(2*cg[0])},${y+cg[4]*scale/(2*cg[0])})`} pointerEvents="none">
      <circle r="9" fill="#fff" stroke="#162f61" strokeWidth="3"/><path d="M-14 0H14M0 -14V14" stroke="#162f61" strokeWidth="2.5"/>
    </g>}
   </svg></div>
   <div className="legend"><span><i/>无倾覆提示</span><span><i className="amber"/>超界或临界</span>
    <span><i className="dash"/>待放置</span><span><Icon name="aim"/>完装重心</span><span>下方数字为排号</span></div>
   <div className="track">
    <button disabled={!step} onClick={()=>set(step-1)} aria-label="前一柱"><Icon name="prev"/></button>
    <input id="loadStep" aria-label="装入柱数" type="range" min="0" max={plan.length} value={step} onChange={e=>set(+e.target.value)}/>
    <button disabled={goal} onClick={()=>set(step+1)} aria-label="后一柱"><Icon name="next"/></button>
    <b id="step">{step} / {plan.length} 柱</b><button onClick={()=>set(goal?0:plan.length)}>{goal?'从空厢看':'看完装'}</button>
   </div>
   <p className="caption">{selection?<>选中第 {step} 柱，货票 {selection[5]}，第 {selection[4]} 排，{selection[6].length} 层。{selection[6].map(z=>'第 '+z[0]+' 具起高 '+z[1]+' mm、重 '+z[3]/1000+' kg').join('，')}。前向剩余需求在 μ 为 0.4 时最大 {selection[10]} N。</>:'空厢。向右逐柱放入，向左按逆序卸出。'}
   已放 {footprint(plan,step)} 具。{placed.length>0?'数字是装入次序，双线表示叠具。':''}</p>
  </div>
}
function Failure({x,l}:{x:Pack,l:number}){
 return <div className="fail">
   <h3>{states[x.state]}</h3>
   <p>{x.state==='SPAN'?'这套固定摆法所需的长度超过车厢前后各保留 150 mm 后的可用长度。':
    x.state==='CG_Y'?'纵向能放下，但外廓质量矩显示横向偏心超过 200 mm。':
    x.state==='NOT_READY'?'既定通知时点尚未齐货。空间另检结果为'+states[x.geom]+'。':'装入或时钟条件未通过。该行不生成发车收益。'}</p>
   {[['可用长度',l-300],['所需长度',x.depth]].map(([name,v])=><div key={name} className="spanBar">
     <div><span>{name}</span><b>{mm(+v)}</b></div><div className="meter"><i style={{width:(+v/Math.max(l-300,x.depth))*100+'%'}}/></div>
   </div>)}<p>失败组合保留判定原因，不显示可执行坐标。</p>
 </div>
}
export function Layout({f}:{f:Data}){
 const [id,select]=useState(1),[car,truck]=useState(3),[code,mode]=useState('P')
 const [cursor,at]=useState<number|null>(null)
 const idx=(id-1)*5+car,entry=f.batches[id-1],v=f.trucks[car],x=f.layout[code][idx],s=f.records[code],joint=f.common[code]
 const baseline=f.modes.find(m=>m.code===code)!.compare
 const ok=x.state==='OK',step=cursor??x.plan.length
 const selectAll=(i:number,c:number,k:string)=>{at(null);select(i);truck(c);mode(k)}
 const demo:[number,number,string,string][]=[[1,3,'P','并排省空间'],[9,1,'P','并排偏心'],[290,1,'T120','三层叠具'],[451,1,'P','改发损失最小']]
 const used=entry.work-415
 return <>
  <div className="selectors">
   <Fields id="batch" label="货组" value={String(id)} options={f.batches.map(t=>[String(t.id),'#'+String(t.id).padStart(3,'0')+'　D'+t.day+' · '+t.stop])} onChange={i=>selectAll(+i,car,code)}/>
   <Fields id="truck" label="合同车" value={String(car)} options={f.trucks.map((t,i)=>[String(i),t.mm[0]/1000+' 米'])} onChange={i=>selectAll(id,+i,code)}/>
   <Fields id="mode" label="固定摆法" value={code} options={f.modes.map(m=>[m.code,m.code+'　'+labels[m.code]])} onChange={k=>selectAll(id,car,k)}/>
   <div className="examples">{demo.map(([i,c,k,name])=><button key={name} aria-pressed={i===id&&car===c&&k===code} onClick={()=>selectAll(i,c,k)}>{name}</button>)}</div>
  </div>
  <div className="split">
   <section className="panel car">
    <div className="row"><h2>{entry.tickets} 票 · {entry.pieces} 件 · {x.n} 具</h2>
     <span id="status" className={'badge '+(ok?'':'warning')}>{states[x.state]}</span></div>
    <p>需求纵深 <strong>{mm(x.depth)}</strong>　{mm(v.mm[0]-300)} 可用　{int(x.row)} 排 · {x.columns} 柱</p>
    {ok?<Rail plan={x.plan} w={v.mm[1]} l={v.mm[0]} step={step} set={at} cg={x.cg}/>:<Failure x={x} l={v.mm[0]}/>}
   </section>
   <section className="panel right">
    <h2>整组改叫专车</h2><p>与保留原班购位相比 · 元</p>
    <div className="balance"><span>全退差额</span><strong id="gain">{x.save===null?'未计':change(x.save)}</strong></div>
    <Readout list={[['订单净额',cash(entry.net)],['合同整车费',cash(v.cost_fen)],['不退购位差额',x.noRefund===null?'—':change(x.noRefund)],
     ['毛利 A',ok?cash(entry.net-v.cost_fen):'—'],['扣作业后',x.worked===null?'—':cash(x.worked)],['登记毛利 B','未知']]}/>
    {ok&&<><div className="ratio">{[['载重',x.weight],['容积',x.volume],['底面',x.floor]].map(([k,b])=>
       <div key={k}><div className="row"><span>{k}</span><b>{(+b/100).toFixed(2)}%</b></div><div className="meter"><i style={{width:+b/100+'%'}}/></div></div>)}</div>
     <p>{time(used)}装具作业，另有 415 秒固定工序。距最早离场期限 {(x.slack/3600).toFixed(2)} 小时。</p></>}
   </section>
  </div>
  <Note>{ok&&x.pressure?<>全组共 {x.pressure[0]} 个接触面，倾覆超界 {x.pressure[1]} 个、临界 {x.pressure[2]} 个。μ 取 0.2 / 0.4 / 0.6 时，前向待约束力最大分别为 {x.pressure.slice(5).join(' / ')} N。</>:null}
   图按整柱举升、原票序装入，逆序卸出。固定、承压、方向许可和实际轴荷均待核实。新增作业秒数未计，不能作为现场装车指令。</Note>
  <section className="panel"><div className="row"><h2>全样本对比</h2><Out f={f} c="03" title="下载摆法对比"/></div>
   <p>每项 640 组 × 5 档车。{baseline?<>与{labels[baseline]}相比，{labels[code]}新增 {s.new} 个，失去 {s.lost} 个。共同通过的 {int(s.common)} 个中，{joint.raised} 个新出现倾覆提示。</>:'单列为原参照。'} 点击名称查看当前货组。</p>
   <Table label="九种摆法" head={['摆法','参照','当前货组与车型','通过组合','涉及货组','新增','失去','有倾覆提示','省钱组合']} rows={f.modes.map(m=>{
     const y=f.records[m.code]
     return [<button className="link" aria-pressed={m.code===code} onClick={()=>selectAll(id,car,m.code)}>{m.code}　{labels[m.code]}</button>,
       m.compare??'—',states[f.layout[m.code][idx].state],int(y.eligible),y.uniqueLots,y.new,y.lost,int(y.uprightAlert+y.criticalOnly),y.saved]
    })}/>
    <p className="caption">平转为全体直立转 90°。仅同票同底的非禁压散件或组合包装有条件叠放，60 / 120 kg 为上方全部重量假设。通过只覆盖原时钟、空间和静矩等检查。</p>
  </section></>
}
