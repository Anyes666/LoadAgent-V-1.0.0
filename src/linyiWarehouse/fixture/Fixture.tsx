import {useLayoutEffect, useRef, useState} from 'react'
import {layout, pose, type FixtureSpec, type FixtureUnit} from './motion'
import {viewport} from './viewport'
import './fixture.css'

export interface FixtureProps {
  unit: FixtureUnit
  specs: FixtureSpec
  step: string
  progress: number
}

export function Fixture({unit,specs,step,progress}: FixtureProps) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const view = useRef<ReturnType<typeof viewport>>(null)
  const [fallback,setFallback] = useState(false)
  const plan = layout(unit,specs)
  const q = pose(plan,step,progress)
  // Some hosts rebuild the display record every tick. Only a new unit or
  // changed dimensions require another set of GPU resources.
  const identity = JSON.stringify([unit.id,unit.carrier,unit.mm,unit.articleMm,unit.gridCols,
    unit.gridPitchMm,unit.gridOriginMm,unit.pieces,specs.deck_mm,specs.cap_mm,specs.gap_mm,specs.edge_mm])
  useLayoutEffect(() => {
    const element = canvas.current!
    const current = viewport(element,plan)
    view.current = current
    setFallback(!current)
    function lost(event: Event) {
      event.preventDefault()
      setFallback(true)
    }
    function restored() {
      setFallback(!current)
      current?.reset()
    }
    element.addEventListener('webglcontextlost',lost)
    element.addEventListener('webglcontextrestored',restored)
    return () => {
      element.removeEventListener('webglcontextlost',lost)
      element.removeEventListener('webglcontextrestored',restored)
      current?.dispose()
      view.current = null
    }
  },[identity])
  useLayoutEffect(() => {view.current?.update(q)},[identity,step,progress])
  const done = q.articles.filter(item => item.support === 'deck').length
  const operation = (step === 'FORM_PICK' ? '第 '+(q.index+1)+' 件 · ' : '') + q.operation
  return <div className="ly-fixture">
    <canvas ref={canvas} role="img" aria-label={'专具动作示意，'+operation+'，已落位 '+done+' 件'}/>
    <div className="ly-fixture-status">{operation}</div>
    {fallback ? <div className="ly-fixture-fallback" role="status">
      <strong>当前设备无法显示三维视图</strong>
      <span>已落位 {done} / {unit.pieces} 件</span>
      <span>专具尺寸 {unit.mm.join(' × ')} 毫米</span>
    </div> : <>
      <div className="ly-fixture-help">拖拽旋转 · 滚轮缩放 · 右键平移</div>
      <div className="ly-fixture-tools" role="group" aria-label="专具视角">
        <button type="button" aria-label="放大" onClick={() => view.current?.zoom(1.25)}>＋</button>
        <button type="button" aria-label="缩小" onClick={() => view.current?.zoom(.8)}>−</button>
        <button type="button" onClick={() => view.current?.reset(true)}>俯视</button>
        <button type="button" onClick={() => view.current?.reset()}>复位</button>
      </div>
    </>}
  </div>
}
