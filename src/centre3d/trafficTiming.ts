type Pose={position:[number,number,number];yaw:number};
type Timeline<R>={start:number;end:number;actor:string;id:string;run:R};
type Body={x:number;z:number;s:number;c:number};
function body(p:Pose):Body{return {x:p.position[0],z:p.position[2],s:Math.sin(p.yaw),c:Math.cos(p.yaw)};}
function overlap(a:Body,b:Body,offset:number,halfLength:number,halfWidth:number){
 const dx=a.x-b.x+(a.s-b.s)*offset,dz=a.z-b.z+(a.c-b.c)*offset;
 const co=Math.abs(a.s*b.s+a.c*b.c),si=Math.abs(a.s*b.c-a.c*b.s);
 const l=halfLength*(1+co)+halfWidth*si,w=halfWidth*(1+co)+halfLength*si;
 return Math.abs(dx*a.s+dz*a.c)<l&&Math.abs(dx*a.c-dz*a.s)<w&&Math.abs(dx*b.s+dz*b.c)<l&&Math.abs(dx*b.c-dz*b.s)<w;
}
/** Select a bounded, monotone visual timing curve once; fixed task and pickup endpoints stay identical. */
export function choosePlaybackTimings<R extends {skew?:number}>(timeline:Timeline<R>[],pose:(run:R,f:number)=>Pose){
 timeline.sort((a,b)=>a.start-b.start||a.id.localeCompare(b.id));
 let active:Timeline<R>[]=[];
 for(const row of timeline){
  active=active.filter(p=>p.end>row.start);
  const neighbors=active.filter(p=>p.actor!==row.actor);
  if(neighbors.length){
   const samples:{fraction:number;neighbors:Body[]}[]=[];
   const limit=Math.min(row.end,Math.max(...neighbors.map(p=>p.end)));
   for(let t=Math.ceil(row.start);t<limit;t++){
    const others:Body[]=[];
    for(const p of neighbors)if(t>=p.start&&t<=p.end)others.push(body(pose(p.run,(t-p.start)/(p.end-p.start))));
    if(others.length)samples.push({fraction:(t-row.start)/(row.end-row.start),neighbors:others});
   }
   const score=(skew:number,cutoff:number)=>{
    row.run.skew=skew;
    let result=0;
    for(const sample of samples){
     const self=body(pose(row.run,sample.fraction));
     for(const other of sample.neighbors){
      if(Math.abs(self.x-other.x)>5||Math.abs(self.z-other.z)>5)continue;
      if(overlap(self,other,.425,2.0625,.76))result++;
      if(overlap(self,other,-.95,.505,.44)||overlap(self,other,.15,.52,.43))result+=6;
     }
     if(result>=cutoff)break;
    }
    return result;
   };
   let best=score(0,Infinity),choice=0;
   if(best>0){
    for(const skew of [-.30,.30,-.60,.60]){
     const alternative=score(skew,best);
     if(alternative<best){best=alternative;choice=skew;}
     if(best===0)break;
    }
   }
   row.run.skew=choice;
  }
  active.push(row);
 }
}
