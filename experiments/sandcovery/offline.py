"""在独立目录重放一个已核验的合成场景。无云端操作，不接触业务库。"""
import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import collect
import compare2
import freeze
import synthetic


REFERENCE = freeze.ROOT/'tests/fixtures/sandcovery/108040.json'


def verify_input(expected):
    rows, design = synthetic.generate(expected['index'], study=True)
    digest = collect.sha(json.dumps(rows, ensure_ascii=False, allow_nan=False).encode('utf8'))
    collect.require(digest == expected['data_hash'] and design['seed'] == expected['seed']
                    and len(rows) == expected['orders']
                    and sum(len(row['hus']) for row in rows) == expected['units'],
                    '样本订单、随机种子或输入指纹与参考组不符')
    print(f"index={design['index']} seed={design['seed']} orders={len(rows)} sha256={digest}", flush=True)


def verify_results(path, expected):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    collect.require([r['arm'] for r in rows] == list(compare2.ARMS), '缺失策略或策略顺序不符')
    for row in rows:
        arm = row['arm']
        collect.require(row['data_hash'] == expected['data_hash'] and int(row['index']) == expected['index'],
                        arm + ' 输入与参考组不符')
        for key, reference in expected['arms'][arm].items():
            collect.require(int(row[key]) == reference,
                            f'{arm} {key} 实际值 {row[key]}，参考值 {reference}')
        print(arm, 'PASS', 'delta_cost_ex_cutoff_cents=' + row['delta_cost_ex_cutoff_cents'],
              'delayed_6h=' + row['delayed_6h'])


def replay(folder, expected):
    files, sources = freeze.sources()
    lab = folder/'lab'
    for key, data in files.items():
        dest = lab/key
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    collect.save(folder/'sources.json', sources)
    index = expected['index']
    out = folder/'out'
    cmd = [sys.executable, '-B', '-X', 'utf8', 'worker.py', str(out), str(index), str(index + 1),
           '1', '1', str(int(time.time()) + 1200), '--study2']
    env = dict(os.environ, PYTHONHASHSEED='0', OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1',
               MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1', PYTHONDONTWRITEBYTECODE='1')
    subprocess.run(cmd, cwd=lab, check=True, env=env)
    status = collect.read(out/'run.json')
    entry = collect.read(out/'index.jsonl')
    collect.require(status['arms'] == list(compare2.ARMS) and status['done'] == 1
                    and status['status'] == 'SUCCESS' and entry['index'] == index
                    and entry['status'] == 'PASS', '本地回放未完整通过')
    hashes = status['engine_sha']
    collect.require(hashes['near_start'] == sources['engine/shared_sim.py']['effective'], '基线源码不符')
    data = (out/f'case_{index:07d}.tgz').read_bytes()
    doc = collect.inspect(data, entry, None, sources['engine/freight_selection.py']['effective'],
                          status['guard_sha'], hashes['near_start'], sources, hashes)
    collect.save(folder/'records'/f'case_{index:07d}.json', doc)
    stats = compare2.build(folder)
    collect.require(stats['passed'] == 1 and stats['jobs'] == 5, '五臂配对汇总失败')
    verify_results(folder/'results.csv', expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--input-only', action='store_true', help='只生成订单并比对输入指纹，无第三方依赖')
    mode.add_argument('--out', type=Path, help='保留本地证据，须指定尚不存在的目录')
    args = parser.parse_args()
    expected = collect.read(REFERENCE)
    verify_input(expected)
    if args.input_only:
        return
    if args.out:
        folder = args.out.resolve()
        folder.mkdir(parents=True, exist_ok=False)
        replay(folder, expected)
    else:
        with tempfile.TemporaryDirectory(prefix='la_') as tmp:
            replay(Path(tmp), expected)


if __name__ == '__main__':
    main()
