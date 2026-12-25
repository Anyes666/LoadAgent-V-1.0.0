"""仅在临时目录验证回收摘要统计，不运行引擎。"""
import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.sandcovery import report


def _case(i, guard=False, cutoff=True):
    n = 70 if i == 0 else (120, 360, 720)[(i-4)%3]
    design = dict(index=i, seed=202612240000+i, tickets=n)
    if i == 0:
        design.update(profile='at_gate', probe_cents=1095000)
    else:
        design.update(profile=f'oa27_{(i-4)%27:02d}', repeat=(i-4)//27)
    rows = []
    for arm in (*report.ARMS, 'guard') if guard else report.ARMS:
        row = dict(arm=arm, mode='near_start' if arm in ('density', 'guard') else arm,
                   status='PASS', config_hash='a'*64, orders=n, departed=n, pending=0,
                   within_24h=n, within_48h=n, dispatched_trips=2, accepted_trips=2,
                   actual_placements_checked=n, native_decisions=4, transport_cents=10000,
                   wait_cents=5000, cost_cents=15000, rmst48_hours=10, calls={},
                   gates={'ECONOMICS_AND_CAPACITY': 1, 'AGED_SERVICE': 1, 'WAIT': 2},
                   selectors={'ORIGINAL': 4})
        if cutoff:
            row.update(cutoff_cents=4200, cutoff_count=1)
        if arm == 'guard':
            row.update(guard_skips=6)
        rows.append(row)
    return dict(status='PASS', source='synthetic', index=i, design=design, tickets=n,
                sha256='b'*64, units=n, arms=rows)


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        self.records = self.run_dir/'records'
        self.records.mkdir()

    def save(self, doc):
        (self.records/f"case_{doc['index']:07d}.json").write_text(json.dumps(doc), encoding='utf8')

    def build(self):
        stats = report.build(self.run_dir)
        self.md = (self.run_dir/'实验进展.md').read_text(encoding='utf8')
        with (self.run_dir/'results.csv').open(encoding='utf8', newline='') as f:
            self.rows = list(csv.DictReader(f))
        return stats

    def test_coverage_weighting_and_incremental_refresh(self):
        self.assertEqual(self.build()['records'], 0)
        self.save(_case(0, cutoff=False))
        self.assertEqual(self.build()['main'], 0)
        self.assertIn('10,950.00', self.md)
        self.assertEqual(self.rows[0]['cutoff_cents'], '')
        self.save(_case(4))
        doc = _case(5)
        doc['arms'][3].update(rmst48_hours=11, within_24h=359, within_48h=359, departed=359,
                              pending=1, selectors={'DUE_DENSITY': 3, 'ORIGINAL': 1},
                              cost_cents=12000, wait_cents=2000, cutoff_cents=0, cutoff_count=0)
        self.save(doc)
        stats = self.build()
        self.assertEqual((stats['passed'], stats['boundary'], stats['main'], stats['cells']), (3, 1, 2, 2))
        self.assertEqual((stats['tickets'], stats['main_tickets']), (550, 480))
        self.assertEqual((stats['density_selected'], stats['density_cases']), (3, 1))
        self.assertEqual(len(self.rows), 12)
        self.assertEqual(self.rows[0]['config_hash'], 'a'*64)
        self.assertEqual(self.rows[0]['data_hash'], 'b'*64)
        self.assertIn('|density|-1|-1|+1|+45.000|-30.00|1|1|0|0|', self.md)
        self.assertIn('|density|1|42.00|-30.00|+12.00|', self.md)
        self.assertIn('density 第 5 组', self.md)
        self.assertIn('|density|2|2|4|3|1|', self.md)
        self.assertEqual(self.build(), stats)
        self.assertEqual(len(self.rows), 12)

    def test_invalid_groups_do_not_enter_either_output(self):
        self.save(dict(index=0, status='PARTIAL'))
        self.save(dict(index=1, status='FAILED'))
        (self.records/'case_0000002.json').write_text('{', encoding='utf8')
        for i, patch in enumerate(({'arm': 'batch'}, {'status': 'FAILED'}, {'orders': 3},
                                   {'wait_cents': 0}, {'config_hash': ''}, {'cutoff_cents': 5100}), 4):
            doc = _case(i)
            doc['arms'][0].update(patch)
            self.save(doc)
        short = _case(10)
        short['arms'].pop()
        self.save(short)
        self.save(_case(11, cutoff=False))
        stats = self.build()
        self.assertEqual((stats['excluded'], stats['passed'], len(self.rows)), (10, 1, 4))
        self.assertIn('差值不可得', self.md)
        self.assertEqual(self.rows[0]['index'], '11')

    def test_guard_required_by_manifest_and_complete_cutoff_pairs(self):
        self.save(_case(4))
        self.save(_case(5, guard=True))
        self.assertEqual(self.build()['passed'], 1)
        manifest = self.run_dir/'manifest.json'
        manifest.write_text(json.dumps(dict(arms=[*report.ARMS, 'guard'])), encoding='utf8')
        self.save(_case(32, guard=True, cutoff=False))
        stats = self.build()
        self.assertEqual((stats['passed'], stats['excluded'], stats['guard_skips']), (2, 1, 12))
        self.assertEqual((len(self.rows), stats['cells']), (10, 1))
        self.assertIn('主样本共 1/2 组', self.md)
        self.assertIn('|guard|+0|+0|+0|', self.md)
        self.assertIn('guard 共暂缓叫车 12 次', self.md)
        self.assertEqual(self.rows[-1]['cost_ex_cutoff_cents'], '')
        self.assertEqual(self.rows[-1]['guard_skips'], '6')
        manifest.write_text('{"arms":["guard"]}', encoding='utf8')
        with self.assertRaises(ValueError):
            self.build()
