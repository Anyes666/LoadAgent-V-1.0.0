"""本期服务时效实验的本机回收器。只连接已登记机器，不付费、不续期。"""
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime
from pathlib import Path

import compare2
from collect import cli, collect, now, read, require, save, sha, shell, TZ
from provision import start_node, timestamp, STUDY_BUNDLE, STUDY_PLAN, BUDGET, RESERVED, RESET

HERE = Path(__file__).resolve().parent
RUN = HERE.parent
ART = RUN.parent
GUARD = ART/'RUN_20261225_024110_guard'
SWEEP = ART/'RUN_20261225_023742_sweep'


def log(event, **kv):
    with (RUN/'recovery.jsonl').open('a',encoding='utf8') as out:
        print(json.dumps({'at':now(),'event':event,**kv},ensure_ascii=False),file=out)


def recover(node, last):
    label, box = node['label'], node['box']
    try:
        if timestamp(node['expires']) <= time.time():
            return dict(label=label,at=now(),status='EXPIRED_UNVERIFIED',closed=True,
                        total=last.get('total',0),error='已过期，最后一次回收未确认')
        if node['phase']!='running':
            start_node(RUN,node,study=True)
        row = collect(RUN,node)
        if row['status']!='RUNNING' or time.time()>node['args'][-1]+90 or row['total']==last.get('total',-1):
            info = shell(box,"docker inspect la-sweep --format '{{.State.Status}} {{.State.ExitCode}}'")
            if info.startswith('exited '):
                if row['status']=='RUNNING':
                    # 再取一次末尾索引，避免容器恰好在读取期间完成。
                    row = collect(RUN,node)
                if row['status']=='RUNNING':
                    row.update(status='PARTIAL',reason='worker_error',error='容器退出，缺少结束记录')
                row.update(closed=True,exit_code=int(info.split()[1]),log_tail=shell(box,'docker logs --tail 6 la-sweep'))
        return row
    except Exception as e:
        return dict(label=label,at=now(),status='RETRY',total=last.get('total',0),
                    errors=last.get('errors',0)+1,error=str(e)[:380])


def report(nodes,states,quota):
    old = read(GUARD/'progress.json')
    one,two = (old['stats'][r.name] for r in (SWEEP,GUARD))
    three = compare2.build(RUN)
    done = all(states.get(n['label'],{}).get('closed') for n in nodes)
    reserved = sum(n['cores']*n['ttl'] for n in nodes)
    count = one['passed']+two['passed']+three['main']
    tickets = one['main_tickets']+two['tickets']+three['main_tickets']
    jobs = 4*one['passed']+5*two['passed']+three['jobs']
    excluded = one['excluded']+two['excluded']+three['excluded']
    total = dict(groups=count,tickets=tickets,jobs=jobs,excluded=excluded)
    save(RUN/'progress.json',dict(at=now(),pid=os.getpid(),states=states,reserved=reserved,quota=quota,
         previous_at=old['at'],stats=three,all_batches=total,closed=done))
    m = read(RUN/'manifest.json')
    m.update(stage='finished' if done else 'rolling',progress_at=now(),nodes=states,local_verified=three,
             results='results.csv, 实验进展.md, records/, raw/, nodes/, progress.json',
             missing='只纳入五臂均通过且已复核的组。丢失、失败、运行中及未签收组不补零。')
    if done:
        ok = (not three['excluded'] and reserved==BUDGET-RESERVED and all(
              s['status']=='SUCCESS' and not s.get('gaps') and s.get('exit_code')==0 for s in states.values()))
        m.update(status='SUCCESS' if ok else 'PARTIAL',ended_at=now(),exit_code=0 if ok else 1,
                 missing=None if ok else '按时限停止或未全部成功，详见各节点 sync.json 与本地签收表。')
    save(RUN/'manifest.json',m)
    lines = ['# LoadAgent 合成订单实验', '',
        f'北京时间 {now()[11:19]} 更新（{now()[:10]}），前两批数据截至 {old["at"][:19].replace("T"," ")}。','',
        f'本机已核验 **{count:,} 组不同输入、{tickets:,} 票合成订单、{jobs:,} 次策略仿真**。'
        f'已回收但未完整通过的有 {excluded:,} 组。4 组边界订单只计复测，未回收的组不计。', '',
        '|报告|有效组数|合成订单|分层覆盖|逐组数据|','|---|---:|---:|---:|---|']
    for folder,s,title,k in [(SWEEP,one,'叫车时机和补货排序',27),(GUARD,two,'防重复叫车',27),(RUN,three,'时效保护和连续到货',54)]:
        lines.append(f"|[{title}]({folder.name}/实验进展.md)|{s['passed']:,}|{s['tickets']:,}|{s['cells']}/{k}|[明细]({folder.name}/results.csv)|")
    lines += ['', '第三批将 1–3 天和 21 天到货分开比较。应先看未发、24/48 小时发车、延后超过 2/6 小时的票数，再看运输费与等待费，另列剔除截止等待费后的结果。慢样本仍可能在算，仿真费用不能外推为实际收益。', '',
              '## 免费时数和实例', '',
              f'第三批已分配 {reserved:,} 虚拟核秒（{reserved/3600:,.2f} 虚拟核小时）。预留量与实际消耗分开记录，提前回收可能退还未使用的时间。']
    if quota:
        lines += ['',f"平台于 {quota['at']} 返回本期可再分配 {quota['seconds']:,} 虚拟核秒。回收器不会续费或使用下期额度。"]
    lines += ['','|节点|虚拟核|到期（北京）|状态|索引签收组数|更新时间|','|---|---:|---|---|---:|---|']
    old_states = {s['label']:s for s in old['states']}
    for n in [read(p) for r in (SWEEP,GUARD) for p in sorted((r/'nodes').glob('*/node.json'))]+nodes:
        label = n['label']
        row = old_states.get(label,states.get(label,{}))
        expiry = datetime.fromtimestamp(timestamp(n['expires']),TZ).strftime('%m-%d %H:%M')
        lines.append(f"|{label}|{n.get('cores',8)}|{expiry}|{row.get('status','首次回收中')}|{row.get('total','—')}|{row.get('at','')[:19].replace('T',' ')}|")
    lines += ['', '索引数含已签收的失败或不完整组。RETRY 表示连接或复核待重试，详见各节点 sync.json。云端临时机到期后未取回的文件可能丢失，请保持本机联网、唤醒并登录。', '',
              '[运行、暂停和恢复说明](运行说明.md) · [最近签收状态]('+RUN.name+'/progress.json)']
    tmp = ART/'全部实验.new'
    tmp.write_text('\n'.join(lines)+'\n',encoding='utf8')
    tmp.replace(ART/'全部实验.md')
    log('report',**total,final=done)
    return done


def main():
    settings = read(RUN/'controller.json')
    require(HERE.name=='controller' and RUN.name=='RUN_20261225_030048_service','仅可从本地冻结批次执行')
    os.environ['LA_SC_CLI'] = settings['cli_path']
    require(sha(Path(settings['cli_path']).read_bytes())==settings['cli_sha256']
            and all(sha((HERE/f).read_bytes())==h for f,h in settings['source_files'].items())
            and sha((RUN/'bundle.tar.gz').read_bytes())==STUDY_BUNDLE,'本机控制器或实验包指纹异常')
    import msvcrt
    with (RUN/'recovery.lock').open('a+b') as lock, ThreadPoolExecutor(4) as pool:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        nodes = [read(p) for p in sorted((RUN/'nodes').glob('*/node.json'))]
        require(nodes and settings['nodes']==[n['label'] for n in nodes] and
                [(n['cores'],n['ttl']) for n in nodes]==STUDY_PLAN[:len(nodes)],'节点与冻结清单不符')
        states, next_at, futures = {}, {}, {}
        for n in nodes:
            label = n['label']
            p = RUN/'nodes'/label/'sync.json'
            if p.exists():
                states[label] = read(p)
            if not states.get(label,{}).get('closed'):
                next_at[label] = 0
        quota = settings.get('quota')
        log('started',pid=os.getpid())
        next_report = next_quota = 0
        while not (RUN/'STOP_LOCAL').exists():
            try:
                for n in sorted(nodes,key=lambda x: x['args'][-1]):
                    label = n['label']
                    if next_at.get(label,float('inf'))<=time.time() and len(futures)<4:
                        futures[pool.submit(recover,n,states.get(label,{}))] = n
                        del next_at[label]
                if futures:
                    finished,_ = wait(futures,timeout=5,return_when=FIRST_COMPLETED)
                    for f in finished:
                        n = futures.pop(f)
                        label = n['label']
                        s = states[label] = f.result()
                        if not s.get('closed'):
                            urgent = time.time()>n['args'][-1]-600
                            delay = 25 if urgent else (45 if s.get('error') else 180)
                            next_at[label] = time.time()+delay
                        save(RUN/'nodes'/label/'sync.json',s)
                        log('sync',**s)
                elif next_at:
                    time.sleep(4)
                if time.time()>=next_quota and time.time()<timestamp(RESET):
                    next_quota = time.time()+1800
                    try:
                        offer = cli('credentials','getOffer',timeout=25)
                        require(offer['resets_at']==RESET,'免费周期已变更')
                        quota = dict(at=now(),seconds=offer['remaining_vcpu_seconds'])
                    except Exception as e:
                        log('quota_check_error',error=str(e)[:320])
                        next_quota = time.time()+300
                if time.time()>=next_report or (not futures and not next_at):
                    next_report = time.time()+60
                    if report(nodes,states,quota):
                        break
            except Exception as e:
                log('error',error=str(e)[:360])
                time.sleep(10)
        log('ended',pid=os.getpid())


if __name__=='__main__':
    main()
