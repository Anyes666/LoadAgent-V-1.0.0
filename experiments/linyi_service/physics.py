"""Corroborate custody, appointments, occupancy and declared dimensions before accounting."""
from collections import Counter
from experiments.linyi_operations import intake_audit
from .archive import check
from .capacity_check import inspect_capacity
from .calendar_check import inspect_calendar
from .lease_check import inspect_leases
from .motion_check import inspect_motion
from . import timeline


def inspect(engine,sc,raw,ticks):
    bills=engine['variants'][sc['branch']]
    p=engine['params'];wh=engine['warehouse'];flow=engine['flow']
    check(sc['id']==raw['id'] and raw['release'] is False,'scenario')
    check([b['id'] for b in bills]==[b['id'] for b in raw['orders']]
          and all(b['side']==o['side'] for b,o in zip(bills,raw['orders'])),'identities')
    pools={**p['pools'],**flow['pools'],**wh['extraPools']}
    use=inspect_leases(raw['ops'],raw['locks'],pools,set(wh['people']),raw['last'])
    times=timeline.clock(raw,ticks,p,flow,pools)
    check(sum(x['queueS'] for x in use['byOp'].values())==times['operationQueueS'],'all jobs queued')
    # Earlier resource checker expects only intake roles, not pooled pre-staging.
    intake={**flow['pools'],'RFID':pools['RFID'],'REVIEW':pools['REVIEW']}
    receipt=dict(raw,locks=[lock for lock in raw['locks'] if not lock[1].startswith('STAGE.')])
    _,peaks=intake_audit._resources(receipt,{o['id']:o for o in raw['orders']},intake)
    check(all(v==use['roles'][r]['peakService'] for r,v in peaks.items()),'receiving peaks')
    capacity=inspect_capacity(bills,raw,sc,p,flow,wh)
    table=inspect_calendar(raw['orders'],bills,raw['trips'],sc,engine['vehicle'],wh['calendar'])
    motion=inspect_motion(bills,raw,p)
    check(motion['unitsN']==sum(len(b['units']) for b in bills) and
          motion['shippedN']+capacity['handoff']['orders']==len(bills),'coverage')
    check(Counter(r['zone'] for r in raw['orders'])['ISO']==sum(b['hard'] for b in bills),'isolation')
    account=use.pop('byOwner')
    check(set(account)=={b['id'] for b in bills}|{u['id'] for b in bills for u in b['units']}|set(table),'unknown owner')
    result=dict(cuts=raw['cuts'],clock=times,motion=motion,leases=use,capacity=capacity,
              geometry=dict(envelopes=len(table),projectionPass=sum(v['centered'] for v in table.values()),
                            actualSafety=None,release=False))
    return result,account,table
