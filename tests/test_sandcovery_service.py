"""第三批防重叫车、冻结分层、预算和回收错误的针对性离线测试。"""
import ast
import csv
import io
import json
import sys
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

HOME = Path(__file__).resolve().parents[1]/'experiments/sandcovery'
with patch.object(sys, 'path', [str(HOME),*sys.path]):
    import collect
    import balanced
    import provision
    import recover_service
    import synthetic
    import worker


class StudyTest(unittest.TestCase):
    def test_full_blocks_and_held_out_repetitions(self):
        stream=io.StringIO()
        writer=csv.writer(stream)
        writer.writerow(['index','horizon','profile','arm','sample','seed','data_hash','worst_delay_seconds',*balanced.COLUMNS])
        for off in range(54*6+1):
            i=108004+off
            a,b=off%3,off//3%3
            number=((840,1344,1848) if i%2 else (120,360,720))[a]
            if (a-b)%3==2 and number in (1344,1848):
                number-=2 if a==1 else 3
            for arm in balanced.ARMS:
                writer.writerow([i,balanced.NAMES[i%2],f'oa27_{off%27:02d}',arm,'main',
                                 202612240000+i,'id'+str(i),0,number,*([0]*9)])
        content=stream.getvalue()
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'results.csv').write_text(content,encoding='utf8',newline='')
            s=balanced.build(root)
            self.assertEqual([s[x] for x in ['early','later','excluded_incomplete']],[2,4,1])
            self.assertIn('四分位数',(root/'完整循环.md').read_text(encoding='utf8'))
        with self.assertRaises(ValueError):
            balanced.summarize(content.replace('id108004','mismatch',1).encode())

    def test_frozen_design(self):
        seen = set()
        deviations = []
        for i in range(108004,108058):
            rows, d = synthetic.generate(i, study=True)
            seen.add((d['profile'],d['horizon']))
            self.assertEqual(len({x['ready']//86400 for x in rows}),d['days'])
            if len(rows)!=d['tickets']:
                deviations.append((i,d['tickets']-len(rows)))
        self.assertEqual(len(seen),54)
        self.assertEqual(deviations,[(108011,2),(108015,3),(108029,2),(108033,3),(108047,2),(108051,3)])
        self.assertEqual(synthetic.generate(81009)[0],synthetic.generate(81009,study=True)[0])

    def test_limit_and_residual(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'engine').mkdir()
            base=HOME.parents[1]/'warehouse_execution/competition_docks/economic_20h/shared_sim.py'
            (root/'engine/shared_sim.py').write_bytes(base.read_bytes())
            methods={}
            with patch.object(worker,'HERE',root):
                for arm in worker.STUDY[1:]:
                    worker.guard_candidate(root/arm,arm)
                    src=ast.parse((root/arm/'shared_sim.py').read_text(encoding='utf8'))
                    func=next(s for s in ast.walk(src) if isinstance(s,ast.FunctionDef) and s.name=='vehicle_calls')
                    ns=dict(ROUTES=('A',),TRUCKS={'x':{}},DOCK_BY_ROUTE={'A':1},RESP=1800,
                            NEAR_AGE=36000,NEAR_TICKETS=30,NEAR_HUS=46,BATCH_HOURS=10800,json=json,
                            QUOTES={'A':{'model':100}},truck_for=lambda _:dict(type='model'),
                            econ_gate=lambda rows,*a,**kw:any(o['enough'] for o in rows))
                    exec(compile(ast.Module(body=[func],type_ignores=[]),'study','exec'),ns)
                    methods[arm]=ns['vehicle_calls']
            def exercise(arm,overlap=4,state='CALLED',hu=36,rest=False,oldest=True):
                old=dict(id='old',status=state,eligible=['A'])
                ready={str(i):dict(id=str(i),hus=[1],ready=0,enough=(i==5 and rest)) for i in range(6)}
                calls=[]
                ids=list(ready)[0 if oldest else 1:overlap]
                w=types.SimpleNamespace(vehicles={'old':old},unlimited=True,t=40000,rank=lambda r:((0,'0'),r),
                    ready={'A':ready},call_mode='near_start',out=root,
                    offers=lambda r,v,*_: [(0,v[-1],list(ready)[:5],[]),(1,old,ids,[None]*hu)],
                    event=lambda *a,**kw:calls.append(a),push=lambda *a:None)
                steps=[]
                for stamp in [40000,41799,41800]:
                    w.t=stamp
                    methods[arm](w)
                    steps.append(len(calls))
                return steps
            self.assertEqual(exercise('guard',1),[0,0,0])
            self.assertEqual(exercise('cover80',4),[0,0,0])
            self.assertEqual(exercise('cover80',3),[1,2,3])
            self.assertEqual(exercise('limit30',1),[0,0,1])
            self.assertEqual(exercise('residual'),[0,0,1])
            for param in [dict(rest=True),dict(hu=35),dict(state='YARD'),dict(oldest=False)]:
                self.assertEqual(exercise('residual',**param),[1,2,3])

    def test_reservation_and_recovery_log(self):
        self.assertEqual(sum(c*t for c,t in provision.STUDY_PLAN)+provision.RESERVED,provision.BUDGET)
        with TemporaryDirectory() as tmp, patch.object(recover_service,'RUN',Path(tmp)):
            recover_service.log('sync',label='n00',at='manual')
            self.assertEqual(collect.read(Path(tmp)/'recovery.jsonl')['at'],'manual')
            stub=dict(args=['out','108004','135004','1','8','10'],status='RUNNING',arms=provision.STUDY_ARMS,
                      engine_sha={'guard':'wrong'},trial_sha=None)
            collect.save(Path(tmp)/'manifest.json',dict(engine_sha={'guard':'expected'},arms=provision.STUDY_ARMS))
            with patch.object(collect,'download',return_value=json.dumps(stub)):
                with self.assertRaisesRegex(ValueError,'预登记'):
                    collect.collect(Path(tmp),dict(label='n04',box='test',args=[108004,135004,1,8,10]))
