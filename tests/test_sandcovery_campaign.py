"""本机额度保护、包一致性与候选版本的离线测试，不访问云端。"""
import hashlib
import io
import json
import sys
import tarfile
import unittest
from pathlib import Path
from unittest.mock import patch

HOME = Path(__file__).resolve().parents[1]/'experiments/sandcovery'
with patch.object(sys, 'path', [str(HOME),*sys.path]):
    import collect
    import provision
    import campaign
    from freeze import sources


class CampaignTest(unittest.TestCase):
    def test_do_not_expand_with_gaps(self):
        self.assertTrue(campaign.can_expand([dict(status='RUNNING'),dict(status='PARTIAL',reason='stop_or_deadline')]))
        for bad in [dict(status='RETRY'),dict(status='EXPIRED_UNVERIFIED'),
                    dict(status='PARTIAL',gaps=[11]),dict(status='PARTIAL',reason='failure_guard')]:
            self.assertFalse(campaign.can_expand([dict(status='RUNNING'),bad]))

    def test_failed_case_does_not_block_recovery(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            r=Path(tmp)
            node=dict(label='n01',box='test',args=[4,31,1,8,9])
            status=dict(args=['/out/sweep','4','31','1','8','9'],status='PARTIAL',reason='worker_error',done=2)
            collect.save(r/'manifest.json',{'arms':collect.ARMS})
            bad=dict(index=5,status='FAILED')
            ok=dict(index=4,status='PASS',sha256='demo',bytes=1)
            (r/'records').mkdir()
            (r/'records/case_0000004.json').write_text('{}',encoding='utf8')
            files=[json.dumps(status).encode(),(json.dumps(bad)+'\n'+json.dumps(ok)).encode(),b'failure']
            with patch.object(collect,'download',side_effect=files):
                s=collect.collect(r,node)
            self.assertEqual((s['gaps'],s['total'],s['failed']),([5],1,1))

    def test_budget_excludes_new_credit_and_concurrent_spend(self):
        offer = dict(resets_at=provision.RESET,month_used_up=False,cap_vcpu_seconds=7200000,
                     remaining_vcpu_seconds=6100000)
        no_card = dict(credit_balance_micro_usd=0,auto_top_up={'enabled':False})
        providers = {'data':[]}
        self.assertEqual(provision.available(offer,no_card,providers,0),6100000)
        self.assertEqual(provision.available(offer,no_card,providers,provision.BUDGET-3300),3300)
        for extra in [dict(credit_balance_micro_usd=1),dict(auto_top_up={'enabled':True})]:
            with self.assertRaises(ValueError):
                provision.available(offer,no_card|extra,providers,0)
        for extra in [dict(month_used_up=True),dict(resets_at='next'),dict(cap_vcpu_seconds=8200000)]:
            with self.assertRaises(ValueError):
                provision.available(offer|extra,no_card,providers,0)
        with self.assertRaises(ValueError):
            provision.available(offer,no_card,{'data':[{'provider':'ec2'}]},0)

    def test_secure_bundle(self):
        files, src = sources()
        self.assertEqual(len(files),24)
        self.assertEqual([k for k,v in src.items() if v['original']!=v['effective']],['engine/pricing_gate.py'])
        self.assertEqual({k for k in files if '/' not in k},{'synthetic.py','worker.py'})
        self.assertEqual(sum(k.startswith('native/') for k in files),12)
        self.assertTrue(all(k.endswith('.py') and '..' not in k for k in files))

    def test_archive_rejected_before_writing(self):
        out = io.BytesIO()
        with tarfile.open(fileobj=out,mode='w:gz') as tf:
            tf.addfile(tarfile.TarInfo('case_0000001/../illegal'))
        data = out.getvalue()
        row = dict(index=1,sha256=hashlib.sha256(data).hexdigest(),bytes=len(data))
        with self.assertRaisesRegex(ValueError,'压缩包路径异常'):
            collect.inspect(data,row,'','')
        with self.assertRaisesRegex(ValueError,'索引'):
            collect.inspect(data+b'!',row,'','')

    def test_repeat_booking_guard(self):
        from tempfile import TemporaryDirectory
        with patch.object(sys,'path',[str(HOME),*sys.path]):
            import worker
        import types
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'engine').mkdir()
            script = (HOME.parents[1]/'warehouse_execution/competition_docks/economic_20h/shared_sim.py').read_text(encoding='utf8')
            (root/'engine/shared_sim.py').write_text(script,encoding='utf8')
            with patch.object(worker,'HERE',root):
                worker.guard_candidate(root/'candidate')
            modified = (root/'candidate/shared_sim.py').read_text(encoding='utf8')
            import ast
            method = next(n for n in ast.walk(ast.parse(modified)) if isinstance(n,ast.FunctionDef) and n.name=='vehicle_calls')
            ns = dict(ROUTES=('A',),TRUCKS=[0],DOCK_BY_ROUTE={'A':1},RESP=1800,NEAR_AGE=36000,
                      NEAR_TICKETS=30,NEAR_HUS=46,BATCH_HOURS=10800,json=json,
                      QUOTES={'A':{'model':100}},truck_for=lambda _:dict(type='model'))
            exec(compile(ast.Module(body=[method],type_ignores=[]),'call_test','exec'),ns)
            for old_id,expected in [('A1',0),('A2',1)]:
                calls = []
                old = dict(id='old',status='CALLED',eligible=['A'])
                w = types.SimpleNamespace(vehicles={'old':old},unlimited=True,t=40000,rank=lambda r:((0,'A1'),r),
                    ready={'A':{k:{'ready':0,'hus':[1]} for k in ('A1','A2')}},call_mode='near_start',
                    offers=lambda r,v,*_: [(0,v[-1],['A1'],[]),(1,old,[old_id],[])],
                    event=lambda *a,**kw:calls.append(a),push=lambda *a:None,out=root)
                ns['vehicle_calls'](w)
                self.assertEqual(len(calls),expected)
            self.assertEqual(json.loads((root/'guard.jsonl').read_text(encoding='utf8'))['overlap'],['A1'])
