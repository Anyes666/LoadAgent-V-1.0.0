"""只打包实际使用的比赛算法，不读取任何订单、数据库或私有映射。"""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
from datetime import datetime, timezone, timedelta

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DOCK = ROOT/'warehouse_execution/competition_docks'
SNAP = Path('snapshots/S1_CROSS_DAY_V1')
NATIVE = ROOT/'engines/competition/RUN_20261118_4L02/scratch/native'/SNAP
TZ = timezone(timedelta(hours=8))
FILES = 'batch_pack constraints economic_check fleet freight_selection loading_sequence pricing_gate s1_policy shared_sim'
SUB = ['__init__', 'loadagent/__init__'] + ['loadagent/domain/'+f for f in
      '__init__ cargo_geometry packing/__init__ packing/collision packing/input_validation packing/loading_sequence rules/__init__ rules/rule_engine rules/rule_confirm rules/unload_geometry'.split()]


def git(*cmd):
    return subprocess.check_output(['git', *cmd], cwd=ROOT, encoding='utf8').strip()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(p, obj):
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf8')


def sources():
    pairs = [(DOCK/'economic_20h'/(f+'.py'), 'engine/'+f+'.py') for f in FILES.split()]
    pairs.append((DOCK/'independent_check.py', 'engine/independent_check.py'))
    pairs += [(NATIVE/'src'/(f+'.py'), 'native/'+SNAP.as_posix()+'/src/'+f+'.py') for f in SUB]
    assert len(pairs) == 22
    if git('status', '--porcelain', '--', *[p.relative_to(ROOT).as_posix() for p, _ in pairs]):
        raise ValueError('比赛引擎已偏离已检查版本，请先核查差异')
    pairs += [(HERE/f, f) for f in ('synthetic.py', 'worker.py')]
    files, origins = {}, {}
    for path, dest in pairs:
        original = path.read_bytes()
        src = original.decode('utf-8-sig')
        if dest == 'engine/pricing_gate.py':
            # 旧的单车型报价不参与本试验。移除历史常量，若意外转入旧分支则显式报错。
            src, n = re.subn(r'(?m)^# July .*?\nPRICES = .*$', 'PRICES = {}', src)
            if n != 1:
                raise ValueError('旧版报价清理失败')
        if re.search(r'(?i)-----BEGIN .{0,18}PRIVATE KEY|(?:password|api_key|token)\s*=\s*["\x27][^\x27"\n]{6,}|AKIA[A-Z0-9]{16}|[A-Za-z]:\\Users\\|\b1[3-9]\d{9}\b|@(?:gmail|qq)\.com', src):
            raise ValueError('疑似敏感内容，停止打包 '+dest)
        compile(src, dest, 'exec')
        files[dest] = src.encode('utf8')
        origins[dest] = dict(source=path.relative_to(ROOT).as_posix(), original=digest(original),
                             effective=digest(files[dest]))
    return files, origins


def freeze(label):
    files, origins = sources()
    now = datetime.now(TZ)
    run = ROOT/'artifacts/sandcovery'/('RUN_'+now.strftime('%Y%m%d_%H%M%S')+'_'+label)
    run.mkdir(exist_ok=False, parents=True)
    with tarfile.open(run/'bundle.tar.gz', 'w:gz') as tar:
        for key, data in sorted(files.items()):
            item = tarfile.TarInfo(key)
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    save(run/'sources.json', origins)
    (run/'local').mkdir()
    for script in HERE.glob('*.py'):
        (run/'local'/script.name).write_bytes(script.read_bytes())
    manifest = dict(run_id=run.name, started_at=now.isoformat(), ended_at=None, mode='isolated synthetic CPU simulation',
                    git_commit=git('rev-parse', 'HEAD'), git_dirty=bool(git('status','--porcelain')),
                    source_hash=digest((run/'bundle.tar.gz').read_bytes()), source_index='sources.json',
                    data_hash='每组 orders.json 的 SHA-256 见回收包 summary.json 和 results.csv',
                    config_hash='每组 world/config.json 的 SHA-256 见各臂 summary.json',
                    algorithm_version='S1_BATCH_V2 / ECONOMIC_20H_V1 / UNLIMITED_SOCIAL',
                    random_seed='202612240000 + index，CP-SAT seed 0，单线程，确定性时间上限 0.15',
                    command='在解包目录 python -B -X utf8 worker.py OUT START STOP STRIDE WORKERS UNIX_DEADLINE',
                    environment='见各实例环境文件及各组 summary.json', status='PARTIAL', stage='prepared',
                    exit_code=None, missing='正在运行或等待回收，完整四臂才纳入比较')
    save(run/'manifest.json', manifest)
    print(run.relative_to(ROOT).as_posix())


if __name__ == '__main__':
    import sys
    freeze(sys.argv[1])
