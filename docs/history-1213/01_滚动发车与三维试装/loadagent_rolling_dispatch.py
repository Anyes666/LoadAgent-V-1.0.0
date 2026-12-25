"""Synthetic lane dispatch; stdlib Python 3.11+, no files, no live data."""
import random, math, statistics as st
from collections import defaultdict
def world(s,scale=1,shock=0):
    # 14 days of orders + 24h to clear; travel times indexed by lane & departure hour
    for k,base_rate in enumerate([.13,.32,.65]):
        a=random.Random(s*13+k); b=random.Random(s*13+k+5)
        hours=[]
        for t in range(336):
            rate=scale*base_rate*(1.9 if 8<=t%24<18 else .36)
            x=a.expovariate(rate); batch=[]
            while x<1:
                batch.append((t,a.randint(1,5))); x+=a.expovariate(rate)
            hours.append(batch)
        travel=[[18,23,29][k]+b.choices([-2,0,3,6,10],[20,45,22,10,3])[0]+shock for _ in range(360)]
        yield k,hours+[[] for _ in range(24)],travel
# Fit from complete historical logs only. First new order must fit (FIFO).
FIT=defaultdict(int);N=defaultdict(int);D=[[],[],[]]
for s in range(32):
    for k,h,r in world(s):
        D[k]+=r[:336]
        for t in range(332):
            u=next(((d,h[t+d][0][1]) for d in range(1,5) if h[t+d]),(5,6))
            N[k,t%24]+=1
            for d in range(u[0],5):
                for c in range(u[1],6):
                    FIT[k,t%24,d,c]+=1
CAP=[min(20,48-sorted(r)[math.ceil(.95*len(r))-1]) for r in D]
def prob(k,t,w,n):
    return FIT[k,t%24,min(4,CAP[k]-w),min(5,14-n)]/N[k,t%24]
# policy=(max_wait,use_lane_guard,threshold); replay receives no IDs, horizon marker or road samples in the decision.
def replay(lane,p,override=None,record=None):
    k,h,r=lane; q=[]; fare=late=small=big=delay=tardy=count=units=sent=0; maxw=0
    for t,b in enumerate(h):
        q.extend(b); count+=len(b); units+=sum(a[1] for a in b)
        while q:
            n=0;j=0
            for a,m in q:
                if n+m>14: break
                n+=m; j+=1
            w=t-q[0][0]
            wait=j==len(q) and n<14 and w<p[0] and (not p[1] or w<CAP[k])
            if wait and p[2]: wait=prob(k,t,w,n)>=p[2]
            if record is not None:
                record.append((t,j,n,w,wait))
            if wait and t!=override: break
            fare+=5700 if n<=8 else 7400; small+=(n<=8);big+=(n>8)
            for a,m in q[:j]:
                duration=t-a+r[t]
                late+=int(duration>48);tardy+=max(0,duration-48);delay+=t-a;maxw=max(maxw,t-a);sent+=m
            del q[:j]
    assert not q and units==sent and maxw<=20
    return [fare,count,late,delay,tardy,small,big]
def sumrows(rows): return [sum(v) for v in zip(*rows)]
def totals(paths,p): return [sumrows([replay(l,p) for l in path]) for path in paths]
def metrics(rows):
    f,n,l,d,t,a,b=sumrows(rows)
    return [n,f/len(rows),l,100*l/n,d/n,t/len(rows),a/len(rows),b/len(rows)]
def fmt(v): return [round(i,4) for i in v]
def pair(a,b):
    delta=[x[0]-y[0] for x,y in zip(a,b)]
    mu=st.mean(delta); half=1.96*st.stdev(delta)/math.sqrt(len(delta))
    return fmt([mu,mu-half,mu+half,100*sum(delta)/sum(y[0] for y in b),sum(z<0 for z in delta),sum(z>0 for z in delta)])
def paths(ids,scale=1,shock=0):
    return [list(world(s,scale,shock)) for s in ids]
NOW=(0,False,0);FULL=(20,False,0);SAFE=(20,True,0)
dev=paths(range(32,64));ref=metrics(totals(dev,SAFE))
def choose(opts):
    feasible=[]
    for p in opts:
        m=metrics(totals(dev,p))
        if m[1]<=1.03*ref[1] and m[3]<=ref[3]+.10:
            feasible.append((m[4],m[1],p))
    return min(feasible)[2]
FIX=choose([(h,True,0) for h in range(21)])
ADAPT=choose([(20,True,t) for t in [0,.02,.04,.06,.08,.1,.15,.2,.3,.4,.5,.6,.8]])
pols=dict(now=NOW,full=FULL,safe=SAFE,fixed=FIX,adaptive=ADAPT)
print('DEV: lane caps, fixed, adaptive',CAP,FIX,ADAPT)
print('metrics: number, freight/trajectory, late orders, late%, mean waiting h/order, late h/trajectory, small/trajectory, big/trajectory')
for key,p in pols.items(): print('dev',key,fmt(metrics(totals(dev,p))))
# Post-selection policies unchanged across holdouts. Each stress uses 100 fresh 14-day windows.
for nm,start,scale,shock in [('normal',100,1,0),('thin',200,.4,0),('peak',300,1.9,0),('traffic',400,1,6)]:
    data=paths(range(start,start+100),scale,shock)
    results={key:totals(data,p) for key,p in pols.items()}
    for key,v in results.items(): print(nm,key,fmt(metrics(v)))
    for key in ['safe','fixed']:
        print('delta adaptive minus',key,'CNY/trajectory, paired 95% normal CI, pooled %, wins, losses',pair(results['adaptive'],results[key]))
    # Exploratory only: paired windows for late counts and robust pooled-wait ratio CI
    for key in ['safe','fixed']:
        for index,tag in [(2,'late_pp'),(3,'wait_min')]:
            delta=[x[index]-y[index] for x,y in zip(results['adaptive'],results[key])]
            size=[v[1] for v in results[key]]
            ratio=sum(delta)/sum(size)
            resid=[d-ratio*n for d,n in zip(delta,size)]
            margin=1.96*st.stdev(resid)/math.sqrt(len(delta))/st.mean(size)
            scale2=100 if index==2 else 60
            print('paired delta',nm,'adaptive minus',key,tag,fmt([scale2*x for x in [ratio,ratio-margin,ratio+margin]]))
    if nm!='normal': continue
    # eligible per-lane counterfactual: first SAFE waiting opportunity after a fixed day-7 offset; all other decisions continue SAFE.
    grp=defaultdict(list);checked=0
    for i,path in enumerate(data):
        for lane in path:
            k,h,r=lane; cut=144+i%24
            z=[];base=replay(lane,SAFE,record=z)
            z2=[]
            replay((k,h[:cut+1]+[[] for _ in range(359-cut)],[80]*360),SAFE,record=z2)
            assert [v for v in z if v[0]<=cut]==[v for v in z2 if v[0]<=cut]; checked+=1
            for t,j,n,w,wait in z:
                if wait and cut<=t<288:
                    alt=replay(lane,SAFE,override=t)
                    val=prob(k,t,w,n)
                    grp['low' if val<.25 else 'mid' if val<.75 else 'high'].append(
                        (alt[0]-base[0],base[2]-alt[2],base[3]-alt[3]))
                    break
    print('prefix & road invariance, SAFE',checked)
    for k,v in grp.items():
        print('wait vs dispatch now: band, cases, mean freight saved, total extra late, mean extra order-hours, cost wins/ties/losses',
              k,len(v),fmt([st.mean(a for a,b,c in v),sum(b for a,b,c in v),st.mean(c for a,b,c in v)]),
              [sum((a>0)-(a<0)==j for a,b,c in v) for j in [1,0,-1]])
    for key,p in pols.items():
        for path in data:
            for k,h,r in path:
                z=[];z2=[];cut=191
                replay((k,h,r),p,record=z)
                replay((k,h[:cut+1]+[[] for _ in range(359-cut)],[80]*360),p,record=z2)
                assert [v for v in z if v[0]<=cut]==[v for v in z2 if v[0]<=cut]
    print('all policies prefix equality, comparisons',len(data)*3*len(pols))
