import {useState,Component,type ReactNode} from 'react'
import {createRoot} from 'react-dom/client'
import {num,pct,money,notes,exportRows,type Study} from './model'
import {Icon,Stat,List} from './ui'
import {Compare} from './Compare'
import {Warehouse} from './Warehouse'
import {Economy} from './Economy'
import {Truck,positions} from './Truck'
import './app.css'

const nav=[['compare','情景对照'],['warehouse','仓内回放'],['truck','装车剖面'],['ledger','经营核算']] as const
function Brand(){
  return <div className="brand">
    <svg width="38" height="38" viewBox="0 0 40 40" fill="none" aria-hidden="true">
      <path d="M20 1 38 11 20 21 2 11Z" fill="#079184"/><path d="M2 14 18 23V39L2 30Z" fill="#123953"/>
      <path d="M38 14 22 23V39L38 30Z" fill="#00746E"/><path d="M11 19v7l7 4" stroke="#fff" strokeWidth="3"/>
      <path d="m13 8 15 8v7" stroke="#f2faf8" strokeWidth="2.5"/>
    </svg>
    <b>Load<span>Agent</span></b>
  </div>
}
function exportOverview(study:Study) {
  exportRows('临沂仓运校准_12情景',['情景','编号','对照','样本票数','出仓票','退接票','到场48h内票','扫描48h内票','72h内发运票',
    '车次','载具附重kg','总容积装载率%','登记运费合计元','每车3000元零报价通过车次','报表单车毛利覆盖车次','实发'],
    Object.values(study.arms).map(x=>{
      const y=x.summary
      return [y.name,y.id,y.control,y.n,y.shipped,y.transferred,y.deadline.A.onTime,y.deadline.S.onTime,y.snapshots[2].shipped,y.trips,
        y.measures.tareG/1000,(y.measures.outerShare*100).toFixed(4),y.commercial.attached.freightFen/100,y.commercial.grossZeroQuoteCount,0,'禁止']
    }))
}
function App({study}:{study:Study}){
  const [id,pick]=useState('RETURN')
  const [section,select]=useState('compare')
  const [seed,choose]=useState('')
  const [transition,reset]=useState(0)
  const arm=study.arms[id]
  const s=arm.summary
  function open(tab:string,target='',scenario=id) {
    choose(target);select(tab);pick(scenario);reset(v=>v+1)
    window.scrollTo({top:0,behavior:'instant'})
  }
  function example(name:string){
    const key=name.startsWith('双层')?'TIER':name.startsWith('隔板')?'MIX':'STRICT'
    const tr=study.arms[key].trips.find(t=>key==='TIER'?t.decks.length:key==='MIX'?t.dividers.length:t.truckWaitS>0)
    if(tr)open('truck',tr.id,key)
  }
  const total=study.receipt.totals
  return <>
    <header><div className="container topbar">
      <Brand/>
      <nav aria-label="研究视图">{nav.map(([k,title])=><button key={k} data-page={k} aria-current={section===k?'page':undefined} onClick={()=>open(k)}><Icon id={k}/>{title}</button>)}</nav>
      <div className="tools">
        <span className="verified" title="本地数据完整性已校验"><i/>离线只读</span>
        <button className="primary" onClick={()=>exportOverview(study)}><Icon id="down" size={17}/>导出对照表</button>
      </div>
    </div></header>
    <main className="container">
      <div className="heading">
        <div><span className="overline">临沂仓运研究　 /　2026.04.01　·　12 条候选专线　25 个候选点</span>
          <h1>{section==='compare'?'仓配与发运对照':section==='warehouse'?'仓内作业回放':section==='truck'?'整票装车剖面':'单车经营核算'}</h1>
          <p>{notes[id]}</p></div>
        <label className="arm-select"><span>当前情景</span>
          <select data-arm aria-label="当前情景" value={id} onChange={e=>open(section,'',e.target.value)}>
            {Object.values(study.arms).map(a=><option key={a.sc.id} value={a.sc.id}>{a.sc.name}　{a.sc.id}</option>)}
          </select>
        </label>
      </div>
      <section className="strip" aria-label="关键指标">
        <Stat label="正常离场" value={s.shipped} suffix={' / '+num(s.n)+' 票'} small={s.transferred==null?'留置 '+num(s.uncredited)+' 票':'另有 '+num(s.transferred)+' 票异常退接'}/>
        <Stat label="扫描后 48 小时内离场" value={s.deadline.S.onTime} suffix="票" small={'占全样本 '+pct(s.deadline.S.pAll)+' · 迟发 '+s.deadline.S.late+' 票'}/>
        <Stat label="模拟车次" value={s.trips} suffix="趟" small={'单票车 '+s.vehicles.single+' 趟'}/>
        <Stat label="外廓装载率" value={pct(s.measures.outerShare,2)} small={'申报体积占比 '+pct(s.measures.declaredShare,2)}/>
        <Stat label="单车运费最高值" value={money(s.commercial.bestGrossRoomFen+300000)} small="按票归集 · 未扣车费"/>
      </section>
      <div key={transition}>
        {section==='compare'?<Compare study={study} arm={arm} pick={k=>{pick(k);choose('')}} open={open}/>:section==='warehouse'?
          <Warehouse arm={arm} seed={seed} toTruck={k=>open('truck',k)}/>:section==='truck'?
          <Truck arm={arm} seed={seed} trace={k=>open('warehouse',k)} example={example}/>:
          <Economy arm={arm} study={study} vehicle={k=>open('truck',k)}/>}
      </div>
      <footer>
        <div><b>{study.version}</b><span>仿真记录只读回放。企业登记与工程假设并用，禁止实发。</span></div>
        <details><summary>核验依据</summary>
          <p>AnyLogic 8.9.10 个人学习版，两个原生审计工程。旧版 BASE 的事件时钟和全部结果与封存版本相同。页面仅索引已有时刻。48 小时包含恰好到期，处罚金额未知。</p>
          <List items={[['不同订单',num(s.n)+' 票'],['12 个情景内的订单记录',num(total.orders)],['作业',num(total.ops)],['资源占用记录',num(total.locks)]]}/>
          <p>审计清单 SHA-256</p><code>{study.audit}</code>
        </details>
      </footer>
    </main>
  </>
}

function Warning(){
  return <main className="container standalone" role="alert"><h1>未能载入仿真记录</h1><p>请使用完整的离线文件和支持本地解压的新版 Chrome 或 Edge。核验未完成时，页面不会显示任何试算结果。</p></main>
}
class Boundary extends Component<{children:ReactNode},{bad:boolean}>{
  state={bad:false}
  static getDerivedStateFromError(){return {bad:true}}
  render(){return this.state.bad?<Warning/>:this.props.children}
}
async function start():Promise<Study> {
  const node=document.querySelector<HTMLScriptElement>('#bundle')!
  const bytes=Uint8Array.from(atob(node.textContent!.trim()),x=>x.charCodeAt(0))
  const raw=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
  const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',raw)),x=>x.toString(16).padStart(2,'0')).join('')
  if(sha!==node.dataset.sha)throw Error('校验失败')
  const data=JSON.parse(new TextDecoder().decode(raw)) as Study
  if(data.production!==false||data.release!==false||data.optimization!==false||!data.receipt.controlExact||
    data.receipt.gates.dispatch!=='BLOCKED'||data.version!=='LY-OPS-1.0'||Object.keys(data.arms).length!==12)throw Error('范围不符')
  for(const [key,a] of Object.entries(data.arms)){
    if(!notes[key]||a.audit.status!=='PASS'||a.orders.length!==1399||a.summary.id!==key||a.trips.length!==a.summary.trips||
      a.ops.length!==a.audit.ops||a.locks.length!==a.audit.locks||a.stage.length!==a.summary.units||a.orders.filter(x=>x.exit!==null).length!==a.summary.shipped)
      throw Error('账本不完整')
    const jobs=new Map<string,typeof a.ops>()
    for(const op of a.ops)if(op[0].startsWith('T')){
      if(!jobs.has(op[0]))jobs.set(op[0],[])
      jobs.get(op[0])!.push(op)
    }
    for(const t of a.trips)positions(a,t,jobs.get(t.id)??[])
  }
  return data
}
const root=createRoot(document.getElementById('root')!)
start().then(study=>root.render(<Boundary><App study={study}/></Boundary>)).catch(()=>root.render(<Warning/>))
