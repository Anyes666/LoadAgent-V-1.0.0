import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Scene } from './Scene'
import { Ledger, Verification } from './Records'
import { simulate } from './simulate'
import { Playback } from './playback'
import { Brand,Icon,type Glyph } from './Icons'
import { samples,devices,fingerprint,saveFile,type Focus } from './columns'
import { notes } from './facts'
import type { Mode,CameraName } from './view'
import type { Block,Proof,ScenarioCode,Shift } from './types'
import './style.css'

declare const __LY_INPUT__: Shift
declare const __LY_GEOMETRY__: Block[]
declare const __LY_PROOF__: Proof
const input=__LY_INPUT__,blocks=__LY_GEOMETRY__,proof=__LY_PROOF__
const tabs:[string,Glyph][]=[['仿真现场','cube'],['作业台账','list'],['模型核验','shield']]
function Workbench() {
  const [code,setCode]=useState<ScenarioCode>('NORMAL')
  const [tab,setTab]=useState(0)
  const [selected,setSelected]=useState(samples.NORMAL[0])
  const [mode,setMode]=useState<Mode>({key:samples.NORMAL[2],revision:0,top:false})
  const [expanded,setExpanded]=useState(false)
  const [t,setT]=useState(samples.NORMAL[1])
  const [speed,setSpeed]=useState(5)
  const [playing,setPlaying]=useState(false)
  const [full,setFull]=useState(false)
  const [current,setCurrent]=useState('')
  const [notice,setNotice]=useState(false)
  const sim=useMemo(()=>new Playback(input,simulate(input,code)),[code])
  const limit=full?sim.data.ends:sim.data.cut
  const h=useRef(t)
  h.current=t
  useEffect(()=>{
    let mounted=true
    setCurrent('')
    fingerprint(sim.data).then(s=>{if(mounted)setCurrent(s)}).catch(()=>{if(mounted)setCurrent('unsupported')})
    return ()=>{mounted=false}
  },[sim])
  useEffect(()=>{
    if (!playing) return
    let id=0,prev=performance.now(),value=h.current
    function draw(ts:number) {
      if (!document.hidden&&ts-prev>=24) {
        value=Math.min(limit,value+Math.min((ts-prev)/1000,.5)*speed)
        prev=ts
        setT(value)
        if (value>=limit) {setPlaying(false);return}
      } else if (document.hidden) prev=ts
      id=requestAnimationFrame(draw)
    }
    id=requestAnimationFrame(draw)
    return ()=>cancelAnimationFrame(id)
  },[playing,speed,limit])
  const play=useCallback(()=>{
    if (h.current>=limit) {h.current=0;setT(0)}
    setPlaying(v=>!v)
  },[limit])
  useEffect(()=>{
    const fn=(ev:KeyboardEvent)=>{
      if(ev.key==='Escape') {setExpanded(false);setNotice(false)}
      const node=ev.target as HTMLElement
      if(tab===0 && ev.code==='Space' && !node.closest('input,select,button,textarea,a')&&!ev.repeat) {
        ev.preventDefault()
        play()
      }
    }
    window.addEventListener('keydown',fn)
    return ()=>window.removeEventListener('keydown',fn)
  },[tab,play])
  function changeHorizon(all:boolean) {
    setFull(all)
    setPlaying(false)
    if (!all && t>sim.data.cut) setT(sim.data.cut)
    if (all && !full) setSpeed(1800)
    if (!all && speed>300) setSpeed(60)
  }
  function jump(seconds:number) {
    if(!Number.isFinite(seconds)||seconds<0) return
    setPlaying(false)
    if(seconds>sim.data.cut) {
      setFull(true)
      if(!full)setSpeed(1800)
    }
    h.current=Math.min(seconds,sim.data.ends)
    setT(h.current)
  }
  function camera(key:CameraName,top=false) {
    setMode(prev=>({key,top,revision:prev.revision+1}))
  }
  const focus:Focus=(id,at,view)=>{
    const supported=devices.includes(id)||input.lots.some(u=>u.id===id)||input.trips.some(tr=>tr.id===id)
    if(!supported)return
    setTab(0)
    setSelected(id)
    if (at!==undefined) {
      if (at<=sim.data.cut && full && t>sim.data.cut) changeHorizon(false)
      jump(at)
    }
    if (view) camera(view)
    else if(mode.key==='follow'||mode.key==='dock')camera(mode.key,mode.top)
  }
  function change(c:ScenarioCode) {
    setCode(c)
    setPlaying(false)
    const [target,time,view]=samples[c]
    setSelected(target)
    setFull(time>sim.data.cut)
    setT(time)
    setSpeed(time>sim.data.cut?1800:5)
    camera(view)
    setNotice(false)
  }
  const trusted=current===proof.digests[code]
  const banner=code!=='NORMAL' || notice
  return <div className={'shell '+(tab===0?'workspace':'report')+(expanded?' maximize':'')}>
    {!expanded&&<>
      <header className="mast">
        <Brand/>
        <nav aria-label="工作区">{tabs.map(([name,icon],i)=>
          <button key={name} className={i===tab?'current':''} aria-current={i===tab?'page':undefined}
           onClick={()=>{setTab(i);setPlaying(false);setNotice(false)}}><Icon name={icon} size={17}/>{name}</button>)}</nav>
        <div className="actions">
          <button className={'verified '+(trusted?'ok':'')} onClick={()=>{setTab(2);setPlaying(false)}} title="查看与 AnyLogic 的核对记录">
            <Icon name="shield" size={16}/>{trusted?'与 AnyLogic 一致':current==='unsupported'?'本机未核验':current?'结果有差异':'核对中'}</button>
          <div className="select switcher">
            <Icon name="layers" size={16}/>
            <select aria-label="选择情景" value={code} onChange={e=>change(e.target.value as ScenarioCode)}>
              {input.cases.map(c=><option key={c.id} value={c.id}>{c.label}</option>)}
            </select><Icon name="down" size={15}/>
          </div>
          <button className="out" aria-label="导出当前情景完整记录" title="导出当前情景的完整 JSON 记录"
            onClick={()=>saveFile('临沂仓配_'+code+'.json',JSON.stringify(sim.data))}><Icon name="download" size={17}/><span>导出记录</span></button>
        </div>
      </header>
      {tab===0&&banner&&<div className="scenario-note"><Icon name="info" size={16}/><span>{notes[code]}</span></div>}
    </>}
    {tab===0?<main className="field">
      <Scene {...{sim,selected,t,focus,jump,blocks,mode,camera,playing,play,speed,setSpeed,full,changeHorizon,expanded,setExpanded}}/>
    </main>:tab===1?<Ledger sim={sim} focus={focus}/>:<Verification {...{sim,proof,current,change}}/>}
    {!expanded&&tab===0&&<footer>
      <button onClick={()=>{setNotice(v=>!v)}} aria-pressed={notice} disabled={code!=='NORMAL'}>
        <Icon name="info" size={14}/> 固定车单 · 整票同车 · 模拟结果不作实车放行依据</button>
      <span>12 条候选专线 · 25 个候选点 · 本班 8 点</span>
    </footer>}
  </div>
}
createRoot(document.getElementById('root')!).render(<Workbench/>)
