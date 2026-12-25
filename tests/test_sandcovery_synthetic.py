"""合成订单契约、分层设计和经营门槛的离线验证。"""
import json
import sys
import unittest
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import combinations
from types import SimpleNamespace
from unittest.mock import patch

from experiments.sandcovery.synthetic import DAY, LANES, PACKS, QUOTE, generate, validate
from warehouse_execution.competition_docks.economic_20h.fleet import QUOTES
from workbench.competition import input as contract


class SyntheticTest(unittest.TestCase):
    def test_round_trip_through_real_workbook_parser(self):
        rows, metadata = generate(2)
        package = {code: label for label, code in contract.PACKAGING.items()}
        origin = datetime(2026, 1, 1, tzinfo=contract.TZ)
        values = [contract.FIELDS]
        for row in rows:
            for h in row['hus']:
                values.append([row['id'], h['id'], package[h['packaging_kind']],
                               *(round(h[k]*100) for k in ('l', 'w', 'h')), h['kg'], h['pieces'],
                               '是' if h['fragile'] else '否', '是' if h['can_stack'] else '否',
                               h['max_top_load_kg'], h['unload_seq'], row['route'],
                               origin + timedelta(seconds=row['open']),
                               origin + timedelta(seconds=row['ready']), row['revenue'],
                               '构造示例', '普货', '长方体'])
        # 不启动工作台，替换与订单转换无关的时间戳及文件来源服务。
        backend = SimpleNamespace(now=origin.isoformat, source_info=lambda sha: {})
        with patch.dict(sys.modules, backend=backend):
            plan = contract.parse_workbook(b'synthetic', 'synthetic.xlsx',
                                           {contract.SHEET: SimpleNamespace(values=values)})
        self.assertEqual(contract.orders(None, plan), (rows, int(origin.timestamp())))
        self.assertEqual(generate(2), (rows, metadata))
        self.assertIsNone(validate(json.loads(json.dumps(rows, allow_nan=False))))
        self.assertEqual(metadata, json.loads(json.dumps(metadata, allow_nan=False)))

    def test_quick_cases(self):
        self.assertEqual(QUOTE, {route: prices['6.8米'] for route, prices in QUOTES.items()})
        for index, margin in enumerate((300000, 299999, 300001, -1)):
            rows, p = generate(index)
            self.assertTrue(60 <= len(rows) <= 110)
            self.assertEqual({r['route'] for r in rows}, set(contract.LANES))
            probe = [r for r in rows if r['route'] == LANES[0]]
            self.assertEqual(len(probe), 10)
            self.assertEqual({r['ready'] for r in probe}, {3600})
            self.assertEqual(sum(r['kg'] for r in probe), 8500)
            cents = sum(int(Decimal(str(r['revenue']))*100) for r in probe)
            self.assertEqual(cents, p['probe_cents'])
            self.assertEqual(cents - QUOTE[LANES[0]], margin)
            units = [h for r in rows for h in r['hus']]
            self.assertTrue(any(len(r['hus']) > 1 for r in rows))
            self.assertTrue(any(h['can_stack'] for h in units))
            self.assertTrue(any(h['fragile'] for h in units))
            self.assertGreater(len({h['unload_seq'] for h in units}), 1)
            self.assertEqual({h['packaging_kind'] for h in units}, set(PACKS))

    def test_balanced_design_and_replicates(self):
        observations = []
        for index in range(4, 31):
            rows, p = generate(index)
            self.assertTrue(120 <= len(rows) == p['tickets'] <= 750)
            self.assertEqual({r['ready']//DAY for r in rows}, set(range(p['days'])))
            observations.append(p)
        factors = ('tickets', 'days', 'mix', 'arrival', 'lane_skew', 'price',
                   'stops', 'multi', 'pressure')
        for left, right in combinations(factors, 2):
            counts = Counter((p[left], p[right]) for p in observations)
            self.assertEqual(sorted(counts.values()), [3]*9, (left, right))
        repeat = generate(31)[1]
        self.assertEqual(repeat['profile'], observations[0]['profile'])
        self.assertNotEqual(repeat['seed'], observations[0]['seed'])
        self.assertEqual([repeat[k] for k in factors], [observations[0][k] for k in factors])

    def test_invalid_index_and_mutations(self):
        for index in (-1, 1.1, True, '1'):
            with self.assertRaises(ValueError):
                generate(index)
        rows, _ = generate(1)
        for change in (
            {'kg': True}, {'m3': 0}, {'revenue': .001}, {'revenue': float('nan')},
            {'pieces': 1.5}, {'route': '未定义'}, {'hu_rule': 'v1'}, {'hus': []},
            {'ready': 21*DAY}, {'open': rows[0]['ready']+1}, {'id': rows[1]['id']},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate([{**rows[0], **change}, *rows[1:]])
        for change in (
            {'id': rows[0]['hus'][0]['id']}, {'kg': float('inf')}, {'l': -1},
            {'dimension_source': '实测'}, {'shape': 'other'}, {'category': 'other'},
            {'can_stack': True, 'fragile': True, 'max_top_load_kg': 12},
            {'can_stack': False, 'max_top_load_kg': 1}, {'can_stack': 1},
            {'pieces': False}, {'unload_seq': 99}, {'packaging_kind': 'other'},
        ):
            mutated = deepcopy(rows)
            next(r for r in mutated if len(r['hus']) > 1)['hus'][1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(mutated)
        for invalid in ([], rows[::-1], [r for r in rows if r['route'] != LANES[0]]):
            with self.assertRaises(ValueError):
                validate(invalid)
