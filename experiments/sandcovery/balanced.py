"""本地只读逐组结果，按预定 54 组循环汇总，记录样本构成和选择偏差。"""
import csv
import hashlib
import io
import json
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
FIRST = 108004
LENGTH = 27000
ARMS = ('near_start','guard','cover80','limit30','residual')
NAMES = ('short','continuous')
COLUMNS = ('orders','delayed_2h','delayed_6h','unpaired','delta_pending','delta_within_24h',
           'delta_within_48h','delta_total_seconds','delta_cost_cents','delta_cost_ex_cutoff_cents')
DEADLINE = datetime(2026,12,26,3,30,tzinfo=TZ).timestamp()


def now():
    return datetime.now(TZ).isoformat(timespec='seconds')


def demand(ok):
    if not ok:
        raise ValueError('组号、种子、票数、输入指纹、五臂配对或分层不完整')


def summarize(blob):
    """每批内各臂按同一输入逐票配对，整块缺任何一组即暂不进入比较。"""
    seen, blocks = {}, defaultdict(lambda: defaultdict(Counter))
    for r in csv.DictReader(io.StringIO(blob.decode('utf-8-sig'))):
        if r['sample']!='main':
            continue
        i = int(r['index'])
        offset = i-FIRST
        block = offset//54
        arm = r['arm']
        h = r['horizon']
        tag = (int(r['orders']),r['data_hash'])
        cell = offset%27
        a,b = cell%3,cell//3%3
        plan = ((840,1344,1848) if i%2 else (120,360,720))[a]
        weights = ((1,1,1,1),(4,2,1,1),(7,1,1,1))[(a-b)%3]
        demand(0<=offset<9*LENGTH and arm in ARMS and h==NAMES[i%2]
               and r['profile']==f'oa27_{cell:02d}' and int(r['seed'])==202612240000+i
               and tag[0]==sum(plan*x//sum(weights) for x in weights))
        old, arms = seen.setdefault(i,(tag,set()))
        demand(arm not in arms and old==tag)
        arms.add(arm)
        z = blocks[block][h,arm]
        z.update({k:int(r[k]) for k in COLUMNS})
        z['count']+=1
        z['worst']=max(z['worst'],int(r['worst_delay_seconds']))
        z['reversal']+=int(int(r['delta_cost_cents'])*int(r['delta_cost_ex_cutoff_cents'])<0)
    demand(all(len(arms)==5 for _,arms in seen.values()))
    complete = [b for b,x in sorted(blocks.items()) if all(x[h,a]['count']==27 for h in NAMES for a in ARMS)]
    rows = []
    for b in complete:
        for h in NAMES:
            for a in ARMS[1:]:
                z = blocks[b][h,a]
                demand(z['orders']==(10800 if h=='short' else 36273))
                rows.append(dict(node=f'n{4+(b*54)//LENGTH:02d}',block=b,first=FIRST+b*54,
                                 last=FIRST+b*54+53,cohort='early' if b%500<2 else 'later',
                                 horizon=h,arm=a,**dict(z)))
    return len(seen),len(blocks),complete,rows


def tables(rows):
    lines=[]
    for h,title in [('short','短期到货'),('continuous','21 天连续到货')]:
        lines.extend(['',f'### {title}','',
                    '|策略|票数|24h 达标票差|48h 达标票差|积压票差|平均时长差（分钟）|延后 >2h / >6h（票）|无法配对（票）|含尾费差（元/票）|去尾费差（元/票）|费用差反号组数|两口径均降费的循环数|',
                    '|---|'+'---:|'*11])
        for a in ARMS[1:]:
            part = [r for r in rows if r['horizon']==h and r['arm']==a]
            s=Counter()
            for p in part:
                s.update({k:p[k] for k in (*COLUMNS,'reversal')})
            n=s['orders']
            win=sum(p['delta_cost_cents']<0 and p['delta_cost_ex_cutoff_cents']<0 for p in part)
            lines.append(f"|{a}|{n:,}|{s['delta_within_24h']:+,}|{s['delta_within_48h']:+,}|{s['delta_pending']:+,}|"
                         f"{s['delta_total_seconds']/60/n:+.3f}|{s['delayed_2h']:,} / {s['delayed_6h']:,}|{s['unpaired']:,}|"
                         f"{s['delta_cost_cents']/100/n:+.3f}|{s['delta_cost_ex_cutoff_cents']/100/n:+.3f}|"
                         f"{s['reversal']}|{win}/{len(part)}|")
        if len(part)>=4:
            lines.extend(['','同一到货周期各完整循环的去尾费差分布，单位为元/票。四分位数衡量跨循环波动。','',
                          '|策略|最小|下四分位数|中位数|上四分位数|最大|','|---|---:|---:|---:|---:|---:|'])
            for a in ARMS[1:]:
                diffs=[r['delta_cost_ex_cutoff_cents']/r['orders']/100 for r in rows if r['arm']==a and r['horizon']==h]
                five=[min(diffs),*statistics.quantiles(diffs,n=4,method='inclusive'),max(diffs)]
                lines.append('|'+a+'|'+''.join(f'{x:+.3f}|' for x in five))
    return lines


def write(path,data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(data,encoding='utf8',newline='')
    tmp.replace(path)


def build(run):
    blob=(run/'results.csv').read_bytes()
    count,entered,complete,rows=summarize(blob)
    at=now()
    split={'early':'前两轮探索','later':'后续独立种子复验'}
    details=dict(at=at,source_sha256=hashlib.sha256(blob).hexdigest(),main=count,entered=entered,
                 blocks=len(complete),excluded_incomplete=count-54*len(complete),
                 early=sum(b%500<2 for b in complete),later=sum(b%500>=2 for b in complete))
    lines=['# 完整循环的时效与成本比较','',f'北京时间 {at[:19].replace("T"," ")}。已收到 {count:,} 组通过五种策略核验的主样本，'
           f'其中 {len(complete):,} 个完整循环共 {len(complete)*54:,} 组进入此表。'
           f'另有 {details["excluded_incomplete"]:,} 组尚未凑齐所在循环，仍计入[全量进展](实验进展.md)。','',
           '每台机器按组号连续 54 组为一个循环。每个周期各有 27 层，每个完整循环含短期 10,800 票和连续到货 36,273 票。'
           '每台前两个循环只作探索，随后独立种子另表复验。分界在首轮数据到达后设定，不以结果好坏选组。','',
           '差值均为候选减原版 near_start，时效按就绪到发车计，最长计 48 小时。单票延后只比较双方均发车的订单。'
           '尾费指期末仍在场车辆的等待费。费用差反号指同组两种费用差严格异号。若有积压，账面降费可能遗漏后续履约成本。'
           '各层等频，按实际票数加权。未完成的困难循环仍可能影响结论，不能推断企业实际收益。']
    for code,title in split.items():
        lines.extend(['',f'## {title}（{details[code]} 个完整循环）'])
        part=[row for row in rows if row['cohort']==code]
        if part:
            lines.extend(tables(part))
        else:
            lines.extend(['','尚无完整循环，暂不计算排名或降费比例。'])
    stream=io.StringIO(newline='')
    cs=csv.DictWriter(stream,fieldnames=['node','block','first','last','cohort','horizon','arm',*COLUMNS,'count','worst','reversal'])
    cs.writeheader()
    cs.writerows(rows)
    lines.extend(['','[逐循环明细](balanced.csv) · [输入版本](balanced.json) · [三批进度](../全部实验.md)'])
    write(run/'balanced.csv',stream.getvalue())
    write(run/'balanced.json',json.dumps(details,ensure_ascii=False,indent=2))
    write(run/'完整循环.md','\n'.join(lines)+'\n')
    return details


def follow(run):
    import msvcrt
    with (run/'balance.lock').open('a+b') as lock, (run/'balance.log').open('a',encoding='utf8') as log:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        while True:
            try:
                closed=json.loads((run/'progress.json').read_text(encoding='utf8'))['closed']
                report=build(run)
                print(json.dumps(dict(pid=os.getpid(),closed=closed,**report)),file=log,flush=True)
                if closed:
                    break
            except Exception as exc:
                print(now(),type(exc).__name__,str(exc)[:160],file=log,flush=True)
            if time.time()>=DEADLINE or (run/'STOP_LOCAL').exists():
                break
            time.sleep(180)


if __name__=='__main__':
    directory=Path(sys.argv[1]).resolve()
    if sys.argv[2:]==['--follow']:
        follow(directory)
    else:
        print(build(directory))
