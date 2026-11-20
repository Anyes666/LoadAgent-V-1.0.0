from urllib.parse import urlparse,parse_qs
from analysis_service import AnalysisService
from deepseek_agent import AgentService

class AnalysisAPI:
 def __init__(self,store,wstore,index):
  self.analysis=AnalysisService(store,wstore,index);self.agent=AgentService(self.analysis,store.path.parent/'agent.sqlite3');self.index=index
  from run_explanation import RunGuide
  self.guide=RunGuide(self.analysis,self.agent)
 def get(self,path):
  u=urlparse(path);p={k:v[-1] for k,v in parse_qs(u.query).items()}
  if u.path=='/api/analysis/model':return self.agent.health
  dataset,key=p['dataset_id'],p['key'];self.analysis.facts(dataset,key)
  if u.path=='/api/analysis/dashboard':return self.analysis.dashboard(dataset,key)
  if u.path=='/api/analysis/history':return self.agent.store.history(dataset,key,p.get('conversation_id'))
  raise ValueError('分析接口不存在')
 def post(self,path,p):
  if path in ('/api/analysis/guide-report','/api/analysis/guide-prepare'):
   from run_explanation import report
   return report(self.analysis,p,prepare=path.endswith('guide-prepare'))
  if path=='/api/analysis/guide-history':return self.guide.messages(p)
  if path=='/api/analysis/guide-answer':return self.guide.answer(p)
  if path=='/api/analysis/insight':
   from replay_insights import generate
   return generate(self.analysis,p)
  if path=='/api/analysis/check':return self.agent.check()
  if path=='/api/analysis/stop':self.agent.stop(p['request_id']);return {'stopping':True}
  dataset,key=p['dataset_id'],p['key'];self.analysis.facts(dataset,key)
  if path=='/api/analysis/clear':
   # Clear current dialog by starting a new one; old history remains reviewable.
   import uuid
   from deepseek_agent import now
   cid='CONV-'+uuid.uuid4().hex[:16]
   with self.agent.store.db() as db:db.execute('INSERT INTO conversation VALUES(?,?,?,?)',(cid,dataset,key,now()))
   return self.agent.store.history(dataset,key,cid)
  raise ValueError('分析接口不存在')
