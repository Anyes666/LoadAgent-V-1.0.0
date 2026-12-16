"""Second pass over native results. No Java scheduler, no re-packing search."""
from collections import Counter, defaultdict
from . import admission
from experiments.linyi_warehouse import oracle
from .archive import check
from . import calendar_audit, intake_audit

# '+' keeps an instance across a queue. Stage slots are reserved for the whole order.
ROLES={**oracle._ROLES, "CHECKIN":"GATE PARK+", "BACK":"DOCK+ YARD PARK",
       "BEAM":"DOCK+ FORK INSPECTOR", "PARTITION":"DOCK+ FORK INSPECTOR",
       **intake_audit._ROLES}


def _ticks(payload, result, clock):
    p=payload['params']
    check(clock and all(type(x) is int and 0<=x<=p['maxS'] for x in clock)
          and clock==sorted(set(clock)) and result['last']==clock[-1], 'time order')
    ticks=set(clock)
    # No time step can exist outside the registered callbacks. At an exact
    # callback tie, a scheduled pulse can already be in the queue at completion.
    causes={0,*range(86400,p['horizonS']+1,86400)}
    causes.update(q['scan'] for q in result['orders'])
    causes.update(q['call'] for q in result['trips'])
    causes.update(op[4] for op in result['ops'])
    last=max(q['handed'] if q['kind']=='HOLD' else q['reserved'] for q in result['orders'])
    optional=set()
    for step in (p['stockS'],payload['design']['flow']['slotsHour']*3600):
        horizon=max(1,(last+step-1)//step)*step
        causes.update(range(step,horizon+1,step))
        if last==horizon:
            optional.add(last+step)
    check(causes<=ticks<=causes|optional,'unexplained or missing wake-up')
    return ticks


def _leases(payload, sc, result, orders, groups, stage, ticks):
    pools={**payload['params']['pools'],'REVIEW':sc['review'],**payload['design']['flow']['pools']}
    devices={f'{role}.{i}':(role,i) for role,n in pools.items() for i in range(1,n+1)}
    held, claims, peaks=Counter(),Counter(),dict.fromkeys(pools,0)
    changes=defaultdict(list)
    for row in result['locks']:
        who,dev,begin,end=oracle._array(row,4)
        check(dev in devices and who in groups and all(type(x) is int and x in ticks for x in (begin,end))
              and begin<end,'invalid locked interval')
        role,num=devices[dev]
        if role=='STAGE':
            check(stage.pop(who,None)==(begin,end),'storage position lost before physical transfer')
        else:
            held[who,dev,begin,end]+=1
        changes[role].extend(((begin,1,num),(end,-1,num)))
    check(not stage,'storage position missing')
    full=defaultdict(list)
    for role,times in changes.items():
        empty=set(range(1,pools[role]+1))
        since=None
        for sec,delta,num in sorted(times):
            if delta>0:
                check(empty and min(empty)==num,'busy instance or skipped idle instance')
                empty.remove(num)
                if not empty:
                    since=sec
                peaks[role]=max(peaks[role],pools[role]-len(empty))
            else:
                check(num not in empty,'instance released twice')
                if not empty:
                    if full[role] and full[role][-1][1]==since:
                        since=full[role].pop()[0]
                    full[role].append((since,sec))
                empty.add(num)
        check(len(empty)==pools[role],'remaining custody')
    for who,ops in groups.items():
        leases={}
        for _,step,queued,begin,end,used in ops:
            roles=intake_audit._ISO.get(step,ROLES[step]) if orders.get(who,{}).get('zone')=='ISO' else ROLES[step]
            keep={x.rstrip('+'):x.endswith('+') for x in roles.split()}
            by_role={devices[name][0]:name for name in used}
            check(keep.keys()==by_role.keys() and len(keep)==len(used)
                  and leases.keys()<=keep.keys(),'unexplained asset role')
            oracle._blocked(full,keep.keys()-leases.keys(),queued,begin)
            for role,dev in by_role.items():
                prior,start=leases.setdefault(role,(dev,begin))
                check(prior==dev,'custody switched while active')
                if not keep[role]:
                    claims[who,dev,start,end]+=1
                    del leases[role]
        check(not leases,'missing terminal release')
    check(held==claims,'operation-to-lock mismatch')
    return peaks


def inspect(payload,sc,result,clock):
    if sc['id']=='BASE':
        return oracle.verify(payload,sc,result,clock)
    try:
        ti=intake_audit.verify(payload,sc,result)
        tc=calendar_audit.verify(payload,sc,result)
        ticks=_ticks(payload,result,clock)
        p=payload['params']
        inputs=oracle._index(payload['variants'][sc['branch']])
        orders=oracle._index(result['orders'])
        trips=oracle._index(result['trips'])
        check(list(inputs)==list(orders) and ti['shipped']==tc['shipped'],'order book')
        active={k:q for k,q in inputs.items() if oracle._units(q)}
        flat=[u for q in active.values() for u in q['units']]
        units=oracle._index(flat)
        check(tc['units']==len(units) and all(all(a<=b for a,b in zip(u['mm'],p['stageEnvelopeMm']))
                                               for u in flat),'unit staging envelope')
        owners=orders.keys()|trips.keys()|units.keys()
        check(len(owners)==len(orders)+len(trips)+len(units) and 'SUPPLY' not in owners,'owner collision')
        check(all(a[3]<=b[3] for a,b in zip(result['ops'],result['ops'][1:])),'ops not in event order')
        groups=oracle._operations(result['ops'],owners,ticks)
        # The original cell starts on physical entry. Reuse the cell check with
        # its intake prefix projected to these two verified entry points.
        scan_groups=groups.copy()
        projected={}
        for key in active:
            q=orders[key]
            scans=[r for r in groups[key] if r[1] in ('SCAN','REVIEW')]
            scan_groups[key]=scans
            projected[key]=dict(q,scan=scans[0][2],reserved=q['zoneOut'] if q['reentry'] else q['inOut'])
        oracle._inhouse(projected,active,scan_groups,p)
        staged={}
        for tr in trips.values():
            feeds=[op[4] for op in groups[tr['id']] if op[1] in ('PRESENT','FORM_PRESENT')]
            for key,until in zip(tr['units'],feeds,strict=True):
                row=orders[key.rpartition('.')[0]]
                check(key not in staged and row['reserved']<row['ready']<=until,'staging')
                staged[key]=(row['reserved'],until)
        check(staged.keys()==units.keys(),'unit coverage')
        peaks=_leases(payload,sc,result,orders,groups,staged.copy(),ticks)
        queued={k:dict(q,decision=q['queueAt']) for k,q in orders.items() if k in active}
        oracle._admission(p,queued,active,staged,result['stock'])
        balance=oracle._stock(p,result['stock'],orders,inputs,ticks)
        fifo=admission.verify(payload,sc,result)
        check(balance==fifo['closingStock'] and peaks['STAGE']==fifo['stagePeak'],'independent stock check')
        return dict(status='PASS',orders=len(orders),shipped=len(active),held=len(orders)-len(active),trips=len(trips),
                    units=len(units),ops=len(result['ops']),locks=len(result['locks']),capacity_peak=peaks,
                    closing_stock=balance,clock_ticks=len(clock),last_s=clock[-1],intake=ti,calendar=tc,admission=fifo)
    except (KeyError,TypeError,AttributeError,IndexError,ArithmeticError) as e:
        raise ValueError('malformed clock or ledger') from e


def cross(results):
    """Compare exposures without redefining the denominators to hide losses."""
    def shipped(k):
        return {q['id'] for q in results[k]['orders'] if q['exit'] is not None}
    core=shipped('GUARD')
    check(all(shipped(k)==core for k in ('TIGHT','TRIM','SCALE')) and core<shipped('BASE'),'guard population')
    alt=shipped('RETURN')
    check(core<alt and shipped('STRICT')<alt and all(shipped(k)==alt for k in ('FLEET','MIX','TIER','FOUR','JOIN')),
          'transport sample')
    added={q['id'] for q in results['RETURN']['orders'] if q['reentry']}
    check(added==alt-core and added.isdisjoint(shipped('BASE')),'recovered set')
    # Pure tare scaling cannot alter a fixed service time or position. Actual clock
    # equality is a finding, not a criterion for the capacity experiment.
    def same(a,b):
        return {k:results[a][k]==results[b][k] for k in ('orders','ops','locks','stock','cuts')}
    return dict(retained=len(core),rescanned=len(added),extraRisk=len(shipped('BASE')-core),stricterRemoved=len(alt-shipped('STRICT')),
                guard_trim=same('GUARD','TRIM'),trim_scale=same('TRIM','SCALE'),
                cohort=len(alt),sameCohort=['RETURN','FLEET','MIX','TIER','FOUR','JOIN'])
