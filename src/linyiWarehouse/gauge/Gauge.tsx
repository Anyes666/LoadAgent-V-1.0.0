import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { FlatView, HallView, type View } from '../../linyiAutomation/view'
import { gaugeFrame, prepareGauge } from './replay'

import {withFeeder,type Feeder} from './feeder'

type GaugeProps = {scene: any; building: any; trace: any; time: number;feeder?:Feeder;ordinal?:number}

/**
 * A single teaching rig, driven entirely by the parent's absolute clock.
 * Use options(sources()).plugins from experiments/linyi_warehouse/teaching-source.mjs
 * when bundling so this shares the half-mm Playback implementation.
 */
export function Gauge({scene, building, trace, time,feeder,ordinal=0}: GaugeProps) {
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<View | null>(null)
  const [revision, reset] = useState(0)
  const [flat, setFlat] = useState(false)
  const [failure, setFailure] = useState('')
  const prepared = useMemo(() => {
    try {
      const source=prepareGauge(scene, building, trace)
      return {sim:feeder?withFeeder(source,building,feeder,ordinal):source, error:''}
    } catch (e) {
      return {sim:null, error:e instanceof TypeError ? '单托教学轨迹字段缺失' :
        e instanceof Error ? e.message : '单托教学轨迹不可用'}
    }
  }, [scene, building, trace, feeder, ordinal])
  const {sim} = prepared
  useLayoutEffect(() => {
    const node = host.current!
    setFailure('')
    setFlat(false)
    if (!sim) return
    let active: View
    try {
      active = new HallView(node, sim.shift, building, () => {})
    } catch {
      node.replaceChildren()
      active = new FlatView(node, building.plant)
      setFlat(true)
    }
    const canvas = node.querySelector('canvas')!
    Object.assign(canvas.style, {position:'absolute', inset:'0', width:'100%', height:'100%', display:'block'})
    canvas.setAttribute('aria-label', active instanceof HallView ?
      '单托单车教学模型。拖动旋转，滚轮缩放，双击复位' : '单托单车教学模型平面图')
    canvas.dataset.gauge = String(trace.sample.index)
    const lost = () => setFailure('三维上下文已中断，请重新打开该工况')
    canvas.addEventListener('webglcontextlost', lost)
    view.current = active
    return () => {
      canvas.removeEventListener('webglcontextlost', lost)
      view.current = null
      active.dispose()
    }
  }, [sim, building, trace])

  const validTime = Number.isFinite(time) && time >= 0
  useLayoutEffect(() => {
    if (!sim || !view.current || !validTime) return
    const state = gaugeFrame(sim, time)
    state.mode.revision = revision
    view.current.draw(state)
  }, [sim, time, validTime, revision])
  const ended = sim && time >= sim.instant(sim.shift.trips[0].id, 'EXIT', true)
  const error = prepared.error || failure || (!validTime ? '回放时刻无效' : '')
  const message = error || (ended ? '车辆已离场，后续路程无三维轨迹' : flat ? '当前设备使用平面回放' : '')
  return <div className="warehouse-gauge" style={{position:'relative', width:'100%', height:'100%',
    overflow:'hidden', background:'#dfe8ed', isolation:'isolate'}}>
    <div ref={host} onDoubleClick={() => reset(n => n+1)}
      style={{position:'absolute', inset:0, visibility:error ? 'hidden' : 'visible'}} />
    {message && <div role="status" style={{position:'absolute', left:'50%', bottom:error ? '48%' : '6%',
      transform:'translateX(-50%)', color:error ? '#883d2a' : '#16374a', background:'#fffffff5',
      borderRadius:6, padding:'8px 12px', fontSize:13, width:'max-content', maxWidth:'90%',
      textAlign:'center', boxShadow:'0 2px 12px #18344819'}}>{message}</div>}
  </div>
}
