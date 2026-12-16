"""Reconstruct motion independently from the native event ledger. Distances in mm.
Linear swept cuboids, open interiors. Contact on faces is allowed. No dynamics.
"""
from collections import Counter, defaultdict
from itertools import combinations
from math import isclose
from .building import building
from .fixture import require

TOL = 1e-6
FORK = {"FORK_PICK","FORK_CARRY","SIDE_SHIFT","INSIDE","FORK_SET"}
CART = {"AGV_PICK","CARRY","WEST_X","AGV_DROP"}
CASE = {"LIFT_CASE","CARRY_CASE","SET_CASE"}


def tracks_of(rows):
    tracks = defaultdict(list)
    for row in rows:
        key, start, end, *coords, tag, owner = row
        require(len(coords)==6 and all(type(v) is int for v in [start,end,*coords])
                and 0<=start<end and key and owner and tag, f"位置段损坏 {key}")
        path = tracks[key]
        if path:
            require(path[-1][2]<=start and path[-1][6:9]==coords[:3], f"轨迹断裂 {key} {start}")
        path.append(row)
    return tracks


def at(row, t):
    f=(t-row[1])/(row[2]-row[1])
    return tuple(row[j]+(row[j+3]-row[j])*f for j in range(3,6))


def collide(a, b, size_a, size_b):
    """One global time intersection is required on all axes, not just path overlap.
    Both moving origins refer to horizontal centre and bottom z.
    """
    start=max(a[1],b[1])
    end=min(a[2],b[2])
    if end<=start:
        return False
    lo,hi=0.,1.
    for axis in range(3):
        i=axis+3
        bound=(size_a[axis]+size_b[axis])/2-TOL
        offset=(size_a[axis]-size_b[axis])/2 if axis==2 else 0
        # Cheap projected range rejection before interpolating endpoints.
        if (min(a[i],a[i+3])-max(b[i],b[i+3])+offset>=bound or
                min(b[i],b[i+3])-max(a[i],a[i+3])-offset>=bound):
            return False
        slope_a=(a[i+3]-a[i])/(a[2]-a[1])
        slope_b=(b[i+3]-b[i])/(b[2]-b[1])
        base=a[i]-b[i]+(start-a[1])*slope_a-(start-b[1])*slope_b+offset
        delta=(slope_a-slope_b)*(end-start)
        if abs(delta)<TOL:
            if abs(base)>=bound:
                return False
        else:
            t0,t1=(-bound-base)/delta,(bound-base)/delta
            lo=max(lo,min(t0,t1))
            hi=min(hi,max(t0,t1))
            if hi<=lo:
                return False
    return hi-lo>1e-10


def stand(key,begin,end,xyz):
    return [key,begin,end,*xyz,*xyz,"STILL",key]


def occupied(segments, until, initial=None):
    if not segments and initial is not None:
        return [stand("idle",0,until,initial)]
    rows=[]
    cursor=0 if initial is not None else segments[0][1]
    pos=initial or segments[0][3:6]
    for seg in segments:
        require(pos==seg[3:6] and cursor<=seg[1] and seg[2]<=until,
                f"空间占用期 {seg[0]} {seg[1]} {cursor} {until}")
        if cursor<seg[1]:
            rows.append(stand(seg[0],cursor,seg[1],pos))
        rows.append(seg)
        cursor=seg[2]
        pos=seg[6:9]
    if cursor<until:
        rows.append(stand(segments[-1][0],cursor,until,pos))
    return rows


def conflict(a, b):
    """Merge each pair of contiguous timelines in O(m+n)."""
    (key1,path1,size1),(key2,path2,size2)=a,b
    i=j=tests=0
    while i<len(path1) and j<len(path2):
        p,q=path1[i],path2[j]
        if p[2]>q[1] and q[2]>p[1]:
            tests+=1
            if collide(p,q,size1,size2):
                raise ValueError(f"运动包络相交 {key1} {key2} {max(p[1],q[1])} {p[9]}/{q[9]}")
        if p[2]<=q[2]:i+=1
        if q[2]<=p[2]:j+=1
    return tests


def swept(scene, result, paths, extra_obstacles=()):
    cut=result["cut"]
    g=scene["geom"]
    ends={(o[0],o[1]):o[3] for o in result["ops"]}
    visible=[]
    lorries=[]
    for u in scene["lots"]:
        k=u["id"]
        tr=scene["trips"][u["trip"]]["id"]
        closed=ends.get((tr,"EXIT"),cut)
        if k in paths:
            visible.append((k,occupied(paths[k],closed),u["envelope"]))
        if not u["full"]:
            tray=k+"/tray"
            if tray in paths:
                visible.append((tray,occupied(paths[tray],ends.get((k,"ASSEMBLE"),cut)),
                                [1040,1240,u["envelope"][2]]))
    for t in scene["trips"]:
        k=t["id"]
        if k not in paths:continue
        p=occupied(paths[k],ends.get((k,"EXIT"),cut))
        length=t["box"][0]+2850
        q=[[x[0],x[1],x[2],x[3],x[4]-length/2,-1100,x[6],x[7]-length/2,-1100,*x[9:]] for x in p]
        lorries.append((k,q,[2650,length,3280]))
    for i in range(2):
        c,f=f"C{i+1}",f"F{i+1}"
        p=occupied(paths[c],cut,[*g["cartHome"][i],g["deck"]])
        q=occupied(paths[f],cut,[g["dock"][i],g["homeY"],0])
        visible.append((c,[[c,x[1],x[2],x[3],x[4],0,x[6],x[7],0,*x[9:]] for x in p],[764,1270,165]))
        # Exclude tines and side carriage, which intentionally interlock with a pallet.
        xx=g["dock"][i]
        visible.append((f,[[f,x[1],x[2],xx,x[4]+1587,0,xx,x[7]+1587,0,*x[9:]] for x in q],[1465,1855,2330]))
    visible.append(("P1",occupied(paths["P1"],cut,[*g["filmPost"],0]),[480,380,1720]))
    checks=sum(conflict(a,b) for a,b in combinations(visible,2))
    checks+=sum(conflict(a,b) for a,b in combinations(lorries,2))
    # Ground markings and supporting conveyors are not rigid exclusion zones.
    obstacles=[]
    groups={"rack","reserve","wall","gate","gantry","film","door","scan"}
    for j,(x,y,z,w,d,h,_,kind) in enumerate([*building(scene),*extra_obstacles]):
        if kind in groups and z+h>60:
            obstacles.append((f"{kind}.{j}",stand(kind,0,cut,[x,y,z]),[w,d,h]))
    near=0
    for k,path,size in visible:
        for p in path:
            low=min(p[3],p[6])-size[0]/2; high=max(p[3],p[6])+size[0]/2
            sy=min(p[4],p[7])-size[1]/2; ny=max(p[4],p[7])+size[1]/2
            for ident,q,sz in obstacles:
                if q[3]+sz[0]/2<=low or q[3]-sz[0]/2>=high or q[4]+sz[1]/2<=sy or q[4]-sz[1]/2>=ny:continue
                near+=1
                if collide(p,q,size,sz):
                    raise ValueError(f"穿固定设施 {k} {p[9]} {p[1]} {ident}")
    return {"mobile_intervals":checks,"fixed_near_intervals":near,"fixed_boxes":len(obstacles),
            "mobile_objects":len(visible),"trucks_entered":len(lorries)}

def check_link(cargo, device, dz):
    """Endpoint agreement implies equal trajectories on a shared linear interval."""
    require(cargo[1:3]==device[1:3] and cargo[9]==device[9],"设备运动相位")
    for i in (3,6):
        require(cargo[i:i+2]==device[i:i+2] and cargo[i+2]+dz==device[i+2],f"承托坐标不一致 {cargo[0]} {cargo[1]}")


def box_origin(g,u,index,source):
    d,w,h=u["article"]
    nx,ny=1000//w,1200//d
    x,y=g["feed" if source else "pack"]
    return [x+(index%nx)*w-(nx-1)*w//2, y+(index//nx%ny)*d-(ny-1)*d//2,
            g["conveyor"]+150+index//(nx*ny)*h]


def support(scene, result, paths):
    ops=result["ops"]
    by={(o[0],o[1]):o for o in ops}
    indexed={(s[0],s[1]):s for s in result["legs"]}
    counts=Counter()
    g=scene["geom"]
    for u in scene["lots"]:
        k=u["id"]
        t=scene["trips"][u["trip"]]
        bay=t["bay"]
        c,f=f"C{bay+1}",f"F{bay+1}"
        first=k if u["full"] else k+"/tray"
        require(first in paths and paths[first][0][1]==u["at"],f"扫描时刻无托批 {k}")
        if paths[first][0][9]=="QUARANTINE":
            require(len(paths[first])==1 and paths[first][-1][2]==result["cut"],"隔离丢失")
            continue
        require(paths[first][0][9]=="SCAN_SLOT" and k in paths,"缺少进线实体")
        if not u["full"]:
            build=by[k,"ASSEMBLE"]
            require(paths[first][-1][6:9]==[*g["feed"],g["conveyor"]] and
                    paths[k][0][1]==build[2] and paths[k][1][6:9]==[*g["pack"],g["conveyor"]],"组托进料")
            cartons=[]
            for j in range(u["pieces"]):
                label=f"{k}#{j}"
                bag=paths[label]
                require([q[9] for q in bag]==["LIFT_CASE","CARRY_CASE","SET_CASE"] and
                        bag[0][3:6]==box_origin(g,u,u["pieces"]-j-1,True) and
                        bag[-1][6:9]==box_origin(g,u,j,False),"箱件源或落点")
                require(build[2]+8<=bag[0][1]<bag[-1][2]<=build[3],"码托时点")
                for segment in bag:
                    grip=indexed["GRIP",segment[1]]
                    require(grip[10]==label,"抓手归属")
                    check_link(segment,grip,u["article"][2])
                    counts["case_contacts"]+=1
                # Resting cases stay at source until pickup and at target until the end.
                cartons.append((label,[stand(label,build[2],bag[0][1],bag[0][3:6]),*bag,
                                        stand(label,bag[-1][2],build[3],bag[-1][6:9])],
                                 [u["article"][1],u["article"][0],u["article"][2]]))
            counts["carton_intervals"]+=sum(conflict(a,b) for a,b in combinations(cartons,2))
        pallet=paths[k]
        tags=[p[9] for p in pallet]
        require(tags.count("AGV_PICK")==1 and tags.count("AGV_DROP")==1 and
                tags.count("BUFFER_IN")==1,"托盘搬运缺段")
        for p in pallet:
            phase=p[9]
            if phase in CART|FORK:
                tool=c if phase in CART else f
                require(p[10]==tool,"设备误配")
                check_link(p,indexed[tool,p[1]],0)
                counts["agv_contacts" if phase in CART else "fork_contacts"]+=1
            if phase=="BUFFER_IN":
                require(p[6:9]==[*u["slot"],g["deck"]] and p[2]==by[k,"TRANSFER"][3],"暂存位移")
            if phase=="ON_BOARD":
                truck=indexed[t["id"],p[1]]
                require(p[10]==t["id"] and truck[9]=="EXIT" and p[1:3]==truck[1:3] and
                        p[3:6]==u["place"] and p[6:9]==[p[3],p[4]+g["gateY"],0],"货车同步")
            if phase=="INSIDE":
                require(p[3:6]==[u["place"][0],g["homeY"],g["forkLift"]]
                        and p[6:9]==[*u["place"][:2],g["forkLift"]],"进厢坐标")
        load=next((x for x in ops if x[1]=="LOAD" and x[7]==k),None)
        if load is not None:
            fork=[x for x in paths[f] if load[2]<=x[1]<load[3]]
            require([x[9] for x in fork]==["FORK_FETCH","ALIGN","RECEIVE","INSERT","CONTACT","FORK_PICK",
                    "FORK_CARRY","SIDE_SHIFT","INSIDE","FORK_SET","DISENGAGE","CLEAR_DOOR","CENTER","FORK_HOME"],"叉取顺序")
            xf=g["dock"][bay]
            gap=g["insertClearance"]
            require(fork[2][3:6]==[xf,u["slot"][1]+g["forkReach"],g["deck"]-gap]
                    and g["forkReach"]-522>600 and fork[4][6:9]==[xf,u["slot"][1],g["deck"]],"插叉净空")
            require(fork[9][6:9]==u["place"] and fork[10][8]==-gap and fork[-1][6:9]==[xf,g["homeY"],0]
                    and fork[-1][2]==load[3],"落托或退出")
            # Runners occupy x near 0 and ±436. Tines are at ±230, z 67..115.
            require(230-125/2>48 and 230+125/2<436-64 and 67-gap>20 and gap>0,"叉孔尺寸")
            require(tags.count("FORK_SET")==1 and tags.count("ON_BOARD")==int((t["id"],"EXIT") in by),"装托或随车")
            counts["insertions"]+=1
        else:
            require(pallet[-1][9]=="BUFFER_IN","未装货丢失")
    return dict(counts)


def verify_contacts(scene, result, rows, frames, audit):
    """Read and recompute position samples recorded from the native presentation."""
    require(len(rows)>0 and bool(frames)!=audit,"接触记录类型")
    heights={u["id"]:u["article"][2] for u in scene["lots"]}
    paths=tracks_of(result["legs"])
    count=Counter()
    for moment,k,device,tag,p,q,dz,gap in rows:
        base=k.split("#")[0]
        require(dz==(heights[base] if tag in CASE else 0) and 0<=gap<.001,"接触高度")
        seg=next(s for s in paths[k] if s[1]<=moment<s[2])
        require(tag==seg[9],"接触状态")
        mid=at(seg,moment)
        expected=("GRIP" if tag in CASE else "PAD" if tag=="LOWER_PAD" else
                  "TABLE" if tag in {"BUFFER_OUT","LIFT_TABLE"} else "R" if tag=="BUFFER_IN" else seg[10])
        require(device==expected or (expected in ("R","TABLE") and device in [expected+"1",expected+"2"]),"承托设备编号")
        for i in range(3):
            require(isclose(p[i],mid[i],abs_tol=.001)
                    and isclose(q[i],p[i]+(dz if i==2 else 0),abs_tol=.001),"画面偏离轨迹")
        count[tag]+=1
    if audit:
        expected=Counter(x[9] for x in result["legs"] if x[0].startswith("S") and
                         x[9] in FORK|CART|CASE|{"BUFFER_IN","LOWER_PAD","BUFFER_OUT","LIFT_TABLE"})
        require(count==Counter({k:v*3 for k,v in expected.items()}),"静态探测未覆盖全部运动段")
    else:
        require(all(x[0]<y[0] and x[1]<=y[1] for x,y in zip(frames,frames[1:]))
                and sum(v[2] for v in frames)==len(rows),"回放采样计数")
    return {"mode":"NORMAL_RECONSTRUCTED" if audit else "NATIVE_LIVE","contacts":len(rows),
            "frames":len(frames),"tags":dict(count),"max_mm":max(x[-1] for x in rows)}
