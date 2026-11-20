import type {Model} from '../warehouseState';
import type {replayLayout} from './replay';

/** Canonical visual sample for a still interval. UI/ledger time continues unabbreviated. */
export function motionSampler(model:Model,layout:ReturnType<typeof replayLayout>){
  if(!layout.fourLane||!layout.timed)return (at:number)=>at;
  const windows:[number,number][]=[];
  for(const t of model.tasks){
    const idle=layout.fourLane.idles.get(t.id);
    const returning=layout.fourLane.returnDurations.get(t.id);
    const until=returning==null?t.end+(idle?.duration??0):t.start+returning;
    windows.push([t.start,until]);
  }
  for(const v of model.vehicles){
    const w=layout.dockWindows.get(v.id);
    windows.push([v.arrival,v.arrival]);
    if(w){windows.push([w.inbound,v.arrival],[w.enter,w.ready]);if(v.departure!=null)windows.push([v.departure,w.exit])}
  }
  for(const c of model.cargo)windows.push([c.arrival,c.arrival]);
  windows.sort((a,b)=>a[0]-b[0]);
  const merged:[number,number][]=[];
  for(const span of windows){
    const prior=merged.at(-1);
    if(prior&&prior[1]>=span[0])prior[1]=Math.max(prior[1],span[1]);else merged.push(span);
  }
  return (at:number)=>{
    let lo=0,hi=merged.length;
    while(lo<hi){const mid=(lo+hi)>>>1;if(merged[mid][0]<=at)lo=mid+1;else hi=mid}
    return lo?Math.min(at,merged[lo-1][1]):model.start;
  };
}

