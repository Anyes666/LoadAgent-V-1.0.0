import React,{useState} from 'react'
import {Icon} from '../linyiAutomation/Icons'
import {Grid,Hint,Jump,OpsTable,Pager,Tag,Empty} from './common'
import {clock,csv,duration,fen,number,txt} from './words'
import type {Index,Nav,Order} from './types'

const status=(o:Order)=>o.exit==null?'留置':o.exit-o.scan>172800?'超时离场':'按时离场'
const why:Record<string,string>={
  UNRESOLVED:'历史货名不足以识别实物形态，无法确认可抓取面、支撑或专具类型。',
  REVIEW:'货名提示内装物、易碎、食品或流体风险。分流至人工核查，不假设复核成功。',
  SCOPE:'涉及鲜活线索，本研究未建立温控、保鲜或专用保护模型。',
  FORM_LIMIT:'专具装入、整票单元数量或车内排布未通过。保留全票，不将其中部分货物单独发车。',
  GROUP:'整票分组或单车承托数量受限。',HANDLING:'模型搬运设备适用条件不足。',
  PACKAGING:'原始包装或箱规条件不足以支持该自动作业。',FILM:'缠膜工位的包络或行程受限。',
  FORM_OFF:'该对照情景未开放专具通道。',PRECISION_BLOCK:'按旧版箱心和贴标坐标条件，该票不能完成全部单元作业。'
}
export function Bills({ix,nav,open}:{ix:Index,nav:Nav,open:string}){
  const [id,select]=useState(ix.ord.has(open)?open:ix.run.orders[0].id)
  const [query,search]=useState(''),[choice,filter]=useState(''),[page,pageTo]=useState(open?Math.max(0,Math.floor(ix.run.orders.findIndex(x=>x.id===open)/12)):0)
  const set=(w:string,c:string)=>{search(w);filter(c);pageTo(0);const first=listing(w,c)[0];if(first)select(first.id)}
  function listing(w:string,c:string){
    return ix.run.orders.filter(v=>{
      const b=ix.tickets.get(v.id)!
      return (!c||v.kind===c||status(v)===c||c===v.reason||c===v.holdArea)
        &&[v.id,b.stop,v.trip??'',txt(b.hint),txt(v.reason),...b.flags.map(txt)].join(' ').toUpperCase().includes(w.trim().toUpperCase())
    })
  }
  const rows=listing(query,choice)
  const r=ix.ord.get(id)!,b=ix.tickets.get(id)!,z=ix.a.orders[id],f=ix.data.fees[id]
  const waits=ix.data.terms[ix.s.id].waits
  const ops=[...(ix.ops.get(id)??[]),...b.units.flatMap(u=>ix.ops.get(u.id)??[])].sort((a,b)=>a[3]-b[3])
  function download(){
    csv(ix.s.id+'-运单台账',[
      ['情景','模拟票号','研究点','件','票重克','申报立方毫米','入仓估计','模拟离场','业务状态','留置原因','留置区','车次','前72小时已观察秒','至离场秒','超时秒（已离场）','罚金（未知）','票侧登记收入分','历史单票毛利分','历史结算干线分',
       '扫描排队秒','复核排队秒','收货服务秒','仅缺载具秒','仅缺暂存位秒','载具与暂存位同时不足秒','处理秒','等同车其他票秒','等门检完成秒','等月台秒','靠台至离场秒','前72小时超时暴露秒','单票直接人工秒'],
      ...rows.map(o=>{const t=ix.tickets.get(o.id)!,v=ix.a.orders[o.id],m=ix.data.fees[o.id]
        const parts=waits[o.id]
        return [ix.s.id,o.id,t.stop,t.pieces,t.weightG,t.declaredMm3,clock(o.scan),o.exit==null?'':clock(o.exit),status(o),o.reason?txt(o.reason):'',o.holdArea??'',o.trip,v.ageAtCutS,v.dwellS,v.overdueS,null,m.freightFen,m.reportedTicketFen,m.settledLineFen,
          v.inboundQueueS,v.reviewQueueS,v.serviceS,parts?.stockOnlyS,parts?.stageOnlyS,parts?.bothS,v.processingS,
          v.consolidationS,v.cargoWaitS,v.dockQueueS,v.dockServiceS,v.exposureAtCutS,v.directOperatorS]})])
  }
  return <>
    <div className="heading"><div><div className="overline">入仓至离场　/　全票留痕</div><h1>运单追溯</h1></div>
      <button className="primary" onClick={download}><Icon name="download"/>导出当前 {rows.length} 票</button></div>
    <div className="ledger-layout">
      <section className="panel ledger-index">
        <div className="searchline">
          <input placeholder="输入票号、研究点或车次" aria-label="搜索运单" value={query} onChange={e=>set(e.target.value,choice)}/>
          <select aria-label="运单筛选" value={choice} onChange={e=>set(query,e.target.value)}>
            <option value="">全部运单</option><option value="AUTO">普通托</option><option value="FORM">专具</option>
            <option>按时离场</option><option>超时离场</option><option value="HOLD">全部留置</option><option value="OVERFLOW">超出留置额度</option>
            {Object.keys(ix.a.summary.holdReasons).map(k=><option value={k} key={k}>{txt(k)}</option>)}
          </select>
        </div>
        <div className="list-cols bill"><span>模拟票号</span><span>研究点</span><span>件数</span><span>最终状态</span></div>
        {rows.slice(page*12,(page+1)*12).map(o=>{
          const t=ix.tickets.get(o.id)!
          return <button key={o.id} className="list-cols bill row" aria-pressed={o.id===id} onClick={()=>select(o.id)}>
            <b>{o.id}</b><span>{t.stop}</span><span>{t.pieces}</span><Tag tone={o.exit==null?'':o.exit-o.scan>172800?'amber':'green'}>{status(o)}</Tag>
          </button>
        })}
        {!rows.length&&<Empty/>}
        <Pager n={rows.length} per={12} page={page} set={v=>{pageTo(v);select(rows[v*12].id)}}/>
      </section>
      {!rows.length?<section className="panel block"><Hint>当前筛选下没有运单。</Hint></section>:
      <section className="panel block profile">
        <div className="panel-title"><h2>{b.id}　<span className="muted">{b.stop}</span></h2>
          <Tag tone={r.exit==null?'amber':'green'}>{r.exit==null?txt(r.reason):txt(r.kind)}</Tag></div>
        <Grid rows={[['件数',b.pieces+' 件'],['登记重量',number(b.weightG/1000,3)+' kg'],['申报体积',number(b.declaredMm3/1e9,4)+' m³'],
          ['模拟车次',r.trip?<Jump onClick={()=>nav.trip(r.trip!)}>{r.trip}</Jump>:'未发运'],['入仓估计',clock(r.scan)],['48 小时界线',clock(r.scan+172800)],
          ['完成人工或自动分流',clock(r.decision)],['模拟离场',clock(r.exit)]]}/>
        {r.exit==null?<Hint tone="gold">{why[r.reason!]??txt(r.reason)} {b.flags.map(txt).join('、')} {(b.issues??[]).map(txt).join('、')}
          {r.holdArea==='OVERFLOW'?' 超出留置额度，按收货端待处置需求登记。':' 占用模型的留置额度。'} 72 小时截面已观察 {duration(z.ageAtCutS)}。</Hint>:
          <>
            <div className="section-head"><h3>在仓时长分解</h3><b>{duration(z.dwellS)}</b></div>
            <div className="segments">{[
              ['收货及复核服务',z.serviceS],['收货与复核排队',z.inboundQueueS+(z.reviewQueueS??0)],
              ['仅缺载具',waits[id].stockOnlyS],['仅缺暂存位',waits[id].stageOnlyS],['两者同时不足',waits[id].bothS],
              ['处理至全票齐备',z.processingS],
              ['等同车其他票',z.consolidationS],['货等车至门检完成',z.cargoWaitS],['齐备后等月台',z.dockQueueS],['靠台至离场',z.dockServiceS]
            ].map(([n,v])=><div key={n}><span>{n}</span><i><b style={{width:v===0?'0':Math.max(.6,100*Number(v)/z.dwellS)+'%'}}/></i><b>{duration(v)}</b></div>)}</div>
            <p className="muted text">全票需同时获得 {b.units.length} 个暂存位和同数载具。按每段结束事件处理后的可用量拆分等待，两者同时不足的区间只计一次。</p>
            <div className="section-head"><h3>整票同车 · {b.units.length} 个作业单元</h3><span>点击查看动作</span></div>
            <div className="buttons">{b.units.map(u=><button key={u.id} className="secondary" onClick={()=>nav.unit(u.id)}>
              <Icon name="play" size={14}/>{u.id}　{u.pieces} 件</button>)}</div>
          </>}
        <div className="section-head"><h3>原表登记金额</h3><span>仅作历史参考</span></div>
        <Grid rows={[['合计运费',fen(f.freightFen)],['净运费',fen(f.netFreightFen)],['源报单票毛利',fen(f.reportedTicketFen)],['结算干线费',fen(f.settledLineFen)]]}/>
        <Hint>票号经过替换。未确认实物包装、实际入仓扫描、实际放行和罚金。各项账款保留原字段语义。</Hint>
        <div className="section-head"><h3>收货与作业记录 · {ops.length} 项</h3><Jump onClick={()=>nav.floor(r.decision)}>查看分流时刻</Jump></div>
        <OpsTable rows={ops} onPick={o=>ix.units.has(o[0])?nav.unit(o[0],o[1]):nav.floor(o[3])}/>
      </section>}
    </div>
  </>
}
