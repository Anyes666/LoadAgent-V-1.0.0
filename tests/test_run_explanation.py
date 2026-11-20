import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from run_explanation import RunGuide, context, draft, edit_copy, polish, reply, render, report, risk_cards, summary
from deepseek_agent import AgentStore
from workbench.competition.decision_evidence import decision_detail


class GuideTests(unittest.TestCase):
    def setUp(self):
        self.trip=dict(id='V1 · T00001',arrival=10,load_start=70,departure=130,lane='兰州',inner_m=[4,2,2],loads=[
            dict(physical_id='P',cargo_id='C',end=100,load_seq=1,placement=dict(vehicle_id='V1',dim_x=100,dim_y=100,dim_z=100))])
        self.model=dict(key='R',start=0,end=200,business={},vehicles=[self.trip],events=[
            dict(id='E1',at=60,kind='START',source_kind='DECISION',reason='兰州 · 可调度 1 票 · 本次选中 1 票',vehicle_id=self.trip['id'])],
            cargo=[dict(id='C',order='O1234',lane='兰州',loaded_at=100,inbound_pieces=[dict(physical_id='P')])])
        self.f={'model':self.model,'risks':[]}

    def ask(self,scope,q,prior=None):
        return reply(self.f,context(self.model,{'scope':scope}),q,prior or {},None,None)

    def test_clock(self):
        scope=dict(view='clock',at=50)
        lines,refs,_=self.ask(scope,'当时的决定是什么')
        self.assertFalse(refs)
        self.assertIn('还没有',draft(lines))
        lines,_,_=self.ask(scope,'已有多少趟车离场')
        self.assertIn('0 个',draft(lines))
        with self.assertRaises(ValueError):context(self.model,{'scope':dict(scope,event='E1')})
        lines,refs,_=self.ask(dict(view='clock',at=65,event='E1'),'当时为什么这样决定')
        self.assertEqual(refs[0]['event'],'E1')
        self.assertIn('可以调度',draft(lines))

    def test_clock_units_change_at_the_recorded_second(self):
        for at,expected in [(99,'0 个'),(100,'1 个')]:
            lines,_,_=self.ask(dict(view='clock',at=at,vehicle=self.trip['id']),'这辆车装了多少个单元？')
            self.assertIn(f'08:01:{at-60:02d}',draft(lines))
            self.assertIn(expected,draft(lines))

    def test_clock_before_second_visit_does_not_deny_first_visit(self):
        self.trip['id']='V1-01 · T00001'
        later=dict(self.trip,id='V1-01 · T00002',arrival=150,load_start=160,departure=195)
        self.model['vehicles'].append(later)
        for q in ('V1-01 · T00002 这辆车装了多少个单元？','T00002 为什么可以开装？','这辆车装了多少个单元？'):
            lines,refs,_=self.ask(dict(view='clock',at=140,vehicle=later['id']),q)
            self.assertIn('V1-01 · T00002 本趟到场',draft(lines))
            self.assertFalse(refs)

    def test_clock_exit_animation_boundaries(self):
        self.model.update(scope='FOUR_LANE_EXPERIMENT',business={'experiment':{'forklifts_per_dock':2}})
        self.trip['loaded_at']=120
        for at,phase in [(129,'已经装完'),(130,'正在驶离月台'),(141,'正在驶离月台'),(142,'已经离场')]:
            lines,_,_=self.ask(dict(view='clock',at=at,vehicle=self.trip['id']),'这辆车为什么可以开装？')
            self.assertIn(phase,draft(lines))

    def test_step_and_followup(self):
        scope=dict(view='truck',step=0,vehicle=self.trip['id'])
        lines,_,_=self.ask(scope,'现在装了多少')
        self.assertIn('0 个',draft(lines))
        lines,_,_=self.ask(scope,'整趟车装了多少')
        self.assertIn('1 个',draft(lines))
        lines,_,focus=self.ask(dict(view='report'),'T00001 这辆车装了多少')
        lines,_,_=self.ask(dict(view='report'),'那它等了多久',focus)
        self.assertIn('1 分钟',draft(lines))
        with self.assertRaises(ValueError):context(self.model,{'scope':dict(scope,piece='different')})
        lines,_,_=self.ask(dict(view='report'),'T99999 等了多久')
        self.assertIn('找不到',draft(lines))

    def test_clock_separates_decision_from_progress_and_keeps_sources(self):
        decision=dict(view='clock',at=110,event='E1')
        lines,refs,_=self.ask(decision,'为什么不继续等货？')
        self.assertIn('08:01:00',draft(lines))
        self.assertIn('具体触发条件',draft(lines))
        self.assertEqual([r['event'] for r in refs],['E1'])
        lines,_,focus=self.ask(decision,'已有多少趟车离场？')
        self.assertIn('0 趟',draft(lines))
        self.assertIn('1 个装载单元',draft(lines))
        self.assertIn('尚未离场',draft(lines))
        lines,_,_=self.ask(decision,'这些数字是怎么算的？',focus)
        self.assertIn('装车完成时间',draft(lines))

    def test_wait_does_not_assign_a_future_trip(self):
        self.model['events'][0].update(kind='WAIT')
        lines,_,_=self.ask(dict(view='clock',at=65,event='E1'),'当时为什么这样决定？')
        self.assertIn('等货',draft(lines))
        self.assertNotIn('T00001',draft(lines))

    def test_clock_question_targets_lane_or_visible_truck_before_latest_decision(self):
        self.trip.update(lane='长春',loaded_at=120)
        start=self.model['events'][0]
        start.update(route='长春',reason='长春 · 可调度 1 票 · 本次选中 1 票')
        self.model['events'].append(dict(id='W',at=75,kind='WAIT',source_kind='DECISION',route='兰州',
                                        reason='兰州 · 可调度 9 票 · 本次选中 0 票'))
        scope=dict(view='clock',at=100,event='W')
        for q in ('为什么这个时候长春的货车可以开装了','这辆车为什么可以开装','T00001 为什么可以开装'):
            with self.subTest(q=q):
                lines,refs,focus=self.ask(scope,q)
                self.assertEqual([r['event'] for r in refs],['E1'])
                self.assertIn('长春',draft(lines))
                self.assertNotIn('兰州',draft(lines))
                self.assertEqual(self.ask(scope,'那它什么时候开始装？',focus)[1][0]['event'],'E1')
        self.assertEqual(self.ask(scope,'为什么兰州还在等货？')[1][0]['event'],'W')
        self.assertFalse(self.ask(dict(view='clock',at=50),'为什么长春可以开装')[1])
        self.model['vehicles'].append(dict(self.trip,id='T00002',lane='兰州'))
        self.assertFalse(self.ask(scope,'这辆车为什么可以开装')[1])
        self.assertEqual(self.ask(dict(scope,vehicle=self.trip['id']),'为什么可以开装')[1][0]['event'],'E1')

    def test_clock_editor_cannot_change_dispatch_lane(self):
        self.model.update(dataset_id='D')
        self.trip.update(lane='长春',loaded_at=120)
        self.model['events'][0].update(route='长春',reason='长春 · 可调度 1 票 · 本次选中 1 票')
        with TemporaryDirectory() as folder:
            store=AgentStore(Path(folder)/'chat.sqlite')
            guide=RunGuide(SimpleNamespace(facts=lambda *_:self.f),SimpleNamespace(store=store,locks={}))
            with patch('run_explanation.polish',return_value=('兰州线正在装货。',True)):
                answer=guide.answer(dict(key='R',dataset_id='D',scope=dict(view='clock',at=100),
                                         question='为什么长春的货车可以开装'))
            self.assertFalse(answer['polished'])
            self.assertIn('长春',answer['text'])
            self.assertNotIn('兰州',answer['text'])

    def test_only_matched_native_evidence_explains_the_start(self):
        row=dict(t=60,decision_id='D1',native_id='N1',action='START',order_ids=['A','B'],
                 admission='ACCEPTED',predicted_total_yuan=100)
        facts=dict(strategy_identity='COST_V2_REFERENCE_RESERVE_V1',native_order_ids=['A','B'],observed_at=60,
                   native_action='START',native_placements=[{}, {}, {}],options=[{'delay_s':0}],
                   forecast_context=dict(reference_trigger_now=True,reference_thresholds=dict(tickets=2,handling_units=3)))
        native=dict(t=60,decision_id='D1',native_id='N1',action='START',native_evidence=facts)
        detail=decision_detail(row,native)
        self.assertIn('3 个装载单元',detail['why'])
        self.assertIn('只评估了立即装车',detail['why'])
        self.assertEqual(detail['estimate_yuan'],100)
        for unmatched in [None,dict(native,t=61),dict(native,native_id='N2')]:
            self.assertIsNone(decision_detail(row,unmatched))
        self.assertIsNone(decision_detail(dict(row,intervened=True),native))

    def test_progress_at_departure_counts_one_trip(self):
        self.model['events'].append(dict(id='E2',at=130,kind='DEPARTURE',vehicle_id=self.trip['id']))
        lines,refs,_=self.ask(dict(view='clock',at=130),'已有多少趟车离场？')
        self.assertIn('兰州 1 趟',draft(lines))
        self.assertNotIn('尚未离场',draft(lines))
        self.assertEqual([r['event'] for r in refs],['E2'])

    def test_edits_and_offline(self):
        lines=render('wait',who='这辆车',avg='',wait='12')
        with patch('run_explanation.model_json',return_value={'text':'车辆等了 2 分钟。'}):
            self.assertEqual(polish(lines),(draft(lines),False))
        with patch('run_explanation.model_json',side_effect=TimeoutError):
            self.assertEqual(polish(lines),(draft(lines),False))
        with patch('run_explanation.model_json',side_effect=[{'text':'车辆因缺货等了 12 分钟。'},{'equivalent':False}]):
            self.assertEqual(polish(lines),(draft(lines),False))

    def test_run_wide_risk(self):
        self.f['risks']=[dict(title='完整约束后检报告未保存',risk_id='r1',rule_id='EVIDENCE-01',severity='待核验',affected_cargos=[],affected_vehicles=[],affected_orders=[])]
        self.assertEqual(risk_cards(self.f)[0]['scope'],'整份档案')


class FieldGuideTests(unittest.TestCase):
    def setUp(self):
        self.trip=dict(id='T00001',lane='兰州',arrival=6600,load_start=7200,departure=8000,inner_m=[4,2,2],loads=[])
        goods=[]
        for index,(cargo,order,ready) in enumerate([('a','O12',0),('b','O12',3600),('c','O123',7200)],1):
            goods.append(dict(id=cargo,order=order,lane='兰州',stored_at=ready,arrival=0,loaded_at=7500,inbound_pieces=[dict(physical_id=cargo)]))
            self.trip['loads'].append(dict(cargo_id=cargo,physical_id=cargo,end=7500,load_seq=index,
                                          placement=dict(vehicle_id='V1',dim_x=100,dim_y=100,dim_z=100)))
        self.events=[dict(id='earlier',at=6500,kind='WAIT',route='兰州',source_kind='DECISION',reason='兰州 · 可调度 1 票 · 本次选中 0 票'),
                     dict(id='start',at=7100,kind='START',route='兰州',source_kind='DECISION',vehicle_id='T00001',
                          reason='兰州 · 可调度 2 票 · 本次选中 2 票',decision_detail=dict(why='票数达到 2 票，这一轮只评估了立即装车。',estimate_yuan=300,record='D00002'))]
        self.m=dict(key='R',dataset_id='D',start=0,end=8100,business={},events=self.events,vehicles=[self.trip],cargo=goods)
        self.f=dict(model=self.m,risks=[])
        self.body=dict(dataset_id='D',key='R')

    def ask(self,q,scope=None,prior=None):
        lines,refs,focus=reply(self.f,context(self.m,{'scope':scope or {}}),q,prior or {},None,None)
        return draft(lines),refs,focus

    def test_questions_about_vehicle_order_and_both(self):
        for q,include,exclude in [
            ('货备齐后，平均等了多久才开装？','0.5 小时','10 分钟'),('车到了以后等多久？','10 分钟','0.5 小时'),
            ('哪一票等得最久？','O12 这票货','O123'),('订单 O123 等了多久？','0 小时','0.5 小时'),
            ('订单 O1234 等了多久？','完整订单号','小时'),('平均等了多久？','你想看哪段等待','分钟'),
            ('T00001 车上的货等了多久？','0.5 小时','10 分钟')]:
            with self.subTest(q=q):
                answer,_,_=self.ask(q)
                self.assertIn(include,answer)
                self.assertNotIn(exclude,answer)
        text,_,_=self.ask('货和车各等了多久？')
        self.assertIn('10 分钟',text)
        self.assertIn('0.5 小时',text)
        _,_,focus=self.ask('查订单号 O123')
        self.assertIn('0 小时',self.ask('那它等了多久？',prior=focus)[0])

    def test_scope_lane_trip_and_cutoff(self):
        other=deepcopy(self.trip)
        other.update(id='T00002',lane='西安',loads=[])
        self.m['vehicles'].append(other)
        for q,scope,expected in [
            ('西安线上货备齐后等多久？',None,'没有能对上'),
            ('这趟车上的货等了多久？',dict(view='truck',vehicle='T00002',step=0),'没有能对上'),
            ('这批货等了多久？',dict(view='clock',at=7999,event='start'),'没有能对上'),
            ('这批货等了多久？',dict(view='clock',at=8000,event='start'),'0.5 小时')]:
            with self.subTest(q=q,scope=scope):
                if q.startswith('西安'):
                    self.m['cargo'].append(dict(id='unshipped',order='Z',lane='西安'))
                self.assertIn(expected,self.ask(q,scope)[0])

    def test_whole_order_ready_last_piece_and_edge_cases(self):
        def stats():
            value=summary(self.m)
            return value['cargo_orders'],value['cargo_hours'],value['wait']
        self.assertEqual(stats(),(2,'0.5','10'))
        self.m['business']['seven']={'metrics':{}}
        self.assertEqual(stats(),(2,'2','10'))
        self.m['business'].clear()
        self.m['cargo'][1]['inbound_pieces'].append(dict(physical_id='missing'))
        self.assertEqual(stats(),(1,'0','10'))
        self.m['cargo'][2]['stored_at']=7199
        self.assertIn('不到',stats()[1])
        for bad in (None,7201,float('nan')):
            self.m['cargo'][2]['stored_at']=bad
            self.assertEqual(stats(),(0,None,'10'))
        self.trip['arrival']=None
        self.assertIsNone(stats()[2])

    def test_split_order_excluded_from_wait_not_from_shipped(self):
        trip2=dict(self.trip,id='T00002',loads=[self.trip['loads'].pop(0)])
        self.m['vehicles'].append(trip2)
        info=summary(self.m)
        self.assertEqual((info['shipped'],info['cargo_orders'],info['cargo_hours']),('2',1,'0'))

    def test_short_questions_stay_focused(self):
        for q,wanted in [('这次用了多少辆车？','1 辆车'),('一共跑了几趟？','1 趟车'),('这次发了多少票？','2 票')]:
            with self.subTest(q=q):
                text,_,_=self.ask(q)
                self.assertIn(wanted,text)
                self.assertEqual(text.count('。'),1)
                self.assertNotIn('平均',text)
        text,_,_=self.ask('这票货等了多久？',dict(view='truck',vehicle='T00001',step=1,piece='c'))
        self.assertIn('订单 O123',text)
        self.assertIn('0 小时',text)

    def test_missing_replay_record_cannot_become_an_observation(self):
        scope=dict(view='clock',at=7150,event='start')
        rows,_,_=reply(self.f,context(self.m,{'scope':scope}),'这趟车已经开装了吗？',{},None,None)
        fake=draft(rows).replace('回放还没有这趟车开始装货的记录','这趟车已经开始装货')
        with patch('run_explanation.model_json',return_value={'text':fake}) as model:
            self.assertFalse(polish(rows)[1])
            self.assertEqual(model.call_count,1)

    def test_language_does_not_parrot_the_question_or_editor_notes(self):
        q='这趟车开装了吗？'
        base='回放还没有这趟车开始装货的记录。'
        for output in [q+base,base+q,'我回放里还没有这趟车开始装货的记录。','底稿显示，'+base]:
            with self.subTest(output=output),patch('run_explanation.model_json',return_value={'text':output}) as model:
                self.assertEqual(polish([[base]],q),(base,False))
                self.assertEqual(model.call_count,1)

    def test_decided_vs_started_before_at_and_after(self):
        for at,shown in [(7099,False),(7100,False),(7199,False),(7200,True),(7300,True)]:
            scope=dict(view='clock',at=at,event='start' if at>=7100 else None)
            text,_,_=self.ask('这趟车实际什么时候开始装？',scope)
            with self.subTest(at=at):
                self.assertEqual('10:00:00' in text,shown)
                self.assertEqual('09:58:20' in text,at>=7100)
        text,links,_=self.ask('刚才还在等，怎么这会儿就装了？',dict(view='clock',at=7150,event='start'))
        self.assertLess(text.index('09:48:20'),text.index('09:58:20'))
        self.assertIn('预计应付 300 元',text)
        self.assertEqual([r['event'] for r in links],['start','earlier'])

    def test_edit_rejects_modified_facts_and_unsupported_cause(self):
        lines=[['09:10:05 决定让 T00001 开装，预计应付 300 元。'],['车等了 12 分钟。']]
        base=draft(lines)
        for src,dst in [('09:10:05','09:05:10'),('T00001','T00002'),('12 分钟','12 小时'),('300 元','300 票')]:
            with self.subTest(dst=dst),patch('run_explanation.model_json',return_value={'text':base.replace(src,dst)}) as model:
                self.assertEqual(polish(lines),(base,False))
                self.assertEqual(model.call_count,1)
        for src,dst in [('预计应付','已经付了'),('决定让','已经让'),('车等了','因为月台被占，车等了')]:
            with self.subTest(dst=dst),patch('run_explanation.model_json',side_effect=[{'text':base.replace(src,dst)},{'equivalent':False}]):
                self.assertEqual(polish(lines),(base,False))
        with patch('run_explanation.model_json',return_value={'text':base}):
            self.assertEqual(edit_copy(lines,'花了多少钱？','经营分析'),(base,'unchanged'))

    def test_entry_sends_full_question_and_ordered_evidence_restores_answer(self):
        with TemporaryDirectory() as d:
            store=AgentStore(Path(d)/'chat.sqlite')
            analysis=SimpleNamespace(facts=lambda *_:self.f)
            guide=RunGuide(analysis,SimpleNamespace(store=store,locks={}))
            body=dict(self.body,scope=dict(view='clock',at=7150,event='start'),question='刚才还在等，怎么这会儿就装了？')
            def edit(instruction,payload):
                if '完整底稿' not in payload:return {'equivalent':True}
                self.assertEqual(payload['原问题'],body['question'])
                self.assertEqual(payload['场景'],'仓储回放')
                for fact in ['预计应付 300 元','D00002','09:48:20','09:58:20','只评估了立即装车']:
                    self.assertIn(fact,payload['完整底稿'])
                return {'text':payload['完整底稿'].replace('我先看','我先翻到')}
            with patch('run_explanation.model_json',side_effect=edit):
                answer=guide.answer(body)
            self.assertTrue(answer['polished'])
            self.assertEqual(guide.messages(body)[-1]['text'],answer['text'])

    def test_report_cache_retry_and_model_status(self):
        self.f['risks']=[dict(title='使用模拟尺寸',rule_id='DIM',risk_id='r1',severity='需要关注',affected_vehicles=[],affected_orders=[],affected_cargos=['a'])]
        with TemporaryDirectory() as d:
            service=SimpleNamespace(store=SimpleNamespace(path=Path(d)/'test.sqlite'),facts=lambda *_:self.f)
            with patch('run_explanation.model_json',side_effect=AssertionError):
                local=report(service,self.body)
            self.assertIn('0.5 小时',local['text'])
            self.assertFalse(local['polished'])
            with patch('run_explanation.model_json',side_effect=TimeoutError) as offline:
                failed=report(service,self.body,prepare=True)
                self.assertEqual(offline.call_count,1)
                self.assertFalse(failed['prepared'])
            with patch('run_explanation.model_json',side_effect=[{'text':local['text']},TimeoutError()]):
                partial=report(service,self.body,prepare=True)
            self.assertEqual((partial['prepared'],partial['edit_status']),(False,'unchanged'))
            with patch('run_explanation.model_json',return_value={'text':local['risks'][0]['text']}) as mock:
                done=report(service,self.body,prepare=True)
                self.assertEqual(mock.call_count,1)
            self.assertTrue(done['prepared'])
            self.assertFalse(done['polished'])
            self.assertEqual(report(service,self.body),done)

