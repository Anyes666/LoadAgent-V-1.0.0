"""本机有限批次管理。仅从对应的本机冻结目录运行，禁止用业务数据替换输入。"""
import argparse
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import report
from collect import collect, now, read, require, save, sha, shell
from provision import BUDGET, BUNDLE, RESET, create, start_node, timestamp

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] if HERE.parent.name=='experiments' else HERE.parents[3]
ART = ROOT/'artifacts/sandcovery'
SWEEP = ART/'RUN_20261225_023742_sweep'
GUARD = ART/'RUN_20261225_024110_guard'
MAX_LIVE = 4
# 仅限当前免费额度，早于下一次重置停止。保留至少 10 GiB 本地空间。
UNTIL = timestamp(RESET)-86400


def log(event,**values):
    row = dict(at=now(),event=event,**values)
    with (GUARD/'campaign.jsonl').open('a',encoding='utf8') as out:
        print(json.dumps(row,ensure_ascii=False),file=out,flush=True)
    print(row,flush=True)


def all_nodes():
    return [(root, read(path)) for root in (SWEEP,GUARD) for path in sorted((root/'nodes').glob('n*/node.json'))]


def update(node_pair):
    root,n = node_pair
    label = n['label']
    folder = root/'nodes'/label
    old = read(folder/'sync.json') if (folder/'sync.json').exists() else {}
    if old.get('closed'):
        return old
    try:
        if time.time()>=timestamp(n['expires']):
            return dict(label=label,at=now(),closed=True,status='EXPIRED_UNVERIFIED',
                        total=old.get('total',0),error='实例已过期，未能核实最后一次回收')
        if n.get('phase','running')!='running':
            start_node(root,n)
        result = collect(root,n)
        if result['status']=='RUNNING' and time.time()>n['args'][-1]+120:
            state = shell(n['box'],"docker inspect la-sweep --format '{{.State.Status}}'")
            if state=='exited':
                result.update(status='PARTIAL',reason='worker_error',error='进程已退出但缺少结束记录')
        if result['status']!='RUNNING':
            result['closed']=True
            result['log_tail']=shell(n['box'],'docker logs --tail 10 la-sweep')
            result['exit_code']=int(shell(n['box'],"docker inspect la-sweep --format '{{.State.ExitCode}}'"))
        result['errors']=0
        return result
    except Exception as e:
        return dict(label=label,at=now(),status='RETRY',error=str(e)[:420],
                    total=old.get('total',0),errors=old.get('errors',0)+1)


def summarize(root,results):
    m = read(root/'manifest.json')
    stats = report.build(root)
    states = [s for s in results if (root/'nodes'/s['label']).exists()]
    final = states and all(s.get('closed') for s in states)
    if root==GUARD and sum(read(p)['ttl']*8 for p in (root/'nodes').glob('*/node.json')) < BUDGET-14400:
        final = False
    m.update(progress_at=now(), local_verified=stats, results='results.csv, 实验进展.md, records/, raw/, nodes/',
             stage='finished' if final else 'rolling', nodes=states,
             missing='仅完整配对纳入。运行中及未回收的组不计，个别失败见 records/ 与 nodes/。')
    if final:
        ok = not stats['excluded'] and all(s['status']=='SUCCESS' for s in states)
        m.update(status='SUCCESS' if ok else 'PARTIAL', ended_at=max(s['at'] for s in states),
                 exit_code=0 if ok else 1,missing=None if ok else '限时停止、缺失或失败详见各节点 sync.json')
    save(root/'manifest.json',m)
    return stats


def overview(status):
    one,two = (status['stats'][r.name] for r in (SWEEP,GUARD))
    totals = one['main_tickets']+two['tickets']
    verified = 4*one['passed']+5*two['passed']
    lines = ['# LoadAgent 云端实验进度', '', f"更新于 {status['at']}（北京时间）", '',
             f"本地已核验 {one['passed']+two['passed']:,} 组、{totals:,} 票合成订单，共 {verified:,} 次策略仿真。"
             f"剔除 {one['excluded']+two['excluded']} 组。四组门槛探针只统计五方案复测，未重复计入早期试跑。",
             '', f"本批新建实例可继续预留的上限约 {status['remaining_budget_seconds']/3600:,.2f} 虚拟核小时。"
             "这是本地预算上限，未扣其他使用，实际额度以控制台为准。", '',
             '|批次|已通过组数|唯一订单|已覆盖主样本层数|下载记录|','|---|---:|---:|---:|---|']
    for folder,s,title in [(SWEEP,one,'三种叫车方式和补货排序'),(GUARD,two,'增加防重复叫车')]:
        lines.append(f"|[{title}]({folder.name}/实验进展.md)|{s['passed']:,}|{s['tickets']:,}|{s['cells']}/27|[配对明细]({folder.name}/results.csv)|")
    lines += ['', '## 实例回收', '', '|编号|本地核对时间|已回收组数|状态|本轮新增|', '|---|---|---:|---|---:|']
    for r in status['states']:
        lines.append(f"|{r['label']}|{r['at']}|{r['total']}|{r['status']}|{r.get('received',0)}|")
    lines += ['', '主样本每组 120、360 或 720 票。27 层循环改变货量、天数、轻重货、入库节奏、线路偏斜、收入、卸货顺序、多件率及禁压比例。每组各方案共享同一份订单。', '',
              '先比较发运时效和未发票数，再看运输费和车辆等待费。现行模型会将未装车的在场车辆计费至第 23 天。报告另列剔除这项费用的敏感性，不能外推为企业实测收益。', '',
              '较慢的任务可能尚未回收，避免按中间排名选定生产策略。各批次 raw 目录保留合成输入、逐票结果、装载坐标、费用、日志与核验报告。']
    if status['paused'] or status['free_disk_low'] or status['errors']:
        lines.extend(['', '部分实例待重试、已暂停新增或有回收缺口，详见进度记录。'])
    lines += ['', f'[进度记录]({GUARD.name}/progress.json) · [运行说明](运行说明.md)']
    tmp = ART/'实验总览.new'
    tmp.write_text('\n'.join(lines)+'\n',encoding='utf8')
    tmp.replace(ART/'实验总览.md')


def can_expand(states):
    return all(s['status'] in ('RUNNING','SUCCESS','PARTIAL') and not s.get('gaps') and not s.get('error')
               and s.get('reason') not in ('failure_guard','worker_error','disk_guard') for s in states)


def tick(expand):
    nodes = all_nodes()
    states = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for (root,n),result in zip(nodes,pool.map(update,nodes)):
            save(root/'nodes'/n['label']/'sync.json',result)
            states.append(result)
            log('sync',**{'result':result})
    stats = {}
    for r in (SWEEP,GUARD):
        stats[r.name] = summarize(r,states)
    live = sum(time.time()<timestamp(n['expires']) for _,n in nodes)
    reserved = sum(n['ttl']*8 for r,n in nodes if r==GUARD)
    left = BUDGET-reserved
    healthy = can_expand(states)
    errors = [s for s in states if s.get('error')]
    short = shutil.disk_usage(GUARD).free < 10*2**30
    pause = (GUARD/'PAUSE_NEW').exists() or (GUARD/'creation_pending.json').exists() or not healthy
    status = dict(at=now(),pid=os.getpid(),live=live,states=states,stats=stats,remaining_budget_seconds=left,
                  paused=pause,free_disk_low=short,errors=errors,concurrency_limit=MAX_LIVE)
    save(GUARD/'progress.json',status)
    overview(status)
    if not live and (left<14400 or pause or short or not healthy or time.time()>=UNTIL):
        for root in (SWEEP,GUARD):
            manifest=read(root/'manifest.json')
            if manifest['stage']=='rolling':
                manifest.update(stage='stopped', ended_at=now(), exit_code=1, status='PARTIAL',
                                missing='暂停新增、免费时数不足、资源保护或回收不完整，见 progress.json 与 campaign.jsonl')
                save(root/'manifest.json',manifest)
        return False
    if (expand and live<MAX_LIVE and healthy and not short and not pause and left>=14400
            and time.time()<UNTIL and not (GUARD/'STOP_LOCAL').exists()):
        try:
            n = create(GUARD)
            if n is None:
                log('free_limit')
                (GUARD/'PAUSE_NEW').touch()
            else:
                log('free_instance',label=n['label'],ttl=n['ttl'])
                start_node(GUARD,n)
                log('launched',label=n['label'])
        except Exception as e:
            log('provision_error',error=str(e)[:420])
    return True


def run(once):
    require(sha((GUARD/'bundle.tar.gz').read_bytes())==BUNDLE,'冻结包不匹配')
    require(sha(Path(os.environ['LA_SC_CLI']).read_bytes())==read(GUARD/'controller.json')['cli_sha256'],'CLI 校验失败')
    import msvcrt
    with (GUARD/'campaign.lock').open('a+b') as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        log('started',pid=os.getpid(),once=once)
        while not (GUARD/'STOP_LOCAL').exists():
            try:
                if not tick(not once):
                    break
            except Exception as e:
                log('error',error=str(e)[:420])
            if once or time.time()>timestamp(RESET):
                break
            for _ in range(24):
                if (GUARD/'STOP_LOCAL').exists():
                    break
                time.sleep(10)
        log('ended',pid=os.getpid())


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--once',action='store_true')
    args = parser.parse_args()
    os.environ['LA_SC_CLI'] = read(GUARD/'controller.json')['cli_path']
    run(args.once)
