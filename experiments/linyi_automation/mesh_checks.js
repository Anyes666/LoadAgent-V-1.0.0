// Read the rendered InstancedMesh transforms after ordinary timeline navigation.
// Evaluated by browser_check.py in a real WebGL2 page. The ledger is supplied by PLE.
async ({contacts,actuators,supports,finishing,magazines,geometry,trips,begin=0,finish=1e9})=>{
  const c=document.querySelector('canvas.model-canvas')
  const slider=document.querySelector('input[type="range"]')
  const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set
  const tick=()=>new Promise(done=>requestAnimationFrame(done))
  const requests=new Map(),sums={},actions={},bearings={},lots=new Set()
  let t=0,tag='',maxMm=0,maxRad=0
  const tally=(o,key)=>o[key]=(o[key]??0)+1
  const need=(ok,m)=>{if(!ok)throw new Error(tag+' at '+t+'s: '+m)}
  const close=(a,b,m)=>{
    const d=Math.abs(a-b)
    need(d<.02,m+' expected '+b+' observed '+a)
    maxMm=Math.max(maxMm,d)
  }
  const xyz=(a,b,m)=>b.forEach((v,i)=>close(a[i],v,m+' axis '+i))
  const expectAngle=(a,b)=>{
    const d=Math.abs(Math.atan2(Math.sin(a-b),Math.cos(a-b)))
    need(d<1e-5,'angle mismatch '+a+' vs '+b)
    maxRad=Math.max(maxRad,d)
  }
  function add(stamp,kind,entry){
    if(stamp<begin||stamp>finish)return
    if(!requests.has(stamp))requests.set(stamp,{support:[],poses:[],jacks:[],shelves:[],finishing:[],keys:new Set()})
    const event=requests.get(stamp)
    event[kind].push(entry)
    const expand=k=>{
      const keys=event.keys
      keys.add(k==='SPLIT'?'XR':k)
      if(k==='SPLIT')keys.add('XL')
      if(k==='FILM')keys.add('SPIN')
      if(k==='LABEL'){keys.add('GUIDE');keys.add('PISTON')}
      if(k==='GRIP'){keys.add('MAST');keys.add('SLIDE')}
      if(/^[CF][12]$/.test(k))keys.add(k+'base')
      if(/^G[12]$/.test(k)){
        for(const sub of ['L','R','wire0','wire1','wire2','wire3','motor'])keys.add(k+sub)
      }
    }
    if(kind==='jacks')for(const [name] of entry[3])event.keys.add(name)
    if(kind==='shelves'){
      event.keys.add('XL');event.keys.add('XR')
      for(let j=0;j<40;j++)event.keys.add('E'+j)
      return
    }
    if(kind==='finishing'){
      for(const name of ['NIP','WEB','tag'+entry[1]])event.keys.add(name)
      return
    }
    expand(entry[1])
    if(kind==='support')expand(entry[2])
  }
  // Every one of the five-point native sample groups contributes its midpoint.
  for(let i=2;i<contacts.length;i+=5)add(contacts[i][0],'support',contacts[i])
  for(const row of actuators)add(row[0],'poses',row)
  for(const row of supports)add(row[0],'jacks',row)
  for(const row of magazines)add(row[0],'shelves',row)
  for(const row of finishing)add(row[0],'finishing',row)
  let ramChecks=0,palletChecks=0,sealChecks=0
  const lookup=new Map(trips.map(v=>[v.id,v]))
  const top=v=>v.center[2]+v.size[2]/2,bottom=v=>v.center[2]-v.size[2]/2
  const size=(a,w,d,h)=>a.filter(p=>[w,d,h].every((n,i)=>Math.abs(p.size[i]-n)<.02))
  const report=[]
  let groups=0,rootReads=0,total=0
  const start=performance.now()
  for(const [stamp,frame] of [...requests].sort(([a],[b])=>a-b)){
    const {keys,support,poses}=frame
    t=stamp
    set.call(slider,t)
    slider.dispatchEvent(new Event('input',{bubbles:true}))
    await tick()
    for(let trial=0;Math.abs(Number(c.dataset.at)-t)>.001&&trial<10;trial++)await tick()
    need(Math.abs(Number(c.dataset.at)-t)<.001,'canvas did not redraw')
    const rows=c.readComponents([...keys])
    const groupsHere=new Map()
    for(const row of rows){
      if(!groupsHere.has(row.key))groupsHere.set(row.key,[])
      groupsHere.get(row.key).push(row)
    }
    total+=rows.length
    const get=k=>{
      const g=groupsHere.get(k)
      need(g?.length>0,'no rendered part '+k)
      return g
    }
    // Reconstruct a common datum from the component matrices. Belt cleats and rollers
    // have their own rotations, so use the load-bearing beams of those mechanisms.
    const origin=(k,b)=>{
      let parts=get(k)
      if(/^L\d/.test(k)||k==='PAD')parts=size(parts,94,1240,26)
      if(k==='TRAY_LIFT')parts=size(parts,1140,1240,90)
      need(parts.length,'missing datum '+k)
      for(const p of parts){xyz(p.origin,b,k);rootReads++}
    }
    const wheels=(object,pos)=>{
      const q=get(object).filter(p=>p.roll!==undefined)
      need(q.length>3,'missing wheel assemblies '+object)
      const idx=Number(object[1])-1
      for(const w of q){
        const dx=w.center[0]-pos[0],dy=w.center[1]-pos[1]
        if(object.startsWith('C')) {
          const [x0,y0]=geometry.cartHome[idx]
          expectAngle(w.roll,(pos[1]-y0+Math.sign(dx*dy)*(pos[0]-x0))/65)
        } else if(object.startsWith('F')) expectAngle(w.roll,(pos[1]-geometry.homeY)/(dy<1500?202.5:184))
        else expectAngle(w.roll,pos[1]/(dy< -lookup.get(object).box[0]?460:471))
      }
      tally(bearings,object)
    }
    for(const [,k,at,links] of frame.jacks) {
      tag=k+' jack'
      origin(k,at)
      if(k.endsWith('.ROLL')){
        const peak=Math.max(...get(k).map(top))
        close(peak,at[2]+88,'roll bar thickness')
        need(peak<=2988.01,'trailer roll above guide')
      }
      for(const [id,base,len] of links){
        if(!base){need(!groupsHere.has(id),'visible idle bridge tail');continue}
        const p=get(id)[0]
        xyz(p.origin,base,id)
        close(p.size[id.endsWith('.TAIL')?1:2],len,id+' span')
        if(id.endsWith('TAIL')){
          close(p.center[1]+len/2,496,'tail to floor')
          close(p.center[1]-len/2,at[1]+496,'tail to leveller')
        } else if(id.endsWith('CURTAIN'))close(top(p),3430,'door to lintel')
        else if(id.endsWith('PLUNGER'))close(top(p),at[2]-30,'piston to retaining hook')
        else if(id.endsWith('SLATS')){
          close(bottom(p),at[2]+88,'shutter hem')
          close(top(p),2988,'trailer guide')
        }
        else if(/^C[12]ram/.test(id))close(top(p),at[2]-30,'ram to cart deck')
        else close(top(p),at[2]-140,'jack to shoe')
        ramChecks++
      }
    }
    for(const [,step,l,r,stack] of frame.shelves){
      tag='dispenser '+step
      origin('XL',l);origin('XR',r)
      const names=new Set(stack.map(([i])=>'E'+i))
      for(let j=0;j<40;j++)need(names.has('E'+j)===groupsHere.has('E'+j),'inventory E'+j)
      for(const [j,p] of stack){origin('E'+j,p);palletChecks++}
    }
    for(const [,id,phase,nip,angle,web,heading,length,tagPos,fraction] of frame.finishing){
      tag='finishing '+phase+' '+id
      origin('NIP',nip)
      expectAngle(get('NIP')[0].yaw,angle)
      if(web){
        origin('WEB',web)
        const sheet=get('WEB')[0]
        close(sheet.size[0],length,'web span')
        expectAngle(sheet.yaw,heading)
      }else need(!groupsHere.has('WEB'),'unattached web')
      if(tagPos){
        origin('tag'+id,tagPos)
        close(get('tag'+id)[0].size[0],136*fraction,'label width')
      }else need(!groupsHere.has('tag'+id),'premature label')
      sealChecks++
    }
    for(const [,key,phase,pos,angle,gap] of poses){
      tag=key+' '+phase
      tally(sums,key)
      origin(key==='SPLIT'?'XR':key,pos)
      if(/^G[12]$/.test(key)){
        for(let j=0;j<4;j++){
          const wire=get(key+'wire'+j)[0]
          close(bottom(wire),pos[2]+2010,'rope fitting')
          close(top(wire),geometry.headBeam,'hoist suspension point')
          close(wire.center[0],pos[0]+(j%2?340:-340),'cable x')
          close(wire.center[1],pos[1]+(j<2?-112:112),'cable y')
        }
        origin(key+'motor',[pos[0],pos[1],geometry.headBeam])
        origin(key+'L',[pos[0]-gap/2,pos[1],pos[2]])
        origin(key+'R',[pos[0]+gap/2,pos[1],pos[2]])
      }
      if(key==='SPLIT')origin('XL',[2*geometry.magFirst-pos[0],pos[1],pos[2]])
      if(key==='GRIP'){
        const rod=get('MAST')[0],slide=get('SLIDE')
        close(bottom(rod),pos[2]+221,'vacuum coupling')
        close(top(rod),Math.min(...slide.map(bottom))+1,'trolley joint')
        close(rod.center[0],pos[0],'vacuum x');close(rod.center[1],pos[1],'vacuum y')
      }
      if(key==='LABEL'){
        const guide=get('GUIDE'),rod=get('PISTON')[0]
        const back=v=>v.center[1]-v.size[1]/2,front=v=>v.center[1]+v.size[1]/2
        close(Math.max(...guide.map(front)),back(rod),'print carriage')
        close(front(rod),Math.min(...get('LABEL').map(back)),'label ram')
      }
      if(key==='FILM')for(const part of [...get('FILM'),...get('SPIN')])expectAngle(part.yaw,angle)
      if(/^[CF][12]$/.test(key)){
        const x=key[0]==='C'?pos[0]:geometry.dock[+key[1]-1]
        origin(key+'base',[x,pos[1],0])
        wheels(key+'base',[x,pos[1],0])
      }
    }
    for(const [,mat,tool,phase,a,b,offset,,left,right] of support){
      tag=mat+' '+phase+' '+tool
      tally(actions,phase)
      groups++
      const cargo=get(mat),device=get(tool)
      origin(mat,a);origin(tool,b)
      const minZ=Math.min(...cargo.map(bottom))
      const assertZ=(parts,n,z,hint)=>{
        need(parts.length===n,hint+' count '+parts.length+'/'+n)
        for(const p of parts)close(top(p),z,hint)
      }
      if(tool==='GRIP'){
        const pads=size(device,59,59,16)
        need(pads.length===4&&cargo.length===1,'vacuum head and case count')
        for(const pad of pads){
          close(bottom(pad),top(cargo[0]),'suction on case top')
          for(const i of [0,1])need(Math.abs(pad.center[i]-cargo[0].center[i])+pad.size[i]*.5<=cargo[0].size[i]*.5+.02,'cup misses carton')
        }
      }else{
        const board=size(cargo,1000,1200,35)
        need(board.length===1,'missing deck plank')
        const underside=bottom(board[0])
        close(underside,minZ+115,'deck thickness')
        if(/^G[12]$/.test(tool)){
          lots.add(mat)
          for(const side of ['L','R']){
            const fingers=size(get(tool+side),254,115,48)
            assertZ(fingers,2,underside,'side fork on upper plank')
            for(const finger of fingers){
              const reach=500+127-Math.abs(finger.center[0]-board[0].center[0])
              close(reach,199,'insertion length')
              close(Math.abs(finger.center[1]-board[0].center[1]),280,'fork pocket ordinate')
            }
          }
          close(left+right,1110,'jaw centres')
        }else if(/^F[12]$/.test(tool))assertZ(size(device,115,1282,48),2,underside,'truck fork bearing')
        else if(/^C[12]$/.test(tool)){
          const pads=[...size(device,628,56,2),...size(device,628,150,2)]
          assertZ(pads,3,minZ,'cart bearing')
        }else if(phase==='ON_BOARD'){
          const [length,width]=lookup.get(tool).box
          assertZ(size(device,width,length,49),1,minZ,'trailer floor')
          wheels(tool,b)
        }else if(tool==='TRAY_LIFT')assertZ(size(device,84,1264,84),12,minZ,'elevator rollers')
        else assertZ(size(device,94,1240,26),2,minZ,'lifting conveyor')
      }
      if(mat==='S006.1'&&['G_HOIST','G_CROSS','G_SET','FORK_CARRY','INSIDE','ON_BOARD'].includes(phase))
        report.push({time:t,phase,material:mat,carrier:tool,observed:cargo[0].origin,expected:a,offset})
    }
  }
  return {render_times:requests.size,elapsed_seconds:(performance.now()-start)*.001,
    jack_parts:ramChecks,magazine_pallets:palletChecks,finishing:sealChecks,
    read_matrices:total,datum_comparisons:rootReads,material_device_pairs:groups,
    distinct_gantry_pallets:lots.size,actions,actuators:sums,wheel_checks:bearings,max_mm:maxMm,max_rad:maxRad,
    carrier_examples:report,mm_limit:.02,rad_limit:1e-5}
}
