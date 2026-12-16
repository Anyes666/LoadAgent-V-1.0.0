import * as T from 'three'
import type { Shift } from './types'

type Panel={x:number;y:number;h:number;w:number;d:number;angle?:number;vertical?:boolean}
export function dress(scene:T.Scene,shift:Shift) {
  const g=shift.geom
  function stamp(c:HTMLCanvasElement,r:Panel,opacity=1){
    const tex=new T.CanvasTexture(c)
    tex.colorSpace=T.SRGBColorSpace
    tex.anisotropy=8
    const material=new T.MeshBasicMaterial({map:tex,transparent:true,opacity,depthWrite:false})
    const plane=new T.Mesh(new T.PlaneGeometry(r.w,r.d),material)
    if(!r.vertical)plane.rotation.x=-Math.PI/2
    if(r.angle)plane.rotateZ(r.angle)
    plane.position.set(r.x,r.h,r.y)
    plane.renderOrder=2
    scene.add(plane)
  }
  const canvas=(w:number,h:number)=>{
    const el=document.createElement('canvas')
    el.width=w;el.height=h
    return el
  }
  function title(word:string,r:Panel,bg:string,ink='#f5faf8'){
    const c=canvas(576,132),ctx=c.getContext('2d')!
    ctx.fillStyle=bg;ctx.fillRect(0,0,576,132)
    ctx.fillStyle=ink
    ctx.font='bold 85px "Microsoft YaHei",sans-serif'
    ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(word,288,71,526)
    stamp(c,r)
  }
  // Wear, control joints and wayfinding are flat paint, without extra collision volumes.
  const pat=canvas(768,768),p=pat.getContext('2d')!
  p.fillStyle='#f7fcff';p.fillRect(0,0,768,768)
  let seed=91453
  const rand=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296)
  for(let j=0;j<57000;j++){
    p.fillStyle='rgba(75,86,88,'+(rand()*.11)+')'
    p.fillRect(rand()*768,rand()*768,rand()*5,rand()*4)
  }
  p.strokeStyle='#8e9c9d';p.lineWidth=3;p.strokeRect(0,0,768,768)
  p.strokeStyle='#d5e2e5';p.lineWidth=2;p.strokeRect(3,3,762,762)
  const tile=new T.CanvasTexture(pat)
  tile.colorSpace=T.SRGBColorSpace;tile.wrapS=tile.wrapT=T.RepeatWrapping
  tile.repeat.set(16,16);tile.anisotropy=8
  const floor=new T.Mesh(new T.PlaneGeometry(72,72),new T.MeshBasicMaterial({map:tile,transparent:true,premultipliedAlpha:true,blending:T.MultiplyBlending,depthWrite:false}))
  floor.rotation.x=-Math.PI/2;floor.position.set(36,.0185,36);floor.renderOrder=1;scene.add(floor)

  // Distinguish the shared apron from the internal slab, and registration from dispatch.
  const paving=canvas(640,640),ac=paving.getContext('2d')!
  ac.fillStyle='#f6f9fd';ac.fillRect(0,0,640,640)
  for(let j=0;j<63000;j++){
    ac.fillStyle=rand()>.4?'rgba(60,73,87,.22)':'rgba(87,97,116,.12)'
    ac.fillRect(rand()*640,rand()*640,rand()*4+1,rand()*4+1)
  }
  const roadTexture=new T.CanvasTexture(paving)
  roadTexture.wrapS=roadTexture.wrapT=T.RepeatWrapping
  roadTexture.colorSpace=T.SRGBColorSpace;roadTexture.repeat.set(21,24)
  const pavingMat=new T.MeshBasicMaterial({map:roadTexture,transparent:true,premultipliedAlpha:true,blending:T.MultiplyBlending,depthWrite:false})
  const asphalt=new T.Mesh(new T.PlaneGeometry(79,85),pavingMat)
  asphalt.rotation.x=-Math.PI/2;asphalt.position.set(36,-1.097,-42.5)
  scene.add(asphalt)
  const traffic=canvas(480,2048),road=traffic.getContext('2d')!
  road.strokeStyle='#e6ebe6';road.lineWidth=18
  for(let j=0;j<2;j++){
    const dy=668+j*895
    road.beginPath();road.moveTo(168,dy);road.lineTo(240,dy-101);road.lineTo(312,dy);road.stroke()
    road.fillStyle='#e6ebe6';road.fillRect(229,dy-68,22,178)
    for(const s of [-1,1]){
      road.fillStyle='rgba(38,48,60,.065)'
      for(let r=0;r<9;r++)road.fillRect(240+s*118-12+r*3,0,2,2048)
    }
  }
  // Only the two travel lanes are modelled. A hatched neutral strip separates them.
  const hatch=canvas(256,1024),hz=hatch.getContext('2d')!
  hz.strokeStyle='#f1ce7a';hz.lineWidth=11;hz.strokeRect(6,5,244,1014)
  for(let i=0;i<7;i++){
    const y=1016-i*137
    hz.beginPath();hz.moveTo(6,y);hz.lineTo(128,y-100);hz.lineTo(250,y);hz.stroke()
  }
  for(const y of [-6,-18,-31,-43,-55,-67,-79])stamp(hatch,{x:63,y,h:-1.074,w:2.45,d:10.8},.8)
  const yellow='#f4c270',asphaltInk='#304b57'
  for(let j=0;j<2;j++){
    const x=g.dock[j]/1000,number=j===0?'06':'07'
    for(const y of [-12,-26,-40,-64])stamp(traffic,{x,y,h:-1.07,w:3.4,d:14.5},.78)
    title('驶 出    '+number,{x,y:g.gateY/1000+1.74,h:-1.069,w:3.04,d:.8},yellow,asphaltInk)
    title('核 验    '+number,{x,y:g.waitingY/1000+2.5,h:-1.069,w:3.08,d:.82},'#285666')
    title('出 场    '+number,{x,y:g.gateY/1000+.169,h:3.483,w:1.85,d:.319,vertical:true},'#254451')
    title('倒 车    '+number,{x,y:-3.92,h:-1.069,w:3.2,d:.78},'#efe4cc',asphaltInk)
    for(const s of [-1,1])title('N '+number,{x:x+s*2.89,y:-3,h:-1.068,w:1.49,d:.42},'#dce5e3',asphaltInk)
  }
  for(let i=0;i<g.feederLanes;i++)
    title('A '+String(i+1).padStart(2,'0'),{x:(g.feeder[0]+g.feederPitch[0]*i)/1000,y:59.12,h:.024,w:1.08,d:.36},'#254654')
  // Nested lane codes, direction arrows and painted keep-clear corners.
  for(let j=0;j<2;j++){
    const s=g.slot[j]/1000,x=g.dock[j]/1000,lane=g.shuttle[j]/1000
    const accent=j?'#216882':'#177a75'
    title('N 0'+(j+6),{x,y:.244,h:3.605,w:2.01,d:.415,vertical:true},'#183b49')
    title('N 0'+(j+6)+'   进厢',{x,y:1.49,h:.025,w:2.66,d:.6},accent)
    for(let k=0;k<g.slotY.length;k++){
      const front=g.slotY[k]/1000
      title('B'+(j+1)+'   暂存',{x:s,y:front-.995,h:.026,w:1.48,d:.293},accent)
      title('C'+(j+1)+'    接驳',{x:lane,y:front-.995,h:.026,w:1.48,d:.293},'#38646c')
      title('F'+(j+1)+'    取托',{x,y:front-.995,h:.026,w:1.48,d:.293},'#a96927')
      for(let r=0;r<7;r++){
        const at=front+r*g.slotPitch/1000
        const id=(j?'B':'A')+String(1+r+7*k).padStart(2,'0')
        title(id,{x:s+.925,y:at,h:.023,w:.55,d:.295,angle:Math.PI/2},'#ffffff00','#4b6b6e')
      }
    }
    const c=canvas(512,2048),ctx=c.getContext('2d')!
    ctx.fillStyle='#e9f4e7'
    for(const y of [310,1295]){
      for(const add of [0,100,200]){
        const b=y+add
        ctx.beginPath();ctx.moveTo(144,b+69);ctx.lineTo(256,b);ctx.lineTo(368,b+69)
        ctx.lineTo(368,b+107);ctx.lineTo(256,b+38);ctx.lineTo(144,b+107);ctx.fill()
      }
    }
    ctx.setLineDash([71,49]);ctx.lineWidth=10;ctx.strokeStyle='#f7fff9'
    for(const x of [71,441]){ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,2048);ctx.stroke()}
    for(const y of [13.8,22.3,30.8,39.3,47.8,56.3,64.8]){
      stamp(c,{x:lane,y,h:.023,w:1.93,d:8.5},.82)
    }
    for(const start of g.slotY){
      const h=canvas(512,2048),ctx=h.getContext('2d')!
      ctx.strokeStyle='#f6b747';ctx.lineWidth=12
      for(let p=0;p<7;p++){
        const mid=146.28+292.57*p
        for(const side of [-1,1])for(const front of [-1,1]){
          const edge=256+side*153
          ctx.beginPath();ctx.moveTo(edge-side*52,mid+front*118)
          ctx.lineTo(edge,mid+front*118);ctx.lineTo(edge,mid+front*64);ctx.stroke()
        }
      }
      stamp(h,{x,y:start/1000+5.1,h:.025,w:2.14,d:11.9})
    }
  }
  title('D W S    量  检',{x:13.5,y:70.32,h:.023,w:4.95,d:.84},'#277470')
  title('空 托    M 1',{x:15.1,y:17.05,h:.023,w:2.1,d:.43},'#315665')
  title('自 动 码 托',{x:11.7,y:22.68,h:.023,w:2.48,d:.55},'#277470')
  title('缠 膜  /  贴 标',{x:16.3,y:22.68,h:.023,w:2.48,d:.55},'#277470')
  title('接  驳  口',{x:20,y:23.59,h:.023,w:1.83,d:.375},'#315665')
  title('无 人 搬 运   /   主 通 道',{x:38,y:25.88,h:.023,w:6.72,d:1.08},'#476a78')
  title('值 守    P 1',{x:31.4,y:13.44,h:.023,w:3.32,d:.68},'#476a78')
}
