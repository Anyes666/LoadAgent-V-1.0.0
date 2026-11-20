"""Run one competition policy, preview the result, and archive only on request."""
from contextlib import closing
from decimal import Decimal
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from uuid import UUID

from workbench.competition.input import (ARCHIVE, ROOT, CONTRACT, ECONOMIC_RULE, UPGRADE, NATIVE, POLICIES, SAMPLE,
                               SOURCE, STANDARD_RULE, WORKBENCH_POLICY, WORKBENCH_STRATEGY_NAME, orders, require)
from workbench.competition.replay import project
from warehouse_execution.competition_docks.economic_20h.fleet import market_terms
from run_management import RunManagement, RunManagementError
from warehouse import canonical, sha


def prepare_engine(target, manifest, rule=STANDARD_RULE):
    """Use the local dock model and the pinned strategy dependencies in one private run directory."""
    paired = ROOT/'warehouse_execution/competition_docks'
    target.mkdir()
    changed = {'shared_sim.py','independent_check.py','reserve_check.py','cost_policy.py'}
    for name in (*sorted(changed),'batch_pack.py','s1_policy.py','reserve_policy.py','reserve_world.py'):
        source = SOURCE/name
        require(hashlib.sha256(source.read_bytes()).hexdigest()==manifest['源码哈希'][name],
                '实验源码版本不匹配：'+name)
        shutil.copyfile(paired/name if name in changed else source,target/name)
    if rule == ECONOMIC_RULE:
        for name in ('shared_sim.py', 'batch_pack.py', 'pricing_gate.py', 'freight_selection.py',
                     'loading_sequence.py', 'constraints.py', 'economic_check.py', 'fleet.py', 's1_policy.py'):
            shutil.copyfile(paired/'economic_20h'/name, target/name)


class Competition:
    def __init__(self,store,wstore,datasets):
        self.store,self.wstore,self.datasets=store,wstore,datasets
        with store.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS competition_preview(
                slot INTEGER PRIMARY KEY CHECK(slot=1), id TEXT NOT NULL, dataset TEXT REFERENCES dataset(id) ON DELETE CASCADE,
                strategy TEXT NOT NULL, state TEXT NOT NULL, summary TEXT, payload TEXT, error TEXT, input_sha TEXT)""")
        gate=self.gate()
        if gate:
            with closing(gate),store.db() as db:
                db.execute("UPDATE competition_preview SET state='failed',error='计算被中断，可重新运行' WHERE state='running'")

    def gate(self):
        conn=sqlite3.connect(self.store.path.parent/'competition-gate.sqlite3',timeout=0,check_same_thread=False)
        try:conn.execute('BEGIN EXCLUSIVE');return conn
        except sqlite3.OperationalError:
            conn.close();return None

    def state(self):
        with self.store.db() as db:
            row=db.execute("""SELECT p.id,p.dataset AS dataset_id,p.strategy,p.state,p.summary,p.error,d.filename
                FROM competition_preview p JOIN dataset d ON d.id=p.dataset""").fetchone()
        state = dict(row) if row else {'state':'idle'}
        summary = json.loads(row['summary']) if row and row['summary'] else {}
        return {**state,'market_tariff':market_terms(),'geometry_contract':CONTRACT,'resource_profile':'four-dock-relay-v1','dispatch_rules':[ECONOMIC_RULE],
                'new_task':{'fleet_scenario':'UNLIMITED_SOCIAL','strategy':WORKBENCH_POLICY,'dispatch_rule':ECONOMIC_RULE,'name':WORKBENCH_STRATEGY_NAME},
                'dispatch_rule':summary.get('dispatch_rule',STANDARD_RULE) if row else ECONOMIC_RULE,
                'summary':summary or None}

    def sample(self):
        from backend import parse
        data=SAMPLE.read_bytes()
        return self.store.save(parse(data,SAMPLE.name),data,'existing')['dataset_id']

    def start(self,body):
        strategy,rule=WORKBENCH_POLICY,ECONOMIC_RULE
        scenario=body.get('fleet_scenario','UNLIMITED_SOCIAL')
        require(scenario in ('BASE','UNLIMITED_SOCIAL'),'无法识别社会运力场景')
        require(body.get('strategy',strategy)==strategy and body.get('dispatch_rule',rule)==rule,
                '新任务统一使用成本驱动的动态集货配载，请刷新后新建任务')
        key='RUN-EXP-'+UUID(body['request_id']).hex
        plan=self.store.get(body['dataset_id'])
        require(plan.get('contract')==CONTRACT,UPGRADE)
        require((SOURCE/POLICIES[strategy][2]).is_file() and (NATIVE/'snapshots/S1_CROSS_DAY_V1').is_dir(),'未找到配套的比赛实验引擎')
        gate=self.gate()
        if not gate:raise RunManagementError('已有策略正在计算，请等待完成')
        try:
            with self.store.db() as db:
                db.execute('BEGIN IMMEDIATE')
                if db.execute("SELECT 1 FROM dispatch_job WHERE status IN ('计算中','排队中') LIMIT 1").fetchone():raise RunManagementError('已有策略正在计算')
                prior=db.execute('SELECT id,state,dataset,strategy,summary FROM competition_preview').fetchone()
                if prior and prior['id']==key:
                    prior_summary=json.loads(prior['summary'] or '{}')
                    require(prior['dataset']==plan['dataset_id'] and prior['strategy']==strategy
                            and prior_summary.get('dispatch_rule',STANDARD_RULE)==rule
                            and prior_summary.get('fleet_scenario','BASE')==scenario,'请求已绑定另一份计算')
                    gate.close();return self.state()
                if prior and prior['state'] in ('running','ready'):raise RunManagementError('请先完成当前计算并保存或放弃结果')
                require(not db.execute('SELECT 1 FROM run WHERE id=?',(key,)).fetchone(),'该次计算已经保存')
                db.execute('INSERT OR REPLACE INTO competition_preview VALUES(1,?,?,?,?,?,NULL,NULL,?)',
                    (key,plan['dataset_id'],strategy,'running',canonical({'dispatch_rule':rule,'fleet_scenario':scenario}),sha(plan)))
            threading.Thread(target=self.calculate,args=(gate,key,plan,strategy,rule,scenario),daemon=True).start()
        except Exception:
            gate.close();raise
        return self.state()

    def calculate(self,gate,key,plan,strategy,rule,scenario):
        try:
            scratch = self.store.path.parent/'scratch'
            scratch.mkdir(parents=True, exist_ok=True)
            with self.datasets.activity(plan['dataset_id']),tempfile.TemporaryDirectory(prefix='competition-run-', dir=scratch) as tmp:
                path=Path(tmp);rows,base=orders(self.store,plan);input_file=path/'orders.json'
                if rule == ECONOMIC_RULE:
                    for order in rows:
                        revenue=order.get('revenue')
                        require(isinstance(revenue,(float,int)) and revenue>=0,
                                f"20 小时经营规则需要每票运费，请补齐订单 {order['id']} 的整票收入元")
                        cents=Decimal(str(revenue))*100
                        require(cents==cents.to_integral_value(),f"订单 {order['id']} 的整票收入请精确到分")
                input_file.write_text(json.dumps(rows,ensure_ascii=False,allow_nan=False),encoding='utf8')
                role,_,runner,checker=POLICIES[strategy];out=path/'world'
                manifest=json.loads((ARCHIVE/'RUN_20261118_21D_FLEET/实验条件.json').read_text(encoding='utf8'))
                engine=path/'engine'
                prepare_engine(engine,manifest,rule)
                for script,args in [(runner,['--orders',input_file,'--native-root',NATIVE,'--scenario',scenario,'--call-mode','near_start','--strategy',role,'--out',out]),
                                    (checker,['--world',out,'--orders',input_file,'--report',path/'check.json'])]:
                    result=subprocess.run([sys.executable,'-B','-X','utf8',str(engine/script),*map(str,args)],
                        cwd=engine,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=1200,
                        env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
                    if result.returncode:
                        diagnostic=(result.stderr or result.stdout).strip().splitlines()
                        raise ValueError('实验计算或独立复核失败：'+(diagnostic[-1][:220] if diagnostic else script))
                require(json.loads((path/'check.json').read_text(encoding='utf8'))['status']=='PASS','独立复核未通过')
                model=project(out,plan,rows,base,strategy,key);model['input_sha']=sha(plan)
                metrics=model['business']['competition']['metrics']
                require(metrics['dispatch_rule']==rule,'计算结果与所选开装规则不符')
                if rule == ECONOMIC_RULE:
                    model['business']['competition']['source_sha256']={
                        p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(engine.glob('*.py'))}
                with self.store.db() as db:
                    db.execute("UPDATE competition_preview SET state='ready',summary=?,payload=? WHERE id=?",(canonical(metrics),canonical(model),key))
        except Exception as exc:
            with self.store.db() as db:
                db.execute("UPDATE competition_preview SET state='failed',error=? WHERE id=?",(str(exc),key))
        finally:gate.close()

    def discard(self,key):
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT id,state FROM competition_preview').fetchone()
            require(row and row['id']==key and row['state']!='running','当前结果已变化，请刷新')
            db.execute('DELETE FROM competition_preview WHERE id=?',(key,))
        return self.state()

    def save(self,body):
        key=body['id'];name=body.get('name','').strip()
        require(len(name)<=80,'作业名称最多 80 字')
        with self.store.db() as db:
            db.execute('ATTACH DATABASE ? AS warehouse',(str(self.wstore.path),))
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM competition_preview WHERE id=?',(key,)).fetchone()
            require(row and row['state'] in ('ready','saved'),'当前结果尚不可保存')
            dataset=row['dataset']
            if row['state']=='ready':
                plan=self.store.get(dataset);require(sha(plan)==row['input_sha'],'本次输入已变化，请重新运行')
                now=RunManagement.now()
                rule=json.loads(row['summary']).get('dispatch_rule',STANDARD_RULE)
                if row['strategy']==WORKBENCH_POLICY and rule==ECONOMIC_RULE:
                    label=WORKBENCH_STRATEGY_NAME
                else:
                    label=POLICIES[row['strategy']][1]+(' · 经营集货 20h' if rule==ECONOMIC_RULE else '')
                name=name or label+' · '+Path(plan['filename']).stem
                db.execute('INSERT INTO run VALUES(?,?,?,?)',(key,dataset,'未开始',now))
                db.execute('INSERT INTO run_input_snapshot VALUES(?,?,?)',(key,sha(plan),canonical(plan)))
                db.execute('INSERT INTO run_management VALUES(?,?,?,?,?)',(key,name,'',None,now))
                db.execute('INSERT INTO warehouse.simulation VALUES(?,?,?,?,?)',(key,dataset,sha(plan),sha(json.loads(row['payload'])['params']),row['payload']))
                db.execute("UPDATE competition_preview SET state='saved',payload=NULL WHERE id=?",(key,))
        self.wstore.event_index.refresh(key)
        return {'id':key,'dataset_id':dataset}

