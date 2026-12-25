"""Order certified upright units for straight insertion from the rear door."""
import heapq
import numpy as np
if __package__:
    from .constraints import AXES, DIMS, EPS, require
else:
    from constraints import AXES, DIMS, EPS, require

DEFAULT_TRUCK=dict(length_cm=1375.,width_cm=245.,height_cm=300.,max_kg=33000,max_m3=101.)

def sequence(placed,hus):
    ids=[p['cargo_id'] for p in placed];index={cid:j for j,cid in enumerate(ids)}
    xyz=np.array([[p[a] for a in AXES] for p in placed]);far=xyz+np.array([[p[a] for a in DIMS] for p in placed])
    overlap=np.minimum(far[:,None,:],far[None,:,:])-np.maximum(xyz[:,None,:],xyz[None,:,:])
    # Edge row -> column. Deep solids enter before shallower solids on the same insertion corridor.
    edges=(xyz[:,None,0]>=far[None,:,0]-EPS)&(overlap[:,:,1]>EPS)&(overlap[:,:,2]>EPS)
    edges |= (np.abs(far[:,None,2]-xyz[None,:,2])<=EPS)&(overlap[:,:,0]>EPS)&(overlap[:,:,1]>EPS)
    for j,cid in enumerate(ids):
        for parent in hus[cid].get('load_after',[]):
            require(parent in index,'UNKNOWN_PREDECESSOR:'+str(parent));edges[index[parent],j]=True
    rank=[(-p['x'],p['z'],p['y'],p['cargo_id'],j) for j,p in enumerate(placed)]
    indegree=edges.sum(axis=0).tolist()
    ready=[rank[j] for j,d in enumerate(indegree) if not d];heapq.heapify(ready)
    out=[]
    for_children=[[] for _ in placed]
    for i,j in zip(*edges.nonzero()):for_children[i].append(j)
    while ready:
        j=heapq.heappop(ready)[-1];out.append(dict(placed[j],load_seq=len(out)+1))
        for child in for_children[j]:
            indegree[child]-=1
            if not indegree[child]:heapq.heappush(ready,rank[child])
    require(len(out)==len(placed),'PRECEDENCE_CYCLE:'+','.join(ids[i] for i,v in enumerate(indegree) if v))
    return out

