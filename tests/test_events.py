import unittest,tempfile,hashlib,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import Store,parse
from warehouse import WarehouseStore,build,DEFAULTS
from warehouse_api import context
from event_index import EventIndex
from test_intake import fixture

class EventTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name);self.store=Store(root/'inputs.sqlite');self.ws=WarehouseStore(root/'warehouse.sqlite')
        data=fixture();self.plan=self.store.save(parse(data,'test.xlsx'),data);self.run=self.store.create_run(self.plan['dataset_id']);p,_,h=context(self.store,self.plan['dataset_id'],self.run['id']);model=build(p,dict(DEFAULTS));self.ws.save(self.run['id'],self.plan['dataset_id'],h,DEFAULTS,model);self.index=EventIndex(root/'index.sqlite',self.store,self.ws);self.p={'dataset_id':self.plan['dataset_id'],'key':self.run['id']}
    def tearDown(self):self.tmp.cleanup()
    def test_identity_sources_and_task_mapping(self):
        rows=self.index.query(self.p)['items'];self.assertEqual(len(rows),6);self.assertEqual(rows[0]['event_id'],'E0000001');self.assertEqual(rows[0]['source_type'],'USER_INPUT')
        move=next(e for e in rows if e['event_type']=='PUTAWAY');self.assertEqual(move['entity_type'],'forklift');self.assertEqual(move['forklift_id'],'FL-01')
        stored=next(e for e in rows if e['event_type']=='STORED');self.assertEqual(stored['target']['entity_type'],'rack')
        detail=self.index.detail(**{'dataset_id':self.p['dataset_id'],'key':self.p['key'],'event_id':move['event_id']});self.assertEqual(detail['source_ref']['row'],2);self.assertIsNone(detail['generated_at'])
    def test_joint_filters_leading_zeros_and_sort(self):
        exact=self.index.query({**self.p,'q':' 000001 ','match':'exact','category':'cargo_arrival','lane':'测试线'});self.assertEqual(exact['total'],1)
        self.assertEqual(self.index.query({**self.p,'q':'000','match':'exact'})['total'],0)
        a=self.index.query(self.p)['items'];b=self.index.query({**self.p,'sort':'desc'})['items'];self.assertEqual([e['event_id'] for e in a],[e['event_id'] for e in reversed(b)])
        self.assertEqual(self.index.query({**self.p,'q':'FL-01'})['total'],2)
    def test_cursor_dynamic_and_queries_read_only(self):
        paths=[self.store.path,self.ws.path,self.index.path];before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
        self.index.query(self.p);self.index.context(**self.p);self.index.detail(**self.p,event_id='E0000001')
        self.assertEqual(before,[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths])
        self.assertEqual(self.index.query({**self.p,'status':'played'})['total'],0)
        model=self.ws.get(self.run['id']);self.ws.progress(self.run['id'],model['end'])
        self.assertEqual(self.index.query({**self.p,'status':'played'})['total'],6)
        self.assertEqual(self.index.query({**self.p,'status':'exception'})['total'],0)
    def test_dataset_and_run_isolation(self):
        with self.assertRaises(ValueError):self.index.query({**self.p,'dataset_id':'wrong'})
        data=fixture();other=self.store.save(parse(data,'other.xlsx'),data,'new');r=self.store.create_run(other['dataset_id']);p,_,h=context(self.store,other['dataset_id'],r['id']);self.ws.save(r['id'],other['dataset_id'],h,DEFAULTS,build(p,dict(DEFAULTS)));self.index.refresh(r['id'])
        other_rows=self.index.query({'dataset_id':other['dataset_id'],'key':r['id']})['items'];self.assertNotEqual(other_rows[0]['event_uid'],self.index.query(self.p)['items'][0]['event_uid'])
    def test_paging_and_time_index(self):
        with self.index.connect() as db:
            explain=' '.join(str(tuple(r)) for r in db.execute('EXPLAIN QUERY PLAN SELECT event_id FROM event WHERE key=? AND at>=? ORDER BY at,sequence LIMIT 20',(self.run['id'],0)))
            self.assertIn('event_time',explain)
        with self.assertRaises(ValueError):self.index.query({**self.p,'size':999})
        with self.assertRaises(ValueError):self.index.query({**self.p,'start':'2025-07-02T00:00:00','end':'2025-07-01T00:00:00'})

if __name__=='__main__':unittest.main()
