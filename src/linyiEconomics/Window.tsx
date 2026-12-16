import {useState} from 'react'
import {type Data,int,met,money} from './data'
import {Choice,Line,Save,Stat,Table,Title} from './common'

export function WindowView({f}:{f:Data}){
  const [scope,setScope]=useState(1),[group,setGroup]=useState(0),[shape,setShape]=useState(1),[gate,setGate]=useState(0)
  const q=f.robust.filter(z=>z.scope===(scope?'STANDARD':'STRICT')&&z.group===(group?'SENDER':'STOP')&&z.shape===(shape?'ONE':'FREE'))
  const most=q[4],field=gate?'floorTarget':'floorZero'
  const n=most[field]
  const focus=f.point, day=f.first
  const points=Array.from(new Set(q.flatMap(r=>r.points)))
  return <>
    <section>
      <Title side={<Save f={f} n="13" label="全部口径"/>}>一辆车要过哪些关</Title>
      <p className="quiet">先要求净运费减整车费至少为 3,000 元，并且比同货委托至少省 1 分，再看作业后余额。单层仅限制投影总面积，允许忽略单列所需长度。</p>
      <div className="switches">
        <Choice id="scope" label="货源范围" items={['严格 197','假设补齐至 640']} set={setScope} value={scope}/>
        <Choice id="direction" label="货源归属" items={['同点','同部门同点']} set={setGroup} value={group}/>
        <Choice id="shape" label="地板约束" items={['不计地板','单层面积']} set={setShape} value={shape}/>
        <Choice id="gate" label="作业后要求" items={['作业后保本','作业后留 3,000']} set={setGate} value={gate}/>
      </div>
      <div className="stats inset" aria-live="polite">
        <Stat label="30 天同方向扫描窗口" value={int(most.windows)} id="windowCount" hint="窗口可重叠，不能视为独立班次"/>
        <Stat label="17.5 米车尚未排除" value={int(n)+' 个窗口'} id="windowRemaining" hint={n?'仍需用整票和实际空间复查':'这套条件下未留下候选'}/>
        <Stat label="17.5 米作业后最高上界 · 元" value={money(most.bestStar)} id="windowCeiling" hint="每个窗口取乐观上界后再取最大"/>
      </div>
      <Table id="screen" head={['车型','毛利初筛','节省初筛','两者同窗','加作业后条件','作业后最高上界']} rows={q.map(v=>[
        met(v.length),int(v.net),int(v.cheaper),int(v.pre),<strong>{int(v[field])}</strong>,money(v.bestStar)])}/>
      <p className="note">{!gate&&points.length?'待核目的点包括 '+points.join('、')+'。':'没有窗口通过全部必要条件。'}
        {!!n&&shape===1&&<b>保留所有重复到货，只恢复固定单列摆放，候选窗口就降为 0。</b>}
        毛利和节省分别检查，共同过线也可能依赖不同的票。窗口数不能当作可发车次数。</p>
    </section>
    <div className="columns">
      <section><Title>单层面积留下的窗口，经得起复查吗</Title>
        <p>下面固定为假设补齐至 640、单层面积和作业后保本。全部候选集中在 {focus.stop}。该点有 {focus.n} 个常规模板，其中 {focus.strict} 个是严格候选。</p>
        <Table id="focus" head={['车型与范围','初筛剩余','仅每日首票','仅加回单列']} rows={focus.cases.map(r=>[
          met(r.length)+(r.group==='STOP'?' · 同点':' · 同部门'),r.windows,r.dailyCount,r.lineCount])}/>
        <p className="quiet">分别对照每个模板每天只取首次出现，或保留所有出现次数但恢复固定单列。两项检查相互独立。</p>
        <Save f={f} n="14" label="单点复核"/>
      </section>
      <section><Title>首日只有一处看似可行</Title>
        <p>仅看登记重方，{day.point} 的 {day.n} 票净额共 {money(day.net)} 元。按 13 米车计算。</p>
        <Line name="扣除整车及毛利目标后" value={money(day.net-day.fee-300000)+' 元'}/>
        <Line name={'每票最低等候 '+money(day.perTicket)+' 元'} value={money(day.n*day.perTicket)+' 元'}/>
        <Line name="固定靠台、查验与两端人工" value={money(day.fixed)+' 元'}/>
        <Line name="作业后至多剩下" value={money(day.margin)+' 元'}/>
        <p className="note">按作业后留 3,000 元的口径，还差 {money(-day.leftAfter)} 元。最小一票净额 8 元，少装任何一票都会降低这个上界。</p>
      </section>
    </div>
  </>
}
