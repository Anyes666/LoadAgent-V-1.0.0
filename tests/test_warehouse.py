import json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import parse,Store
from warehouse import build,DEFAULTS,WarehouseStore,sha
from warehouse_api import context,route_post
from test_intake import fixture

class WarehouseTests(unittest.TestCase):
    def test_future_inbound_does_not_delay_today_pick(self):
        from warehouse import epoch
        p=parse(fixture(),'demo.xlsx');base=p['cargo'][0];a=epoch(base['arrival'])
        from datetime import datetime,timedelta
        p['cargo']=[base,{**base,'id':'FUTURE','row':99,'arrival':(datetime.fromisoformat(base['arrival'])+timedelta(days=3)).isoformat()}]
        v=p['vehicles'][0];p['vehicles']=[v]
        business={'status':'COMPUTED','placements':[],'vehicles':[{'id':v['id'],'loads':[{'cargo_id':base['id'],'start':a+3600,'end':a+3603,'load_seq':1,'placement_ref':'TEST'}]}]}
        m=build(p,{**DEFAULTS,'forklifts':1},business=business)
        today=next(c for c in m['cargo'] if c['id']==base['id']);self.assertLessEqual(today['staged_at'],a+3600);self.assertEqual(m['conflicts'],[])
        self.assertEqual(len({e['id'] for e in m['events']}),len(m['events']))
        jobs=m['tasks'];self.assertTrue(all(a['end']<=b['start'] for a,b in zip(jobs,jobs[1:])))
    def test_deterministic_identity_and_times(self):
        p=parse(fixture(),'demo.xlsx');a=build(p,dict(DEFAULTS));b=build(p,dict(DEFAULTS))
        self.assertEqual(a,b);self.assertEqual(a['cargo'][0]['id'],'C0001')
        self.assertEqual(a['events'][0]['source_kind'],'INPUT_PLAN')
        self.assertTrue(all(t['end']>t['start'] for t in a['tasks']))
        self.assertTrue(all(e['source_kind']=='VIRTUAL_WAREHOUSE' for e in a['events'] if e['kind'] in ('STORED','PICK','UNLOAD')))
        self.assertFalse(any(e['kind'] in ('LOAD','DEPARTURE') for e in a['events']))
    def test_snapshots_run_membership_and_immutability(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'inputs.sqlite');data=fixture();a=store.save(parse(data,'A.xlsx'),data);b=store.save(parse(data,'B.xlsx'),data,'new');run=store.create_run(a['dataset_id'])
            with self.assertRaises(ValueError):context(store,b['dataset_id'],run['id'])
            plan,runs,h=context(store,a['dataset_id'],run['id']);self.assertEqual(plan['cargo'],a['cargo'])
            ws=WarehouseStore(Path(d)/'warehouse.sqlite');m=build(plan,dict(DEFAULTS));ws.save(run['id'],a['dataset_id'],h,DEFAULTS,m);ws.progress(run['id'],m['start']+1)
            self.assertEqual(ws.get(run['id'])['cursor'],m['start']+1)
            self.assertIsNone(ws.get('OTHER-RUN'))
            with self.assertRaises(ValueError):ws.progress(run['id'],m['end']+100)
            with self.assertRaises(ValueError):ws.save(run['id'],a['dataset_id'],'wrong',DEFAULTS,m)
    def test_conflict_keeps_business_time(self):
        p=parse(fixture(),'demo.xlsx');arrival=__import__('warehouse').epoch(p['cargo'][0]['arrival'])
        business={'vehicles':[{'id':'V0001','loads':[{'cargo_id':'C0001','start':arrival+1,'end':arrival+2,'load_seq':1,'placement_ref':'REAL-REF'}],'departure':arrival+4}],'status':'COMPUTED','placements':[]}
        m=build(p,dict(DEFAULTS),business=business)
        self.assertTrue(m['conflicts']);self.assertEqual(next(e['at'] for e in m['events'] if e['kind']=='LOAD'),arrival+1)
        self.assertEqual(next(e['at'] for e in m['events'] if e['kind']=='DEPARTURE'),arrival+4)
    def test_direct_staging_and_large_scope(self):
        p=parse(fixture(),'demo.xlsx');p['vehicles']=[]
        base=p['cargo'][0];p['cargo']=[{**base,'id':f'C{i:05d}','order':f'O{i:05d}','row':i+2} for i in range(9223)]
        m=build(p,{**DEFAULTS,'storage_mode':'direct'})
        self.assertEqual(len(m['cargo']),9223);self.assertEqual(len(m['tasks']),0);self.assertEqual(m['zones'],52)
        self.assertTrue(all(c['slot_id']=='DIRECT-STAGING' for c in m['cargo']))
    def test_business_parameters_frozen(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'inputs.sqlite');data=fixture();p=store.save(parse(data,'A.xlsx'),data);run=store.create_run(p['dataset_id']);plan,_,h=context(store,p['dataset_id'],run['id']);ws=WarehouseStore(Path(d)/'warehouse.sqlite')
            m=build(plan,dict(DEFAULTS));m['business']={'status':'COMPUTED','options':{'load_seconds':3},'placements':[]};ws.save(run['id'],p['dataset_id'],h,DEFAULTS,m)
            with self.assertRaisesRegex(ValueError,'新建调度运行'):route_post('/api/warehouse/start',{'dataset_id':p['dataset_id'],'run_id':run['id'],'params':dict(DEFAULTS),'compute':True,'options':{'load_seconds':7}},store,ws)

if __name__=='__main__':unittest.main()
