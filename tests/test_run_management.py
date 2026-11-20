"""Run lifecycle contracts against isolated fixtures; no algorithm execution."""
import hashlib,json,sqlite3,sys,threading,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import test_loading,test_dispatch_entry
from run_management import RunManagement,RunManagementError,run_metadata
from archive_service import ArchiveService
from analysis_service import AnalysisService
from event_index import EventIndex
from warehouse_api import context,route_get,route_post
from archive_exports import ArchiveExports


class RunManagementTests(unittest.TestCase):
 def setUp(self):
  self.f=test_loading.LoadingTests();self.f.setUp();self.store=self.f.store;self.ws=self.f.ws;self.dataset,self.run=self.f.scope
  self.other=self.store.create_run(self.dataset)['id'];self.manager=RunManagement(self.store,threading.Lock())
  self.archive=ArchiveService(self.store.path,self.ws.path)
 def tearDown(self):self.f.tearDown()
 def trash(self,ids=None):return self.manager.set_trashed({'run_ids':ids or [self.run]},trashed=True)
 def restore(self,ids=None):return self.manager.set_trashed({'run_ids':ids or [self.run]},trashed=False)
 def test_names_notes_limits_and_clear(self):
  r=self.manager.update(self.run,{'display_name':' 测试名称 ','note':' 第一行\n第二行 '});self.assertEqual(r['display_name'],'测试名称');self.assertEqual(r['note'],'第一行\n第二行')
  self.manager.update(self.other,{'display_name':'测试名称'})
  self.manager.update(self.run,{'display_name':'😀'*80,'note':'字'*1000})
  for data in [{'display_name':'字'*81},{'note':'字'*1001},{'note':None},{'status':'完成'},{},[]]:
   with self.subTest(data=str(data)[:50]),self.assertRaises(ValueError):self.manager.update(self.run,data)
  self.assertEqual(self.manager.update(self.run,{'display_name':''})['display_name'],'')
 def test_missing_and_batch_transaction(self):
  with self.assertRaises(RunManagementError):self.trash([self.run,'RUN-missing'])
  self.assertIsNone(run_metadata(self.store,self.run)['trashed_at'])
  self.assertEqual(len(self.archive.catalog({})['items']),2)
 def test_batch_idempotence_and_restore(self):
  self.trash([self.run,self.other,self.run]);before=run_metadata(self.store,self.run)
  self.trash();self.assertEqual(run_metadata(self.store,self.run),before)
  self.assertEqual(self.archive.catalog({})['total'],0);self.assertEqual(self.archive.catalog({'visibility':'trash'})['total'],2)
  self.restore([self.run,self.other]);restored=run_metadata(self.store,self.run);self.restore()
  self.assertEqual(run_metadata(self.store,self.run),restored);self.assertEqual(self.archive.catalog({})['total'],2)
 def test_search_and_active_statistics(self):
  self.manager.update(self.run,{'display_name':'装载演示','note':'等待方案B'})
  self.assertEqual(self.archive.catalog({'q':'方案B'})['total'],1)
  self.assertEqual(self.archive.catalog({'q':'装载演示'})['total'],1)
  self.assertEqual(self.archive.catalog({})['stats']['saved_results'],1)
  self.trash();self.assertEqual(self.archive.catalog({})['stats']['saved_results'],0)
  self.assertEqual(self.archive.catalog({})['stats']['runs'],1)
  self.assertEqual(self.archive.catalog({'visibility':'trash','q':'方案B'})['total'],1)
 def test_all_data_preserved_and_shared_dataset_retained(self):
  self.ws.progress(self.run,self.ws.get(self.run)['start']+1)
  files=[self.store.path,self.ws.path];native=self.store.path.parent/'dispatch'/self.run;native.mkdir(parents=True);(native/'result.json').write_text('{"original":true}')
  def facts():
   with self.store.db() as db:inputs={t:[tuple(r) for r in db.execute('SELECT * FROM '+t+' ORDER BY rowid')] for t in ['dataset','run','run_input_snapshot','import_file','imported_cargo','imported_vehicle']}
   return inputs,self.ws.get(self.run),hashlib.sha256((native/'result.json').read_bytes()).hexdigest()
  before=facts();self.trash();self.restore();self.assertEqual(facts(),before)
 def test_warehouse_loading_and_event_filters(self):
  index=EventIndex(self.store.path.parent/'events.sqlite3',self.store,self.ws)
  self.assertTrue(index.context(self.dataset)['models']);self.trash()
  self.assertEqual(index.context(self.dataset)['models'],[])
  self.assertEqual([r['id'] for r in context(self.store,self.dataset)[1]],[self.other])
  for call in [lambda:context(self.store,self.dataset,self.run),lambda:self.f.service.overview(self.dataset,self.run),lambda:index.identity(self.dataset,self.run),lambda:index.context(self.dataset,self.run),lambda:route_get('/api/warehouse/result?key='+self.run,self.store,self.ws),lambda:route_post('/api/warehouse/progress',{'key':self.run,'at':0},self.store,self.ws)]:
   with self.assertRaises(RunManagementError) as e:call()
   self.assertEqual(e.exception.code,'RUN_TRASHED')
  self.restore();self.assertTrue(index.context(self.dataset,self.run)['models'])
 def test_cached_analysis_is_guarded(self):
  service=AnalysisService(self.store,self.ws,None);original=service.facts(self.dataset,self.run);self.trash()
  with self.assertRaises(RunManagementError):service.facts(self.dataset,self.run)
  self.restore();self.assertEqual(service.facts(self.dataset,self.run),original)
 def test_export_history_reappears_without_rewriting_files(self):
  root=self.store.path.parent/'exports';folder=root/('a'*32);folder.mkdir(parents=True)
  record={'id':'a'*32,'run_id':self.run,'created_at':'2026-11-06','files':[]};path=folder/'export_record.json';path.write_text(json.dumps(record))
  exports=ArchiveExports(self.archive,root);before=path.read_bytes();self.assertEqual(len(exports.history()['items']),1)
  self.trash();self.assertEqual(exports.history()['items'],[]);self.restore();self.assertEqual(len(exports.history()['items']),1);self.assertEqual(path.read_bytes(),before)
 def test_old_database_remains_readonly_without_management_table(self):
  with self.store.db() as db:db.execute('DROP TABLE run_management')
  before=hashlib.sha256(self.store.path.read_bytes()).hexdigest();self.assertEqual(self.archive.catalog({})['total'],2)
  self.assertEqual(run_metadata(self.store,self.run)['display_name'],'');self.assertEqual(hashlib.sha256(self.store.path.read_bytes()).hexdigest(),before)
 def test_request_validation(self):
  for body in [{},{'run_ids':[]},{'run_ids':'RUN-x'},{'run_ids':['PREVIEW-x']},{'run_ids':[1]}]:
   with self.subTest(body=body),self.assertRaises(ValueError):self.manager.set_trashed(body,trashed=True)
  with self.assertRaises(ValueError):self.archive.catalog({'visibility':'other'})


class DispatchManagementTests(unittest.TestCase):
 def setUp(self):
  self.f=test_dispatch_entry.DispatchEntryTests();self.f.setUp();self.service=self.f.service
  self.run=self.service.create({'draft_id':self.f.make()['id']})['id'];self.other=self.service.create({'draft_id':self.f.make()['id']})['id']
 def tearDown(self):self.f.tearDown()
 def test_busy_batch_rejected_and_names_still_editable(self):
  self.service.start(self.run,{'auto_accept':True})
  with self.assertRaises(RunManagementError):self.service.management.set_trashed({'run_ids':[self.other,self.run]},trashed=True)
  self.assertIsNone(self.service.get(self.other)['trashed_at']);self.assertEqual(self.service.management.update(self.run,{'display_name':'排队运行'})['display_name'],'排队运行')
  with self.f.store.db() as db:db.execute("UPDATE dispatch_job SET status='计算中' WHERE run_id=?",(self.run,))
  with self.assertRaises(RunManagementError):self.service.management.set_trashed({'run_ids':[self.run]},trashed=True)
 def test_trashed_run_cannot_start_or_appear_in_list(self):
  self.service.management.set_trashed({'run_ids':[self.run]},trashed=True)
  self.assertNotIn(self.run,[r['id'] for r in self.service.runs()])
  with self.assertRaises(RunManagementError):self.service.start(self.run,{'auto_accept':True})
  self.assertEqual(len(self.f.pool.calls),0)
  self.service.management.set_trashed({'run_ids':[self.run]},trashed=False);self.assertEqual(len(self.f.pool.calls),0)
 def test_start_and_trash_race_has_one_winner(self):
  for _ in range(8):
   run=self.service.create({'draft_id':self.f.make()['id']})['id'];barrier=threading.Barrier(3);out=[]
   def action(fn):
    barrier.wait()
    try:fn();out.append('ok')
    except RunManagementError:out.append('conflict')
   threads=[threading.Thread(target=action,args=(lambda:self.service.start(run,{'auto_accept':True}),)),threading.Thread(target=action,args=(lambda:self.service.management.set_trashed({'run_ids':[run]},trashed=True),))]
   for thread in threads:thread.start()
   barrier.wait()
   for thread in threads:thread.join(timeout=10);self.assertFalse(thread.is_alive())
   self.assertCountEqual(out,['ok','conflict']);result=self.service.get(run)
   self.assertFalse(result['trashed_at'] and result['status'] in ('排队中','计算中'))


if __name__=='__main__':unittest.main()
