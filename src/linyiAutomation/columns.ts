import type { Result, ScenarioCode } from './types'
import type { CameraName } from './view'
export type Focus=(id:string,at?:number,camera?:CameraName)=>void
export type Jump=(t:number)=>void
export const samples:Record<ScenarioCode,[string,number,CameraName]>={
  NORMAL:['S006.1',2269,'bridge'],MAINT:['GRIP',954,'packing'],HOLD:['S003.1',90,'inlet'],
  TRUCK:['T03',1345,'gate'],ARRIVE:['T01',3070,'dock'],SAFETY:['T04',10015,'dock'],
  ROAD:['T01',187200,'hall'],AGE:['S001.1',124,'inlet'],BILL:['T01',3348,'dock'],
}
export const devices=['DWS','SPLIT','GRIP','TRAY_LIFT','FILM','PAD','C1','C2','G1','G2','F1','F2','N6','N7','P1']
export function saveFile(name:string,data:string,content='application/json') {
  const url=URL.createObjectURL(new Blob([data],{type:content+';charset=utf-8'}))
  const link=document.createElement('a')
  link.download=name
  link.href=url
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(()=>URL.revokeObjectURL(url),2000)
}
export function diff(a:unknown,b:unknown,p='记录'):string {
  if (Object.is(a,b)) return ''
  if (Array.isArray(a)&&Array.isArray(b)) {
    if (a.length!==b.length) return p+' 的行数或列数不同'
    for (let j=0;j<a.length;j++) {
      const out=diff(a[j],b[j],p+'['+j+']')
      if (out) return out
    }
    return ''
  }
  if (a && b && typeof a==='object' && typeof b==='object') {
    const left=a as Record<string,unknown>,right=b as Record<string,unknown>
    const keys=Object.keys(left)
    if (keys.length!==Object.keys(right).length) return p+' 字段数量不同'
    for (const k of keys) {
      if (!Object.hasOwn(right,k)) return p+'.'+k+' 字段缺失'
      const out=diff(left[k],right[k],p+'.'+k)
      if (out) return out
    }
    return ''
  }
  return p+' 的值不同'
}
export async function fingerprint(result:Result) {
  const arr=new TextEncoder().encode(JSON.stringify(result))
  const hash=await crypto.subtle.digest('SHA-256',arr)
  return Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,'0')).join('')
}
