"""Identity, atomic input freeze, native routing and bounded admission contracts."""
import json, sqlite3, sys, tempfile, unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import Store
from warehouse import WarehouseStore
from dispatch_service import DispatchService
from dispatch_config import preset, default_config, preflight

ROOT=Path(__file__).resolve().parents[1]

def approved_plan():
    return json.loads((ROOT/'tests/fixtures/dispatch_synthetic_17.json').read_text('utf8'))

class HoldingExecutor:
    def __init__(self):self.calls=[]
    def submit(self,*args):self.calls.append(args)
    def shutdown(self,**kw):pass

class DispatchEntryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.store=Store(self.root/'showcase.sqlite3');self.ws=WarehouseStore(self.root/'warehouse.sqlite3');self.pool=HoldingExecutor()
        self.service=DispatchService(self.store,self.ws,executor=self.pool)
        self.plan=approved_plan();self.plan.pop('dataset_id',None)
        self.dataset=self.store.save(self.plan,b'controlled-fixture')['dataset_id']
    def tearDown(self):self.temp.cleanup()
    def make(self,sid='COST_NATIVE'):
        d=self.service.new_draft({'strategy_id':sid})
        c=preset(self.plan) if sid=='COST_NATIVE' else default_config()
        c['options']['strategy']=sid;c['options']['reference_economics_confirmed']=True
        return self.service.update_draft(d['id'],{'dataset_id':self.dataset,'config':c})
    def test_only_two_strategies_and_strategy_lock(self):
        with self.assertRaises(ValueError):self.service.new_draft({'strategy_id':'COMPARE'})
        d=self.make()
        with self.assertRaises(ValueError):self.service.update_draft(d['id'],{'strategy_id':'S1'})
        self.assertEqual(self.service.draft(d['id'])['strategy_id'],'COST_NATIVE')
    def test_atomic_freeze_draft_idempotency_and_isolation(self):
        a=self.make();b=self.make('S1');ra=self.service.create({'draft_id':a['id']});rb=self.service.create({'draft_id':b['id']})
        self.assertNotEqual(ra['id'],rb['id']);self.assertEqual(ra['dataset_id'],rb['dataset_id'])
        self.assertEqual(self.service.create({'draft_id':a['id']})['id'],ra['id'])
        self.assertEqual(ra['strategy_id'],'COST_NATIVE');self.assertEqual(rb['strategy_id'],'S1')
        with self.assertRaises(ValueError):self.service.update_draft(a['id'],{'config':{}})
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM run_input_snapshot').fetchone()[0],2)
            with self.assertRaises(sqlite3.IntegrityError):db.execute("UPDATE dispatch_binding SET strategy_id='S1'")
            with self.assertRaises(sqlite3.IntegrityError):db.execute("UPDATE run_input_snapshot SET payload='{}'")
    def test_start_explicit_authorization_and_idempotency(self):
        d=self.make();r=self.service.create({'draft_id':d['id']})
        with self.assertRaises(ValueError):self.service.start(r['id'],{})
        with self.assertRaises(ValueError):self.service.start(r['id'],{'auto_accept':True,'strategy_id':'S1'})
        a=self.service.start(r['id'],{'auto_accept':True});b=self.service.start(r['id'],{'auto_accept':True})
        self.assertEqual(a['job_id'],b['job_id']);self.assertEqual(len(self.pool.calls),1)
        self.assertEqual(a['status'],'排队中')
    def test_old_unknown_identity_and_restart(self):
        old=self.store.create_run(self.dataset)
        self.assertFalse(self.service.get(old['id'])['managed']);self.assertIsNone(self.service.get(old['id'])['strategy_id'])
        d=self.make();r=self.service.create({'draft_id':d['id']});self.service.start(r['id'],{'auto_accept':True})
        other=DispatchService(self.store,self.ws,executor=HoldingExecutor())
        self.assertEqual(other.get(r['id'])['status'],'已中断')
        with self.store.db() as db:self.assertEqual(db.execute('SELECT status FROM run WHERE id=?',(old['id'],)).fetchone()[0],'未开始')
    def test_native_limits_do_not_drop_orders(self):
        p=deepcopy(self.plan)
        for i in range(4):p['cargo'].append({**p['cargo'][0],'order':'EXTRA'+str(i),'id':'EXTRA'+str(i)})
        c=preset(p);n=len(p['cargo']);f=preflight(p,'COST_NATIVE',c)
        self.assertIn('ORDER_SEARCH_LIMIT',[i['code'] for i in f['issues']]);self.assertEqual(len(p['cargo']),n)
        p=deepcopy(self.plan);p['vehicles']=[{**p['vehicles'][0],'id':'V'+str(i)} for i in range(7)]
        self.assertIn('VEHICLE_SEARCH_LIMIT',[i['code'] for i in preflight(p,'COST_NATIVE',preset(p))['issues']])
        p=deepcopy(self.plan);p['cargo'][0]['lane']='OTHER'
        self.assertIn('INCOMPATIBLE_LANES',[i['code'] for i in preflight(p,'COST_NATIVE',preset(p))['issues']])
    def test_missing_money_readiness_policy_resources_and_events(self):
        c=preset(self.plan)
        for path,code in [('money','INCOMPLETE_COST'),('ready','COST_CONTRACT'),('policy','POOL_PERMISSION_UNKNOWN'),('resource','RESOURCE_UNKNOWN')]:
            x=deepcopy(c)
            if path=='money':x['cost']['profile']['wait_rate_cents_per_hour']=None
            if path=='ready':x['cost']['orders'][self.plan['cargo'][0]['order']].pop('ready_at')
            if path=='policy':x['cost']['pooling_policy']={}
            if path=='resource':x['cost']['operations']['resource_profile']={}
            with self.subTest(path=path):self.assertIn(code,[i['code'] for i in preflight(self.plan,'COST_NATIVE',x)['issues']])
        p=deepcopy(self.plan);p['cargo'][0]['quantity']=200
        self.assertIn('LOOP_EVENT_LIMIT',[i['code'] for i in preflight(p,'COST_NATIVE',preset(p))['issues']])
    def test_s1_route_cannot_call_cost_worker(self):
        d=self.make('S1');r=self.service.create({'draft_id':d['id']})
        self.service.start(r['id'],{'auto_accept':True})
        fake={'status':'COMPUTED','strategy':'S1','actual_strategy':'S1','placements':[],'vehicles':[],'geometry_versions':{},'actions':[]}
        with patch('dispatch_service.execute_s1',return_value=fake) as s1,patch('dispatch_service.subprocess') as worker:
            self.service._execute(r['id'])
        worker.run.assert_not_called()
        self.assertEqual(s1.call_count,1);self.assertEqual(self.service.get(r['id'])['actual_strategy'],'S1')
    def test_cost_failure_never_falls_back_to_s1(self):
        d=self.make();r=self.service.create({'draft_id':d['id']})
        self.service.start(r['id'],{'auto_accept':True})
        with patch('dispatch_service.execute_s1',side_effect=AssertionError('S1 path invoked')),patch('dispatch_service.subprocess') as worker:
            worker.run.side_effect=RuntimeError('controlled COST failure')
            self.service._execute(r['id'])
        self.assertEqual(self.service.get(r['id'])['status'],'失败');self.assertEqual(self.service.get(r['id'])['actual_strategy'],'COST_NATIVE')

if __name__=='__main__':unittest.main()
