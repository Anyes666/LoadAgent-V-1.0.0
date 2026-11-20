"""Independently reconcile archived trips, dates, slots, equipment, placement and fees."""
import argparse
import csv
import json
import re
import sqlite3
from collections import Counter,defaultdict
from pathlib import Path

from cost_social_fleet import duration_cost,bundle
from .seven_baseline import audit,check,DAY,SLA
from .seven_resources import Site
from .seven_packing import verify


def verify_run(inputs,out):
    rows,base=audit(inputs)
    orders={o['id']:o for o in rows}
    root=Path(out)
    report={};outcomes={}
    asset=(Path(__file__).resolve().parents[1]/'src/assets3d/factory.ts').read_text(encoding='utf8')
    width=float(re.search(r"make\('forklift',id,\{length:[\d.]+,width:([\d.]+)",asset).group(1))
    reach=float(re.search(r'FORKLIFT_LOAD_REACH=([\d.]+)',asset).group(1))
    for mode in ('baseline','joint'):
        r=json.loads((root/(mode+'-trace.json')).read_text(encoding='utf8'))
        m=r['metrics'];rated=bundle()['contract']['forklift_rate_cents_per_hour']
        lateral=[];visits=[];seen=set();tasks=defaultdict(list);slots=defaultdict(list);fees=Counter();by_dock=Counter()
        departure={};site=Site.load()
        with sqlite3.connect((root/(mode+'-bookings.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as db:
            for tr in r['trips']:
                a=tr['actual'];v=tr['vehicle'];p=tr['places']; batch=[orders[oid] for oid in tr['orders']]
                check(all(not o['exception'] and o['ready']<=tr['request'] and o['id'] not in seen for o in batch),'未就绪、重复或异常订单装车')
                seen.update(tr['orders'])
                for o in batch:departure[o['id']]=a['depart']
                volume=verify(batch,v,p)
                landed={u:(pick,feed,start,drop) for u,pick,feed,start,drop in a['landed']}
                unit_actions=defaultdict(dict)
                busy=0
                for t in a['tasks']:
                    tasks[t['device']].append(t);busy+=t['end']-t['start']
                    if t['unit']:unit_actions[t['unit']][t['kind']]=t
                check(busy==a['busy'],'作业工时无法复算')
                for item in p:
                    u=item['unit'];pick,feed,start,drop=landed[u];steps=unit_actions[u]
                    # At the recorded straight-in final pose, the chassis follows the load centreline.
                    # A body already inside the truck must fit between its two walls.
                    centre_y=item['y']+item['w']/2
                    inside=item['x']+item['l']/2>reach
                    gap=min(centre_y,v['inner_m'][1]-centre_y)-width/2
                    if inside and gap < -1e-7:lateral.append(dict(trip=tr['id'],unit=u,clearance_m=round(gap,4)))
                    check(item['kg']<=2000 and steps['PICK_APPROACH']['end']==pick==steps['FEED']['start'] and steps['FEED']['end']==feed and feed<=start and start==steps['LOAD']['start'] and drop==steps['LOAD']['end'],'货物无搬运前序')
                    slots[tr['slots'][u]].append((r['admitted_at'][item['order']],pick))
                for name,intervals in r['resources'].items():
                    if name=='DOCK-'+str(a['dock']):check([a['docked'],a['depart']] in intervals,'缺少月台占用')
                wait=duration_cost(max(0,a['start']-a['arrival']-1800),12000)
                components=dict(transport=tr['quote_cents'],vehicle_wait=wait,forklift=duration_cost(busy,rated),labor=0)
                actual=dict(db.execute('SELECT component,cents FROM charge WHERE task=? AND trip=?',(mode,tr['booking_id'])))
                check(actual==components,'逐车结算不符')
                fees.update(actual);by_dock[a['dock']]+=1
                visits.append([tr['id'],tr['lane'],v['id'],a['dock'],len(batch),len(p),round(volume,6),v['geometric_m3'],tr['request'],tr['appointment'],a['arrival'],a['start'],a['loaded'],a['depart'],tr['estimated_cost_cents'],tr['quote_cents'],actual['transport'],actual['vehicle_wait'],actual['forklift'],actual['labor']])
        for spans in [*r['resources'].values(),*slots.values()]:
            seq=sorted(spans)
            check(all(lo<=hi for lo,hi in seq) and all(a[1]<=b[0] for a,b in zip(seq,seq[1:])),'资源或储位重叠')
        for device,seq in tasks.items():
            seq.sort(key=lambda t:t['start'])
            check(all(a['end']<=b['start'] and a['path'][-1]==b['path'][0] for a,b in zip(seq,seq[1:])),'设备时间或位置不连续')
            check(list(site.station(int(device[3:])))==seq[-1]['path'][-1],'设备未返待命位')
        check(seen|set(r['exceptions'])==set(orders) and not seen.intersection(r['exceptions']),'订单去向不全')
        outcomes[mode]=departure
        check(sum(fees.values())==m['known_cost_cents'],'总成本不符')
        check(sum(departure[k]<=orders[k]['ready']+SLA for k in seen)==m['terminal']['ON_TIME'],'时限不符')
        with (root/(mode+'-逐车复核.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f);w.writerow('车次 目的地 车型 月台 订单数 单元数 外廓立方米 几何容积 叫车秒 约到秒 签到秒 开装秒 装完秒 离场秒 预计分 锁价分 运输分 等待分 叉车分 人工分'.split());w.writerows(visits)
        report[mode]=dict(trips=len(visits),orders=len(seen),exceptions=len(r['exceptions']),docks=by_dock,fees_cents=fees,
            checks=['整票就绪及唯一归属','逐件支撑承压、重心、三维边界与碰撞','设备载重、位置及任务前序','储位、月台和通道互斥','各项费用与账本一致','实际离场期限'],
            side_clearance_screen=dict(asset_width_m=width,load_reach_m=reach,failed_units=len(lateral),affected_trips=len({x['trip'] for x in lateral}),examples=lateral[:4]),
            not_certified=['现场货物尺寸与堆码属性','整车轴荷与系固参数','设备连续转弯扫掠及整机入厢净空','入库至集货位的机械作业与费用'])
    with (root/'逐票离场与时限.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['订单','线路','就绪秒','最晚离场秒','异常原因','常规离场秒','联合离场秒','常规停收','联合停收','常规收尾','联合收尾'])
        from .seven_baseline import status
        for o in rows:
            dep=[outcomes[k].get(o['id']) for k in ('baseline','joint')]
            w.writerow([o['id'],o['route'],o['ready'],o['ready']+SLA,o['exception'],*dep,
                        *(status(o['ready'],d,at) for at in (7*DAY,9*DAY) for d in dep)])
    (root/'独立复核.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--inputs',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    args=p.parse_args();verify_run(args.inputs,args.out)

