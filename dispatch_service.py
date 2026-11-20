"""Run identity, atomic freezing and single-slot execution for two native policies."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from threading import Lock
import hashlib, json, sqlite3, subprocess, sys, uuid
from backend import uid, now, dumps, digest
from dispatch_config import COST_STRATEGIES, V2_ROOT, default_config, identity, preflight, preset, strategies
from adapter import execute as execute_s1, source_root
from warehouse import build, sha
from dispatch_progress import publish, snapshot as progress_snapshot
from dispatch_safety import validate_result
from dispatch_inputs import vehicle_capacity
from dispatch_read import result_available
from run_management import RunManagement, assert_active, run_metadata

ROOT = Path(__file__).resolve().parent

class DispatchService:
    def __init__(self, store, wstore, *, executor=None, runtime_root=None):
        self.store, self.wstore = store, wstore
        self.root = Path(runtime_root or store.path.parent/'dispatch')
        self.pool = executor or ThreadPoolExecutor(max_workers=1,thread_name_prefix='dispatch')
        self.lock = Lock()
        with store.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS dispatch_draft(id TEXT PRIMARY KEY,strategy_id TEXT NOT NULL,dataset_id TEXT,config TEXT NOT NULL,created_at TEXT NOT NULL,run_id TEXT);
            CREATE TABLE IF NOT EXISTS dispatch_binding(run_id TEXT PRIMARY KEY REFERENCES run(id),strategy_id TEXT NOT NULL,strategy_version TEXT NOT NULL,dataset_id TEXT NOT NULL,config TEXT NOT NULL,config_sha TEXT NOT NULL,identity TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS dispatch_job(run_id TEXT PRIMARY KEY REFERENCES dispatch_binding(run_id),job_id TEXT UNIQUE NOT NULL,status TEXT NOT NULL,actual_strategy TEXT,started_at TEXT,completed_at TEXT,error TEXT,result_ref TEXT);
            CREATE TRIGGER IF NOT EXISTS binding_no_update BEFORE UPDATE ON dispatch_binding BEGIN SELECT RAISE(ABORT,'strategy binding immutable'); END;
            CREATE TRIGGER IF NOT EXISTS binding_no_delete BEFORE DELETE ON dispatch_binding BEGIN SELECT RAISE(ABORT,'strategy binding immutable'); END;
            CREATE TRIGGER IF NOT EXISTS draft_strategy_immutable BEFORE UPDATE OF strategy_id ON dispatch_draft BEGIN SELECT RAISE(ABORT,'draft strategy immutable'); END;
            ''')
            db.execute("UPDATE dispatch_job SET status='已中断',completed_at=?,error='后端重启，执行现场保留；请新建运行重新执行' WHERE status IN ('排队中','计算中')",(now(),))

        self.management = RunManagement(store, self.lock)

    def draft(self, draft_id):
        with self.store.db() as db: r=db.execute('SELECT * FROM dispatch_draft WHERE id=?',(draft_id,)).fetchone()
        if not r: raise ValueError('草稿不存在')
        return {**dict(r),'config':json.loads(r['config'])}

    def new_draft(self, body):
        sid=body.get('strategy_id'); identity(sid)
        config=default_config();config['options']['strategy']=sid
        did=uid('DRAFT')
        with self.store.db() as db: db.execute('INSERT INTO dispatch_draft VALUES(?,?,?,?,?,NULL)',(did,sid,None,dumps(config),now()))
        return self.draft(did)

    def update_draft(self, did, body):
        with self.lock:return self._update_draft(did,body)

    def _update_draft(self, did, body):
        d=self.draft(did)
        if d['run_id']: raise ValueError('草稿已冻结，请新建运行')
        if 'strategy_id' in body and body['strategy_id']!=d['strategy_id']: raise ValueError('策略已锁定，请新建运行')
        dataset=body.get('dataset_id',d['dataset_id'])
        if dataset:self.store.get(dataset)
        config=body.get('config',d['config'])
        if 'config' not in body and dataset!=d['dataset_id'] and (d['config'].get('cost') or {}).get('site_profile'):
            config=default_config()
            config['options']['strategy']=d['strategy_id']
        if not isinstance(config,dict):raise ValueError('配置必须为对象')
        with self.store.db() as db:
            changed=db.execute('UPDATE dispatch_draft SET dataset_id=?,config=? WHERE id=? AND run_id IS NULL',(dataset,dumps(config),did)).rowcount
            if not changed:raise ValueError('草稿已冻结')
        return self.draft(did)

    def apply_site_profile(self,did,profile_id,*,simulation_confirmed=False):
        from workbench.cost_v2.site import build_site_config
        with self.lock:
            draft=self.draft(did)
            if draft['run_id'] or draft['strategy_id']!='COST_V2' or not draft['dataset_id']:
                raise ValueError('请选择已绑定数据集、尚未冻结的 COST_V2 草稿')
            if profile_id=='LOADING-UNITS-V2-SIM' and simulation_confirmed is not True:raise ValueError('请明确确认仿真规格与仿真费用')
            config=build_site_config(self.store.get(draft['dataset_id']),profile_id)
            return self._update_draft(did,{'config':config})

    def check(self,did):
        d=self.draft(did)
        if not d['dataset_id']:return {'available':False,'issues':[{'code':'DATASET_REQUIRED','message':'请选择或导入数据集'}]}
        return preflight(self.store.get(d['dataset_id']),d['strategy_id'],d['config'])

    def create(self,body):
        did=body.get('draft_id')
        if not did:raise ValueError('请先选择策略并完成运行草稿')
        with self.lock:
            d=self.draft(did)
            if d['run_id']:return self.get(d['run_id'])
            if not d['dataset_id']:raise ValueError('请选择或导入数据集')
            p=self.store.get(d['dataset_id'])
            check=preflight(p,d['strategy_id'],d['config'])
            if not check['available']:raise ValueError('；'.join(i['message'] for i in check['issues']))
            runid=uid('RUN');snapshot=dumps(p);created=now()
            with self.store.db() as db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('INSERT INTO run VALUES(?,?,?,?)',(runid,d['dataset_id'],'未开始',created))
                db.execute('INSERT INTO run_input_snapshot VALUES(?,?,?)',(runid,digest(snapshot.encode()),snapshot))
                ident=check['identity']
                db.execute('INSERT INTO dispatch_binding VALUES(?,?,?,?,?,?,?,?)',(runid,d['strategy_id'],ident['strategy_version'],d['dataset_id'],dumps(d['config']),sha(d['config']),dumps(ident),created))
                db.execute('INSERT INTO dispatch_job VALUES(?,?,?,?,?,?,?,?)',(runid,uid('JOB'),'未开始',None,None,None,None,None))
                db.execute('UPDATE dispatch_draft SET run_id=? WHERE id=?',(runid,did))
            return self.get(runid)

    def get(self,runid):
        with self.store.db() as db:
            r=db.execute('SELECT * FROM run WHERE id=?',(runid,)).fetchone()
            if not r:raise ValueError('运行不存在')
            b=db.execute('SELECT * FROM dispatch_binding WHERE run_id=?',(runid,)).fetchone()
            j=db.execute('SELECT * FROM dispatch_job WHERE run_id=?',(runid,)).fetchone()
        if not b:return {**dict(r),'strategy_id':None,'strategy_version':None,'managed':False,**run_metadata(self.store,runid)}
        result={**dict(r),**dict(b),**dict(j),'id':runid,'managed':True,'config':json.loads(b['config']),'identity':json.loads(b['identity'])}
        result['progress']=progress_snapshot(self.root/runid,result)
        if result_available(self.store, runid, binding=result):
            m=self.wstore.get(runid)
            if m:
                business=m.get('business',{})
                result['result_summary']={'native_status':business.get('native_status'),'decisions':len(business.get('decisions',[])),
                    'placements':len(business.get('placements',[])),'costs':business.get('costs'),'manual_seconds':business.get('manual_execution',{}).get('seconds'),'manual_cost_cents':business.get('manual_execution',{}).get('cost_cents')}
                terminal=business.get('terminal') or {}
                if result['status']=='已收班' and terminal.get('status')=='AT_HORIZON':
                    pending=len(terminal['pending_order_ids'])
                    departed=[v for v in business['vehicles'] if v.get('departure') is not None]
                    result['result_summary']['shift']={
                        'departed_orders':business['input_orders']-pending,'pending_orders':pending,
                        'departed_pieces':sum(len(v['loads']) for v in departed),
                        'departed_vehicles':len(departed),'arrived_vehicles':len(m['vehicles']),
                    }
        return {**result,**run_metadata(self.store,runid)}

    def runs(self):
        with self.store.db() as db:ids=[r[0] for r in db.execute('SELECT id FROM run ORDER BY rowid DESC')]
        return [r for i in ids if not (r:=self.get(i))['trashed_at'] and not r.get('dataset_trashed_at')]

    def start(self,runid,body):
        with self.lock:
            assert_active(self.store,runid)
            r=self.get(runid)
            if not r['managed']:raise ValueError('历史运行只读，请新建有明确策略的运行')
            if body.get('strategy_id',r['strategy_id']) != r['strategy_id']:raise ValueError('策略与冻结身份不一致')
            if r['status']!='未开始':return r
            if body.get('auto_accept') is not True:raise ValueError('启动前须明确授权本Run自动接受原生建议')
            self._checked_snapshot(r)
            with self.store.db() as db:
                queued = db.execute("UPDATE dispatch_job SET status='排队中' WHERE run_id=? AND status='未开始'",(runid,)).rowcount
            if queued:
                try:
                    self.pool.submit(self._execute,runid)
                except Exception as e:
                    self._fail(runid, '无法提交调度任务：'+str(e))
            return self.get(runid)

    def _snapshot(self,runid):
        with self.store.db() as db:r=db.execute('SELECT sha,payload FROM run_input_snapshot WHERE run_id=?',(runid,)).fetchone()
        if not r or digest(r[1].encode())!=r[0]:raise ValueError('输入快照缺失或哈希不匹配')
        return json.loads(r[1])

    def _checked_snapshot(self, run):
        if identity(run['strategy_id']) != run['identity'] or sha(run['config']) != run['config_sha']:
            raise ValueError('源码或配置版本已变化，请新建运行')
        plan = self._snapshot(run['id'])
        check = preflight(plan, run['strategy_id'], run['config'])
        if check['identity'] != run['identity']:
            raise ValueError('校验期间策略版本发生变化，请新建运行')
        if not check['available']:
            raise ValueError('；'.join(i['message'] for i in check['issues']))
        return plan

    def _fail(self, runid, error):
        with self.store.db() as db:
            db.execute("UPDATE dispatch_job SET status='失败',completed_at=?,error=?,result_ref=NULL "
                       "WHERE run_id=? AND status IN ('排队中','计算中')",(now(),error,runid))

    def _execute(self,runid):
        with self.store.db() as db:
            claimed = db.execute("UPDATE dispatch_job SET status='计算中',started_at=? "
                                 "WHERE run_id=? AND status='排队中'",(now(),runid)).rowcount
        if not claimed:
            return
        directory=self.root/runid
        try:
            r=self.get(runid)
            directory.mkdir(parents=True,exist_ok=False)
            publish(directory,'CHECKING','正在核对冻结输入和策略版本')
            plan=self._checked_snapshot(r)
            (directory/'request.json').write_text(dumps({'run_id':runid,'plan':plan,'config':r['config'],'identity':r['identity']}),encoding='utf8')
            publish(directory,'SOLVING','正在启动原生调度与装载计算')
            with self.store.db() as db:
                db.execute("UPDATE dispatch_job SET actual_strategy=? WHERE run_id=? AND status='计算中'",(r['strategy_id'],runid))
            if r['strategy_id']=='S1':
                business=execute_s1(plan,runid,r['config']['options'],output_root=directory)
            elif r['strategy_id'] in COST_STRATEGIES:
                native_root=V2_ROOT if r['strategy_id']=='COST_V2' else source_root()
                result=subprocess.run([sys.executable,'-B',str(ROOT/'dispatch_worker.py'),str(native_root),str(directory)],
                    input=dumps({'run_id':runid,'plan':plan,'config':r['config'],'identity':r['identity']}),capture_output=True,text=True,encoding='utf8',timeout=300)
                (directory/'worker.log').write_text(result.stderr,encoding='utf8')
                if result.returncode:
                    try:reason=json.loads(result.stdout.splitlines()[-1]).get('error','未知错误')
                    except (ValueError,IndexError):reason='执行进程异常，诊断已保存'
                    raise ValueError('COST原生执行失败：'+reason[:180])
                business=json.loads((directory/'result.json').read_text('utf8'))
            else:raise ValueError('不支持的策略')
            loaded, all_departed = validate_result(plan, r['strategy_id'], business)
            if r['strategy_id'] == 'S1':
                business['native_status'] = 'COMPLETE' if all_departed else 'PARTIAL'
            elif business['native_status'] == 'COMPLETE' and not all_departed:
                raise ValueError('COST原生完成状态缺少完整装车及离场反馈')
            business['complete'] = all_departed and business['native_status'] == 'COMPLETE'
            business['vehicle_capacities'] = {v['id']:vehicle_capacity(plan,v) for v in plan['vehicles']}
            business.update(strategy_version=r['strategy_version'],identity=r['identity'],options=r['config']['options'])
            publish(directory,'BUILDING','正在整理装载结果和生成回放')
            model=build(plan,r['config']['warehouse'],business=business);model.update(run_id=runid,scope='规划装载回放 · 虚拟仓储仿真')
            with self.store.db() as db:h=db.execute('SELECT sha FROM run_input_snapshot WHERE run_id=?',(runid,)).fetchone()[0]
            publish(directory,'SAVING','正在保存运行结果与事件记录')
            self.wstore.save(runid,r['dataset_id'],h,r['config']['warehouse'],model)
            if hasattr(self.wstore,'event_index'):self.wstore.event_index.refresh(runid)
            if hasattr(self.wstore,'invalidate_analysis'):self.wstore.invalidate_analysis()
            closed = (r['strategy_id'] == 'COST_V2' and
                      bool(r['config']['cost'].get('site_profile')) and
                      business['terminal']['status'] == 'AT_HORIZON')
            status='完成' if business['complete'] else '已收班' if closed else '部分完成' if loaded else '阻断'
            error=None if status in ('完成', '已收班') else '原生状态：'+business.get('native_status','UNKNOWN')
            with self.store.db() as db:
                db.execute("UPDATE dispatch_job SET status=?,completed_at=?,error=?,result_ref=? "
                           "WHERE run_id=? AND status='计算中'",(status,now(),error,runid,runid))
        except Exception as e:
            import traceback
            self._fail(runid, str(e))
            try:
                (directory/'failure.log').write_text(traceback.format_exc(),encoding='utf8')
            except OSError:
                # The job record keeps the error even if its directory is unavailable.
                pass

    def shutdown(self):self.pool.shutdown(wait=True)
