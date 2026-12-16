export type Tab='现场'|'仓内'|'运单'|'车次'|'情景'
export type Op=[string,string,number,number,number,string[]]
export type Lease=[string,string,number,number]
export type Unit={
  id:string,carrier:string,pieces:number,first:number,last:number,netG:number,grossG:number,tareG:number,
  mm:number[],articleMm:number[],declaredMm3:number,times:Record<string,number>,gauge:number|null,
  gridOriginMm:number[],gridPitchMm:number[],gridCols:number,proof:string,staticMarginMm:number|null
}
export type Tkt={
  id:string,stop:string,lane:string,kind:string,reason:string|null,route:string,hint:string,flags:string[],
  weightG:number,declaredMm3:number,pieces:number,units:Unit[],scans:number[],issues?:string[]
}
export type Order={
  id:string,kind:string,reason:string|null,scan:number,screen:number,decision:number,reserved:number|null,
  ready:number|null,trip:string|null,exit:number|null,hold:number|null,holdArea:string|null
}
export type Trip={
  id:string,stop:string,carrier:string,orders:string[],units:string[],close:number,call:number,arrive:number,
  check:number,ready:number,back:number,exit:number,bay:string,placements:[string,number,number,number][],
  grossG:number,outerMm3:number
}
export type Run={id:string,orders:Order[],trips:Trip[],ops:Op[],locks:Lease[],stock:[number,string,number,number,string][],last:number}
export type Scenario={id:string,name:string,forms:boolean,precision:boolean,review:number,clock:number}
export type Exposure={operations:number,capacity:number,occupiedS:number,activeS:number,activeCutS:number,
 occupiedCutS:number,activeShareCut:number,occupiedShareCut:number}
export type Settlement={freightFen:number,settledLineFen:number|null,reportedTicketFen:number|null,netFreightFen:number|null}
export type Book={summary:any,orders:Record<string,any>,trips:Record<string,any>,
 resources:{byRole:Record<string,Exposure>,byOperation:Record<string,any>,laborS:number,illustrationFen:number}}
export type Data={
  model:{tickets:Tkt[],scenarios:Scenario[],params:any},runs:Record<string,Run>,accounts:Record<string,Book>,
  fees:Record<string,Settlement>,roads:Record<string,any>,specs:any,prices:any,proof:any,raw:any,
  exposure:any,terms:Record<string,{waits:Record<string,Record<string,number>>,access:Record<string,any>}>,
  access:Record<string,any>,
  scene:any,building:any,traces:any[],dock:any[],feeder:any,pairing:Record<string,any>,confirm:any
}
export type Index={
  data:Data, s:Scenario, run:Run, a:Book, tickets:Map<string,Tkt>, ord:Map<string,Order>,
  trucks:Map<string,Trip>,units:Map<string,Unit>,ops:Map<string,Op[]>, end:number
}
export type Nav={bill:(id:string)=>void,trip:(id:string)=>void,unit:(id:string,step?:string)=>void,
 scene:(s:string)=>void,tab:(v:Tab)=>void, floor:(time:number)=>void}
export function index(data:Data,s:Scenario):Index{
  const run=data.runs[s.id],a=data.accounts[s.id], rows=data.model.tickets
  const ops=new Map<string,Op[]>()
  for (const row of run.ops){
    const all=ops.get(row[0])??[]
    all.push(row)
    ops.set(row[0],all)
  }
  return {data,s,run,a,tickets:new Map(rows.map(b=>[b.id,b])),ord:new Map(run.orders.map(o=>[o.id,o])),
    trucks:new Map(run.trips.map(t=>[t.id,t])),units:new Map(rows.flatMap(x=>x.units.map(u=>[u.id,u] as const))),
    ops,end:Math.max(a.summary.lastExit,a.summary.lastDecision,259200)}
}
