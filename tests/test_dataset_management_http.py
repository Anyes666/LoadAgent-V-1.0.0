"""Public dataset APIs over disposable Excel fixtures and an isolated HTTP server."""
import base64,hashlib,json,socket,subprocess,sys,time,unittest,urllib.request,urllib.error
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import test_loading
from test_intake import fixture

class DatasetManagementHTTPTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.f=test_loading.LoadingTests();cls.f.setUp();cls.addClassCleanup(cls.f.tearDown)
  cls.dataset,cls.run_id=cls.f.scope
  with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
  cls.base=f'http://127.0.0.1:{port}';cls.log=(cls.f.store.path.parent/'api.log').open('w',encoding='utf-8')
  cls.process=subprocess.Popen([sys.executable,'-B','backend.py','--port',str(port),'--db',str(cls.f.store.path)],cwd=Path(__file__).resolve().parents[1],stdout=cls.log,stderr=cls.log)
  cls.addClassCleanup(cls.stop)
  for _ in range(100):
   try:urllib.request.urlopen(cls.base+'/api/health',timeout=.3).close();break
   except OSError:
    if cls.process.poll() is not None:raise RuntimeError('Isolated backend exited')
    time.sleep(.05)
  else:raise RuntimeError('Isolated backend unavailable')
 @classmethod
 def stop(cls):
  if cls.process.poll() is None:cls.process.terminate();cls.process.wait(timeout=10)
  cls.log.close()
 def raw(self,path,body=None):
  req=urllib.request.Request(self.base+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
  try:response=urllib.request.urlopen(req,timeout=10)
  except urllib.error.HTTPError as e:response=e
  with response:return response.status,response.read(),dict(response.headers)
 def api(self,path,body=None):
  status,raw,_=self.raw(path,body);return status,json.loads(raw)
 def test_complete_public_lifecycle_import_download_block_restore_and_purge(self):
  status,raw,headers=self.raw('/api/dataset-management/original?dataset_id='+self.dataset)
  self.assertEqual(status,200);self.assertEqual(hashlib.sha256(raw).hexdigest(),self.f.plan['sha256']);self.assertIn('attachment;',headers['Content-Disposition'])
  upload={'filename':'owned-fixture.xlsx','base64':base64.b64encode(fixture()).decode(),'choice':'new'}
  status,other=self.api('/api/import',upload);self.assertEqual(status,200)
  ids={'dataset_ids':[self.dataset,other['dataset_id']]}
  self.assertEqual(self.api('/api/dataset-management/trash',ids)[0],200)
  self.assertEqual(self.api('/api/datasets')[1],[]);self.assertEqual(self.api('/api/runs')[1],[])
  self.assertEqual(self.api('/api/dataset-management/catalog?visibility=trash')[1]['total'],2)
  q=f'dataset_id={self.dataset}&key={self.run_id}'
  for path in [f'/api/datasets/{self.dataset}',f'/api/runs/{self.run_id}',f'/api/warehouse/context?dataset_id={self.dataset}',f'/api/events/context?{q}',f'/api/loading/context?{q}',f'/api/analysis/dashboard?{q}',f'/api/archive/detail?{q}']:
   with self.subTest(path=path):
    status,value=self.api(path);self.assertEqual(status,409);self.assertEqual(value['code'],'DATASET_TRASHED');self.assertEqual(value['dataset_ids'],[self.dataset])
  self.assertEqual(self.api('/api/archive/catalog')[1]['stats']['datasets'],0)
  self.assertEqual(self.api('/api/dataset-management/restore',ids)[0],200)
  self.assertEqual(self.api(f'/api/runs/{self.run_id}')[0],200)
  self.assertEqual(self.api('/api/dataset-management/trash',ids)[0],200)
  status,impact=self.api('/api/dataset-management/impact',ids);self.assertEqual(status,200);self.assertEqual(len(impact['runs']),1)
  body={**ids,'token':impact['token'],'confirmation':'永久删除'}
  self.assertEqual(self.api('/api/dataset-management/purge',{**body,'confirmation':''})[0],400)
  status,result=self.api('/api/dataset-management/purge',body);self.assertEqual(status,200);self.assertEqual(result['status'],'complete')
  self.assertEqual(self.api('/api/dataset-management/catalog?visibility=trash')[1]['total'],0)
  self.assertEqual(self.api(f'/api/runs/{self.run_id}')[0],404)
  self.assertEqual(self.raw('/api/dataset-management/original?dataset_id='+self.dataset)[0],404)
  self.assertEqual(self.api('/api/dataset-management/retry-cleanup',{'operation_id':result['operation_id']})[1]['status'],'complete')

if __name__=='__main__':unittest.main()
