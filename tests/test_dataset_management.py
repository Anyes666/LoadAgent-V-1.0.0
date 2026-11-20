"""Dataset lifecycle and destructive paths use temporary fixtures exclusively."""
from pathlib import Path
from threading import Lock
from unittest.mock import patch
import hashlib,json,sqlite3,sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import test_loading
from backend import Store
from warehouse import build,DEFAULTS,WarehouseStore
from warehouse_api import context,route_get
from run_management import RunManagement
from dataset_management import DatasetManagement,DatasetError,assert_dataset_active
from event_index import EventIndex
from deepseek_agent import AgentStore
from archive_service import ArchiveService
from analysis_service import AnalysisService


class DatasetManagementTests(unittest.TestCase):
 def setUp(self):
  self.f=test_loading.LoadingTests();self.f.setUp();self.store=self.f.store;self.root=self.store.path.parent;self.dataset,self.run_id=self.f.scope
  with sqlite3.connect(self.root/'warehouse.sqlite3') as target,sqlite3.connect(self.f.ws.path) as source:source.backup(target)
  self.ws=WarehouseStore(self.root/'warehouse.sqlite3')
  self.lock=Lock();self.manager=DatasetManagement(self.store,self.lock);self.rm=RunManagement(self.store,self.lock)
  self.events=EventIndex(self.root/'event_index.sqlite3',self.store,self.ws)
  self.agent=AgentStore(self.root/'agent.sqlite3');cid=self.agent.conversation(self.dataset,self.run_id);mid=self.agent.add(cid,'assistant','fixture','complete','fixture')
  with self.agent.db() as db:db.execute('INSERT INTO tool_call VALUES(?,?,?,?,?,?)',('TOOL-test',mid,'fixture','{}','{}','2026-11-06'))
  self.raw=(self.root/'enterprise-original.xlsx');self.raw.write_bytes(b'external source file')
  self.other=self.store.save(self.f.plan,b'second-controlled-version','new')['dataset_id']
  self.other_run=self.store.create_run(self.other)['id'];plan,_,h=context(self.store,self.other,self.other_run)
  self.ws.save(self.other_run,self.other,h,DEFAULTS,build(plan,dict(DEFAULTS)))
  self.files=self.root/'dispatch'/self.run_id;self.files.mkdir(parents=True);(self.files/'result.json').write_text('{"preserved":true}')
  export=self.manager.roots['exports']/('b'*32);export.mkdir(parents=True);(export/'export_record.json').write_text(json.dumps({'dataset_id':self.dataset,'run_id':self.run_id}));(export/'report.txt').write_text('fixture report')
 def tearDown(self):self.f.tearDown()
 def trash(self,ids=None):return self.manager.set_trashed({'dataset_ids':ids or [self.dataset]},trashed=True)
 def impact(self,ids=None):return self.manager.impact({'dataset_ids':ids or [self.dataset]})
 def purge(self,ids=None,plan=None):
  ids=ids or [self.dataset];plan=plan or self.impact(ids)
  return self.manager.purge({'dataset_ids':ids,'token':plan['token'],'confirmation':'永久删除'})
 def hashes(self):
  result={}
  for path in [self.store.path,self.ws.path,self.events.path,self.agent.path]:
   db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
   result[path.name]={t:hashlib.sha256(json.dumps(db.execute('SELECT * FROM '+t+' ORDER BY rowid').fetchall(),default=lambda x:x.hex(),ensure_ascii=True).encode()).hexdigest() for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")};db.close()
  return result
 def test_catalog_original_bytes_and_related_runs(self):
  row=next(d for d in self.manager.catalog()['items'] if d['id']==self.dataset)
  self.assertEqual(row['cargo_records'],1);self.assertEqual(row['vehicles'],1);self.assertEqual(row['runs'][0]['id'],self.run_id)
  data,name=self.manager.original(self.dataset);self.assertEqual(name,'fixture.xlsx');self.assertEqual(hashlib.sha256(data).hexdigest(),self.f.plan['sha256'])
  self.trash();self.assertEqual(self.manager.original(self.dataset),(data,name))
 def test_archive_restore_preserves_individual_run_trash(self):
  self.rm.set_trashed({'run_ids':[self.run_id]},trashed=True);self.trash()
  self.assertNotIn(self.dataset,[d['id'] for d in self.store.datasets()])
  self.assertEqual(self.manager.catalog(visibility='trash')['total'],1)
  with self.assertRaises(DatasetError):context(self.store,self.dataset,self.run_id)
  self.manager.set_trashed({'dataset_ids':[self.dataset]},trashed=False)
  with self.store.db() as db:self.assertIsNotNone(db.execute('SELECT trashed_at FROM run_management WHERE run_id=?',(self.run_id,)).fetchone()[0])
  self.assertEqual(len(self.store.datasets()),2)
 def test_normal_run_preview_events_and_cached_analysis_blocked(self):
  analysis=AnalysisService(self.store,self.ws,self.events);analysis.facts(self.dataset,self.run_id);self.trash()
  for call in [lambda:self.store.get(self.dataset),lambda:context(self.store,self.dataset),lambda:route_get('/api/warehouse/result?key='+self.run_id,self.store,self.ws),lambda:self.events.context(self.dataset),lambda:analysis.facts(self.dataset,self.run_id)]:
   with self.assertRaises(DatasetError) as e:call()
   self.assertEqual(e.exception.code,'DATASET_TRASHED')
  archive=ArchiveService(self.store.path,self.ws.path);self.assertNotIn(self.dataset,[r['dataset_id'] for r in archive.catalog({})['items']])
  self.assertEqual(archive.catalog({})['stats']['saved_results'],0)
 def test_atomic_missing_dataset_batch(self):
  with self.assertRaises(DatasetError):self.trash([self.dataset,'DS-000000000000'])
  assert_dataset_active(self.store,self.dataset)
 def test_busy_run_and_inflight_activity_block_mutations(self):
  with self.store.db() as db:db.execute('CREATE TABLE dispatch_job(run_id TEXT PRIMARY KEY,status TEXT)');db.execute('INSERT INTO dispatch_job VALUES(?,?)',(self.run_id,'计算中'))
  with self.assertRaises(DatasetError):self.trash([self.dataset,self.other])
  assert_dataset_active(self.store,self.other)
  with self.store.db() as db:db.execute("UPDATE dispatch_job SET status='完成'")
  with self.manager.activity(self.dataset,self.run_id):
   with self.assertRaises(DatasetError):self.trash()
  with self.assertRaises(DatasetError):
   with self.manager.activity(self.other,self.run_id):pass
  self.trash()
 def test_impact_counts_all_related_content(self):
  plan=self.impact();self.assertEqual(len(plan['runs']),1);self.assertEqual(plan['counts']['replays'],1);self.assertGreater(plan['counts']['events'],0);self.assertEqual(plan['counts']['messages'],1);self.assertEqual(plan['counts']['tool_calls'],1);self.assertEqual(plan['file_count'],3)
 def test_purge_cascades_and_preserves_other_dataset_and_sources(self):
  self.trash();result=self.purge();self.assertEqual(result['status'],'complete')
  with self.store.db() as db:
   self.assertEqual(db.execute('SELECT COUNT(*) FROM run WHERE id=?',(self.run_id,)).fetchone()[0],0)
   self.assertEqual(db.execute('SELECT COUNT(*) FROM run_input_snapshot WHERE run_id=?',(self.run_id,)).fetchone()[0],0)
   self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
   self.assertTrue(db.execute("SELECT sql FROM sqlite_master WHERE name='snapshot_no_delete'").fetchone())
   with self.assertRaises(sqlite3.IntegrityError):db.execute('DELETE FROM run_input_snapshot WHERE run_id=?',(self.other_run,))
  self.assertIsNone(self.ws.get(self.run_id));self.assertIsNotNone(self.ws.get(self.other_run))
  self.assertEqual(self.store.get(self.other)['dataset_id'],self.other)
  self.assertFalse(self.files.exists());self.assertTrue(self.raw.exists())
  with self.events.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM event WHERE key=?',(self.run_id,)).fetchone()[0],0)
  with self.agent.db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM conversation WHERE dataset_id=?',(self.dataset,)).fetchone()[0],0);self.assertEqual(db.execute('SELECT COUNT(*) FROM tool_call').fetchone()[0],0)
  backup=self.root/'dataset-management-backups'/result['operation_id'];self.assertTrue((backup/'showcase.sqlite3').exists());self.assertTrue((backup/'database_hashes.json').exists());self.assertTrue((backup/'files/dispatch'/self.run_id/'result.json').exists())
 def test_permanent_delete_requires_trash_confirmation_and_current_impact(self):
  with self.assertRaises(DatasetError):self.purge()
  self.trash();plan=self.impact()
  with self.assertRaises(ValueError):self.manager.purge({'dataset_ids':[self.dataset],'token':plan['token'],'confirmation':'确认'})
  self.rm.update(self.run_id,{'display_name':'changed'})
  with self.assertRaises(DatasetError) as e:self.purge(plan=plan)
  self.assertEqual(e.exception.code,'IMPACT_CHANGED');self.assertTrue(self.files.exists())
 def test_failed_sql_rolls_back_all_databases_and_trigger(self):
  self.trash()
  with self.store.db() as db:db.execute("CREATE TRIGGER fail_dataset_delete BEFORE DELETE ON dataset BEGIN SELECT RAISE(ABORT,'injected failure'); END;")
  before=self.hashes()
  with self.assertRaises(sqlite3.IntegrityError):self.purge()
  self.assertEqual(self.hashes(),before);self.assertTrue(self.files.exists())
 def test_backup_failure_keeps_database_and_files(self):
  self.trash();before=self.hashes()
  with patch.object(self.manager,'backup',side_effect=OSError('injected backup failure')):
   with self.assertRaises(OSError):self.purge()
  self.assertEqual(self.hashes(),before);self.assertTrue(self.files.exists())
 def test_file_cleanup_failure_is_reported_and_retryable(self):
  self.trash();original=Path.unlink
  def denied(path,*args,**kwargs):
   if path==self.files/'result.json':raise PermissionError('injected file lock')
   return original(path,*args,**kwargs)
  with patch.object(Path,'unlink',denied):result=self.purge()
  self.assertEqual(result['status'],'files_pending');self.assertTrue(self.files.exists())
  self.assertEqual(self.manager.operations()['items'][0]['status'],'files_pending')
  self.assertEqual(self.manager.cleanup(result['operation_id'])['status'],'complete');self.assertFalse(self.files.exists())
 def test_changed_files_are_not_removed_with_old_impact(self):
  self.trash();plan=self.impact();(self.files/'result.json').write_text('changed')
  with self.assertRaises(DatasetError):self.purge(plan=plan)
  self.assertEqual((self.files/'result.json').read_text(),'changed')
 def test_versions_continue_after_latest_version_is_permanently_deleted(self):
  self.trash([self.other]);self.purge([self.other])
  version=self.store.save(self.f.plan,b'next-version','new')['version'];self.assertEqual(version,3)
 def test_reports_hidden_and_old_download_blocked_even_when_cleanup_pending(self):
  from archive_exports import ArchiveExports
  exports=ArchiveExports(ArchiveService(self.store.path,self.ws.path),root=self.manager.roots['exports'])
  fake=self.manager.roots['exports']/('b'*32)/'export_record.json'
  record=json.loads(fake.read_text());record.update(created_at='2026-11-06',files=[]);fake.write_text(json.dumps(record))
  result=exports.create({'dataset_id':self.dataset,'key':self.run_id,'kind':'csv','category':'cargo'})
  target=exports.root/result['id']/result['filename'];self.assertTrue(exports.history()['items'])
  self.trash();self.assertEqual(exports.history()['items'],[])
  with self.assertRaises(DatasetError):exports.download(result['id'],result['filename'])
  self.manager.set_trashed({'dataset_ids':[self.dataset]},trashed=False);self.assertTrue(exports.history()['items']);self.trash()
  original=Path.unlink
  def denied(path,*args,**kwargs):
   if path==target:raise PermissionError('injected file lock')
   return original(path,*args,**kwargs)
  with patch.object(Path,'unlink',denied):self.assertEqual(self.purge()['status'],'files_pending')
  self.assertEqual(exports.history()['items'],[])
  with self.assertRaises(DatasetError) as error:exports.download(result['id'],result['filename'])
  self.assertEqual(error.exception.status,404)
 def test_scope_conflict_and_file_path_escape_rejected(self):
  with self.assertRaises(DatasetError):self.manager.checked(self.raw,self.manager.roots['dispatch'])
  with self.ws.db() as db:db.execute('UPDATE simulation SET dataset_id=? WHERE key=?',(self.other,self.run_id))
  with self.assertRaises(DatasetError):self.impact()
 def test_idempotence_and_input_validation(self):
  self.trash();before=self.manager.catalog(visibility='trash')['items'][0]['trashed_at'];self.trash();self.assertEqual(before,self.manager.catalog(visibility='trash')['items'][0]['trashed_at'])
  for body in [{},{'dataset_ids':[]},{'dataset_ids':['DS-../../outside']},{'dataset_ids':'DS-x'}]:
   with self.assertRaises(ValueError):self.manager.set_trashed(body,trashed=True)
 def test_start_and_trash_race_has_only_one_winner(self):
  import test_dispatch_entry
  from concurrent.futures import ThreadPoolExecutor
  from threading import Barrier
  for _ in range(3):
   f=test_dispatch_entry.DispatchEntryTests();f.setUp()
   try:
    manager=DatasetManagement(f.store,f.service.lock);draft=f.make('S1');run_id=f.service.create({'draft_id':draft['id']})['id'];gate=Barrier(2)
    def invoke(action):
     gate.wait()
     try:
      return ('start',f.service.start(run_id,{'auto_accept':True})) if action=='start' else ('trash',manager.set_trashed({'dataset_ids':[f.dataset]},trashed=True))
     except DatasetError:return ('blocked',None)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(invoke,['start','trash']))
    self.assertEqual(sum(r[0]=='blocked' for r in results),1)
    state=manager.catalog(visibility='trash')['total']
    self.assertEqual(len(f.pool.calls),0 if state else 1)
   finally:f.tearDown()

if __name__=='__main__':unittest.main()
