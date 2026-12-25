"""Re-tabulate the frozen LY-AUTO-2.0 ledgers. Python 3.10+, standard library only.

Usage: python derive.py --root PATH_TO_CHAPTER --out NEW_DIRECTORY
Only writes the requested table directory. It neither starts the model nor runs an optimizer.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

NAMES = dict(item.split('=', 1) for item in """
REGISTER=扫描登记 ADMIT=并线入列 DWS=量方称重扫码 REVIEW=例外复核 FEED=输送至分选位 CELL=分流入单元
SUPPLY=整垛补托 ISSUE=底部分托 ASSEMBLE=逐箱码托 RECYCLE=进料盘回空 FILM=进站与包装 RELEASE=输出至双链台
CART=潜伏车取送 TRANSFER=龙门入位 RETURN=潜伏车回位 BOOK=叫车至确认 TRAVEL_IN=车辆接近 CHECKIN=核验入场
BACK=倒车靠台 PREPARE=装前联锁 POSITION=空叉预置 PRESENT=龙门出托 LOAD=叉装与退回 SECURE=装后复核
EXIT=驶离出闸 ROAD=干线行驶 STOP_WAIT=到站等待 UNLOAD=站点卸货 RECEIPT=交接签收
""".split())
ACTIONS = dict(item.split('=',1) for item in """
SCAN_SLOT=扫描位稳定 STEP_UP=支线前移 INFEED=支线入主线 CHAIN_DOWN=链台下降 MERGE=并线 RECEIVE=输送到排队位置 INDEX=队列步进
BELT=主线辊送 CHAIN=纵向链送 CHAIN_UP=链台抬升 TABLE_PRIME=转角台预举 TABLE_RESET=转角台复位 SORT=分流输送
SPLIT_CLEAR=拆垛臂让位 SPLIT_OVERHEAD=高位避让 SPLIT_RETURN=拆垛臂回落 MAG_CHECK=整垛进给检查 MAG_ADVANCE=储备垛前进 MAG_STOP=整垛停止
SPLIT_IN=拆垛侧叉伸入 SPLIT_CONTACT=拆垛侧叉接触 SPLIT_LIFT=余垛起升 SPLIT_RETAIN=保持余垛 SPLIT_LOWER=余垛下放
SPLIT_RELEASE=拆垛侧叉卸力 SPLIT_OUT=拆垛侧叉抽出 SPLIT_RESET=拆垛复位 SPLIT_LAST=末托等待 STACK_LIFT=余托随叉上升 STACK_HELD=余托悬持
STACK_LOWER=余托随叉下放 MAG_HOLD=底托等待 MAG_FEED=底托输送 MAG_LOCATE=底托定位 STACK=目标托码垛占位
RESET=吸具寻位 ENGAGE=下降吸附 LIFT_CASE=举箱 CARRY_CASE=横移单箱 SET_CASE=落箱 OPEN_GRIP=释吸上返 HOME_GRIP=吸具回零
TRAY_OUT=空进料盘退出 RETURN_LIFT_UP=进料盘上升 TRAY_BRIDGE=空盘高架回流 LIFT_UP=升降台上行 LIFT_WAIT=升降台高位等待 LIFT_HOME=升降台回程
ROLLER=缠膜进站 FILM_UP=膜头上旋 FILM_DOWN=膜头下旋 CUT_FILM=夹膜切断 RING_STOP=停环 LABEL_INDEX=贴标头寻位 LABEL_APPROACH=贴标头伸出
PRINT_PRESS=压贴 LABEL_RETRACT=贴标头收回 LABEL_HOME=贴标头回零 WRAP=包装期间托盘静置 OUTFEED=出包装站 PAD_IN=进入接驳台 PAD_STOP=接驳停止
PAD_LOWER=接驳台下降 PAD_RESET=接驳台回升 FETCH=潜伏车空驶 CART_DOCK=潜伏车对中 CART_TOUCH=顶板接触 AGV_PICK=潜伏车顶升 CARRY=潜伏车载运
WEST_X=载货通过主道分段 CART_BRAKE=潜伏车制停 DECK_HOME=顶板回低位 EMPTY=空车返回 PARK=潜伏车停靠 WEST_X_BACK=空车通过主道分段
G_SEEK=龙门纵向寻位 G_TRAVERSE=龙门空横移 G_ALIGN=龙门对中 G_DOWN=龙门空降 G_CLOSE=双侧叉闭合 G_TOUCH=侧叉接触
G_PROVE=侧叉试承 G_HOIST=龙门起升 G_CROSS=龙门带托横移 G_SET=龙门落托 G_SEATED=落座确认 G_UNWEIGHT=侧叉卸力 G_LOCKED=侧叉保持
G_OPEN=侧叉退出 G_RAISE=龙门空升 G_PARK=横移头回中 GATE_CHECK=车辆核验进场 BACK=倒车入位 DOCK_CLAMP=升钩锁车 SHUTTER_OPEN=开启库门
TRAILER_OPEN=开启厢门 BRIDGE_DEPLOY=伸桥 PROFILE=装前扫描 FORK_FETCH=空叉接近 FORK_PARK=空叉制停 ALIGN=调叉高 PALLET_SCAN=扫托 INSERT=进叉
CONTACT=货叉接触 FORK_PROVE=货叉试承 FORK_PICK=叉取起升 FORK_CARRY=叉车带托运行 SIDE_SHIFT=滑座侧移 INSIDE=带托进厢
FORK_SET=厢内落托 DEPOSIT_CHECK=落位复核 DISENGAGE=降叉卸力 CLEAR_DOOR=空叉退厢 CENTER=滑座回中 FORK_HOME=叉高复位
VERIFY=装后扫描 TRAILER_CLOSE=关闭厢门 BRIDGE_CLOSE=收桥 SHUTTER_CLOSE=关闭库门 DOCK_RELEASE=降钩解锁 EXIT=驶离月台 ON_BOARD=托随车出闸
QUARANTINE=隔离位保持
""".split())
READ = lambda f: json.loads(f.read_text(encoding='utf-8-sig'))
DIGEST = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()


def need(condition, comment):
    if not condition:
        raise ValueError(comment)


def save(out, name, rows):
    rows = list(rows)
    if not rows:
        raise ValueError(name)
    with (out/(name+'.csv')).open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def stats(values):
    v = list(values)
    return dict(n=len(v), min_s=min(v), median_s=median(v),
                mean_s=round(sum(v)/len(v), 4), max_s=max(v), sum_s=sum(v))


def motion(d, speed):
    return math.ceil(100*abs(d)/(85*speed))


def peak(spans):
    n = maximum = 0
    # End before start for half-open intervals.
    for _, delta in sorted((t,d) for b,e in spans for t,d in ((b,1),(e,-1))):
        n += delta
        need(n>=0, 'negative occupancy')
        maximum = max(n, maximum)
    need(n==0,'occupancy did not close')
    return maximum


def unit_metrics(scene, row):
    u = [scene['lots'][j] for j in row['units']]
    cube = sum(math.prod(i['envelope']) for i in u)
    bare = sum(i['pieces']*math.prod(i['article']) for i in u)
    mass = sum(i['gross'] for i in u)
    return dict(net_g=sum(i['net'] for i in u), gross_g=mass, package_mm3=bare,
                pallet_body_mm3=len(u)*1200000*150, envelope_mm3=cube,
                nominal_cube_mm3=row['cube'], box_mm3=math.prod(row['box']),
                floor_pct=round(len(u)*120000000/(row['box'][0]*row['box'][1]),6),
                volume_pct=round(100*cube/row['cube'],6),
                weight_pct=round(100*mass/row['payload'],6))


def transmission(scene, journeys, tickets, out):
    """Fixed appointment, station delay and unloading work. No dispatch selection."""
    base = {x['trip']:x for x in journeys if x['case']=='NORMAL'}
    rows=[]
    for j in journeys:
        name=j['trip']
        ref=base[name]
        early=max(0,ref['appointment_s']-ref['arrival_s'])
        gate_room=min(o['billing_scan_s']+scene['rules']['timeout']-ref['depart_s']
                      for o in tickets if o['case']=='NORMAL' and o['trip']==name)
        r=dict(case=j['case'],trip=name,normal_arrival_early_s=early,
               normal_handoff_slack_s=ref['slack_s'],normal_gate_slack_s=gate_room,
               normal_dispatch_slack_s=min(gate_room,early+ref['slack_s']))
        delay=change=predicted=actual=lag=None
        if j['handoff_s']>=0:
            need(ref['loaded']==j['loaded'] and ref['appointment_s']==j['appointment_s'],name+' service changed')
            change=j['depart_s']-ref['depart_s']
            delay=change+(j['road_s']-ref['road_s'])
            delta=ref['arrival_s']-ref['appointment_s']
            predicted=max(0,delta+delay)-max(0,delta)
            if delay>=0:need(predicted==max(0,delay-early),name+' positive delay formula')
            actual=j['handoff_s']-ref['handoff_s']
            lag=max(0,predicted-ref['slack_s'])
            need(predicted==actual and lag==max(0,-j['slack_s']),name+' time propagation')
        rows.append(dict(**r,depart_change_s=change,arrival_change_s=delay,model_handoff_change_s=predicted,
                         ledger_handoff_change_s=actual,predicted_lateness_s=lag))
    save(out,'transmission',rows)


def cases(scene, runs, out):
    scenarios, journeys, tickets = [], [], []
    sec = scene['sec']
    for case in scene['cases']:
        code=case['id']
        r=runs[code]
        need(len(r['tickets'])==len(scene['orders']) and len(r['trips'])==8,code)
        need(not r['release'] and len(set(t[0] for t in r['tickets']))==40,code)
        now = r['cut']
        groups = defaultdict(list)
        for resource,owner,b,e in r['holds']:
            need(0<=b<e<=now,(resource,b,e))
            groups[resource].append((b,e))
        for k,spans in groups.items():
            need(peak(spans)==1,(code,k))
        stages={i:b for b,i,k,_ in r['events'] if k=='STAGED'}
        seen = Counter(h[-1] for h in r['couplings'])
        need(seen['LOAD']==sum(t[7] for t in r['trips']),code+' LOAD')
        need(seen['EXIT']==sum(t[7] for t in r['trips'] if t[4]>=0),code+' EXIT')
        need(seen['INBOUND']==seen['CART']==len(stages),code+' staged')
        op=defaultdict(list)
        for j,step,b,e,_,_,idx,tag in r['ops']:
            op[j,step].append((b,e,tag))
        rows=[]
        for idx,(record,trip) in enumerate(zip(r['trips'],scene['trips'])):
            t,a,q,b,d,rch,h,loaded,state,diff,book,release=record
            need(t==trip['id'] and not release,t)
            units=[scene['lots'][k]['id'] for k in trip['units']]
            need(q==(max(stages[u] for u in units) if all(u in stages for u in units) else -1),t+' ready')
            bound=now if b<0 else b
            goods=max(0,(a if a>=0 else bound)-q) if q>=0 else None
            vehicle=max(0,(q if q>=0 else bound)-a) if a>=0 else None
            joint=bound-max(a,q) if min(a,q)>=0 else None
            if a>=0:need(bound-a==vehicle+(joint or 0),t+' vehicle time')
            if q>=0:need(bound-q==goods+(joint or 0),t+' goods time')
            if b>=0:need(b>=max(a,q) and min(q,a)>=0,t+' dock')
            duration={k.lower()+'_s':sum(y-x for x,y,_ in op[t,k]) for k in
                      ['CHECKIN','BACK','PREPARE','POSITION','PRESENT','LOAD','SECURE','EXIT','ROAD','STOP_WAIT','UNLOAD','RECEIPT']}
            if d>=0:
                need(loaded==len(units) and h>=0,t+' unfinished')
                need(rch==d+trip['drive']+(case.get('extraTransit',0) if case.get('delayTrip')==t else 0),t+' road')
                need(duration['stop_wait_s']==max(0,trip['appointment']-rch)+sec['receivingWait'][idx],t+' wait')
                need(h==rch+duration['stop_wait_s']+sec['unloadSetup']+loaded*sec['unload']+sec['receipt'],t+' receipt')
            if code!='BILL' or t!='T01':need(diff is None and book is None,t+' missing fees')
            else:need((diff,book)==(300200,263000),'BILL')
            measure=unit_metrics(scene,trip)
            rows.append(dict(case=code,trip=t,city=trip['city'],door='N'+str(6+trip['bay']),source=trip['source'],
                truck=trip['truck'],tickets=sum(o[1]==idx for o in r['tickets']),plan_units=len(units),loaded=loaded,state=state,
                call_s=trip['call'],confirmed_s=trip['confirm'],gate_s=a,ready_s=q,dock_s=b,depart_s=d,arrival_s=rch,handoff_s=h,
                appointment_s=trip['appointment'],deadline_s=trip['deadline'],slack_s=trip['deadline']-h if h>=0 else None,
                vehicle_wait_s=vehicle,goods_wait_s=goods,joint_wait_s=joint,censored=int(b<0),
                diff_fen=diff,reported_fen=book,**duration,**measure))
        journeys.extend(rows)
        ticketrows=[]
        for oid,i,scan,d,h,due,over,lag,state in r['tickets']:
            t=rows[i]
            need((d,h,due)==(t['depart_s'],t['handoff_s'],t['deadline_s']),oid)
            age=(d if d>=0 else now)-scan
            need(over==(age>scene['rules']['timeout']) and lag==(max(0,h-due) if h>=0 else None),oid+' deadlines')
            ls=[u for u in scene['lots'] if u['order']==oid]
            need(all(u['trip']==i for u in ls),oid+' split')
            oq=max(stages[u['id']]for u in ls) if all(u['id']in stages for u in ls)else None
            ticketrows.append(dict(case=code,order=oid,trip=t['trip'],state=state,units=len(ls),
                billing_scan_s=scan,physical_scan_s=ls[0]['at'],order_ready_s=oq,batch_ready_s=t['ready_s'],
                wait_other_goods_s=t['ready_s']-oq if t['ready_s']>=0 and oq is not None else None,
                depart_s=d,handoff_s=h,gate_age_or_lower_s=age,gate_censored=int(d<0),over48h=int(over),
                after_gate_s=h-d if h>=0 else None,end_to_end_s=h-scan if h>=0 else None,
                deadline_s=due,lag_s=lag))
        tickets.extend(ticketrows)
        st=Counter(x['state']for x in ticketrows)
        scenarios.append(dict(case=code,label=case['label'],loaded=sum(x['loaded'] for x in rows),
             exited=sum(x['depart_s']>=0 for x in rows),handed=st['HANDED'],unclosed=len(ticketrows)-st['HANDED'],
             isolated=st['ISOLATED'],no_vehicle=st['NO_VEHICLE'],locked=st['SAFETY_HOLD'],pending=st['PENDING'],
             overdue48h=sum(x['over48h'] for x in ticketrows),late=sum((x['lag_s'] or 0)>0 for x in ticketrows),
             max_lag_s=max((x['lag_s'] or 0)for x in ticketrows),
             last_exit_s=max(x['depart_s']for x in rows),last_handoff_s=max(x['handoff_s']for x in rows),
             **{k:sum(x[k] or 0 for x in rows)for k in ['vehicle_wait_s','goods_wait_s','joint_wait_s']},
             censored_trips=sum(x['censored'] for x in rows),ops=len(r['ops']),legs=len(r['legs']),holds=len(r['holds']),
             waits=len(r['waits']),couplings=len(r['couplings']),events=len(r['events'])))
    transmission(scene,journeys,tickets,out)
    save(out,'scenarios',scenarios)
    save(out,'trips',journeys)
    save(out,'tickets',tickets)
    return scenarios,[x for x in journeys if x['case']=='NORMAL'],[x for x in tickets if x['case']=='NORMAL']

def normal(scene,runs,out,journeys,tickets):
    r=runs['NORMAL']
    g,sec,v=scene['geom'],scene['sec'],scene['speed']
    units={u['id']:u for u in scene['lots']}
    op=defaultdict(dict)
    slot={}
    for who,step,b,e,tools,where,i,tag in r['ops']:
        key=tag if step in ('POSITION','PRESENT','LOAD') else who
        need(step not in op[key],(key,step))
        op[key][step]=(b,e)
        if step=='DWS':slot[who]=where
    duration=lambda i,k:op[i][k][1]-op[i][k][0] if k in op[i] else 0
    T=lambda x,k: motion(x,v[k])
    def route(lengths,key): return sum(T(x,key) for x in lengths)
    lines=[]
    sy=defaultdict(lambda:g['portalY'])
    tokens=sorted([(b,e,s,who if s=='TRANSFER' else tag) for who,s,b,e,*_,tag in r['ops'] if s in ('TRANSFER','PRESENT')])
    for b,e,s,u in tokens:
        info=units[u]
        side=scene['trips'][info['trip']]['bay']
        x,y=info['slot']
        src,dst,box0,box1=(g['shuttle'][side],x,g['cartLift'],g['seat']) if s=='TRANSFER' else (x,g['dock'][side],g['seat'],0)
        seconds=(T(sy[side]-y,'bridge')+T(x-src,'craneEmpty')+2+T(g['cranePark']-box0+14,'craneLift')
                 +2+1+2+3+T(src-dst,'craneLoad')+4+2+1+2+T(g['cranePark']-box1+14,'craneLift')
                 +T(dst-x,'craneEmpty'))
        need(seconds==e-b,(s,u,seconds,e-b))
        sy[side]=y
    for uid,u in units.items():
        trip=scene['trips'][u['trip']]
        t=trip['id']
        side=trip['bay']
        n,full=u['pieces'],u['full']
        q=op[uid]
        x,y=u['slot']
        d,w,h=u['article']
        layers=math.ceil(n/((1000//w)*(1200//d)))
        need(1<=layers<=3 and u['tiers']==layers and u['envelope']==[1000,1200,150+layers*h],uid+' tier')
        need(u['gross']==u['net']+27000<=750000 and u['envelope'][2]<=1550,uid+' limits')
        need(not u['physicalVerified'] and u['handling']=='DRY_BOX_SIM',uid+' scope')
        need(full==('ISSUE' not in q) and u['review']==('REVIEW'in q),uid+' routing')
        queue=next(z for z in r['legs'] if z[9]=='INFEED' and z[0]==(uid if full else uid+'/tray'))
        lock=next(hld for hld in r['holds'] if hld[0]=='I'+uid)
        count=sum(a<=lock[2]<b for k,o,a,b in r['holds'] if k.startswith('IS'))
        tx=5400+slot[uid]*2250
        home=g['cartHome'][side]
        mx,my=g['main']
        sx=g['shuttle'][side]
        approach=route([home[1]-my,home[0]-20000,my-22250],'agvEmpty')
        transit=route([my-22250,mx-1600-20000,3200,sx-mx-1600,y-my],'agvLoaded')
        leave=route([y-my,sx-mx-1600,3200,mx-1600-home[0],my-home[1]],'agvEmpty')
        py=u['place'][1]-g['truckGap']
        expected=dict(REGISTER=0,ADMIT=5+T(queue[3]-34500,'belt')+(12-count)*3,DWS=22+2*n,
            FEED=route([11300,56500,tx-2200,2300],'belt')+6,
            CELL=route([2200,tx-(20000 if full else 9900),4300],'feed')+6,
            RELEASE=(0 if full else T(3800,'feed'))+2+T(1450,'feed')+2+5,
            CART=approach+2+2+3+transit+2,RETURN=leave,
            POSITION=T(y+1550-4150,'forkEmpty')+2,
            LOAD=2+2+T(1550,'forkInsert')+1+2+3+T(y-4150,'forkLoaded')+
                 2*T(550,'shift')+2*T(4150-py,'forkDoor')+4+1+1+1)
        if not full:expected.update(ISSUE=21,ASSEMBLE=15*n+4,RECYCLE=route([4400,6900],'feed')+14,FILM=T(3700,'feed')+60)
        if 'SUPPLY' in q:expected['SUPPLY']=14
        if u['review']:expected['REVIEW']=212
        need(set(q)==set(expected)|{'TRANSFER','PRESENT'},(uid,set(q)^set(expected)))
        for k,val in expected.items():need(duration(uid,k)==val,(uid,k,duration(uid,k),val))
        joint={reason:(beg,end)for obj,provider,beg,end,src,dst,reason in r['couplings']if obj==uid}
        need(all(k in joint for k in ('CART','INBOUND','OUTBOUND','LOAD','EXIT')),uid)
        need(joint['CART'][1]==joint['INBOUND'][0] and joint['INBOUND'][1]<=q['TRANSFER'][1]
             <=joint['OUTBOUND'][0]<joint['OUTBOUND'][1]<=joint['LOAD'][0]<joint['LOAD'][1]
             <=q['LOAD'][1]<=joint['EXIT'][0],uid+' support')
        pre=[step for step in q if step not in ('RETURN','POSITION','PRESENT','LOAD')]
        staged=q['TRANSFER'][1]
        waiting=sum(b-a for obj,k,a,b,_ in r['waits'] if obj==uid and k in pre)
        active=sum(duration(uid,k)for k in pre)
        need(staged-u['at']==waiting+active,uid+' inbound mass balance')
        lines.append(dict(lot=uid,order=u['order'],trip=t,sort_bin='S'+str(slot[uid]),
            path='PREPALLET' if full else 'PACK',pieces=n,tiers=layers,review=int(u['review']),scan_s=u['at'],
            staged_s=staged,scan_to_staged_s=staged-u['at'],process_s=active,
            blocking_s=waiting,nest_touch_s=joint['INBOUND'][1],nest_pick_s=joint['OUTBOUND'][0],
            nest_rest_s=joint['OUTBOUND'][0]-joint['INBOUND'][1],face_rest_s=joint['LOAD'][0]-joint['OUTBOUND'][1],
            on_floor_s=joint['LOAD'][1],fork_clear_s=q['LOAD'][1],
            cycle_s=q['LOAD'][1]-q['POSITION'][0],cycle_blocking_s=q['LOAD'][1]-q['POSITION'][0]-
                sum(duration(uid,k)for k in ['POSITION','PRESENT','LOAD']),
            **{k+'_s':duration(uid,k) for k in NAMES if k not in ('BOOK','TRAVEL_IN','CHECKIN','BACK','PREPARE','SECURE','EXIT','ROAD','STOP_WAIT','UNLOAD','RECEIPT')}))
    for i,t in enumerate(scene['trips']):
        k=t['id']
        need(t['call']==max(o['scan'] for o in scene['orders'] if o['trip']==k),k+' call')
        exp={'BOOK':t['confirm']-t['call'],'TRAVEL_IN':t['gate']-t['confirm'],'CHECKIN':45,'BACK':45,'PREPARE':90,
             'SECURE':240,'EXIT':40,'ROAD':t['drive'],'STOP_WAIT':max(0,t['appointment']-op[k]['ROAD'][1])+sec['receivingWait'][i],
             'UNLOAD':300+90*len(t['units']),'RECEIPT':180}
        need(set(op[k])==set(exp) and all(duration(k,step)==val for step,val in exp.items()),k+' activities')
        need(op[k]['BACK'][0]==max(op[scene['lots'][id]['id']]['TRANSFER'][1] for id in t['units']),k+' ready')
    stage_summary=[]
    for step,cn in NAMES.items():
        spans=[e-b for who,k,b,e,*_ in r['ops'] if k==step]
        stage_summary.append(dict(step=step,name=cn,**stats(spans)))
    need(sum(x['n'] for x in stage_summary)==len(r['ops']),'missing steps')
    save(out,'steps',stage_summary)
    save(out,'pallets',lines)
    save(out,'operations',(dict(actor=a,step=k,name=NAMES[k],start_s=b,end_s=e,elapsed_s=e-b,
                               transient_resources=tool,sort_index=sl,trip=scene['trips'][i]['id'],tag=tag)
                           for a,k,b,e,tool,sl,i,tag in r['ops']))
    save(out,'couplings',(dict(load=i,tool=k,start_s=b,end_s=e,duration_s=e-b,origin=s,destination=t,kind=z)
                          for i,k,b,e,s,t,z in r['couplings']))
    save(out,'reservations',(dict(resource=k,owner=i,start_s=a,end_s=b,reserved_s=b-a)for k,i,a,b in r['holds']))
    save(out,'waits',(dict(actor=i,step=s,start_s=a,end_s=b,reason=k,duration_s=b-a)for i,s,a,b,k in r['waits']))
    spans=defaultdict(list)
    for i,s,b,e,reason in r['waits']:spans[(s,reason)].append(e-b)
    save(out,'wait_reasons',(dict(step=s,reason=reason,**stats(vv))for(s,reason),vv in sorted(spans.items(),key=lambda pair:-sum(pair[1]))))
    need({x[9]for occ in runs.values()for x in occ['legs']}==set(ACTIONS),'action vocabulary')
    actionrows=[]
    for action,cn in ACTIONS.items():
        candidate='HOLD' if action=='QUARANTINE' else 'NORMAL'
        spans=[e-b for _,b,e,*_,tag,ref in runs[candidate]['legs'] if tag==action]
        actionrows.append(dict(case=candidate,action=action,name=cn,**stats(spans)))
    save(out,'actions',actionrows)
    def actor(line):
        obj,b,e,x,y,z,xx,yy,zz,tag,ref=line
        return dict(actor=obj,action=tag,name=ACTIONS[tag],start_s=b,end_s=e,duration_s=e-b,
                    x0=x,y0=y,z0=z,x1=xx,y1=yy,z1=zz,reference=ref)
    save(out,'trajectories',(actor(row) for row in r['legs']))
    save(out,'examples',(actor(row) for row in sorted(r['legs'],key=lambda x:(x[1],x[2])) if
          any(row[i].split('/')[0].split('#')[0] in ['S001.1','S006.1'] for i in (0,10))))
    resources=[]
    for name in ('DWS','QA','CELL','FEEDER','SUPPLY_RAIL','ARM','TRAY_LIFT','RETURN_LINE','FILM','LABEL','PAD','C1','C2',
                 'TRUNK','EAST_X','G1','G2','Y1','Y2','N6','N7','DOCK1','DOCK2','LAND1','LAND2','F1','F2','P1'):
        vls=[e-b for key,_,b,e in r['holds']if key==name]
        resources.append(dict(resource=name,**stats(vls),window_s=r['cut'],reserved_pct=round(100*sum(vls)/r['cut'],6)))
    save(out,'resources',resources)
    cls={'scan':('Q',35),'inlet':('IS',12),'sorting':('S',6),'yard':('Y',2),'dock':('N',2),'buffers':('BS',56)}
    cap=[]
    for header,(pre,limit) in cls.items():
        sel=[(b,e)for k,_,b,e in r['holds'] if k.startswith(pre) and
             (k[1].isdigit() if pre in ('S','Q','Y','N') else True)]
        need(peak(sel)<=limit,header+' capacity')
        cap.append(dict(resource=header,limit=limit,peak=peak(sel),sum_s=sum(e-b for b,e in sel)))
    cap.append(dict(resource='nest_physical',limit=56,peak=peak([(x['nest_touch_s'],x['nest_pick_s'])for x in lines]),
                    sum_s=sum(x['nest_rest_s']for x in lines)))
    save(out,'capacity',cap)
    last,initial=r['stock'][-1],r['stock'][0]
    need(last[1]+last[4]+sum(not u['full'] for u in units.values())==initial[1]+initial[4],'empty pallets')
    vv=[dict(group=label,measure=att,**stats(x[att]for x in sample)) for label,sample,attrs in [
        ('order',tickets,['gate_age_or_lower_s','wait_other_goods_s','end_to_end_s']),
        ('trip',journeys,['vehicle_wait_s','goods_wait_s','joint_wait_s','slack_s']),
        ('all',lines,['cycle_s','cycle_blocking_s','scan_to_staged_s','process_s','blocking_s','nest_rest_s','face_rest_s']),
        *[(path,[x for x in lines if x['path']==path],['scan_to_staged_s','process_s','blocking_s','CELL_s','RELEASE_s','cycle_s'])for path in ('PACK','PREPALLET')]
    ]for att in attrs]
    save(out,'durations',vv)
    return dict(counts=dict(orders=len(tickets),lots=len(lines),pieces=sum(u['pieces']for u in units.values()),
            events=len(r['events']),ops=len(r['ops']),reservations=len(r['holds']),legs=len(r['legs']),
            movements=len(r['drives']),contacts=Counter(x[-1]for x in r['couplings']),stock_records=len(r['stock'])),
            checked_stage_durations=len(r['ops']),case_count=len(runs),usage=dict(reserved=sum(row['sum_s'] for row in resources if row['resource']=='CELL'),cut=r['cut']),
            ledger_counts_checked=sum(len(s['tickets'])for s in runs.values()),
            normal_mass_g=sum(u['gross']for u in units.values()),normal_net_g=sum(u['net']for u in units.values()),
            volumes_mm3={k:sum(x[k] for x in journeys)for k in ['package_mm3','pallet_body_mm3','envelope_mm3','nominal_cube_mm3']},
            supported_scope='Frozen event and resource ledgers, not field performance')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True,help='chapter containing source/')
    parser.add_argument('--out',type=Path,required=True,help='new, empty table directory')
    args=parser.parse_args()
    out=args.out
    need(not out.exists() or not any(out.iterdir()),'Use a new or empty output directory')
    out.mkdir(parents=True,exist_ok=True)
    d=args.root/'source'
    meta=READ(d/'identity.json')
    for f,h in meta['files'].items():need(DIGEST(d/f)==h,f+' hash mismatch')
    for f in ['Facility.java.txt','Experiment.java.txt']:
        need(DIGEST(d/f)==meta['sources']['experiments/linyi_automation/'+f],f)
    s=READ(d/'parameters.json')
    need(s['version']=='LY-AUTO-2.0' and s['source']=='SYNTHETIC_TRAINING','scope')
    runs={c['id']:READ(d/(c['id']+'.json')) for c in s['cases']}
    need(all(k==r['id'] for k,r in runs.items()),'scenarios')
    for o in s['orders']:
        group=[u for u in s['lots'] if u['order']==o['id']]
        need(len(group)>0 and all(u['at']==o['scan'] for u in group),o['id']+' scan')
        for k in ('pieces','net'):need(sum(u[k] for u in group)==o[k],o['id']+' '+k)
    _,journeys,tickets=cases(s,runs,out)
    result=normal(s,runs,out,journeys,tickets)
    (out/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    print('OK',result['case_count'],'cases,',result['ledger_counts_checked'],'ticket records,',
          result['checked_stage_durations'],'normal operation times checked')


if __name__=='__main__':
    main()
