"""离线参考组与云端默认禁用开关。所有外部调用均用桩替代。"""
import csv
import os
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

HOME = Path(__file__).resolve().parents[1]/'experiments/sandcovery'
with patch.object(sys, 'path', [str(HOME), *sys.path]):
    import collect
    import offline
    import provision


class OfflineTest(unittest.TestCase):
    def test_cloud_disabled_without_opt_in(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(collect.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, '默认关闭'):
                collect.cli('test')
            with self.assertRaisesRegex(ValueError, '计划已失效'):
                provision.create(Path('.'))
            run.assert_not_called()

    def test_reference_input(self):
        ref = collect.read(offline.REFERENCE)
        with patch('builtins.print'):
            offline.verify_input(ref)
        with self.assertRaisesRegex(ValueError, '指纹'):
            offline.verify_input({**ref, 'data_hash': '0'*64})

    def test_compare_each_arm_and_detect_mismatch(self):
        ref = collect.read(offline.REFERENCE)
        rows = [dict(index=ref['index'], arm=arm, data_hash=ref['data_hash'], **data)
                for arm, data in ref['arms'].items()]
        with TemporaryDirectory() as root, patch('builtins.print'):
            path = Path(root)/'results.csv'
            with path.open('w', encoding='utf8', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            offline.verify_results(path, ref)
            ref['arms']['guard']['delayed_6h'] += 1
            with self.assertRaisesRegex(ValueError, 'guard delayed_6h'):
                offline.verify_results(path, ref)
