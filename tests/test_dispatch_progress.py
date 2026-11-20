import json,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dispatch_progress import publish,snapshot,solver_observer

class ProgressTests(unittest.TestCase):
    def test_observed_stages_and_complete_only_when_run_completes(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            for i,stage in enumerate(['CHECKING','SOLVING','BUILDING','SAVING']):
                publish(p,stage,'实际阶段')
                self.assertEqual(snapshot(p,{'status':'计算中'})['completed_steps'],i)
            self.assertEqual(snapshot(p,{'status':'完成'})['completed_steps'],4)
            for state in ['失败','阻断','已中断','部分完成']:
                row=snapshot(p,{'status':state});self.assertEqual(row['completed_steps'],3);self.assertFalse(row['active'])
    def test_latest_worker_progress_then_parent_save_stage(self):
        with tempfile.TemporaryDirectory() as d, patch('dispatch_progress.time.time',return_value=100):
            p=Path(d);(p/'s1').mkdir();publish(p,'SOLVING','正在启动');publish(p/'s1','SOLVING','真实装载验证')
            self.assertEqual(snapshot(p,{'status':'计算中'})['message'],'真实装载验证')
            publish(p,'SAVING','正在保存');self.assertEqual(snapshot(p,{'status':'计算中'})['completed_steps'],3)
    def test_missing_malformed_legacy_and_queue_progress(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            self.assertEqual(snapshot(p,{'status':'完成'})['completed_steps'],4)
            (p/'progress.json').write_text('{','utf8')
            self.assertEqual(snapshot(p,{'status':'排队中'})['message'],'等待可用计算资源')
            self.assertEqual(snapshot(p,{'status':'未开始'})['completed_steps'],0)
    def test_solver_counts_and_telemetry_failure_do_not_change_solver(self):
        with tempfile.TemporaryDirectory() as d:
            observer=solver_observer(Path(d));observer({'COST_ARRANGEMENTS':3,'INVENTORY_GEOMETRY':12})
            row=snapshot(d,{'status':'计算中'});self.assertIn('第12次装载验证',row['message']);self.assertEqual(row['search_rounds'],3)
            with patch('dispatch_progress.publish',side_effect=PermissionError('busy')):
                solver_observer(Path(d))({'COST_ARRANGEMENTS':1})

if __name__=='__main__':unittest.main()
