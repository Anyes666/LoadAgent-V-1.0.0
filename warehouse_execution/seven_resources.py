"""Seven-dock simulation calendar. All times are integer seconds from the input epoch."""
from bisect import bisect_left
from collections import defaultdict
from math import ceil, dist
from pathlib import Path
import json

from cost_equipment import DEFAULT_EQUIPMENT as EQ
from dynamic_schedule import SITE as PROTOTYPE
from .seven_baseline import check


def route(*points):
    return list(dict.fromkeys(points)) if len(points)<3 else [p for i,p in enumerate(points) if not i or p!=points[i-1]]


def path_time(points, speed, multiplier=1.):
    return ceil(sum(dist(a,b) for a,b in zip(points,points[1:]))/speed*multiplier)


class Site:
    def __init__(self, layout):
        self.layout=layout
        self.doors={i:tuple(line['dock_rear_anchor']) for i,line in enumerate(layout['lines'],1)}
        self.slots=[tuple(slot) for line in layout['lines'] for slot in line['slot_centres']]
        self.handoff={i:tuple(line['outbound_handoff']) for i,line in enumerate(layout['lines'],1)}
        check(len(self.doors)==7 and len(set(self.slots))==len(self.slots)==56,'布局缺少月台或储位')
        for i,(x,y,z) in self.doors.items():
            check(abs(x-42.5)<.001 and abs(z-(-18+(i-1)*6))<.001,'场景月台定位不一致')
        check(all(-24<=p[0]<=-4 and -27<p[2]<27 for p in self.slots),'集货位越界')
        check(min(dist(a,b) for i,a in enumerate(self.slots) for b in self.slots[i+1:])>=1.9,'储位包络相交')

    @classmethod
    def load(cls, path=None):
        root=Path(__file__).resolve().parents[1]
        source=path or root/'reference/seven_line_layout_v2.json'
        return cls(json.loads(Path(source).read_text(encoding='utf8')))

    def station(self,n):
        # Marked standby strip at the south/north edge of the shipping area.
        return (27.+(n-1)%5*2.6,1.2,(-24. if n<=5 else 24.))

    def approach(self,a,b):
        return route(a,(23.,1.2,a[2]),(23.,1.2,b[2]),b)


def corridors(points):
    cells=set()
    for a,b in zip(points,points[1:]):
        lo,hi=sorted((a[2],b[2]))
        if abs(a[0]-23)<.01 and abs(b[0]-23)<.01:
            cells.update(f'SPINE-{k}' for k in range(7) if lo<=-15+6*k and hi>=-21+6*k)
        else:
            cells.add('AISLE-'+str(min(6,max(0,round(((a[2]+b[2])/2+18)/6)))))
    return sorted(cells)


class Calendar:
    def __init__(self):
        self.booked=defaultdict(list)

    def gap(self,resources,at,length):
        while True:
            later=at
            for name in resources:
                seq=self.booked.get(name,[])
                i=bisect_left(seq,(at,))
                for begin,end in seq[max(0,i-1):i+1]:
                    if begin<at+length and at<end:later=max(later,end)
            if later==at:return at
            at=later

    def block_known(self, spans):
        """Future bookings also see occupied intervals learned during execution."""
        for name,start,end in spans:
            seq=self.booked[name]
            i=bisect_left(seq,(start,))
            if i and seq[i-1][1]>=start:i-=1
            j=i
            while j<len(seq) and seq[j][0]<=end:
                start=min(start,seq[j][0]);end=max(end,seq[j][1]);j+=1
            seq[i:j]=[(start,end)]

    def put(self,spans):
        for name,a,b in spans:
            check(b>a and self.gap([name],a,b-a)==a,'资源时段相交 '+name)
            seq=self.booked[name]
            seq.insert(bisect_left(seq,(a,b)),(a,b))


class ResourceModel:
    def __init__(self,site,n,window=30,multiplier=1.,fault=None):
        check(n>=2 and n<=9,'设备规模超出本仿真')
        self.site=site;self.n=n;self.window=window*60;self.multiplier=multiplier;self.calendar=Calendar()
        self.active=2;self.below=None;self.transitions=[]
        if fault:self.calendar.put([fault])

    def resize(self,at,work,urgent=False):
        need=min(self.n,max(2,ceil(work/self.window)+(1 if urgent else 0)))
        if need>=self.active:
            self.below=None
            if need==self.active:return
        else:
            if self.below is None:self.below=at
            if at-self.below<2*self.window:return
        self.active=need;self.below=None;self.transitions.append((at,need))

    def proposal(self, dock, arrival, earliest, places, slot_map, *, detail=False, just_in_time=False):
        site=self.site; span=self.multiplier; z=site.doors[dock][2]
        hand=site.handoff[dock];mouth=site.doors[dock];paths=[]
        feed_wait=(hand[0]-4.,hand[1],z); load_wait=(hand[0]+4.,hand[1],z)
        for p in places:
            check(0<p['kg']<=PROTOTYPE['forklift_max_kg'],'超出仿真设备承载能力')
        # Joint reservation of door + two machines. The shared spine is occupied only during crossings.
        # Claiming a device for the trip also prevents insertion of an incompatible movement before its return.
        for p in places:
            slot=site.slots[slot_map[p['unit']]];lane_z=slot[2]+2.25
            feed=route(feed_wait,(23.,1.2,z),(23.,1.2,lane_z),(slot[0],1.2,lane_z),slot)
            target=(mouth[0]+p['x']+p['l']/2,mouth[1]+p['z'],z+1.225-p['y']-p['w']/2)
            delivery=route(*reversed(feed),hand)
            clear=route(hand,feed_wait)
            reach=route(load_wait,hand)
            load=route(hand,(38.,1.2,z),(38.,1.2,target[2]),(38.,target[1],target[2]),target)
            back=route(*list(reversed(load))[:-1],load_wait)
            f1=path_time(feed,EQ['feeder_mps'],span)+ceil(EQ['pick_seconds']*span)
            f2=path_time(delivery,EQ['feeder_mps'],span)+ceil(EQ['handoff_seconds']*span)
            f3=path_time(clear,EQ['feeder_mps'],span)
            l1=path_time(reach,EQ['loader_mps'],span)+ceil(EQ['pick_seconds']*span)
            l2=path_time(load,EQ['loader_mps'],span)+ceil(EQ['place_seconds']*span)
            l3=path_time(back,EQ['loader_mps'],span)
            paths.append((feed,delivery,clear,reach,load,back,f1,f2,f3,l1,l2,l3,p,corridors(delivery)))
        pairs=[(i,j) for i in range(1,self.active+1) for j in range(1,self.active+1) if i!=j]
        # Symmetric candidates differ only by parking and availability; choose earliest usable pair.
        def pair_rank(pair):
            i,j=pair
            return (max(self.calendar.gap([f'FL-{i:02}'],earliest,1),self.calendar.gap([f'FL-{j:02}'],earliest,1)),
                    dist(site.station(i),hand)+dist(site.station(j),hand),i,j)
        pairs.sort(key=pair_rank)
        def plan_pair(i,j):
            feeder=f'FL-{i:02}';loader=f'FL-{j:02}';t=earliest
            d1=site.approach(site.station(i),feed_wait);d2=site.approach(site.station(j),load_wait)
            a=max(1,path_time(d1,EQ['feeder_mps'],span));b=max(1,path_time(d2,EQ['loader_mps'],span))
            while True:
                spans=[];tasks=[];feed_busy=2*a;load_busy=2*b;empty_seconds=2*(a+b)
                def add(res,start,end):spans.append((res,start,end))
                def move(id,kind,begin,end,path,p=None):
                    if detail:tasks.append(dict(device=id,kind=kind,start=begin,end=end,path=path,unit=p and p['unit'],order=p and p['order']))
                def cross(path,begin,length):
                    res=corridors(path);start=self.calendar.gap(res,begin,length)
                    for key in res:add(key,start,start+length)
                    return start
                fa=cross(d1,t,a);move(feeder,'APPROACH',fa,fa+a,d1)
                la=cross(d2,fa+a,b);move(loader,'APPROACH',la,la+b,d2)
                first=None;landed=[];available=la+b
                for feed,delivery,clear,reach,load,back,f1,f2,f3,l1,l2,l3,p,res in paths:
                    f=f1+f2+f3;l=l1+l2+l3
                    begin=self.calendar.gap(res,available,f);pick=begin+f1;end=pick+f2
                    for key in res:add(key,begin,end+f3)
                    move(feeder,'PICK_APPROACH',begin,pick,feed,p)
                    move(feeder,'FEED',pick,end,delivery,p)
                    move(feeder,'CLEAR',end,end+f3,clear,p)
                    reach_at=max(end+f3,arrival+EQ['dock_setup_seconds']-l1)
                    move(loader,'LOAD_APPROACH',reach_at,reach_at+l1,reach,p)
                    start=reach_at+l1
                    if first is None:first=start
                    drop=start+l2;finish=drop+l3
                    add(f'HANDOFF-{dock}',end, max(start+1,end+1))
                    move(loader,'LOAD',start,drop,load,p);move(loader,'RETURN',drop,finish,back,p)
                    landed.append((p['unit'],pick,end,start,drop));available=finish
                    feed_busy+=f;load_busy+=l;empty_seconds+=f1+f3+l1+l3-2*ceil(EQ['pick_seconds']*span)
                ra=cross(d1,available,a);move(feeder,'PARK',ra,ra+a,list(reversed(d1)))
                rb=cross(d2,ra+a,b);move(loader,'PARK',rb,rb+b,list(reversed(d2)))
                docked=max(arrival,first-EQ['dock_setup_seconds']);depart=available+EQ['departure_check_seconds']
                blocks=[(feeder,fa,ra+a),(loader,la,rb+b),(f'DOCK-{dock}',docked,depart)]
                holds=blocks+[span for span in spans if span[0].startswith('HANDOFF-')]
                shifts=[self.calendar.gap([name],s,e-s)-s for name,s,e in holds]
                if any(shifts):
                    t+=max(shifts);continue
                yard=None
                booked_arrival=docked if just_in_time else arrival
                if booked_arrival<docked:
                    yard=next((f'YARD-{k}' for k in (1,2) if self.calendar.gap([f'YARD-{k}'],arrival,docked-arrival)==arrival),None)
                    if not yard:return None
                    blocks.append((yard,arrival,docked))
                return dict(dock=dock,arrival=booked_arrival,docked=docked,start=first,loaded=landed[-1][4],depart=depart,
                            busy=feed_busy+load_busy,empty_seconds=empty_seconds,operators=0,spans=spans+blocks,tasks=tasks,landed=landed,pair=(i,j))
        answer=None
        for i,j in pairs:
            # A later pair cannot improve a plan that started without a resource delay.
            result=plan_pair(i,j)
            if result and (answer is None or (result['depart'],result['busy'])<(answer['depart'],answer['busy'])):answer=result
            if answer and self.calendar.gap([f'FL-{i:02}',f'FL-{j:02}'],earliest,answer['depart']-earliest)==earliest:break
        return answer
