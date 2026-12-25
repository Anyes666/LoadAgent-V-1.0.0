"""分组运行真实比赛引擎。每个子进程独占一份输出，保留完整可审计证据。"""
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone, timedelta
from pathlib import Path

from synthetic import generate

HERE = Path(__file__).resolve().parent
ARMS = ('near_start', 'batch', 'immediate', 'density', 'guard')
STUDY = ('near_start','guard','cover80','limit30','residual')
METRICS = 'orders departed pending dispatched_trips accepted_trips actual_placements_checked wait_cents transport_cents within_24h within_48h rmst48_hours native_decisions'.split()
TZ = timezone(timedelta(hours=8))


def stamp():
    return datetime.now(TZ).isoformat(timespec='seconds')


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save(p, value):
    p.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf8')


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def candidate(dest):
    shutil.copytree(HERE/'engine', dest)
    path = dest/'freight_selection.py'
    text = path.read_text(encoding='utf8')
    mark = "    winner, best_ids, best_placements="
    # 保留原整票底单、FIFO 和 CP-SAT 两种候选及全部复核。只新增一个方案。
    insert = """    ranked = sorted(choices, key=lambda o: (now-o['ready'] < 43200,
                    -cents(o)/len(o['hus']), o['ready'], o['id']))
    options.append(('DUE_DENSITY', fifo(base, ranked, limit, truck)))
"""
    if text.count(mark) != 1:
        raise ValueError('候选插入位置异常')
    path.write_text(text.replace(mark, insert+mark), encoding='utf8')
    return sha(path)


def guard_candidate(dest, arm='guard'):
    """若同线已有可行车的试装票与新车重叠，延后一次采购，下一次决策重新判断。"""
    shutil.copytree(HERE/'engine', dest)
    path = dest/'shared_sim.py'
    src = path.read_text(encoding='utf8')
    mark = "            v.update(status='CALLED',cycle=v['cycle']+1,called=self.t,arrived=None,trip_id=None)"
    insert = """            if self.unlimited:
                shared = next(((old['id'], sorted(set(ids).intersection(candidate_ids)))
                               for _,old,ids,_plan in offers
                               if old['status'] in ('YARD','CALLED') and not set(ids).isdisjoint(candidate_ids)), None)
                if shared:
                    with (self.out/'guard.jsonl').open('a',encoding='utf8') as stream:
                        print(json.dumps(dict(t=self.t,route=route,existing=shared[0],overlap=shared[1])),file=stream)
                    continue
"""
    if arm not in STUDY[1:]:
        raise ValueError('未识别的叫车对照')
    if arm != 'guard':
        insert = """            if self.unlimited:
                mode = %r
                proposed = set(candidate_ids)
                oldest_id = self.rank(route)[0][1]
                for _,old,ids,_plan in offers:
                    if old['status'] not in ('YARD','CALLED'):
                        continue
                    old_ids = set(ids)
                    overlap = proposed & old_ids
                    if not overlap:
                        continue
                    if mode=='cover80' and 5*len(overlap)<4*len(proposed):
                        continue
                    if mode=='residual':
                        if old['status']!='CALLED' or oldest_id not in old_ids:
                            continue
                        if len(ids)<24 and len(_plan)<36:
                            continue
                        rest = [r for r in ready if r['id'] not in old_ids]
                        if any(econ_gate(rest,route,self.t,truck=truck,lead=RESP) for truck in TRUCKS.values()):
                            continue
                    if mode in ('limit30','residual'):
                        if not hasattr(self,'first_hold'):
                            self.first_hold = {}
                        at = self.first_hold.setdefault((route,oldest_id),self.t)
                        if self.t-at>=RESP:
                            continue
                    with (self.out/'guard.jsonl').open('a',encoding='utf8') as stream:
                        print(json.dumps(dict(t=self.t,route=route,existing=old['id'],status=old['status'],
                             overlap=sorted(overlap),candidate=len(proposed),oldest=oldest_id,mode=mode)),file=stream)
                    break
                else:
                    old = None
                if old is not None:
                    continue
""" % arm
    if src.count(mark) != 1:
        raise ValueError('防重复叫车插入位置异常')
    path.write_bytes(src.replace(mark,insert+mark).encode('utf8'))
    return sha(path)


def events(path):
    with path.open(encoding='utf8') as src:
        for line in src:
            yield json.loads(line)


def execute(folder, arm, trial, deadline):
    path = folder/arm
    path.mkdir()
    world = path/'world'
    src = folder/'orders.json'
    start = time.monotonic()
    mode = arm if arm in ('batch','immediate') else 'near_start'
    eng = trial.parent/arm if arm in STUDY[1:] else trial if arm=='density' else HERE/'engine'
    row = dict(arm=arm, mode=mode, started=stamp(), status='FAILED', exit_code=None,
               selector_sha=sha(eng/'freight_selection.py'), commands=[])
    try:
        for step, exe, args in [
            ('solve',eng/'shared_sim.py',['--orders',src,'--native-root',HERE/'native','--scenario',
              'UNLIMITED_SOCIAL','--call-mode',mode,'--strategy','S1','--out',world]),
            ('audit',HERE/'engine/independent_check.py',['--world',world,'--orders',src,'--report',path/'check.json'])]:
            row['stage'] = step
            cmd = [sys.executable,'-B','-X','utf8',str(exe),*map(str,args)]
            row['commands'].append(dict(cwd=str(exe.parent),argv=cmd))
            with (path/(step+'.log')).open('wb') as log:
                left = deadline-time.time()
                if left <= 0:
                    raise TimeoutError('已到回收截止时间')
                rc = subprocess.run(cmd, cwd=exe.parent, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=min(1200,left)).returncode
                row['exit_code'] = rc
                if rc:
                    raise RuntimeError(step+' exit '+str(rc))
        conf = read(world/'config.json')
        check = read(path/'check.json')
        if not (check['status']=='PASS' and check['input_sha256']==sha(src)==conf['order_sha256']
                and check['common_call_mode']==mode and conf['strategy_identity']=='S1_BATCH_V2'
                and conf['dispatch_rule']=='ECONOMIC_20H_V1' and conf['scenario']=='UNLIMITED_SOCIAL'
                and check['departed']+check['pending']==check['orders']==len(read(src))):
            raise ValueError('验收、语义或输入身份不一致')
        row.update({k:check[k] for k in METRICS})
        row['config_hash'] = sha(world/'config.json')
        row['guard_skips'] = sum(1 for _ in events(world/'guard.jsonl')) if (world/'guard.jsonl').exists() else 0
        row['gates'] = dict(Counter(e['reason'] for e in events(world/'financial.jsonl')))
        row['selectors'] = dict(Counter(e['selector'] for e in events(world/'topups.jsonl')))
        row['calls'] = check['call_reasons']
        row['cost_cents'] = check['transport_cents']+check['wait_cents']
        row['order_outcomes'] = sha(world/'orders.csv')
        row.update(status='PASS',stage='done')
    except Exception as exc:
        row['error'] = str(exc)[:300]
        (path/'failure.log').write_text(traceback.format_exc(), encoding='utf8')
    row.update(seconds=round(time.monotonic()-start,3), ended=stamp())
    save(path/'summary.json',row)
    return row


def run_case(index, out, trial, deadline, arms=ARMS):
    name = f'case_{index:07d}'
    final = out/(name+'.tgz')
    if final.exists():
        raise FileExistsError(final)
    with tempfile.TemporaryDirectory(dir=out,prefix='work_') as temp:
        work = Path(temp)
        doc = dict(index=index, started=stamp(), python=sys.version, platform=platform.platform(),
                   arms=[], status='PARTIAL', source='synthetic')
        try:
            rows, meta = generate(index, study=arms==STUDY)
            save(work/'orders.json',rows)
            doc.update(design=meta, sha256=sha(work/'orders.json'), tickets=len(rows),
                       units=sum(len(o['hus']) for o in rows))
            for arm in arms:
                if time.time() >= deadline:
                    break
                doc['arms'].append(execute(work,arm,trial,deadline))
            if len(doc['arms'])==len(arms):
                doc['status'] = 'PASS' if all(a['status']=='PASS' for a in doc['arms']) else 'FAILED'
        except Exception:
            (work/'failure.log').write_text(traceback.format_exc(), encoding='utf8')
            doc['status'] = 'FAILED'
        doc['ended'] = stamp()
        save(work/'summary.json',doc)
        tmp = out/(name+'.tmp')
        with tarfile.open(tmp,'w:gz',compresslevel=3) as tar:
            tar.add(work,arcname=name)
        tmp.rename(final)
        rec = dict(index=index, status=doc['status'], sha256=sha(final), bytes=final.stat().st_size,
                   tickets=doc.get('tickets'), ended=doc['ended'], arms=len(doc['arms']))
        return rec


def main(argv):
    study = argv[-1]=='--study2'
    if study:
        argv = argv[:-1]
    arms = STUDY if study else ARMS
    out = Path(argv[0]).resolve()
    start,stop,stride,workers,deadline = map(int,argv[1:])
    if not (0<=start<stop and 1<=workers<=8 and stride>=1 and time.time()<deadline):
        raise ValueError('批次参数错误')
    out.mkdir(exist_ok=False)
    trial = out/'trial'
    info = dict(started=stamp(), args=argv, trial_sha=None if study else candidate(trial), guard_sha=guard_candidate(out/'guard'), arms=arms,
                status='RUNNING', done=0, failed=0)
    if study:
        info['engine_sha'] = {'near_start':sha(HERE/'engine/shared_sim.py'), 'guard':info['guard_sha']}
        for arm in STUDY[2:]:
            info['engine_sha'][arm] = guard_candidate(out/arm,arm)
    save(out/'run.json',info)
    todo = iter(range(start,stop,stride))
    recent = []
    with ThreadPoolExecutor(max_workers=workers) as pool, (out/'index.jsonl').open('x',encoding='utf8') as journal:
        pending = {}
        reason = None
        while True:
            while not reason and len(pending)<workers:
                if (out/'STOP').exists() or time.time()>=deadline-90:
                    reason = 'stop_or_deadline'
                elif shutil.disk_usage(out).free < 5*2**30:
                    reason = 'disk_guard'
                elif len(recent)>=8 and sum(recent[-16:])>=max(4,len(recent[-16:])*.25):
                    reason = 'failure_guard'
                else:
                    i = next(todo,None)
                    if i is None:
                        reason = 'range_complete'
                    else:
                        pending[pool.submit(run_case,i,out,trial,deadline,arms)] = i
            if not pending:
                break
            for job in wait(pending,return_when=FIRST_COMPLETED).done:
                i = pending.pop(job)
                try:
                    result = job.result()
                except Exception:
                    (out/f'fatal_{i}.log').write_text(traceback.format_exc(),encoding='utf8')
                    result = dict(index=i,status='FAILED',ended=stamp())
                    reason = 'worker_error'
                recent.append(result['status']!='PASS')
                info['done'] += 1
                info['failed'] += int(recent[-1])
                print(json.dumps(result),file=journal,flush=True)
                print(i, result['status'],stamp(),flush=True)
    info.update(ended=stamp(), reason=reason, status='SUCCESS' if reason=='range_complete' and not info['failed'] else 'PARTIAL')
    save(out/'run.json',info)
    return int(info['status']!='SUCCESS')


if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
