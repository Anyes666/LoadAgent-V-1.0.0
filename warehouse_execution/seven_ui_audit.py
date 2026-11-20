"""Reconcile both workbench saves with the independent, frozen seven-day run."""
import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from .seven_baseline import check,fingerprint


def read_json(path):
    return json.loads(path.read_text(encoding='utf8'))


def validate(directory,previous_runtime):
    dbfile=directory/'ui-check/warehouse.sqlite3'
    evidence={}
    origin=int(datetime.fromisoformat(read_json(directory/'业务数据核验.json')['origin']).timestamp())
    with closing(sqlite3.connect(dbfile.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        saved=db.execute("SELECT key,payload FROM simulation WHERE key LIKE 'RUN-7D11-%'").fetchall()
        for key,body in saved:
            model=json.loads(body)
            metrics=model['business']['seven']['metrics'];mode=metrics['rules']
            run=read_json(directory/(mode+'-trace.json'))
            check(metrics==run['metrics'],'六页档案与独立仿真指标不一致')
            trips={v['id']:v for v in model['vehicles']}
            check(len(trips)==len(run['trips']),'车次不一致')
            n=0
            for r in run['trips']:
                v=trips[r['id']];a=r['actual']
                check((v['booking_id'],v['dock'],v['appointment'],v['departure'])==
                      (r['booking_id'],a['dock'],origin+r['appointment'],origin+a['depart']),'车次或时刻不一致')
                landed={u:(start,drop) for u,_,_,start,drop in a['landed']}
                check(len(v['loads'])==len(r['places']),'装载单元数不一致')
                for l,p in zip(v['loads'],r['places']):
                    check((l['cargo_id'],l['physical_id'],l['load_seq'])==(p['order'],p['unit'],p['seq']),'整票或装序不一致')
                    check(all(abs(l['placement'][axis]-p[src]*100)<1e-7 for axis,src in zip(('x','y','z','dim_x','dim_y','dim_z'),'xyzlwh')),'回放坐标不一致')
                    check((l['start']-origin,l['end']-origin)==landed[p['unit']],'回放放置时刻不一致')
                    n+=1
            forecast=sum(v['estimated_cost_cents'] for v in trips.values())
            paid=sum(sum(v['settlement'].values()) for v in trips.values())
            check(paid==metrics['known_cost_cents'],'归档费用不一致')
            by_id={c['id']:c for c in model['cargo']}
            check(all(by_id[k]['exception_reason']==reason for k,reason in run['exceptions'].items()),'异常原因不一致')
            evidence[mode]=dict(key=key,orders=len(by_id),placements_checked=n,trips_checked=len(trips),
                                expected_cost_cents=forecast,billed_cents=paid)
        check(set(evidence)=={'baseline','joint'},'成对档案缺失')
        with closing(sqlite3.connect((previous_runtime/'warehouse.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as old:
            sql="SELECT payload FROM simulation WHERE key='RUN-4L02-COST'"
            check(db.execute(sql).fetchone()==old.execute(sql).fetchone(),'旧档有效载荷发生变化')
    evidence['legacy']='RUN-4L02-COST payload identical'
    evidence['ui_sources']={str(path.relative_to(Path(__file__).resolve().parents[1])):fingerprint(path)
           for name in ('backend.py','archive_service.py','experiment_loading.py','loading_service.py','analysis_service.py',
                        'warehouse_execution/seven_replay.py','warehouse_execution/seven_workbench.py','reference/seven_dock_v11.json',
                        'src/main.tsx','src/WarehousePage.tsx','src/WarehouseCentreScene.tsx','src/centre3d/replay.ts',
                        'src/Operations.tsx','src/operationsFacts.ts','src/ArchivePage.tsx','src/warehouseState.ts')
           for path in [Path(__file__).resolve().parents[1]/name]}
    (directory/'工作台对账.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True);parser.add_argument('--original-runtime',type=Path,required=True)
    args=parser.parse_args();validate(args.out,args.original_runtime)

