import sys,json,unittest,tempfile,hashlib
from datetime import datetime,timezone,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import Store,parse
from warehouse import WarehouseStore,build,DEFAULTS,epoch
from warehouse_api import context
from loading_service import LoadingService,PRODUCER,KNOWN_PRODUCERS
from test_intake import fixture

class LoadingTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name);self.store=Store(root/'input.sqlite');self.ws=WarehouseStore(root/'warehouse.sqlite');raw=fixture();self.plan=self.store.save(parse(raw,'fixture.xlsx'),raw);self.run=self.store.create_run(self.plan['dataset_id']);plan,_,sha=context(self.store,self.plan['dataset_id'],self.run['id']);self.scope=(self.plan['dataset_id'],self.run['id']);self.service=LoadingService(self.store,self.ws)
  ps=[];loads=[];actions=[];at=epoch(plan['vehicles'][0]['arrival'])
  for i in range(2):
   p=dict(vehicle_id='SPEC-TEST',cargo_id=f'000001-{i+1}',x=100*i,y=0,z=0,dim_x=100,dim_y=100,dim_z=100,orientation=0,load_seq=i+1,record_id='C0001',physical_id=f'测试线/000001-{i+1}',ref='GEOMETRY-TEST');ps.append(p)
   loads.append(dict(cargo_id='C0001',physical_id=p['physical_id'],load_seq=i+1,placement_ref=p['ref'],placement=p,start=at+i*3,end=at+i*3+3,source_sequence=i+1));actions.append(dict(kind='CARGO_LOADED',vehicle_id='测试线/V0001',cargo_id=p['physical_id'],load_seq=i+1,sequence=i+1,at=datetime.fromtimestamp(at+i*3+3,timezone(timedelta(hours=8))).isoformat(),started_at=datetime.fromtimestamp(at+i*3,timezone(timedelta(hours=8))).isoformat()))
  business=dict(status='COMPUTED',strategy='S1',placements=ps,source_hashes={PRODUCER:next(iter(KNOWN_PRODUCERS))},geometry_versions={'GEOMETRY-TEST':[dict(result_records=[{k:v for k,v in p.items() if k not in ('record_id','physical_id','ref')} for p in ps])]},vehicles=[dict(id='V0001',loads=loads,load_start=at,loaded_at=at+6)],actions=actions)
  self.ws.save(self.run['id'],self.plan['dataset_id'],sha,DEFAULTS,build(plan,DEFAULTS,business=business))
 def tearDown(self):self.tmp.cleanup()
 def result(self):return self.service.vehicle(*self.scope,'V0001')
 def mutate(self,fn):
  with self.ws.db() as db:
   m=json.loads(db.execute('SELECT payload FROM simulation').fetchone()[0]);fn(m);db.execute('UPDATE simulation SET payload=?',(json.dumps(m),))
 def test_coordinates_and_read_only(self):
  paths=[self.store.path,self.ws.path];before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths];r=self.result();self.assertEqual(r['mode'],'spatial');self.assertEqual(r['placements'][1]['scene_center_m'],[1.5,.5,.5]);self.assertEqual(r['placements'][1]['scene_size_m'],[1,1,1]);self.assertEqual(r['placements'][0]['order_id'],'000001');self.assertEqual(r['statistics']['weight'],16);self.assertEqual(r['vehicle']['inner_m'],[6,2.5,2]);self.assertEqual(before,[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths])
 def test_isolation(self):
  for dataset,key,vehicle in [(self.scope[0],'PREVIEW-wrong','V0001'),(self.scope[0],'RUN-other','V0001'),(*self.scope,'V-other')]:
   with self.subTest(key=key,vehicle=vehicle),self.assertRaises(ValueError):self.service.vehicle(dataset,key,vehicle)
  self.mutate(lambda m:m.update(dataset_id='another'))
  with self.assertRaises(ValueError):self.result()
 def test_missing_coords_retains_sequence(self):
  self.mutate(lambda m:m['vehicles'][0]['loads'][0]['placement'].pop('x'));r=self.result();self.assertEqual(r['mode'],'sequence');self.assertEqual(len(r['placements']),2);self.assertIsNone(r['placements'][0]['position_m'])
 def test_unverified_producer_falls_back(self):
  self.mutate(lambda m:m['business'].update(source_hashes={}));r=self.result();self.assertEqual(r['mode'],'sequence');self.assertIsNone(r['placements'][0]['position_m'])
 def test_unknown_capacity_not_inferred(self):
  self.mutate(lambda m:m['vehicles'][0].pop('weight',None));r=self.result();self.assertEqual(r['vehicle']['max_weight'],10000);self.assertIsNone(r['vehicle']['outer_length_m'])
 def test_duplicate_order_and_reference(self):
  self.mutate(lambda m:m['vehicles'][0]['loads'][1].update(load_seq=1));r=self.result();self.assertEqual(r['mode'],'sequence');self.assertTrue(r['issues'])
 def test_statistics_by_saved_clock(self):
  m=self.ws.get(self.scope[1]);t=m['vehicles'][0]['load_start'];self.ws.progress(self.scope[1],t+3);self.assertEqual(self.result()['statistics']['completed_simulation_units'],1)
 def test_bounds_diagnostic(self):
  def change(m):
   m['vehicles'][0]['loads'][0]['placement']['x']=600
  self.mutate(change);r=self.result();self.assertEqual(r['mode'],'sequence');self.assertIn('货物位置超出输入车厢边界',r['issues'])
 def test_preview_and_no_placements(self):
  r=self.service.overview(self.scope[0],'PREVIEW-'+self.scope[0]);self.assertFalse(r['has_result']);self.assertEqual(self.service.vehicle(self.scope[0],'PREVIEW-'+self.scope[0],'V0001')['mode'],'empty')
 def test_separate_runs_same_business_ids(self):
  raw=fixture();other=self.store.save(parse(raw,'second.xlsx'),raw,'new');r2=self.store.create_run(other['dataset_id']);p,_,sha=context(self.store,other['dataset_id'],r2['id']);self.ws.save(r2['id'],other['dataset_id'],sha,DEFAULTS,build(p,DEFAULTS));self.assertEqual(self.service.vehicle(other['dataset_id'],r2['id'],'V0001')['mode'],'empty');self.assertEqual(self.result()['mode'],'spatial')
  with self.assertRaises(ValueError):self.service.vehicle(other['dataset_id'],self.run['id'],'V0001')
 def test_orientation_is_applied_once(self):
  from io import BytesIO
  from openpyxl import load_workbook
  wb=load_workbook(BytesIO(fixture()));ws=wb['货物到场计划'];ws['I2']=2;ws['J2']=1;ws['K2']=.5;raw=BytesIO();wb.save(raw);data=raw.getvalue();saved=self.store.save(parse(data,'rotated.xlsx'),data);run=self.store.create_run(saved['dataset_id']);plan,_,sha=context(self.store,saved['dataset_id'],run['id']);b=self.ws.get(self.run['id'])['business']
  for p in b['placements']:p.update(dim_x=50,dim_y=200,dim_z=100,orientation=3)
  for l,p in zip(b['vehicles'][0]['loads'],b['placements']):l['placement']=p
  b['geometry_versions']['GEOMETRY-TEST'][0]['result_records']=[{k:v for k,v in p.items() if k not in ('record_id','physical_id','ref')} for p in b['placements']];self.ws.save(run['id'],saved['dataset_id'],sha,DEFAULTS,build(plan,DEFAULTS,business=b));r=self.service.vehicle(saved['dataset_id'],run['id'],'V0001');self.assertEqual(r['mode'],'spatial');self.assertEqual(r['placements'][0]['size_m'],[.5,2,1]);self.assertEqual(r['placements'][0]['scene_size_m'],[.5,1,2]);self.assertEqual(r['placements'][0]['scene_center_m'],[.25,.5,1])

if __name__=='__main__':unittest.main()
