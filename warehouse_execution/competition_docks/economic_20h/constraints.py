"""Independent ordered replay for the fixed, upright, general-freight simulation contract (cm, kg)."""
import hashlib
import json
import math
from decimal import Decimal, ROUND_HALF_UP

import numpy as np

EPS = 1e-7
VERSION = 'multi-stop-explicit-v2'
AXES = ('x','y','z')
DIMS = ('dim_x','dim_y','dim_z')

class Rejected(ValueError):
    pass

def require(value, message):
    if not value:
        raise Rejected(message)

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'),
                                     allow_nan=False).encode('utf8')).hexdigest()

def mm(cm):
    return int((Decimal(str(cm))*10).to_integral_value(rounding=ROUND_HALF_UP))

def union(intervals):
    merged=[]
    for left,right in sorted(intervals):
        if not merged or left>merged[-1][1]:
            merged.append([left,right])
        else:
            merged[-1][1]=max(merged[-1][1],right)
    return merged

def mass_center(p,h,axis):
    # Only orientation 0 is admitted; offsets are signed from the placed cuboid centre.
    offset=h.get('cg_offset_cm',(0,0,0))
    require(len(offset)==3 and all(math.isfinite(v) for v in offset),'INVALID_MASS_OFFSET:'+h['id'])
    require(abs(offset[axis]) <= p[DIMS[axis]]/2+EPS,'MASS_CENTER_OUTSIDE_HU:'+h['id'])
    return p[AXES[axis]]+p[DIMS[axis]]/2+offset[axis]

def metrics(boxes,hus,truck):
    spans=union((p['x'],p['x']+p['dim_x']) for p in boxes)
    gaps=[(a[1],b[0]) for a,b in zip(spans,spans[1:])]
    raw=sum(b-a for a,b in gaps)
    required=union(truck.get('reserved_x_cm',[]))
    excluded=sum(max(0,min(b,d)-max(a,c)) for a,b in gaps for c,d in required)
    mass=sum(hus[p['cargo_id']]['kg'] for p in boxes)
    cg=[sum(hus[p['cargo_id']]['kg']*mass_center(p,hus[p['cargo_id']],i) for p in boxes)/mass for i in range(3)]
    top=max(p['z']+p['dim_z'] for p in boxes)
    front=truck['length_cm']-spans[-1][1]
    floor=sum(p['z']<=EPS for p in boxes)
    return dict(H_cm=top,Gf_cm=front,Gi_cm=max(0.,raw-excluded),raw_Gi_cm=raw,rear_cm=spans[0][0],
                front_clearance_cm=truck.get('front_clearance_cm',0.),cargo_cg_cm=cg,
                floor=floor,raised=len(boxes)-floor,mean_bottom_cm=sum(p['z'] for p in boxes)/len(boxes),
                score_mm=[mm(x) for x in (top,front,max(0.,raw-excluded))])

def ordered_check(boxes,hus,truck,details=False):
    """Verify actual insertion order directly against already installed solids. No dependency graph is used."""
    n=len(boxes)
    ids=[p['cargo_id'] for p in boxes]
    require(n and n==len(hus) and set(ids)==set(hus),'CHANGED_HU_SET')
    require([p['load_seq'] for p in boxes]==list(range(1,n+1)),'NONCONTIGUOUS_SEQUENCE')
    require(n<=truck.get("trip_hu_limit",80) and sum(h['kg'] for h in hus.values())<=truck['max_kg']+EPS,'CAPACITY')
    xyz=np.array([[p[k] for k in AXES] for p in boxes],dtype=float)
    sides=np.array([[p[k] for k in DIMS] for p in boxes],dtype=float)
    far=xyz+sides
    expected=np.array([[hus[i][k]*100 for k in ('l','w','h')] for i in ids])
    require(np.isfinite(xyz).all() and np.isfinite(sides).all() and (sides>0).all(),'INVALID_NUMBERS')
    require(all(p.get('orientation')==0 for p in boxes) and np.allclose(sides,expected,rtol=0,atol=EPS),'UPRIGHT_OR_DIMENSION')
    require(np.prod(sides,axis=1).sum()/1e6 <= truck['max_m3']+EPS,'VOLUME_LIMIT')
    dims=[truck['length_cm'],truck['width_cm'],truck['height_cm']]
    require((xyz >= -EPS).all() and (far<=np.array(dims)+EPS).all(),'OUTSIDE')
    require(far[:,0].max()<=dims[0]-truck.get('front_clearance_cm',0.)+EPS,'FRONT_CLEARANCE')
    for a,b in truck.get('reserved_x_cm',[]):
        require(0<=a<=b<=dims[0],'INVALID_RESERVED_SPAN')
        require(not np.any(np.minimum(far[:,0],b)-np.maximum(xyz[:,0],a)>EPS),'RESERVED_SPAN_OCCUPIED')
    for j,i in enumerate(ids):
        for a in range(3):
            mass_center(boxes[j],hus[i],a)
    cg=metrics(boxes,hus,truck)['cargo_cg_cm']
    for a,(low,high) in enumerate(((.3,.7),(.2,.8))):
        require(dims[a]*low-EPS<=cg[a]<=dims[a]*high+EPS,'CARGO_CG_RANGE')
    # [i,j] means that j is an installed solid when i is inserted.
    overlap=np.minimum(far[:,None,:],far[None,:,:])-np.maximum(xyz[:,None,:],xyz[None,:,:])
    earlier=np.tri(n,n,-1,dtype=bool)
    pair=np.argwhere(earlier & np.all(overlap>EPS,axis=2))
    if len(pair):
        i,j=pair[0];raise Rejected('OVERLAP:'+ids[i]+':'+ids[j])
    sweep=earlier & (xyz[None,:,0]<far[:,None,0]-EPS) & (overlap[:,:,1]>EPS) & (overlap[:,:,2]>EPS)
    pair=np.argwhere(sweep)
    if len(pair):
        i,j=pair[0];raise Rejected('INSERT_BLOCKED:'+ids[i]+':'+ids[j])
    parent=np.full(n,-1,dtype=int)
    support=earlier & (np.abs(xyz[:,None,2]-far[None,:,2])<=EPS)
    for a in (0,1):
        support &= (xyz[:,None,a]>=xyz[None,:,a]-EPS) & (far[:,None,a]<=far[None,:,a]+EPS)
    depth=[1]*n
    above=[0.]*n
    rank={hid:i for i,hid in enumerate(ids)}
    for i in range(n):
        h=hus[ids[i]]
        for pre in h.get('load_after',[]):
            require(pre in rank and rank[pre]<i,'BUSINESS_PRECEDENCE:'+ids[i]+':'+str(pre))
        if xyz[i,2]<=EPS:continue
        supports=np.flatnonzero(support[i])
        require(len(supports)==1,'INCOMPLETE_INSTALLED_SUPPORT:'+ids[i])
        j=int(supports[0]);parent[i]=j;depth[i]=1+depth[j]
        require(depth[i]<=3,'LAYER_LIMIT:'+ids[i])
        while j>=0:
            base=hus[ids[j]];above[j]+=h['kg']
            limit=min(base['kg'],base.get('max_top_load_kg',base['kg']))
            require(base.get('can_stack',True) and not base.get('fragile',False),'FORBIDDEN_STACK:'+ids[j])
            require(above[j]<=limit+EPS,'STACK_BEARING:'+ids[j])
            j=parent[j]
    # Later-stop solids cannot obstruct an earlier stop's straight withdrawal or rest above it.
    stops=np.array([hus[i].get('unload_seq',1) for i in ids])
    require((stops>0).all(),'INVALID_UNLOAD_STOP')
    door=(xyz[None,:,0]<xyz[:,None,0]) & (overlap[:,:,1]>EPS) & (overlap[:,:,2]>EPS)
    on_top=(xyz[None,:,2]>=far[:,None,2]-EPS) & (overlap[:,:,0]>EPS) & (overlap[:,:,1]>EPS)
    pair=np.argwhere((stops[:,None]<stops[None,:]) & (door|on_top))
    if len(pair):
        i,j=pair[0];raise Rejected('UNLOAD_BLOCKED:'+ids[i]+':'+ids[j])
    return [dict(step=i+1,hu=hid,entry_clear=True,support_id=ids[parent[i]] if parent[i]>=0 else 'FLOOR',
                 support_coverage=1.,depth=depth[i],supported_kg=above[i],
                 bearing_limit_kg=min(hus[hid]['kg'],hus[hid].get('max_top_load_kg',hus[hid]['kg'])))
            for i,hid in enumerate(ids)] if details else None

