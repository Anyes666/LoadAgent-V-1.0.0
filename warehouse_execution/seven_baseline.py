"""Reproducible input and fee contract for seven shared outbound docks."""
import csv
import hashlib
import json
from collections import Counter
from functools import lru_cache
from datetime import datetime
from decimal import Decimal
from math import prod, isfinite
from pathlib import Path

from cost_social_fleet import bundle, duration_cost, TZ
from dynamic_schedule import DIMENSIONS

VERSION = 'SOCIAL_SEVEN_V11'
DAY = 86400
SLA = 2 * DAY


def check(value, message):
    if not value:
        raise ValueError(message)


def fingerprint(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def status(ready, departure, at):
    if departure is None or departure > at:
        return 'PENDING'
    return 'ON_TIME' if departure <= ready + SLA else 'LATE'


def vehicles():
    return [{**v, 'inner_m': DIMENSIONS[v['id']], 'geometric_m3': round(prod(DIMENSIONS[v['id']]), 6)}
            for v in bundle()['catalog']['vehicles']]


@lru_cache(maxsize=1)
def fee_rule():
    return bundle()['contract']['vehicle_wait']


def wait_fee(arrived, first_load):
    check(first_load >= arrived, '开装早于实际到场')
    rule = fee_rule()
    return duration_cost(max(0, first_load-arrived-rule['free_seconds']), rule['rate_cents_per_hour'])


def audit(directory):
    root = Path(directory)
    pool, unit_file = root/'order_pool.csv', root/'orders.json'
    with pool.open(encoding='utf-8-sig', newline='') as stream:
        raw = list(csv.DictReader(stream))
    rows = json.loads(unit_file.read_text(encoding='utf8'))
    by_id = {r['order_id']: r for r in raw}
    check(len(rows) == len(raw) == len(by_id) == len({o['id'] for o in rows}), '整票输入不唯一')
    origin = min(datetime.fromisoformat(r['ready_at']) for r in raw).replace(hour=0,minute=0,second=0,microsecond=0,tzinfo=TZ)
    units = set()
    exceptions = Counter()
    for o in rows:
        r = by_id[o['id']]
        check(o['pieces'] > 0 and all(isfinite(o[k]) and o[k] > 0 for k in ('kg','m3')), '订单物理量无效')
        for field, source in [('ready','ready_at'),('open','open_time')]:
            t = datetime.fromisoformat(r[source]).replace(tzinfo=TZ)
            check(int((t-origin).total_seconds()) == o[field], '时间来源不一致 '+field)
        check((o['route'],o['pieces']) == (r['direction'],int(r['pieces'])), '方向或件数不一致')
        for k, col in [('kg','weight_kg'),('m3','volume_m3')]:
            check(abs(o[k]-float(r[col])) <= 1e-5, '重量或体积不一致')
        heavy = Decimal(str(o['kg'])) > 500*o['pieces']
        bulky = Decimal(str(o['m3'])) > Decimal('1.2')*o['pieces']
        reason = ('WEIGHT_VOLUME' if heavy and bulky else 'WEIGHT' if heavy else 'VOLUME' if bulky else None)
        check(o['hu_rule']==('INDIVISIBLE_PIECE_OVER_HU_LIMIT' if reason else 'ACCEPTED'), '超限分类不一致')
        o['exception'] = reason
        if reason:
            exceptions[reason] += 1
        check(sum(h['pieces'] for h in o['hus']) == o['pieces'] and abs(sum(h['kg'] for h in o['hus'])-o['kg'])<1e-4,'装载单元不守恒')
        for h in o['hus']:
            check(h['id'] not in units and all(isfinite(h[k]) and h[k]>0 for k in ('l','w','h','kg')), '单元重复或无效')
            units.add(h['id'])
    evidence = dict(version=VERSION, origin=origin.isoformat(), orders=len(rows), units=len(units),
                    regular=len(rows)-sum(exceptions.values()), exceptions=dict(exceptions), vehicles=vehicles(),
                    hashes={p.name:fingerprint(p) for p in (pool, unit_file)},
                    rates=bundle()['contract'], dimensions_basis='模拟外廓及车型内尺寸；声明容量单列')
    return rows,evidence
