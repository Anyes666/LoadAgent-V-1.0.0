import test from 'node:test'
import assert from 'node:assert/strict'
import {retire} from '../src/linyiWarehouse/retire.ts'
for(const [name,initial,final,lost,release] of [
  ['React unmount',true,false,false,1],
  ['React reuses canvas',true,true,false,0],
  ['canvas attached again before commit ends',false,true,false,0],
  ['context already lost',true,false,true,0]
]){
  test(name,async()=>{
    const domElement={isConnected:initial}
    let disposed=0,retired=0
    retire({domElement,dispose(){disposed++},forceContextLoss(){retired++},
      getContext:()=>({isContextLost:()=>lost})})
    assert.equal(disposed,1)
    assert.equal(retired,0)
    domElement.isConnected=final
    await Promise.resolve()
    assert.equal(retired,release)
  })
}
