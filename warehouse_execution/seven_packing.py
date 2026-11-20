"""Upright whole-order packing on a bounded truck, dimensions in metres."""
from math import prod

EPS = 1e-7
# Dimensions of the workbench's simulated forklift (assets3d/factory.ts), in metres.
BODY_WIDTH = 1.52
BODY_HEIGHT = 2.45
FORK_REACH = 2.12


def straight_access(places,truck):
    """Truck-local straight approach and reverse exit. Check body, load and placed cargo."""
    length,width,height=truck['inner_m']
    if BODY_WIDTH>width or BODY_HEIGHT>height:return False
    for i,p in enumerate(places):
        tip=p['x']+p['l']/2
        cy=p['y']+p['w']/2
        # The approach is aligned outside the door. Side-shift is not assumed.
        if cy-BODY_WIDTH/2 < -EPS or cy+BODY_WIDTH/2 > width+EPS:return False
        body_end=max(0.,tip-FORK_REACH+1.)  # front wheel/body extent ahead of chassis origin
        for q in places[:i]:
            qy=q['y']+q['w']
            cargo_cross=min(p['y']+p['w'],qy)-max(p['y'],q['y'])>EPS
            cargo_up=min(p['z']+p['h'],q['z']+q['h'])-max(p['z'],q['z'])>EPS
            if cargo_cross and cargo_up and q['x']<p['x']+p['l']-EPS:return False
            body_cross=min(cy+BODY_WIDTH/2,qy)-max(cy-BODY_WIDTH/2,q['y'])>EPS
            if body_cross and q['z']<BODY_HEIGHT-EPS and q['x']<body_end-EPS:return False
    return True


def pack(batch, vehicle, tolerance=.05, *, single_row=False):
    units = [(o['id'], h) for o in batch for h in o['hus']]
    if not units or any(o.get('exception') or o['hu_rule'] != 'ACCEPTED' for o in batch):
        return None
    L,W,H = vehicle['inner_m']
    mass = sum(h['kg'] for _,h in units)
    if mass > vehicle['max_weight_kg']+EPS or sum(o['m3'] for o in batch) > vehicle['volume_m3']+EPS:
        return None
    columns = []
    for oid,h in sorted(units,key=lambda item:(-item[1]['l']*item[1]['w'],-item[1]['kg'],item[1]['id'])):
        if h['l']>L or h['w']>W or h['h']>H:
            return None
        choices=[]
        for i,col in enumerate(columns):
            _,top=col[-1]
            if (len(col)<3 and h['l']<=top['l']+EPS and h['w']<=top['w']+EPS
                and all(u.get('can_stack',True) and not u.get('fragile',False)
                        and sum(a['kg'] for _,a in col[j+1:])+h['kg']<=min(u['kg'],u.get('max_top_load_kg',u['kg']))+EPS
                        for j,(_,u) in enumerate(col)) and sum(u['h'] for _,u in col)+h['h']<=H+EPS):
                choices.append((top['l']*top['w'],i))
        if choices:
            columns[min(choices)[1]].append((oid,h))
        else:
            columns.append([(oid,h)])
    # Maximal free rectangles on the floor; stack members share a supported base.
    free=[(0.,0.,L,W)]
    placements=[];row_end=0.
    for col in columns:
        base=col[0][1];dx,dy=base['l'],base['w']
        fits=[r for r in free if r[2]-r[0]+EPS>=dx and r[3]-r[1]+EPS>=dy]
        if not fits:return None
        def score(r):
            a,b=r[2]-r[0]-dx,r[3]-r[1]-dy
            return (min(a,b),max(a,b),r[0],r[1])
        x,y,_,_=min(fits,key=score)
        if single_row:
            x,y=row_end,(W-dy)/2;row_end+=dx
            if row_end>L+EPS:return None
        xx=x+dx;yy=y+dy;z=0.
        for order,h in col:
            placements.append(dict(order=order,unit=h['id'],kg=h['kg'],pieces=h['pieces'],
                x=x+(dx-h['l'])/2,y=y+(dy-h['w'])/2,z=z,l=h['l'],w=h['w'],h=h['h'],
                base=base['id'],base_x=x))
            z+=h['h']
        split=[]
        for a,b,c,d in free:
            if x>=c-EPS or y>=d-EPS or xx<=a+EPS or yy<=b+EPS:split.append((a,b,c,d));continue
            if a<x-EPS:split.append((a,b,x,d))
            if b<y-EPS:split.append((a,b,c,y))
            if c>xx+EPS:split.append((xx,b,c,d))
            if d>yy+EPS:split.append((a,yy,c,d))
        if single_row:continue
        unique=set(split)
        free=[r for r in unique if not any(s!=r and s[0]<=r[0] and s[1]<=r[1] and s[2]>=r[2] and s[3]>=r[3] for s in unique)]
    for axis,span,dim,low,high in [('x',L,'l',.3,.7),('y',W,'w',.2,.8)]:
        cg=sum((p[axis]+p[dim]/2)*p['kg'] for p in placements)/mass
        lo=max(-min(p[axis] for p in placements),low*span-cg)
        hi=min(span-max(p[axis]+p[dim] for p in placements),high*span-cg)
        if lo>hi+EPS:return None
        shift=max(lo,min(hi,span/2-cg))
        if axis=='x':
            # Round-trip distance to each placement plus fixed pickup/set-down seconds.
            central=sum(11+(2*(p['x']+p['l']/2+shift)+2*p['z'])/.8 for p in placements)
            forward=central+len(placements)*2*(hi-shift)/.8
            if forward<=central*(1+tolerance)+EPS:shift=hi
        for p in placements:p[axis]+=shift
    placements.sort(key=lambda p:(-p['base_x'],p['base'],p['z'],p['unit']))
    for i,p in enumerate(placements,1):p['seq']=i
    if straight_access(placements,vehicle):return placements
    if not single_row:return pack(batch,vehicle,tolerance,single_row=True)
    return None


def verify(batch, truck, places):
    """Independent checks on emitted coordinates and final loading sequence."""
    from .seven_baseline import check
    src={h['id']:(o['id'],h) for o in batch for h in o['hus']}
    check(len(src)==len(places) and set(src)=={p['unit'] for p in places},'整票归属失败')
    dims=truck['inner_m'];mass=0.;centres=[0.,0.]; supported_by={};loads={}
    for i,p in enumerate(places):
        oid,h=src[p['unit']]
        check(p['order']==oid and p['seq']==i+1 and all(abs(h[k]-p[k])<EPS for k in ('kg','l','w','h')), '装序或尺寸失真')
        check(all(-EPS<=p[a] and p[a]+p[d]<=extent+EPS for a,d,extent in zip('xyz','lwh',dims)), '越界')
        parents=[]
        for q in places[:i]:
            overlap=[min(p[a]+p[d],q[a]+q[d])-max(p[a],q[a]) for a,d in zip('xyz','lwh')]
            check(min(overlap)<=EPS,'空间重叠')
            if abs(q['z']+q['h']-p['z'])<EPS and all(overlap[j]>=p['lw'[j]]-EPS for j in (0,1)):parents.append(q)
        if p['z']>EPS:
            check(len(parents)==1,'缺少完整先置支撑')
            parent=parents[0]['unit'];supported_by[p['unit']]=parent;depth=1
            while parent:
                low=src[parent][1];loads[parent]=loads.get(parent,0)+p['kg'];depth+=1
                check(depth<=3 and low.get('can_stack',True) and not low.get('fragile',False)
                      and loads[parent]<=min(low['kg'],low.get('max_top_load_kg',low['kg']))+EPS,'支撑承压失败')
                parent=supported_by.get(parent)
        mass+=p['kg']
        for j in (0,1):centres[j]+=(p['xy'[j]]+p['lw'[j]]/2)*p['kg']
    check(mass<=truck['max_weight_kg']+EPS and sum(o['m3'] for o in batch)<=truck['volume_m3']+EPS,'超载')
    for j,(lo,hi) in enumerate(((.3,.7),(.2,.8))):
        check(lo-EPS<=centres[j]/mass/dims[j]<=hi+EPS,'水平重心越界')
    check(straight_access(places,truck),'入厢路径与车壁或已装货物相交')
    return sum(prod(p[k] for k in 'lwh') for p in places)

