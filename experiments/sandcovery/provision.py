"""历史批次调度模板。旧授权不随项目转移，默认不允许新增实例。"""
import time
from datetime import datetime
from pathlib import Path

from collect import BASE, ARMS, cli, read, save, require, sha, shell, now

BUNDLE = 'e5c1b5488f0d378e100931d0bcdba991b3ccbd372d9f102969fb88243a530604'
RESET = '1970-01-01T00:00:00Z'  # 失效占位值。新批次须重新核准周期、规格和额度。
STUDY_BUNDLE = '6f55bdd1ba08753e8f5011a324300f4a12052bc4a7c1f8cb6c2d2a1626c3ee06'
STUDY_ARMS = ['near_start','guard','cover80','limit30','residual']
RESERVED = 3*79200*8
STUDY_PLAN = [(8,79200)]*7+[(8,25000),(2,14751)]
BUDGET = RESERVED + sum(cores*seconds for cores,seconds in STUDY_PLAN)
BUILD = """FROM python:3.11.18-slim
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1
RUN python -B -m pip install --no-cache-dir --only-binary=:all: numpy==2.2.6 pandas==2.3.3 ortools==9.8.3296 protobuf==4.25.8 openpyxl==3.1.5 absl-py==2.5.1 et_xmlfile==2.0.0 packaging==26.4 python-dateutil==4.0.0 pytz==2026.6 tzdata==2026.6 && python -B -m pip check
"""
DOCKER = ('docker run -d --network none --cap-drop ALL --security-opt no-new-privileges --read-only '
          '--tmpfs /tmp:rw,size=512m --memory 12g --cpus 7.9 -v "$PWD/source:/lab:ro" '
          '-v "$PWD/sweep_out:/out:rw" -w /lab --name la-sweep la-sim:1225 python -B -X utf8 worker.py /out/sweep ')


def timestamp(iso):
    return int(datetime.fromisoformat(iso.replace('Z','+00:00')).timestamp())


def available(offer, billing, providers, used):
    require(offer['resets_at']==RESET and not offer['month_used_up'] and offer['cap_vcpu_seconds']==7200000,
            '免费额度周期或条件发生变化')
    require(billing['credit_balance_micro_usd']==0 and billing['auto_top_up']['enabled'] is False
            and providers['data']==[], '出现可能扣费的支付途径或自有云账号，禁止新开')
    return min(offer['remaining_vcpu_seconds'],BUDGET-used)


def create(run, *, study=False):
    require(time.time() < timestamp(RESET)-3600, '实例创建计划已失效')
    bundle,arms = (STUDY_BUNDLE,STUDY_ARMS) if study else (BUNDLE,ARMS+['guard'])
    require(sha((run/'bundle.tar.gz').read_bytes())==bundle and read(run/'manifest.json')['arms']==arms,
            '实验源码包与确认版本不符')
    require(not (run/'creation_pending.json').exists(),'上次创建结果待人工核对，不重试新建')
    nodes = [read(p) for p in sorted((run/'nodes').glob('n*/node.json'))]
    used = sum(n['ttl']*n.get('cores',8) for n in nodes)
    n = len(nodes)+(4 if study else 1)
    cores = 8
    if study:
        if len(nodes)>=len(STUDY_PLAN):
            return None
        previous = run.parent/'RUN_20261225_024110_guard'
        require((previous/'PAUSE_NEW').is_file() and not (previous/'creation_pending.json').exists()
                and sum(read(p)['ttl']*8 for p in (previous/'nodes').glob('n*/node.json'))==RESERVED,
                '上一批未锁定或预留数不匹配')
        require([(x['cores'],x['ttl']) for x in nodes]==STUDY_PLAN[:len(nodes)],'实例计划不匹配')
        cores, planned = STUDY_PLAN[len(nodes)]
        used += RESERVED
    offer = cli('credentials','getOffer')
    billing = cli('billing','getBilling')
    providers = cli('credentials','listProviderCredentials')
    remain = available(offer,billing,providers,used)
    ttl = planned if study else min(79200,remain//8)
    if study:
        require(0<cores*ttl<=remain and time.time()+ttl<timestamp(RESET)-3600,'当前免费余额或剩余时间不足')
    if ttl < 1800:
        return None
    label = f'n{n:02d}'
    path = run/'nodes'/label
    intent = dict(label=label,at=now(),free_before=offer['remaining_vcpu_seconds'],reserved_by_this_batch=used,cores=cores,
                  ttl=ttl,paid_balance=0,automatic_top_up=False,own_providers=0)
    pending = run/'creation_pending.json'
    save(pending,intent)
    try:
        data = cli('sandboxes','createSandbox','--slug',f'ec2/{cores}x{cores*2}','--ttl_seconds',str(ttl),'--docker','true')
    except RuntimeError as exc:
        if any(x in str(exc).lower() for x in ('too_many_sandboxes','concurrency_limit','capacity_exceeded','no_capacity','rate_limited','insufficient_credit','quota_exceeded','limit_exceeded')):
            pending.rename(run/('rejected_'+str(time.time_ns())+'.json'))
        raise
    require(data['cost']['payer']=='vcpu_hours' and data['vcpu']==cores and data['ttl_seconds']==ttl and data['provider']=='ec2',
            '新实例的计费或规格异常，停止扩容并核对')
    # 各实例起点相距 1000 个完整正交循环。
    start = 27000*n+4
    end = start+27000
    deadline = timestamp(data['expires_at'])-min(1500,ttl//6)
    node = dict(intent,box=data['id'],expires=data['expires_at'],payer='vcpu_hours',
                args=[start,end,1,cores,deadline],phase='created',started=data['created_at'])
    save(path/'node.json',node)
    pending.rename(path/'reservation.json')
    return node


def environment(box):
    details = shell(box,"cd "+BASE+" && docker image inspect la-sim:1225 --format '{{.Id}}' && docker run --rm --network none la-sim:1225 sh -c 'python -V && python -B -m pip freeze && python -B -c \"from ortools.sat.python import cp_model; import numpy,pandas,openpyxl\"' && uname -sm")
    return dict(at=now(),image_packages=details.splitlines(),dockerfile=shell(box,'cat '+BASE+'/Dockerfile'))


def start_node(run,node,*,study=False):
    label,box = node['label'],node['box']
    path = run/'nodes'/label
    info = cli('sandboxes','getSandbox','--sandbox_id',box)
    require(info['cost']['payer']=='vcpu_hours' and info['provider']=='ec2' and info['status']=='running'
            and info['id']==box and info['expires_at']==node['expires'],'实例状态不符合预期')
    blob = (run/'bundle.tar.gz').read_bytes()
    bundle = STUDY_BUNDLE if study else BUNDLE
    require(sha(blob)==bundle,'源码包指纹不符')
    if node['phase']=='created':
        script = ("set -eu; umask 077; mkdir -p "+BASE+"; cd "+BASE+
                  "; mkdir -p build; cd build; cat > Dockerfile <<'DOCKER_EOF'\n"+BUILD+
                  "DOCKER_EOF\ncp Dockerfile ../Dockerfile; docker build -t la-sim:1225 . >build.log 2>&1 || { tail -15 build.log; exit 1; }")
        shell(box,script)
        save(path/'environment.json', environment(box))
        cli('sandboxes','uploadFile','--sandbox_id',box,'--path',BASE+'/src.tgz',payload=blob)
        node.update(phase='staged')
        save(path/'node.json',node)
    if node['phase']=='staged':
        docker = DOCKER if node.get('cores',8)==8 else DOCKER.replace('12g --cpus 7.9','2800m --cpus 1.9')
        command = (f"set -eu; cd {BASE}; echo '{bundle}  src.tgz' | sha256sum -c -; mkdir -p source sweep_out; "
                   "tar xzf src.tgz -C source; "+docker+' '.join(map(str,node['args']))+(' --study2' if study else ''))
        save(path/'launch.json',dict(at=now(),command=command))
        running = shell(box,"docker ps -a --filter name=^/la-sweep$ --format '{{.Names}}'")
        if not running:
            shell(box,command)
        node.update(phase='running')
        save(path/'node.json',node)
    return node
