import type {WebGLRenderer} from 'three'

/** Dispose the scene immediately. React may reuse the canvas for the next unit
 * in the same commit, in which case losing its context would blank the new view. */
export function retire(renderer:WebGLRenderer){
  const canvas=renderer.domElement
  renderer.dispose()
  queueMicrotask(()=>{
    if(!canvas.isConnected && !renderer.getContext().isContextLost())renderer.forceContextLoss()
  })
}
