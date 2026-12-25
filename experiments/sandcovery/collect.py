"""只读回收已结案的压缩包。用外层索引、输入和独立校验器提供的文件指纹做复验。"""
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = '/tmp/la_sc_1225'
TZ = timezone(timedelta(hours=8))
ARMS = ['near_start','batch','immediate','density']


def now():
    return datetime.now(TZ).isoformat(timespec='seconds')


def save(path,value):
    path.parent.mkdir(exist_ok=True,parents=True)
    tmp = path.with_suffix('.new')
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def cli(*args, payload=None, binary=False, timeout=180):
    # 团队副本离线优先，所有云端动作共用此入口。仅设置 CLI 路径不能启用。
    require(os.environ.get('LA_SC_ALLOW_CLOUD') == '1', '云端操作默认关闭，请先核对授权和预算')
    # 不读取或复制本机凭据。CI 模式在未登录时失败，不创建试用组织。
    env = dict(os.environ, CI='1')
    if any(env.get(k) for k in ('SANDCOVERY_API_KEY','SANDCOVERY_BASE_URL')):
        raise ValueError('仅支持已确认的官方 CLI 登录与默认站点')
    exe = os.environ['LA_SC_CLI']
    r = subprocess.run(['node',exe,*args],input=payload or b'',capture_output=True,env=env,timeout=timeout)
    if r.returncode:
        msg = r.stderr.decode('utf8','replace')
        msg = re.sub(r'https?://\S+|[A-Za-z0-9_-]{28,}', '[redacted]',msg)
        raise RuntimeError(' '.join(args[:2])+' '+msg[:350])
    return r.stdout if binary else json.loads(r.stdout)


def shell(box,command):
    x = cli('sandboxes','execSandbox','--sandbox_id',box,'--command',command)
    if x['exit_code'] != 0:
        raise RuntimeError('远程命令失败 '+str(x['exit_code'])+' '+x['stderr'][-320:]+' '+x['stdout'][-250:])
    return x['stdout'].strip()


def download(box,path):
    return cli('sandboxes','downloadFile','--sandbox_id',box,'--path',path,binary=True)


def inspect(data,entry,trial_sha,base_sha,guard_sha=None,engine_sha=None,sources=None,engine_map=None):
    i = entry['index']
    require(len(data)==entry['bytes'] and sha(data)==entry['sha256'],f'云端索引与本地数据不一致 {i}')
    prefix = f'case_{i:07d}/'
    with tarfile.open(fileobj=io.BytesIO(data),mode='r|gz') as tf:
        files, docs = {}, {}
        for item in tf:
            if item.isdir():
                continue
            require(item.isfile() and item.name.startswith(prefix) and '..' not in item.name, '压缩包路径异常')
            k = item.name[len(prefix):]
            require(k not in files, '压缩包重复路径')
            blob = tf.extractfile(item).read()
            files[k] = sha(blob)
            if k.endswith('/world/costs.csv'):
                costs = csv.DictReader(io.StringIO(blob.decode('utf-8-sig')))
                docs[k] = [int(row['amount_cents']) for row in costs if row['component']=='VEHICLE_WAIT_AT_CUTOFF']
            if k.endswith('/world/orders.csv'):
                orders = csv.DictReader(io.StringIO(blob.decode('utf-8-sig')))
                docs[k] = {r['id']:int(r['depart']) if r['depart'] else None for r in orders}
            if k=='summary.json' or k.endswith('/check.json') or k.endswith('/world/config.json'):
                docs[k] = json.loads(blob)
    doc = docs['summary.json']
    require(doc['index']==i and doc['status']==entry['status'],f'组号或状态不一致 {i}')
    if doc['status']=='PASS':
        arms = list(engine_map) if engine_map else ARMS+(['guard'] if guard_sha else [])
        require([a['arm'] for a in doc['arms']]==arms and doc['sha256']==files['orders.json'],'对照组或订单指纹不一致')
        for a in doc['arms']:
            arm = a['arm']
            check = docs[arm+'/check.json']
            tail = docs[arm+'/world/costs.csv']
            a.update(cutoff_cents=sum(tail),cutoff_count=len(tail))
            cfg = docs[arm+'/world/config.json']
            if sources:
                require(cfg['batch_pack_sha256']==sources['engine/batch_pack.py']['effective']
                        and cfg['policy_sha256']==check['native_source_id']==sources['engine/s1_policy.py']['effective']
                        and check['validator_sha256']==sources['engine/independent_check.py']['effective'], '引擎身份异常')
            baseline = docs['near_start/world/orders.csv']
            test = docs[arm+'/world/orders.csv']
            require(len(test)==doc['tickets'] and test.keys()==baseline.keys(), '配对订单出现遗漏')
            gaps = [t-baseline[k] for k,t in test.items() if t is not None and baseline[k] is not None]
            a.update(earlier=sum(g<0 for g in gaps),later=sum(g>0 for g in gaps),
                     delayed_2h=sum(g>7200 for g in gaps),delayed_6h=sum(g>21600 for g in gaps),
                     same=sum(g==0 for g in gaps),unpaired=len(test)-len(gaps),
                     worst_delay_seconds=max([0]+gaps))
            require(check['status']==a['status']=='PASS' and check['input_sha256']==cfg['order_sha256']==doc['sha256']
                    and cfg['call_mode']==('near_start' if engine_map or arm in ('density','guard') else arm)
                    and (not engine_sha or cfg['engine_sha256']==(engine_map[arm] if engine_map else guard_sha if arm=='guard' else engine_sha))
                    and cfg['dispatch_rule']=='ECONOMIC_20H_V1' and cfg['scenario']=='UNLIMITED_SOCIAL'
                    and cfg['strategy_identity']=='S1_BATCH_V2'
                    and a['selector_sha']==(trial_sha if arm=='density' else base_sha)
                    and a['config_hash']==files[arm+'/world/config.json'],f'配置不符 {i} {arm}')
            for key in 'orders departed pending within_24h within_48h actual_placements_checked dispatched_trips transport_cents wait_cents rmst48_hours'.split():
                require(a[key]==check[key],f'指标不符 {i} {arm} {key}')
            require(a['orders']==doc['tickets']==a['departed']+a['pending']
                    and a['cost_cents']==a['transport_cents']+a['wait_cents'],'账目不一致')
            for name,expected in check['world_files_sha256'].items():
                require(expected==files[arm+'/world/'+name],f'证据文件指纹错误 {name}')
    return doc


def ingest(run, data, entry, trial_sha, label, guard_sha=None):
    name = f"case_{entry['index']:07d}"
    sources = read(run/'sources.json')
    base_sha = sources['engine/freight_selection.py']['effective']
    engine_sha = sources['engine/shared_sim.py']['effective']
    manifest = read(run/'manifest.json')
    engine_map = manifest.get('engine_sha')
    require((trial_sha is None if engine_map else trial_sha=='a60aee6280a1b718b11f9912e150f342fa036e31cf63b374405e91a174e1b782')
            and guard_sha==('debb591dbf055e9a79eedffe618ba2b12f4f27d6b566651de02b1fed43ec4c97'
            if 'guard' in manifest.get('arms',[]) else None),'试验分支源码不符合冻结版本')
    doc = inspect(data,entry,trial_sha,base_sha,guard_sha,engine_sha,sources,engine_map)
    file = run/'raw'/(name+'.tgz')
    file.parent.mkdir(exist_ok=True)
    if not file.exists():
        temp = file.with_suffix('.part')
        temp.write_bytes(data)
        temp.rename(file)
    require(sha(file.read_bytes())==entry['sha256'],'已有包指纹冲突')
    doc.update(archive_sha256=entry['sha256'], archive='raw/'+file.name, node=label)
    save(run/'records'/(name+'.json'),doc)


def collect(run,node):
    label = node['label']
    box = node['box']
    path = BASE+'/sweep_out/sweep'
    status = json.loads(download(box,path+'/run.json'))
    require(status['args'][1:]==list(map(str,node['args'])),'实例任务身份不匹配')
    manifest = read(run/'manifest.json')
    if manifest.get('engine_sha'):
        require(status['engine_sha']==manifest['engine_sha'] and status['arms']==manifest['arms']
                and status['trial_sha'] is None,'云端实验与本地预登记的对照组不一致')
    index = download(box,path+'/index.jsonl')
    entries = [json.loads(line) for line in index.splitlines() if line]
    require(len({e['index'] for e in entries})==len(entries),'索引重复')
    if status['status']!='RUNNING':
        require(status['done']==len(entries),'已结束的任务缺少索引')
    cache = run/'nodes'/label
    cache.mkdir(exist_ok=True,parents=True)
    (cache/'index.jsonl').write_bytes(index)
    save(cache/'run.json',status)
    todo, gaps = {}, []
    for e in entries:
        i = e['index']
        require(type(i)==int and node['args'][0]<=i<node['args'][1],'异常索引')
        if 'sha256' not in e or 'bytes' not in e:
            gaps.append(i)
            if not (cache/f'fatal_{i}.log').exists():
                try:
                    (cache/f'fatal_{i}.log').write_bytes(download(box,path+f'/fatal_{i}.log'))
                except Exception:
                    pass
            continue
        if not (run/'records'/f'case_{i:07d}.json').exists():
            todo[i] = e
    count = len(todo)
    while todo:
        part, size = [], 0
        for i,e in todo.items():
            if part and (size+e['bytes']>15*2**20 or len(part)>=48):
                break
            part.append(i)
            size += e['bytes']
        require(shutil.disk_usage(run).free>size+8*2**30,'本机空间不足')
        # 不在远端清理用户文件，只更新本工具专有的临时传输包。
        names = ' '.join(f'case_{i:07d}.tgz' for i in part)
        digest = shell(box,f'cd {path} && tar cf ../transfer.tar {names} && sha256sum ../transfer.tar').split()[0]
        outer = download(box,BASE+'/sweep_out/transfer.tar')
        require(sha(outer)==digest,'传输包指纹不符')
        with tarfile.open(fileobj=io.BytesIO(outer),mode='r:') as tar:
            for i in part:
                payload = tar.extractfile(f'case_{i:07d}.tgz').read()
                ingest(run,payload,todo.pop(i),status['trial_sha'],label,status.get('guard_sha'))
    return dict(at=now(),label=label,received=count,total=len(entries)-len(gaps),gaps=gaps,failed=sum(e['status']!='PASS' for e in entries),
                status=status['status'],reason=status.get('reason'))
