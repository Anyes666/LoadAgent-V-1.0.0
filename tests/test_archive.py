"""Archive tests use temporary fixture databases only; never run a solver."""
import unittest,sys,tempfile,json,hashlib,sqlite3,io,csv,copy
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile
from openpyxl import load_workbook
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import test_loading
from archive_service import ArchiveService
from archive_exports import ArchiveExports,excel_bytes,csv_bytes,filename

class ArchiveTests(unittest.TestCase):
 def setUp(self):
  self.fixture=test_loading.LoadingTests();self.fixture.setUp();self.s=ArchiveService(self.fixture.store.path,self.fixture.ws.path);self.scope=self.fixture.scope;self.out=tempfile.TemporaryDirectory();self.exports=ArchiveExports(self.s,Path(self.out.name)/'exports')
 def tearDown(self):self.fixture.tearDown();self.out.cleanup()
 def test_readonly_connections_and_hashes(self):
  paths=[self.s.store.path,self.s.wstore.path];before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
  for owner in [self.s.store,self.s.wstore]:
   with owner.db() as db:
    self.assertEqual(db.execute('PRAGMA query_only').fetchone()[0],1)
    with self.assertRaises(sqlite3.OperationalError):db.execute('CREATE TABLE prohibited(a)')
  self.s.catalog({});self.s.detail(*self.scope);self.s.browse(dict(dataset_id=self.scope[0],key=self.scope[1],category='events'));self.assertEqual(before,[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths])
 def test_catalog_all_saved_states(self):
  p=self.s.catalog({});self.assertEqual(p['total'],1);self.assertEqual(p['items'][0]['status'],'未开始');self.assertEqual(p['items'][0]['result_status'],'规划结果已保存')
  # Explicit compatibility fixtures: do not rewrite the current status-limited schema.
  for status in ('已停止','存在异常','已完成'):
   self.assertEqual(self.s.state({'status':status},self.fixture.ws.get(self.scope[1]),self.scope[1])['status'],status)
 def test_search_and_filters(self):
  with self.fixture.store.db() as db:db.execute("UPDATE run SET created_at='2098-05-01' WHERE id=?", (self.scope[1],))
  date=self.s.catalog({})['items'][0]['simulation_date']
  self.assertEqual(self.s.catalog(dict(start=date,end=date))['total'],1)
  self.assertEqual(self.s.catalog(dict(start='2098-05-01',end='2098-05-01'))['total'],0)
  for q in [dict(q='000001'),dict(q='V0001'),dict(strategy='S1'),dict(status='未开始')]:self.assertEqual(self.s.catalog(q)['total'],1)
  self.assertEqual(self.s.catalog(dict(q='NOT-FOUND'))['total'],0);self.assertEqual(self.s.catalog(dict(start='2099-01-01'))['total'],0)
  with self.assertRaises(ValueError):self.s.catalog(dict(start='2026-12-01',end='2026-01-01'))
 def test_scope_and_field_whitelist(self):
  self.assertNotEqual(filename('车辆/A'),filename('车辆_A'));self.assertEqual(filename('V0001'),'V0001')
  with self.assertRaises(ValueError):self.s.detail(self.scope[0],'RUN-WRONG')
  with self.assertRaises(ValueError):self.s.browse(dict(dataset_id=self.scope[0],key=self.scope[1],category='agent'))
  with self.assertRaises(ValueError):self.s.browse(dict(dataset_id=self.scope[0],key=self.scope[1],category='cargo',field='raw SQL'))
  with self.assertRaises(ValueError):self.exports.create(dict(dataset_id=self.scope[0],key=self.scope[1],kind='html',vehicle_id='OTHER'))
 def test_workbook_strings_nulls_and_consistency(self):
  b=self.s.bundle(*self.scope);wb=load_workbook(io.BytesIO(excel_bytes(self.s,b)));self.assertEqual(len(wb.sheetnames),8);self.assertEqual(wb['订单明细']['A2'].value,'000001');self.assertEqual(wb['订单明细']['A2'].data_type,'s');self.assertIsNone(wb['订单明细']['F2'].value);self.assertEqual(wb['装载位置明细'].max_row,3)
 def test_csv_preserves_numbers_and_blocks_formulas(self):
  data=csv_bytes([{'订单号':'000001','备注':'=HYPERLINK("x")','运费':None}]);rows=list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))));self.assertEqual(rows[0]['订单号'],'000001');self.assertTrue(rows[0]['备注'].startswith("'="));self.assertEqual(rows[0]['运费'],'')
 def test_business_pagination_and_detail_projection(self):
  q=dict(dataset_id=self.scope[0],key=self.scope[1],category='placements',q='000001',field='订单号',sort='装载序号',direction='desc');r=self.s.browse(q);self.assertEqual(r['total'],2);self.assertEqual(r['items'][0]['装载序号'],2);self.assertNotIn('raw',r['items'][0])
 @patch('archive_exports.pdf_bytes',return_value=b'%PDF-EXPLICIT-TEST-FIXTURE')
 def test_zip_manifest_and_download_integrity(self,_):
  result=self.exports.create(dict(dataset_id=self.scope[0],key=self.scope[1],kind='zip'));data,mime,name=self.exports.download(result['id'],result['filename']);self.assertEqual(mime,'application/zip')
  with ZipFile(io.BytesIO(data)) as z:
   m=json.loads(z.read(next(n for n in z.namelist() if n.endswith('manifest.json'))));self.assertEqual(m['run_id'],self.scope[1]);self.assertEqual(m['dataset_id'],self.scope[0]);prefix=self.scope[1]+'/'
   for f in m['files']:self.assertEqual(hashlib.sha256(z.read(prefix+f['name'])).hexdigest(),f['sha256'])
  with self.assertRaises(ValueError):self.exports.download(result['id'],'../../runtime/private/deepseek.json')
  path=self.exports.root/result['id']/name;path.write_bytes(b'changed')
  with self.assertRaises(ValueError):self.exports.download(result['id'],name)
 def test_offline_single_file_and_json_escaping(self):
  b=self.s.bundle(*self.scope);b['filename']='x</script><img src=x onerror=alert(1)>';html=self.exports.offline(b,b['vehicles'][0]).decode();self.assertNotIn('x</script><img',html);self.assertIn('\\u003c/script>',html);self.assertNotIn('http://127.0.0.1:8611',html);self.assertNotIn('placement_ref',html);self.assertIn('connect-src',html)
 def test_unknown_cost_is_not_zero(self):
  b=self.s.detail(*self.scope);self.assertTrue(all(v is None for v in b['costs'].values()));self.assertNotEqual(b['summary']['planned_units'],b['summary']['physical_units'])

 def test_four_lane_archive_uses_load_membership_and_frozen_vehicle_capacity(self):
  from experiment_loading import recorded_trip_view
  plan, runs, model = self.s.scope(*self.scope)
  trip = model['vehicles'][0]
  cargo = next(c for c in model['cargo'] if c['id'] == trip['loads'][0]['cargo_id'])
  cargo['inbound_pieces'] = [dict(physical_id=l['physical_id'],size=[1,1,1]) for l in trip['loads']]
  trip.update(type='13.75米', inner_m=[13.75,2.45,3], departure=model['end'])
  for l in trip['loads']:
   l['placement'].pop('record_id')
   l['placement']['cargo_id'] = l['physical_id']
  model.update(scope='FOUR_LANE_EXPERIMENT',key='RUN-4L02-COST')
  model['business']['placements'] = [l['placement'] for l in trip['loads']]
  view = recorded_trip_view(model)
  self.assertNotIn('max_weight',trip)
  self.assertIs(recorded_trip_view({**model,'key':'OTHER'})['vehicles'],model['vehicles'])
  plan = {**plan,'vehicles':[]}
  with patch.object(self.s,'scope',return_value=(plan,runs,view)), patch.object(self.s.analysis,'wstore') as warehouse:
   warehouse.get.return_value=model
   b = self.s.bundle(*self.scope,include_events=False)
   self.assertEqual(b['unmatched_records'],len(plan['cargo'])-1)
   self.assertEqual(len(self.s.rows(b,'cargo')),len(plan['cargo']))
   self.assertEqual([r['货物ID'] for r in self.s.rows(b,'placements')],[cargo['id']]*2)
   detail=b['vehicles'][0]
   self.assertEqual((detail['vehicle']['max_weight'],detail['vehicle']['max_volume']),(33000,101))
   self.assertIsNone(detail['placements'][0]['weight'])

if __name__=='__main__':unittest.main()
