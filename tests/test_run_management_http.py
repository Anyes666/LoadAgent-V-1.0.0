"""Real HTTP routing over temporary fixture databases, with no solver jobs."""
import json,socket,subprocess,sys,time,unittest,urllib.request,urllib.error
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import test_loading

class RunManagementHTTPTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.fixture=test_loading.LoadingTests();cls.fixture.setUp();cls.addClassCleanup(cls.fixture.tearDown);cls.dataset,cls.run_id=cls.fixture.scope
  cls.other=cls.fixture.store.create_run(cls.dataset)['id']
  with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
  cls.base=f'http://127.0.0.1:{port}';cls.log=(cls.fixture.store.path.parent/'api.log').open('w',encoding='utf-8')
  cls.process=subprocess.Popen([sys.executable,'-B','backend.py','--port',str(port),'--db',str(cls.fixture.store.path)],cwd=Path(__file__).resolve().parents[1],stdout=cls.log,stderr=cls.log)
  cls.addClassCleanup(cls.stop_backend)
  for _ in range(100):
   try:
    urllib.request.urlopen(cls.base+'/api/health',timeout=.3).close();break
   except OSError:
    if cls.process.poll() is not None:raise RuntimeError('Isolated backend exited')
    time.sleep(.05)
  else:raise RuntimeError('Isolated backend did not become ready')
 @classmethod
 def stop_backend(cls):
  if cls.process.poll() is None:cls.process.terminate();cls.process.wait(timeout=10)
  cls.log.close()
 def request(self,path,body=None,method=None):
  req=urllib.request.Request(self.base+path,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json'},method=method)
  try:response=urllib.request.urlopen(req,timeout=5)
  except urllib.error.HTTPError as e:response=e
  with response:return response.status,json.load(response)
 def setUp(self):self.request('/api/runs/restore',{'run_ids':[self.run_id,self.other]})
 def test_readonly_compatibility_and_service_identity(self):
  with self.fixture.store.db() as db:
   before=[db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0] for table in ('dataset','run','dispatch_draft')]
  status,health=self.request('/api/health')
  self.assertEqual(status,200)
  self.assertEqual(Path(health['workspace_root']),Path(__file__).resolve().parents[1])
  self.assertEqual(Path(health['runtime_root']),self.fixture.store.path.parent)
  status,result=self.request('/api/dispatch/compatibility',{'dataset_id':self.dataset})
  self.assertEqual(status,200)
  self.assertEqual(result['schema'],'showcase-strategy-compatibility-v1')
  self.assertEqual([r['strategy_id'] for r in result['strategies']],['S1','COST_NATIVE','COST_V2'])
  with self.fixture.store.db() as db:
   after=[db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0] for table in ('dataset','run','dispatch_draft')]
  self.assertEqual(before,after)
 def test_lifecycle_and_409_across_all_read_paths(self):
  self.assertEqual(self.request(f'/api/runs/{self.run_id}/metadata',{'display_name':'HTTP演示','note':'可恢复'},'PATCH')[0],200)
  self.assertEqual(self.request(f'/api/runs/{self.run_id}')[1]['display_name'],'HTTP演示')
  self.assertEqual(self.request('/api/runs/trash',{'run_ids':[self.run_id]})[0],200)
  self.assertNotIn(self.run_id,[r['id'] for r in self.request('/api/runs')[1]])
  q=f'dataset_id={self.dataset}&key={self.run_id}'
  paths=[f'/api/runs/{self.run_id}',f'/api/warehouse/context?dataset_id={self.dataset}&run_id={self.run_id}',f'/api/warehouse/result?key={self.run_id}',f'/api/events/context?{q}',f'/api/events?{q}',f'/api/loading/context?{q}',f'/api/analysis/dashboard?{q}',f'/api/analysis/history?{q}',f'/api/archive/detail?{q}',f'/api/archive/data?{q}&category=cargo']
  for path in paths:
   with self.subTest(path=path):
    status,body=self.request(path);self.assertEqual(status,409);self.assertEqual(body['code'],'RUN_TRASHED')
  for path,body in [('/api/warehouse/progress',{'key':self.run_id,'at':0}),('/api/analysis/chat',{'dataset_id':self.dataset,'key':self.run_id,'question':'test'})]:
   status,value=self.request(path,body);self.assertEqual(status,409);self.assertEqual(value['code'],'RUN_TRASHED')
  trash=self.request('/api/archive/catalog?visibility=trash')[1];self.assertEqual(trash['items'][0]['id'],self.run_id)
  self.assertEqual(self.request('/api/runs/restore',{'run_ids':[self.run_id]})[0],200)
  self.assertEqual(self.request(f'/api/archive/detail?{q}')[0],200)
  self.assertEqual(self.request(f'/api/runs/{self.run_id}')[1]['note'],'可恢复')
 def test_atomic_batch_and_metadata_method_validation(self):
  status,_=self.request('/api/runs/trash',{'run_ids':[self.run_id,'RUN-missing']});self.assertEqual(status,404)
  self.assertEqual(self.request(f'/api/runs/{self.run_id}')[0],200)
  self.assertEqual(self.request(f'/api/runs/{self.run_id}/metadata',{'note':'字'*1001},'PATCH')[0],400)
  self.assertEqual(self.request(f'/api/runs/{self.run_id}/metadata',{'status':'完成'},'PATCH')[0],400)
  self.assertEqual(self.request(f'/api/runs/{self.run_id}/metadata',{'note':'x'},'POST')[0],404)

if __name__=='__main__':unittest.main()
