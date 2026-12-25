"""Rebuild the public statistics only if authorised local source workbooks are mounted."""
import argparse
import csv
import json
import statistics as stats
from collections import Counter, defaultdict
from pathlib import Path
from openpyxl import load_workbook

LANES = ('兰州', '哈尔滨', '沈阳于洪', '长春')


def groups(rows, n=20):
    if len(rows) < 10:
        raise ValueError('分组支持数过低')
    blocks = max(1, len(rows) // n)
    for i in range(blocks):
        yield rows[i*len(rows)//blocks:(i+1)*len(rows)//blocks]


def calibrate(csv_path, plan, demonstration):
    # Only aggregate statistics leave this function. No source identifier is exported.
    with csv_path.open(encoding='utf-8-sig', newline='') as f:
        source = list(csv.DictReader(f))
    book = load_workbook(plan, read_only=True, data_only=True)
    tickets = defaultdict(list)
    for row in list(book['四方向实验订单'].values)[1:]:
        tickets[row[0]].append(row)
    book.close()
    book = load_workbook(demonstration, read_only=True, data_only=True)
    sample = Counter(row[1] for row in list(book.active.values)[1:] if row[0])
    book.close()
    if set(sample) != set(LANES) or sum(sample.values()) != 73 or min(sample.values()) < 10:
        raise ValueError('演示批次不匹配')
    if len(tickets) != 4002 or len(source) != 4006 or sum(map(len,tickets.values())) != 5276:
        raise ValueError('需要 21 天历史研究批次')
    if sum(not r['原单体积m³'] for r in source) != 4:
        raise ValueError('缺失口径不符')
    base = min(row[14] for rs in tickets.values() for row in rs).replace(
        hour=0, minute=0, second=0, microsecond=0)
    out = {}
    for lane in LANES:
        full = [r for r in source if r['方向'] == lane and r['原单体积m³']]
        trips = [rs for rs in tickets.values() if rs[0][12] == lane]
        if len(full) != len(trips):
            raise ValueError('方向票数不同')
        # The two views are aggregated separately. Joint values are rounded within each bin.
        demand = []
        for g in groups(sorted(full, key=lambda r:(float(r['原单体积m³']),float(r['原单重量kg'])))):
            flows = [float(r['历史合计运费元']) for r in g if r['历史合计运费元']]
            demand.append(dict(n=len(g),
                kg=round(stats.mean(float(r['原单重量kg']) for r in g)),
                pieces=round(stats.mean(float(r['原单件数']) for r in g),1),
                m3=round(stats.mean(float(r['原单体积m³']) for r in g),2),
                freight_yuan=round(stats.mean(flows)) if len(flows)>=10 else None))
        # Collapse consecutive three-hour slots until each published interval has >=12 tickets.
        timeline = []
        pending = 0
        start = 0
        counts = Counter(int((rs[0][14]-base).total_seconds()//10800) for rs in trips)
        if min(counts)<0 or max(counts)>=168:
            raise ValueError('超过统计起止范围')
        for i in range(168):
            pending += counts[i]
            if pending>=12:
                timeline.append(dict(start_hour=start*3,end_hour=(i+1)*3,n=pending))
                start = i+1
                pending = 0
        timeline[-1]['end_hour'] = 504
        timeline[-1]['n'] += pending
        # Keep total unit count but do not retain outlier combinations or exact source measurements.
        def load_key(rs):
            return len(rs), rs[0][3]*rs[0][4]*rs[0][5], sum(r[6] for r in rs)
        loads = []
        for g in groups(sorted(trips,key=load_key)):
            units = [r for rs in g for r in rs]
            loads.append(dict(n=len(g),units=len(units),
                kg_per_unit=max(1,round(stats.mean(r[6] for r in units))),
                pieces_per_unit=max(1,round(stats.mean(r[7] for r in units),1)),
                envelope_l=round(stats.mean(r[3]*r[4]*r[5]/1000 for r in units)),
                lag_min=max(0,round(stats.median((rs[0][14]-rs[0][13]).total_seconds()/60 for rs in g)/5)*5)))
        out[lane] = dict(demo_count=sample[lane], clock=timeline, cargo=demand, loads=loads)
    return out


if __name__ == '__main__':
    p = argparse.ArgumentParser(description='仅供持有旧脱敏包的受控环境复核。普通克隆直接使用随仓汇总。')
    for arg in ['source_csv','plan_xlsx','demo_xlsx','new_output']:
        p.add_argument(arg,type=Path)
    a = p.parse_args()
    result = calibrate(a.source_csv,a.plan_xlsx,a.demo_xlsx)
    with a.new_output.open('x',encoding='utf8',newline='\n') as f:
        json.dump(result,f,indent=2,ensure_ascii=False)
        f.write('\n')
