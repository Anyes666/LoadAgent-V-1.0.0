"""Shared order contract for the two reproducible competition policies."""
import hashlib
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = Path(os.environ.get('LOADAGENT_COMPETITION_EXPERIMENTS',
                    ROOT/'engines/competition'))
SOURCE = ARCHIVE/'RUN_20261118_21D/source'
NATIVE = ARCHIVE/'RUN_20261118_4L02/scratch/native'
SHEET = '四方向实验订单'
CONTRACT = 'competition-orders-v3'
DIMENSIONED_CONTRACTS = ('competition-orders-v2', CONTRACT)
SAMPLE = ROOT/'templates/四方向实验订单示例.xlsx'
FIELDS = ['订单号','装载单元ID','包装类型','外长厘米','外宽厘米','外高厘米','单元毛重千克','内部件数',
          '是否易碎','顶部可压','顶部许用载荷千克','卸货顺序','专线','开单时间','实际入库时间','整票收入元',
          '尺寸来源','货物品类','外形']
PACKAGING = {'纸箱':'parcel','托盘箱货':'standard-pallet','笼式托盘':'cage-pallet','缠膜托盘':'wrapped-pallet'}
UPGRADE = '请下载新版单表订单模板，每行一个装载单元，填写包装类型、长宽高和承压资料；旧版需补齐后导入。'
LANES = ('兰州','哈尔滨','沈阳于洪','长春')
STANDARD_RULE = 'NATIVE'
ECONOMIC_RULE = 'ECONOMIC_20H_V1'
WORKBENCH_POLICY = 'S1_BATCH_V2'
WORKBENCH_STRATEGY_NAME = '成本驱动的动态集货配载'
POLICIES = {'S1_BATCH_V2':('S1','S1 · 规则调度','shared_sim.py','independent_check.py'),
            'COST_V2_REFERENCE_RESERVE_V1':('COST','COST · 车源保护','reserve_world.py','reserve_check.py')}

def require(value,message):
    if not value:raise ValueError(message)

def amount(value,label,optional=False):
    if value is None and optional:return None
    require(type(value) in (int,float) and math.isfinite(value) and value>=0,label+'须为非负数值')
    return value

def instant(value):
    if isinstance(value,str):
        try:value=datetime.fromisoformat(value)
        except ValueError:pass
    require(isinstance(value,datetime),'请填写完整的开单与实际入库时间')
    return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)

def identifier(value,label):
    require(type(value) in (str,int) and str(value).strip() and not str(value).lstrip().startswith('='),label+'缺失或无效')
    return str(value).strip()


def parse_workbook(data,name,wb):
    from backend import now,source_info
    rows=iter(wb[SHEET].values)
    require(list(next(rows,()))==FIELDS,UPGRADE)
    grouped,seen={},set()
    for i,values in enumerate(rows,2):
        if all(v is None for v in values):continue
        require(i<=20001,'订单表最多填写 20000 个装载单元')
        oid,uid,kind,length,width,height,kg,pieces,fragile,stack,limit,stop,lane,opened,ready,revenue,source,category,shape=values
        try:
            oid=identifier(oid,'订单号')
            uid=identifier(uid,'装载单元ID')
            require(uid not in seen,'装载单元ID重复')
            require(kind in PACKAGING,'包装类型须选择纸箱、托盘箱货、笼式托盘或缠膜托盘')
            require(type(pieces)==int and pieces>0,'内部件数须为正整数')
            for value,label in zip((length,width,height,kg),FIELDS[3:7]):
                require(amount(value,label)>0,label+'须大于零')
            require(source in ('实测','包装规格档案','构造示例'),'尺寸来源须为实测、包装规格档案或构造示例')
            require(category=='普货','R012/R013：液体、危险品和未知品类需专门审核')
            require(shape=='长方体','R014：非标准外形需核实固定方案')
            require(fragile in ('是','否') and stack in ('是','否'),'是否易碎和顶部可压须明确填写是或否')
            limit=amount(limit,'顶部许用载荷千克')
            require((stack=='是' and fragile=='否' and limit>0) or (stack=='否' and limit==0),
                    '易碎货须禁压；禁压填0千克，可压须给出正的许用载荷')
            require(type(stop)==int and stop>0,'卸货顺序须为正整数，1为最先卸货')
            require(lane in LANES,'请选择四条实验线路之一')
            opened,ready=instant(opened),instant(ready)
            require(ready>=opened,'入库时间早于开单时间')
            revenue=amount(revenue,'整票收入',True)
            unit=dict(id=uid,packaging_kind=PACKAGING[kind],pieces=pieces,kg=kg,l=length/100,w=width/100,h=height/100,
                      dimension_source=source,category='general',shape='box',fragile=fragile=='是',
                      can_stack=stack=='是',max_top_load_kg=limit,unload_seq=stop)
            envelope=unit['l']*unit['w']*unit['h']
            require(math.isfinite(envelope) and envelope>0,'外廓体积无效')
            raw={'开单时间':opened.isoformat(),'实际入库时间':ready.isoformat()}
            if oid not in grouped:
                grouped[oid]=dict(row=i,sheet=SHEET,raw=raw,lane=lane,arrival=ready.isoformat(),
                    order=oid,id=oid,waybill=oid,province='',province_basis='',type='普通货物',requirements='',
                    units=[],unload_seq=stop,declared_volume=None,historical_freight_yuan=None)
            order=grouped[oid]
            require(order['lane']==lane and order['raw']==raw and order['unload_seq']==stop,
                    f'同票 {oid} 的专线、开单时间、实际入库时间和卸货顺序须一致')
            if revenue is not None:
                require(order['historical_freight_yuan'] in (None,revenue),f'同票 {oid} 的整票收入不一致')
                order['historical_freight_yuan']=revenue
            order['units'].append(unit)
            seen.add(uid)
        except ValueError as exc:
            raise ValueError(f'{SHEET}第 {i} 行（{uid}）：{exc}') from exc
    cargo=list(grouped.values())
    require(cargo,'请至少填写一个装载单元')
    for order in cargo:
        units=order['units']
        sources={h['dimension_source'] for h in units}
        order.update(quantity=sum(h['pieces'] for h in units),weight=math.fsum(h['kg'] for h in units),
                     volume=math.fsum(h['l']*h['w']*h['h'] for h in units),
                     dimension_source=next(iter(sources)) if len(sources)==1 else '逐单元填报')
    base=instant(min(r['raw']['开单时间'] for r in cargo)).replace(hour=0,minute=0,second=0,microsecond=0)
    require(all(instant(r['raw']['开单时间'])<base+timedelta(days=21) and instant(r['arrival'])<base+timedelta(days=21) for r in cargo),'开单和实际入库须在前 21 天内，最后 48 小时用于收尾')
    sha=hashlib.sha256(data).hexdigest()
    return dict(contract=CONTRACT,origin=base.isoformat(),filename=Path(name).name,sha256=sha,previewed_at=now(),
                mode='四方向实验订单',cargo=cargo,vehicles=[],issues=[],can_run=False,**source_info(sha))

def orders(store,plan):
    require(plan.get('contract')==CONTRACT, UPGRADE)
    base=instant(plan['origin'])
    result=[]
    for c in plan['cargo']:
        require(c.get('units') and all(h.get(k) is not None for h in c['units']
                for k in ('l','w','h','unload_seq','can_stack','max_top_load_kg','fragile','category','shape','dimension_source')), UPGRADE)
        require(all(h.get('packaging_kind') in PACKAGING.values() for h in c['units']), UPGRADE)
        result.append(dict(id=c['id'],route=c['lane'],pieces=c['quantity'],kg=c['weight'],m3=c['volume'],
            revenue=c['historical_freight_yuan'],open=int((instant(c['raw']['开单时间'])-base).total_seconds()),
            ready=int((instant(c['arrival'])-base).total_seconds()),hus=c['units'],hu_rule='EXPLICIT_HANDLING_UNITS_V3'))
    return sorted(result,key=lambda r:(r['ready'],r['id'])),int(base.timestamp())
