"""Build shareable, simulated competition-orders-v3 inputs from grouped observations."""
import argparse
import io
import json
import math
import random
import re
import sys
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from workbench.competition.input import FIELDS, SHEET
from backend import parse

BASE = datetime(2030, 1, 1)
SEED = 20261226
RATES = {'兰州':'0.5352','哈尔滨':'0.5440','沈阳于洪':'0.4165','长春':'0.4787'}
SIZES = [('纸箱',62,38,32), ('纸箱',90,45,38), ('笼式托盘',100,80,100),
         ('托盘箱货',145,85,95), ('托盘箱货',120,100,115), ('笼式托盘',120,100,117),
         ('缠膜托盘',120,100,145), ('缠膜托盘',160,80,150), ('托盘箱货',200,120,160),
         ('缠膜托盘',210,140,180)]


def demand(value):
    if not value:
        raise ValueError('共享数据的覆盖、分组或订单契约不一致')


def generate(short):
    stats=json.loads((HERE/'calibration.json').read_bytes())
    rng=random.Random(SEED + int(short))
    jobs=[]
    demand(set(stats)==set(RATES))
    for lane,item in stats.items():
        demand(item['demo_count']>=10)
        demand(all(r['n']>=10 for table in ('clock','loads','cargo') for r in item[table]))
        demand(len({sum(g['n'] for g in item[k]) for k in ('clock','loads','cargo')})==1)
        patterns=[]
        for g in item['loads']:
            q,r=divmod(g['units'],g['n'])
            demand(q>=1)
            patterns.extend((g,q+(j<r)) for j in range(g['n']))
        rng.shuffle(patterns)
        if short:
            times=sorted(rng.randrange(7*60,18*60) for _ in range(item['demo_count']))
            patterns=patterns[:len(times)]
        else:
            times=sorted(rng.randrange(g['start_hour']*60,g['end_hour']*60)
                         for g in item['clock'] for _ in range(g['n']))
        for t,(g,n) in zip(times,patterns,strict=True):
            hu=min(SIZES,key=lambda h:abs(math.prod(h[1:])/1000-g['envelope_l']))
            kg=max(2,round(g['kg_per_unit']*rng.uniform(.84,1.16)))
            pcs=max(1,round(g['pieces_per_unit']*rng.uniform(.8,1.2)))
            lag=max(0,round(g['lag_min']*rng.uniform(.7,1.3)))
            ready=BASE+timedelta(minutes=t)
            opened=max(BASE,ready-timedelta(minutes=lag))
            fragile=rng.random()<.15
            stack=not fragile and rng.random()<.63
            volume_kg=Decimal(math.prod(hu[1:]))/4800
            fee=int((max(Decimal(kg),volume_kg)*n*Decimal(RATES[lane])).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
            jobs.append((ready,lane,opened,hu,kg,pcs,n,fragile,stack,fee,rng.randint(1,3)))
    return sorted(jobs)


def rows(jobs,tag):
    yield FIELDS
    for i,(ready,lane,opened,hu,kg,pcs,n,fragile,stack,fee,stop) in enumerate(jobs,1):
        key=f'SIM{tag}-{i:04d}'
        for j in range(n):
            yield [key, f'{key}-{j+1:02d}', *hu,kg,pcs,'是' if fragile else '否',
                   '是' if stack else '否',min(kg,250) if stack else 0,stop,lane,opened,ready,
                   fee if not j else None,'构造示例','普货','长方体']


def build_excel(items):
    book=Workbook()
    book.properties.creator='LoadAgent'
    book.properties.created=BASE
    ws=book.active
    ws.title=SHEET
    ws.freeze_panes='C2'
    for x in items:
        ws.append(x)
    ws.auto_filter.ref=ws.dimensions
    for i,w in enumerate([18,22,17,14,14,14,18,13,13,13,23,14,16,23,23,16,16,14,14],1):
        ws.column_dimensions[get_column_letter(i)].width=w
    ws.row_dimensions[1].height=26
    for c in ws[1]:
        c.fill=PatternFill('solid',fgColor='135C64')
        c.font=Font(name='微软雅黑',color='FFFFFF',bold=True)
        c.alignment=Alignment(horizontal='center',vertical='center')
    file=io.BytesIO()
    book.save(file)
    # Stabilize archive member metadata to make content-based provenance reproducible.
    out=io.BytesIO()
    with ZipFile(file) as z, ZipFile(out,'w') as target:
        for name in sorted(z.namelist()):
            data=z.read(name)
            if name=='docProps/core.xml':
                data=re.sub(rb'(<dcterms:modified[^>]*>)[^<]+',rb'\g<1>2030-01-01T00:00:00Z',data)
            info=ZipInfo(name,date_time=(2026,12,26,0,0,0))
            info.create_system=3
            target.writestr(info,data,compress_type=ZIP_DEFLATED)
    return out.getvalue()


def main():
    p=argparse.ArgumentParser(description='默认对照仓内样本并验证解析。--out 指向新目录时另存重建版。')
    p.add_argument('--out',type=Path)
    a=p.parse_args()
    if a.out:
        a.out.mkdir(parents=True,exist_ok=False)
    original = HERE / "四方向_3天.xlsx"
    sample = parse(original.read_bytes(), original.name)
    demand(sample['contract']=='competition-orders-v3' and sample['source_kind']=='SYNTHETIC_DEMO')
    demand(len(sample['cargo'])==556 and sum(len(c['units']) for c in sample['cargo'])==742)
    print(original.name, 556, '票', 742, '单元', sample['source_kind'])
    all_jobs=generate(False)
    demand(len(all_jobs)==4002 and sum(j[6] for j in all_jobs)==5276)
    week=[(t,l,max(BASE+timedelta(days=4),o),*rest) for t,l,o,*rest in all_jobs if 4<=(t-BASE).days<11]
    for name,tag,jobs in [('四方向_73票.xlsx','S',generate(True)),('四方向_7天.xlsx','W',week),('四方向_21天.xlsx','L',all_jobs)]:
        expect=list(rows(jobs,tag))
        if a.out:
            path=a.out/name
            path.write_bytes(build_excel(expect))
        else:
            path=HERE/name
        wb=load_workbook(path,read_only=True)
        demand(wb.sheetnames==[SHEET] and wb.active.sheet_state=='visible')
        demand([tuple(x) for x in expect]==list(wb.active.values))
        wb.close()
        plan=parse(path.read_bytes(),name)
        demand(plan['contract']=='competition-orders-v3' and len(plan['cargo'])==len(jobs))
        demand({c['lane'] for c in plan['cargo']}==set(RATES))
        if not a.out:
            demand(plan['source_kind']=='SYNTHETIC_DEMO')
        print(name,len(jobs),'票',len(expect)-1,'单元',plan['source_kind'])


if __name__=='__main__':
    main()
