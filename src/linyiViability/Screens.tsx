import {useState} from 'react'
import {Evidence, Scope, pretty, yuan, delta, tone, download} from './ledger'

const lengths=[4200,6800,9600,13000,17500]
const interpreters:Record<string,string>={
 ONE:'装具之间不叠放。按各具直立底面积相加，免去间距与通道。',
 PAIR60:'同票同型同底面，最多两层，上部总毛重假设不超过 60 kg。',
 PAIR120:'同票同型同底面，最多两层，上部总毛重假设不超过 120 kg。',
 TRIPLE120:'同票同型同底面，最多三层。仅限未标禁压的散件和组合包，假设每具可承受上方共 120 kg。',
 IDEAL2:'把所有底面积除以二，放宽同票、承压及禁压要求。只能用于排除。',
 IDEAL3:'把所有底面积除以三，放宽同票、承压及禁压要求。只能用于排除。',
 FREE:'只核含装具重量和体积，放开摆放限制。对委托的节省另按原委托班逐班核算。',
 BARE:'只用登记重量和体积。装具及新作业流程尚未定义，无法计算作业后的余款。'
}
export function Screens({f}:{f:Evidence}){
  const [basis,clock]=useState('EXT')
  const [scope,pick]=useState<Scope>('ALL')
  const [len,choose]=useState(17500)
  const [name,set]=useState('TRIPLE120')
  const matches=f.stats.filter(t=>t.scope===scope&&t.clock===basis)
  const list=matches.filter(t=>t.length===len)
  const t=list.find(t=>t.side===name)!
  const cash=list.find(t=>t.side==='FREE')!
  const height=t.length===4200?2100:2900
  const ly=f.geometry.layers.filter(x=>x.clearance===height)
  const opt=ly.find(x=>x.side===name)
  const axis=Math.ceil(Math.max(t.fee+300000,...list.map(x=>x.maxA))/200000)*200000
  const width=(v:number)=>(100*v/axis)+'%'
  const exportBounds=()=>download('本仓单车必要条件_'+basis+'_'+scope+'_'+len,[
    ['时钟','集合','毫米','口径','窗数','车费分','净运费上界分','作业后余款上界分','达标未排除窗','扣作业达标未排除窗','相对委托增益上界分'],
    ...list.map(r=>[basis,scope,len,r.side,r.windows,r.fee,r.maxA,r.maxDirect,r.target,r.targetDirect,r.gainMax])])
  return <>
    <section className="panel filters">
      <label>扫描时钟<select id="basis" value={basis} onChange={e=>clock(e.target.value)}>
        <option value="EXT">原委托 EXT</option><option value="LOCAL">本仓制备 LOCAL</option></select></label>
      <label>货源范围<select id="scope" value={scope} onChange={e=>pick(e.target.value as Scope)}>
        <option value="ALL">同点全部副本</option><option value="FIRST">每日每模板首份</option><option value="SENDER">同点按发货部门细分</option></select></label>
      <div><span>合同车长（米）</span><div className="choices" role="group" aria-label="合同车长">
        {lengths.map(l=><button key={l} data-len={l} aria-pressed={l===len} onClick={()=>choose(l)}>{l/1000}</button>)}
      </div></div>
    </section>
    <div className="split graph">
      <section className="panel">
        <div className="between"><h2>整车能归入多少净运费</h2><small>分口径的最高上界 · 元</small></div>
        <div className="legend"><span>选一行查看</span><span>车费 {yuan(t.fee)}</span><span>加毛利目标 {yuan(t.fee+300000)}</span></div>
        <div role="group" aria-label="叠放口径" className="screenRows">
          {list.map(row=><button key={row.side} data-side={row.side} aria-pressed={row.side===name} onClick={()=>set(row.side)}>
            <span>{f.sideNames[row.side]}</span>
            <span className="hbar"><span style={{width:width(row.maxA)}}/>
              <i style={{left:width(t.fee)}}/><i style={{left:width(t.fee+300000)}}/></span>
            <b>{yuan(row.maxA)}</b>
          </button>)}
        </div>
        <p>基于 {pretty(t.tickets)} 票严格准入样本和 {pretty(t.windows)} 个可重叠窗口。每窗最多覆盖扫描后 48 小时，同一票可能出现在多个窗口。</p>
      </section>
      <section className="panel selected">
        <small>{len/1000} 米合同车　/　{t.side}</small>
        <h2>{f.sideNames[name]}</h2><p>{interpreters[name]}</p>
        {opt&&<p>在 {height/1000} 米净高下，{f.geometry.templates} 个模板中，{opt.reduced} 个所需投影下界降低。相对单层，总投影下界减少 {(100*(1-opt.area6/ly[0].area6)).toFixed(1)}%。</p>}
        <dl className="kv" aria-live="polite">
          <div><dt>净运费上界</dt><dd id="maxA">{yuan(t.maxA)}</dd></div>
          <div><dt>减车费后的 A 上界</dt><dd className={tone(t.maxA-t.fee)}>{delta(t.maxA-t.fee)}</dd></div>
          <div><dt>扣作业后 B* 上界</dt><dd id="maxDirect">{t.maxDirect===null?'未定义':delta(t.maxDirect-t.fee)}</dd></div>
          <div><dt>A 达标未排除的窗口</dt><dd id="okA">{t.target}</dd></div>
          <div><dt>B* 达标未排除的窗口</dt><dd>{t.targetDirect??'未定义'}</dd></div>
        </dl>
        <p>达到上界仍需同时满足时间、几何、承压、固定和车辆条件。各列峰值可能出现在不同的窗口。</p>
      </section>
    </div>
    <section className="panel">
      <div className="between"><h2>同一口径下的五种车</h2><button className="link" id="export" onClick={exportBounds}>导出本车型八种口径 ↓</button></div>
      <div className="scroll"><table><thead><tr>{['车长','车费','A 上界','A ≥ 3,000 未排除窗','B* 上界','B* ≥ 3,000 所需最高车费'].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{matches.filter(x=>x.side===name).map(v=><tr key={v.length} className={len===v.length?'current':''}>
          <td>{v.length/1000} 米</td><td>{yuan(v.fee)}</td><td>{delta(v.maxA-v.fee)}</td><td>{v.target}</td>
          <td>{v.maxDirect===null?'—':delta(v.maxDirect-v.fee)}</td>
          <td>{v.maxDirect===null?'—':v.maxDirect<300000?'零车费仍不足':yuan(v.maxDirect-300000)}</td></tr>)}</tbody>
      </table></div>
      <small>车价以 3 批 13 米合同登记的中位数 7,300 元为锚点，按既有曲线推算。表内金额单位为元，实际分线路报价未知。</small>
    </section>
    <section className="panel caution">
      <h2>企业整体与单车毛利分开算</h2>
      {cash.gainMax===undefined?<p>相对原委托的节省只在 EXT 和同点全部副本组合下核算。<button className="link" onClick={()=>{clock('EXT');pick('ALL');set('FREE')}}>查看原委托对照</button></p>:
      <p>以含具仅重方为最宽松条件，固定其他委托班和工资不变，所选车长的企业增益上界为 <b id="cash">{delta(cash.gainMax)} 元</b>。逐窗同时未排除 A 达标和企业增益为正的有 {cash.jointA} 个。此项不适用于移除包装的口径。</p>}
      <p>不允许把具内承压当作整托可叠证明。本仓分析仅覆盖严格准入模板，完整回放仍保留所有订单。</p>
    </section>
  </>
}
