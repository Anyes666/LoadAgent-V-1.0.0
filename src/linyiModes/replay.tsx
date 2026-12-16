import React,{useEffect,useMemo,useState} from 'react'
import {Arm,Data,Table,T,number as fmt,title,grade,status,stamp,yuan} from './schema'

function timeIndex(a:number[],t:number){
 let l=0,r=a.length
 while(l<r){const h=(l+r)>>1;if(a[h]<=t)l=h+1;else r=h}
 return l
}
function series(table:Table){
 const clocks=[3,4,6,7,8,9,10,11].map(k=>table.t.map(t=>t[k]).filter((s):s is number=>typeof s==='number').sort((a,b)=>a-b))
 const first=table.t.findIndex(t=>t[12]===1)
 const valid=first>=0?first:0
 const final=Math.max(...table.t.map(t=>Math.max(t[20]+1,t[11]||0)))
 const start=table.t[valid][8]??table.t[valid][4]
 return {clocks,valid,final,start}
}
function phase(t:T,at:number){
 if(t[3]>at)return '待到货'
 if(t[4]>at)return '待扫描'
 if(t[10]!=null&&t[10]<=at)return t[11]!=null&&t[11]<=at?'预计到站':'已离场'
 if(t[20]<at)return '已失约'
 if(t[6]==null)return t[5]<=at?'等自组判定':'仓内处理'
 if(t[6]>at)return '仓内处理'
 if(t[7]==null||t[7]>at)return '待分班'
 if(t[8]!=null&&t[8]>at)return '等装车'
 if(t[9]!=null&&t[9]>at)return '装车中'
 return '待离场'
}

export function Replay({data,a,table}:{data:Data,a:Arm,table:Table}){
 const source=useMemo(()=>series(table),[table])
 const [at,move]=useState(source.start),[play,toggle]=useState(false),[speed,setSpeed]=useState(600)
 const [query,search]=useState(''),[filter,limit]=useState('ALL'),[selected,select]=useState(source.valid),[page,setPage]=useState(0)
 useEffect(()=>{
  if(!play)return
  const timer=window.setInterval(()=>move(t=>Math.min(t+speed,source.final)),140)
  return ()=>window.clearInterval(timer)
 },[play,source.final,speed])
 useEffect(()=>{if(at===source.final)toggle(false)},[at,source.final])
 const list=useMemo(()=>{
  const q=query.toUpperCase().trim()
  return table.t.map((t,i)=>({t,i})).filter(({t})=>(filter==='ALL'||(filter==='SEND'?t[12]===1:t[12]!==1))&&
   (!q||t[0].includes(q)||t[1].includes(q)||t[18].includes(q)||(t[13]!=null&&'B'+t[13]===q)))
 },[filter,query,table])
 const index=useMemo(()=>new Map(table.b.map(b=>[b[0],b])),[table])
 const s=table.t[selected],v=s[13]==null?undefined:index.get(s[13])
 const [arrived,scanned,transfer,cut,load,done,gone,eta]=source.clocks.map(series=>timeIndex(series,at))
 const stage=[['待扫描',arrived-scanned],['仓内及待处理',scanned-transfer],['移交待分班',transfer-cut],['等装车',cut-load],['装车中',load-done],['装完待离场',done-gone],['在途估计',gone-eta],['预计到站',eta]] as const
 const times:[string,number|null][]=[['到场',s[3]],['卸货开始',s[22]],['入库扫描',s[4]],['仓内备好',s[5]],['移交完成',s[6]],['预约截单',s[7]],['开始装车',s[8]],['装车完成',s[9]],['干线离场',s[10]],['预计到站',s[11]]]
 function seek(t:number){toggle(false);move(t)}
 const count=Math.ceil(list.length/8)
 return <div className="replay">
 <section className="panel clock"><div className="player">
 <button className="play" onClick={()=>{if(at>=source.final)move(0);toggle(!play)}}>{play?'暂停':'播放'}</button>
 <strong data-testid="stamp">{stamp(at)}</strong>
 <input aria-label="回放时刻" type="range" min="0" max={source.final} value={at} onChange={e=>seek(+e.target.value)}/>
 <select aria-label="时间步长" value={speed} onChange={e=>setSpeed(+e.target.value)}>{[1,60,600,3600,14400].map(k=><option value={k} key={k}>{k===1?'1 秒':k<3600?k/60+' 分钟':k/3600+' 小时'} / 步</option>)}</select>
 <button onClick={()=>seek(0)}>起点</button><button onClick={()=>seek(source.final)}>终态</button></div>
 <div className="phases">{stage.map(([label,n])=><div key={label}><span>{label}</span><strong data-stage={label}>{fmt(n)}</strong></div>)}</div>
 <p className="small" data-testid="arrivals">已到 {fmt(arrived)} / {fmt(a.c.n)} 票，已离场 {fmt(gone)} 票。到站按历史路时估计，未发票保留至终态。</p></section>
 <div className="grid">
 <section className="panel find"><div className="paneltitle"><h2>{title(a.c.id)}　逐票查验</h2><span>选中一票定位到作业时刻</span></div>
 <div className="finder"><input type="search" aria-label="搜索票号网点或班次" placeholder="票号、点号、模板号或 B 加班次号" value={query} onChange={e=>{search(e.target.value);setPage(0)}}/>
 <select aria-label="按终态筛选" value={filter} onChange={e=>{limit(e.target.value);setPage(0)}}><option value="ALL">全部终态</option><option value="SEND">已发车</option><option value="LEFT">未发车</option></select></div>
 <div className="scroll"><table><thead><tr><th>仿真票号</th><th>交接点</th><th>当前状态</th><th>终态</th><th>班次</th></tr></thead><tbody>{list.slice(page*8,page*8+8).map(({t,i})=><tr key={i} className={selected===i?'chosen':''} onClick={()=>{select(i);seek(t[8]??t[20]+1)}}>
 <td><button aria-pressed={selected===i} onClick={()=>{select(i);seek(t[8]??t[20]+1)}}>{t[0]}</button></td><td>{t[1]}</td><td>{phase(t,at)}</td>
 <td>{status[t[12]]}</td><td>{t[13]==null?'—':'B'+t[13]}</td></tr>)}</tbody></table></div>
 {!count&&<p className="empty">没有符合条件的票。保留右侧上一张票的记录。</p>}
 <div className="pages"><span>共 {fmt(list.length)} 票</span><button disabled={page===0} onClick={()=>setPage(page-1)}>上一页</button>
 <span>{count?page+1:0} / {count}</span><button disabled={page+1>=count} onClick={()=>setPage(page+1)}>下一页</button></div>
 </section>
 <section className="panel ticket"><div className="paneltitle"><h2 data-testid="selected">{s[0]}　{grade(s[2])}</h2><span className="pill neutral">{phase(s,at)}</span></div>
 <p className="small">{s[1]}　{fmt(s[17])} 件　{fmt(s[16]/1000,2)} kg　模板 {s[18]}</p>
 <div className="nodes">{times.map(([name,k])=><button key={name} disabled={k==null} className={k!=null&&k<=at?'happened':''} onClick={()=>k!=null&&seek(k)}><i/>{name}<b>{stamp(k)}</b></button>)}</div>
 <p className="small">扫描起 48 小时止于 {stamp(s[20])}</p>
 {v?<div className="box"><b>B{v[0]} · {v[8]} 票　{Number(data.pools[v[5]].model.replace('CONTRACT_',''))/1000} 米参照</b>
 <button className="link peers" onClick={()=>{search('B'+v[0]);limit('ALL');setPage(0)}}>查看同班票</button>
 <p>本票采购 {yuan(s[15])} 元　整班补差 {yuan(v[4])} 元</p><p>整班订位 {fmt(v[6]/1e6,3)} 吨 / {fmt(v[7]/1e9,2)} 方</p></div>:
 <div className="box"><b>{status[s[12]]} · 计入分母</b><p>本票未计收入。超期罚款金额未知。</p></div>}
 </section></div>
 </div>
}
