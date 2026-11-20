import sys,unittest,json,tempfile,hashlib,socket
from pathlib import Path
from urllib.error import HTTPError
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import Store,parse
from warehouse import WarehouseStore,build,DEFAULTS
from warehouse_api import context
from event_index import EventIndex
from analysis_service import AnalysisService,run_tool,TOOL_DESCRIPTIONS
from deepseek_agent import AgentStore,safe_error
from test_intake import fixture

class AnalysisTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();root=Path(self.tmp.name);self.store=Store(root/'inputs.sqlite');self.ws=WarehouseStore(root/'warehouse.sqlite');data=fixture();self.plan=self.store.save(parse(data,'A.xlsx'),data);self.run=self.store.create_run(self.plan['dataset_id']);p,_,h=context(self.store,self.plan['dataset_id'],self.run['id']);self.ws.save(self.run['id'],self.plan['dataset_id'],h,DEFAULTS,build(p,dict(DEFAULTS)));self.index=EventIndex(root/'index.sqlite',self.store,self.ws);self.a=AnalysisService(self.store,self.ws,self.index);self.scope=(self.plan['dataset_id'],self.run['id'])
 def tearDown(self):self.tmp.cleanup()
 def test_all_readonly_tools(self):
  paths=[self.store.path,self.ws.path,self.index.path];before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
  for name in TOOL_DESCRIPTIONS:
   with self.subTest(tool=name):r=run_tool(self.a,name,{},*self.scope);self.assertEqual(r['dataset_id'],self.scope[0]);self.assertEqual(r['key'],self.scope[1])
  self.assertEqual(before,[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths])
 def test_tool_authorization(self):
  for name,args in [('execute_sql',{}),('query_cargo',{'sql':'select *'}),('get_current_run',{'dataset_id':'other'}),('query_events',{'size':999}),('query_cargo',{'page':0})]:
   with self.subTest(tool=name,args=args),self.assertRaises(ValueError):run_tool(self.a,name,args,*self.scope)
  with self.assertRaises(ValueError):run_tool(self.a,'get_current_run',{},'other',self.scope[1])
 def test_unknown_data_not_zero(self):
  d=self.a.dashboard(*self.scope);self.assertIsNone(d['summary']['assigned_records']);self.assertIsNone(d['summary']['placements']);self.assertEqual(d['summary']['missing_historical_freight'],1)
  self.assertEqual(run_tool(self.a,'query_cargo',{'object_id':'DOES-NOT-EXIST'},*self.scope)['data']['total'],0)
 def test_risk_stability(self):
  a=self.a.dashboard(*self.scope);b=AnalysisService(self.store,self.ws,self.index).dashboard(*self.scope);self.assertEqual(a['risks'],b['risks']);self.assertTrue(all(r['severity'] in ('已确认问题','需要关注','待核验') for r in a['risks']))
 def test_invalid_optional_model_config_allows_workbench_startup(self):
  import os
  from unittest.mock import patch
  from deepseek_agent import AgentService
  root=Path(self.tmp.name)
  folder=root/'runtime/private';folder.mkdir(parents=True)
  (folder/'deepseek.json').write_text('{malformed',encoding='utf8')
  with patch('deepseek_agent.ROOT',root),patch.dict(os.environ,{'DEEPSEEK_API_KEY':''}):
   agent=AgentService(self.a,root/'invalid-config.sqlite')
   self.assertIn('配置无法读取',agent.check()['status'])
 def test_stream_rejects_truncated_text_and_recovers(self):
  from io import BytesIO
  from unittest.mock import patch
  from deepseek_agent import AgentService
  agent=AgentService(self.a,Path(self.tmp.name)/'stream.sqlite')
  body=dict(dataset_id=self.scope[0],key=self.scope[1],question='测试')
  partial=b'data: {"choices":[{"delta":{"content":"partial"}}]}\n'
  complete=b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n'
  for payload,state in ((partial,'error'),(complete,'complete')):
   events=[]
   with patch('deepseek_agent.request',return_value=BytesIO(payload)):
    agent.chat(body,lambda e:events.append(e) or True)
   self.assertEqual(events[-1]['state'],state)
   self.assertEqual(agent.store.history(*self.scope)['messages'][-1]['state'],state)

 def test_stop_does_not_wait_for_provider(self):
  from threading import Event
  from io import BytesIO
  from unittest.mock import patch
  from deepseek_agent import AgentService
  agent=AgentService(self.a,Path(self.tmp.name)/'stop.sqlite')
  release=Event()
  class SlowStream(BytesIO):
   def __iter__(self):
    yield b'data: {"choices":[{"delta":{"content":"part"}}]}\n'
    if not release.wait(2):raise TimeoutError()
  events=[]
  def receive(event):
   events.append(event)
   if event['type']=='delta':agent.stop(events[0]['request_id'])
   return True
  try:
   with patch('deepseek_agent.request',return_value=SlowStream()):
    agent.chat(dict(dataset_id=self.scope[0],key=self.scope[1],question='测试'),receive)
   self.assertEqual(events[-1]['state'],'stopped')
  finally:release.set()

 def test_conversation_isolation_restore(self):
  path=Path(self.tmp.name)/'agent.sqlite';s=AgentStore(path);cid=s.conversation(*self.scope);mid=s.add(cid,'assistant','真实答案','complete','test');s.update(mid,'真实答案','complete',[])
  restored=AgentStore(path);self.assertEqual(restored.history(*self.scope,cid)['messages'][0]['content'],'真实答案')
  with self.assertRaises(ValueError):restored.conversation('wrong',self.scope[1],cid)
 def test_sanitized_errors(self):
  self.assertEqual(safe_error(HTTPError('url',401,'secret',{},None)),'模型认证失败，请检查本地模型配置。')
  self.assertEqual(safe_error(socket.timeout('secret')),'本次分析超时，可以重新尝试。')
  self.assertNotIn('secret',safe_error(RuntimeError('secret')))
 def test_loaded_count_uses_replay_cursor(self):
  with self.ws.db() as db:
   row=db.execute('SELECT payload FROM simulation WHERE key=?',(self.scope[1],)).fetchone();m=json.loads(row[0]);m['business']={'status':'COMPUTED','placements':[]};m['vehicles'][0]['loads']=[{'end':m['start']+10,'cargo_id':'C0001','physical_id':'C0001-1','load_seq':1},{'end':m['start']+20,'cargo_id':'C0001','physical_id':'C0001-2','load_seq':2}];db.execute('UPDATE simulation SET payload=? WHERE key=?',(json.dumps(m),self.scope[1]))
  self.assertEqual(self.a.dashboard(*self.scope)['summary']['loaded_units'],0)
  self.ws.progress(self.scope[1],m['start']+15)
  self.assertEqual(self.a.dashboard(*self.scope)['summary']['loaded_units'],1)
  self.ws.progress(self.scope[1],m['start']+25)
  self.assertEqual(self.a.dashboard(*self.scope)['summary']['loaded_units'],2)
 def test_required_missing_excludes_invalid_values(self):
  from io import BytesIO
  from openpyxl import load_workbook
  for field,value,expected in [('G2',0,0),('G2',None,1)]:
   wb=load_workbook(BytesIO(fixture()));wb['货物到场计划'][field]=value;out=BytesIO();wb.save(out);data=out.getvalue();p=self.store.save(parse(data,field+str(value)+'.xlsx'),data);d=self.a.dashboard(p['dataset_id'],'PREVIEW-'+p['dataset_id']);self.assertEqual(d['summary']['required_missing'],expected);self.assertGreater(d['summary']['required_errors'],0)

if __name__=='__main__':unittest.main()
