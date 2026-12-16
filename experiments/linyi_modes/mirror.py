"""Independent station-by-station reconstruction. Sees only eligible releases at each cutoff."""
from collections import defaultdict, deque

def demand(row, observed):
    return [row[7],row[8],1,row[10],row[9]] if observed else [row[3],row[4],1,row[5],0]

def mirror(m,s):
    rows=m["layers"][s["arm"]]
    service=s["calendar"]
    observed=service=="observed"
    buses=m["calendars"][service]
    members=defaultdict(list)
    stops=defaultdict(list)
    times={m["end"]}
    events=[]
    blocks=[-1]*len(buses)
    for i,a in enumerate(rows):
        times.update((a[0],a[1]+1))
        g=a[6 if observed else 2]
        if a[0]>a[1]:
            status=7
        elif service=="none":
            status=2
        elif g==-2:
            status=3
        elif g==-1:
            status=4
        elif any(x>y for x,y in zip(demand(a,observed),m["caps"][g],strict=True)):
            status=5
        else:
            status=6
            members[g].append(i)
        events.append([status,-1,-1,-1,-1])
    for b,(t,pool) in enumerate(buses):
        times.update((t,t+m["delay"]))
        stops[pool].append((b,t))
    for group,indices in members.items():
        q=deque(sorted(indices,key=lambda i:(rows[i][0],i)))
        for b,t in stops[group]:
            depart=t+m["delay"]
            remaining=m["caps"][group].copy()
            begin=t+m["dock"]
            while q and rows[q[0]][0]<=t:
                i=q[0]
                if rows[i][1]<depart:
                    q.popleft()
                    continue
                need=demand(rows[i],observed)
                rest=[u-v for u,v in zip(remaining,need,strict=True)]
                if min(rest)<0:
                    blocks[b]=i
                    break
                remaining=rest
                q.popleft()
                events[i]=[1,b,begin,begin+need[3],depart]
                times.update((begin,begin+need[3]))
                begin+=need[3]
    n=sum(e[0]==1 for e in events)
    return dict(events=events,blocks=blocks,served=n,unserved=len(rows)-n,
                used=len({e[1] for e in events if e[0]==1}),last=m["end"]),sorted(times)
