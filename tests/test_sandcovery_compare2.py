"""仅在临时目录测试第二批配对汇总。"""
import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.sandcovery import compare2


def _case(i):
    r, cell = divmod(i-4, 27)
    continuous = i >= 108004 and i % 2
    n = (840, 1344, 1848)[cell%3] if continuous else (120, 360, 720)[cell%3]
    d = dict(index=i, tickets=n, seed=202612240000+i, profile=f'oa27_{cell:02d}', repeat=r,
             days=21 if continuous else 1+(cell%3 + cell//3)%3,
             horizon='continuous' if continuous else 'short')
    arms = []
    for arm in compare2.ARMS:
        arms.append(dict(arm=arm, mode='near_start', status='PASS', orders=n, departed=n,
                         within_24h=n, within_48h=n, pending=0, dispatched_trips=2, accepted_trips=2,
                         actual_placements_checked=n, native_decisions=4, rmst48_hours=10,
                         transport_cents=10000, wait_cents=5000, cost_cents=15000,
                         cutoff_count=1, cutoff_cents=4200, seconds=n/10, guard_skips=0,
                         selectors={'ORIGINAL': 4}, gates={'AGED_SERVICE': 2, 'WAIT': 2}, calls={},
                         same=n, earlier=0, later=0, unpaired=0, delayed_2h=0, delayed_6h=0,
                         worst_delay_seconds=0, config_hash='a'*64))
    return dict(index=i, source='synthetic', tickets=n, units=n, design=d, sha256='b'*64,
                arms=arms, status='PASS')


class CompareTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.records = self.root/'records'
        self.records.mkdir()

    def save(self, doc):
        (self.records/f"case_{doc['index']:07d}.json").write_text(json.dumps(doc), encoding='utf8')

    def build(self):
        result = compare2.build(self.root)
        self.md = (self.root/'实验进展.md').read_text(encoding='utf8')
        with (self.root/'results.csv').open(encoding='utf8', newline='') as stream:
            self.rows = list(csv.DictReader(stream))
        return result

    def test_separate_retests_and_horizons(self):
        self.assertEqual(self.build()['records'], 0)
        doc = _case(4)
        del doc['design']['horizon']
        doc['arms'][1].update(guard_skips=111, later=1, same=119, worst_delay_seconds=25200,
                              delayed_2h=1, delayed_6h=1, rmst48_hours=10+7/120)
        self.save(doc)
        self.assertEqual(self.build()['main'], 0)
        self.assertIn('|4|guard|0|119|1|0|1|1|7.0000|', self.md)
        self.save(_case(108004))
        self.save(_case(108031))
        stats = self.build()
        self.assertEqual([stats[k] for k in ('records', 'passed', 'excluded', 'jobs', 'tickets',
                                             'main', 'main_tickets', 'retests', 'cells')],
                         [3, 3, 0, 15, 1080, 2, 960, 1, 2])
        self.assertEqual(stats['paired']['guard']['guard_skips'], 0)
        self.assertEqual(stats['paired']['guard']['later'], 0)
        self.assertEqual(stats['by_horizon']['continuous']['tickets'], 840)
        self.assertEqual(stats['by_horizon']['short']['tickets'], 120)
        self.assertIn('|840|1|1|1|420.00|420.00|', self.md)
        self.assertEqual(self.build(), stats)
        self.assertEqual(len(self.rows), 15)
        self.assertEqual(self.rows[0]['sample'], 'retest')
        self.assertEqual(self.rows[-1]['horizon'], 'continuous')

    def test_ticket_endpoints_and_group_fee_reversal(self):
        doc = _case(108004)
        doc['arms'][1].update(wait_cents=2000, cost_cents=12000, cutoff_cents=0, cutoff_count=0,
                              guard_skips=7, later=3, same=116, earlier=1, worst_delay_seconds=21601,
                              delayed_2h=2, delayed_6h=1, rmst48_hours=10+36001/(3600*120))
        doc['arms'][2].update(later=1, same=119, worst_delay_seconds=7200, rmst48_hours=10+2/120)
        doc['arms'][3].update(later=1, same=119, worst_delay_seconds=21600, delayed_2h=1,
                              rmst48_hours=10+6/120)
        doc['arms'][4].update(pending=1, departed=119, within_24h=119, within_48h=119, same=119,
                              unpaired=1, rmst48_hours=10+38/120)
        self.save(doc)
        self.save(_case(108006))
        stats = self.build()
        t = stats['paired']['guard']
        self.assertEqual((t['delta_cost_cents'], t['delta_cost_ex_cutoff_cents']), (-3000, 1200))
        self.assertEqual((t['cheaper_slower'], t['cheaper_slower_ex_cutoff'], t['cheaper_worse'],
                          t['cheaper_later'], t['worst_index']), (1, 0, 1, 1, 108004))
        self.assertIn('|guard|+0|+0|+0|+0.714|-30.00|+12.00|1 / 0|1 / 0|1 / 0|1 / 0|', self.md)
        self.assertEqual(stats['paired']['residual']['unpaired'], 1)
        self.assertEqual(self.rows[1]['delayed_6h'], '1')
        self.assertEqual(self.rows[2]['delayed_2h'], '0')
        self.assertEqual(self.rows[3]['delayed_6h'], '0')
        self.assertEqual(self.rows[4]['delta_within_48h'], '-1')

    def test_lane_rounding_and_mismatched_inputs(self):
        for i,actual in [(108011,1342),(108015,1845)]:
            doc = _case(i)
            doc['tickets']=actual
            doc['design']['lane_skew']=2
            for a in doc['arms']:
                for k in ['orders','departed','within_24h','within_48h','same']:
                    a[k]=actual
            self.save(doc)
        self.save(_case(108029))
        stats=self.build()
        self.assertEqual((stats['passed'],stats['excluded'],stats['tickets'],stats['rounding_loss']),
                         (2,1,3187,5))
        self.assertEqual((self.rows[0]['planned_orders'],self.rows[0]['orders']),('1344','1342'))

    def test_exclusions_and_bad_manifest_preserves_outputs(self):
        self.save(dict(index=4, status='PARTIAL'))
        self.save(dict(index=5, status='FAILED'))
        (self.records/'case_0000006.json').write_text('{', encoding='utf8')
        for i, patch in enumerate((dict(arm='guard'), dict(mode='batch'), dict(status='FAILED'),
                                   dict(guard_skips=-1), dict(same=0), dict(cutoff_cents=5001),
                                   dict(delayed_2h=1), dict(config_hash='')), 108004):
            doc = _case(i)
            doc['arms'][2].update(patch)
            self.save(doc)
        doc = _case(108012)
        doc['arms'].pop()
        self.save(doc)
        self.save(_case(108013))
        stats = self.build()
        self.assertEqual((stats['excluded'], stats['passed'], len(self.rows)), (12, 1, 5))
        self.assertEqual(self.rows[0]['index'], '108013')
        csv_path = self.root/'results.csv'
        before = csv_path.read_bytes()
        (self.root/'manifest.json').write_text('{"arms":["guard"]}', encoding='utf8')
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(csv_path.read_bytes(), before)
