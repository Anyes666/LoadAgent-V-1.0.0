"""Run reproducible v1.1 data, capacity, and paired scenario checks."""
import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

from .seven_baseline import audit,check,VERSION,TZ,fingerprint,DAY
from .seven_dispatch import simulate
from .seven_ledger import SevenLedger


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')


def trial(args):
    rows,settings=args
    result=simulate(rows,**settings)
    return settings,result['metrics']


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    rows,base=audit(inputs)
    write(out/'业务数据核验.json',base)
    with (out/'订单核对.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.writer(f);w.writerow(['订单','线路','开单秒','就绪秒','最晚离场秒','件数','千克','申报立方米','装载单元数','尺寸来源','异常'])
        for o in rows:w.writerow([o['id'],o['route'],o['open'],o['ready'],o['ready']+2*DAY,o['pieces'],o['kg'],o['m3'],len(o['hus']),'仿真外廓',o['exception'] or ''])
    root=Path(__file__).resolve().parents[1]
    dependencies=['dynamic_schedule.py','dynamic_booking.py','cost_social_fleet.py','cost_equipment.py','reference/social_fleet_cost_contract_v1.json','reference/social_fleet_vehicle_catalog_v1.json','reference/seven_line_layout_v2.json']
    engine=[Path(__file__).with_name('seven_'+k+'.py').resolve() for k in ('acceptance','baseline','dispatch','ledger','packing','resources','verify')]
    sources={str(p.relative_to(root)):fingerprint(p) for p in [*engine,*(root/k for k in dependencies),root/'src/assets3d/factory.ts']}
    manifest=dict(version=VERSION,created=datetime.now(TZ).isoformat(),mode='SIMULATION',sources=sources,
                  command=sys.argv,seed='deterministic',input_hashes=base['hashes'],state='CALIBRATING')
    write(out/'manifest.json',manifest)
    with ProcessPoolExecutor(max_workers=3) as executor:
        capacities=list(executor.map(trial,[(rows,dict(mode='joint',fleet=n,days=5)) for n in (3,5,7,9)]))
        def rank(item):
            s,m=item
            return (m['regular'].get('PENDING',0),m['regular'].get('LATE',0),m['delay_seconds'],m['known_cost_cents'],s['fleet'])
        settings,metrics=min(capacities,key=rank)
        write(out/'前五天设备定容.json',capacities)
        frozen=dict(fleet=settings['fleet'],window=30,multiplier=1.,tolerance=.05)
        write(out/'冻结配置.json',dict(**frozen,calibration_days=5,selection='按未发、逾期、延误、可核算费用、台数排序',
             versions=sources,input_hashes=base['hashes'], scenarios='one factor at a time; constant ETA offset in seconds'))
        variants={'nominal':{},'window15':dict(window=15),'window60':dict(window=60),'time80':dict(multiplier=.8),
                  'time120':dict(multiplier=1.2),'front0':dict(tolerance=0.),'front10':dict(tolerance=.1),
                  'arrival15':dict(late=900),'arrival30':dict(late=1800),
                  'outage':dict(fault=('FL-01',2*DAY+8*3600,2*DAY+12*3600))}
        cases=[(name,mode,{**frozen,**override,'mode':mode}) for name,override in variants.items() for mode in ('baseline','joint')]
        pending=[(name,mode,executor.submit(trial,(rows,s))) for name,mode,s in cases]
        pairs={}
        for name,mode,future in pending:
            _,m=future.result();pairs.setdefault(name,{})[mode]=m
            write(out/'七天配对指标.json',pairs)
    gates={}
    for name,pair in pairs.items():
        a,b=pair['baseline'],pair['joint']
        gates[name]=dict(cost_delta_cents=b['known_cost_cents']-a['known_cost_cents'],
            same_exceptions=b['exception_reasons']==a['exception_reasons'],
            service_noninferior=all(b['regular'].get(k,0)<=a['regular'].get(k,0) for k in ('PENDING','LATE')) and b['delay_seconds']<=a['delay_seconds'])
    write(out/'配对判定.json',gates)
    for mode in ('baseline','joint'):
        ledger=SevenLedger(out/(mode+'-bookings.sqlite3'),base['origin'],mode)
        try:
            r=simulate(rows,mode=mode,trace=True,ledger=ledger,**frozen)
            booked=ledger.db.execute('SELECT SUM(cents) FROM charge WHERE task=?',(mode,)).fetchone()[0]
            check(booked==r['metrics']['known_cost_cents'],'四项费用对账失败')
        finally:
            ledger.db.close()
        check(r['metrics']==pairs['nominal'][mode],'明细与汇总不一致')
        with (out/(mode+'-trace.json')).open('w',encoding='utf8') as f:
            json.dump(r,f,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    manifest.update(state='PAIRED_COMPLETE',economic_gate=all(g['cost_delta_cents']<0 and g['same_exceptions'] and g['service_noninferior'] for g in gates.values()),
                    release='PENDING_RESOURCE_AND_UI_ACCEPTANCE')
    from .seven_verify import verify_run
    checks=verify_run(inputs,out)
    check(all(m['side_clearance_screen']['failed_units']==0 for m in checks.values()),'直线入厢净宽复核失败')
    manifest['release']='PENDING_UI' if manifest['economic_gate'] else 'ECONOMIC_GATE_FAILED'
    write(out/'manifest.json',manifest)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--inputs',type=Path,required=True);parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    try:
        run(args.inputs,args.out)
    except Exception as error:
        path=args.out/'manifest.json'
        if not isinstance(error,FileExistsError) and path.is_file():
            manifest=json.loads(path.read_text(encoding='utf8'))
            manifest.update(state='FAILED',error=str(error))
            write(path,manifest)
        raise
