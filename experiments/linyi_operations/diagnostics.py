"""Post-run necessary conditions only. Do not change any native order or event."""
from collections import Counter, defaultdict
from math import ceil, prod
from .archive import DESIGN, check
from .ledger import stats


def _peak_count(records, column, limit):
    """Even the smallest records cannot all stay. Ignore all other dimensions."""
    total=0
    for n,value in enumerate(sorted(r[column] for r in records)):
        if total+value>limit:
            return n
        total+=value
    return len(records)


def without_receiver(rows,factor):
    """Unavoidable deficit if every nonreturnable exception has to stay for the cohort.

    Subtract only the final, externally handed-off tickets. The estimate ignores
    splitting; deliberate re-entry jobs are omitted, making the deficit optimistic.
    """
    flow=DESIGN['flow']
    group=defaultdict(list)
    slots=defaultdict(list)
    for q in rows:
        if q['handed'] is None:
            continue
        check(q['zone'] in ('WAIT','ISO') and not q['reentry'] and q['exit'] is None and
              q['confirm']<q['handed'] and q['assessed']<q['confirm'],'custody counterfactual')
        use=((q['declaredMm3']*6+4)//5,q['weightG'],1)
        group[q['zone']].append(use)
        slots[q['confirm']].append(use)
    result={}
    for zone in ('WAIT','ISO'):
        n,c,seats=flow['limits'][zone]
        cap=[n*10**9//factor,c*10**6//factor,seats//factor]
        asks=group[zone]
        total=[sum(x[k] for x in asks) for k in range(3)]
        maximum=min(_peak_count(asks,i,c) for i,c in enumerate(cap))
        result[zone]=dict(demand=total,available=cap,shortage=[max(0,x-lim) for x,lim in zip(total,cap)],
                           atLeastOutside=len(asks)-maximum)
    n,c,seats=flow['handoff']
    cap=[n*10**9,c*10**6,seats]
    usage=[[sum(x[i] for x in xs) for i in range(3)] for _,xs in sorted(slots.items())]
    check(all(0<x<=cap[i] for wave in usage for i,x in enumerate(wave)),'handoff peak')
    lower=max((sum(w[i] for w in usage)+limit-1)//limit for i,limit in enumerate(cap))
    check(lower<=len(usage),'handoff count')
    return dict(zones=result,minimumOutside=sum(x['atLeastOutside'] for x in result.values()),
                waves=len(slots),minWaves=lower,first=min(slots,default=None),last=max(slots,default=None))


def frame_cases(tickets,trace):
    """Test 0/50/100% fixed weight at unchanged contents. Nominal pallet weight stays fixed."""
    buckets=defaultdict(Counter)
    per_ticket={}
    for ticket in tickets:
        units=ticket['units']
        if not units:
            continue
        k=ticket['id']
        family=units[0]['carrier']
        origin=trace[k]
        grams=ticket['weightG']
        if family=='PALLET':
            mass=[sum(u['tareG'] for u in units)]*3
            reference=units
        else:
            records={v['id']:v for v in origin['trace']}
            check(records.keys()=={u['id'] for u in units},'unchanged units')
            mass=[sum(t['tareGByFixedPct'][k] for t in records.values()) for k in ('0','50','100')]
            reference=[{'mm':records[u['id']]['oldMm']} for u in units]
        check(0<mass[0]<=mass[1]<=mass[2] and mass[1]==sum(u['tareG'] for u in units),'weight assumption')
        bounds=dict(netG=grams,minG=mass[0],centralG=mass[1],fixedG=mass[2],oldVolume=sum(prod(u['mm']) for u in reference),
                    volume=sum(prod(u['mm']) for u in units),units=len(units),tickets=1,
                    heavyMin=int(mass[0]>grams),heavyCentral=int(mass[1]>grams),heavyFixed=int(mass[2]>grams))
        per_ticket[k]=dict(bounds,carrier=family)
        for name in (family,'ALL'):
            buckets[name].update(bounds)
    return dict(buckets),per_ticket


def factor_decomposition(rows):
    """Show where a shift from the frozen estimated arrival to the simulated scan changes labels."""
    normal=[q for q in rows if q['exit'] is not None]
    changed=[q for q in normal if q['onTimeS'] and not q['onTimeA']]
    worst=sorted(changed,key=lambda q:(-q['scanLagS'],q['id']))
    reasons=Counter()
    for q in changed:
        before=q.get('inAt',q['scan'])-q['scan']
        gate=q['scanLagS']-before
        overage=q['leadA']-48*3600
        check(0<overage<=before+gate,'clock difference')
        reasons['outsideSufficient' if before>=overage else 'needsGateLag']+=1
    return dict(n=len(changed),dependsOn=dict(reasons),changedLag=stats(q['scanLagS'] for q in changed),
                fullLag=stats(q['scanLagS'] for q in normal)),[q['id'] for q in worst]


def ticket_bound(values, limit, goal):
    """If j trucks qualify, at most j*limit distinct tickets must cover j*goal.

    The descending prefix is an upper bound even when no such truck fits.
    A failed prefix implies no longer prefix can meet the per-truck average.
    """
    income=sorted(values,reverse=True)
    check(limit>0 and goal>0 and all(type(x) is int and x>=0 for x in income),'ticket bound')
    partial=0
    for j in range(1,min(len(income),sum(income)//goal)+1):
        partial+=sum(income[(j-1)*limit:j*limit])
        if partial<goal*j:
            return j-1
    return min(len(income),sum(income)//goal)


def competition(rows, trips, raw, prices):
    """Ceilings by actual compatibility. No assumed booking times or extra vehicles."""
    # Deliberately give every compatible group access to the largest vehicle, ignore
    # length, cell throughput, available appointments, and fixed charges. One unit
    # takes one place even when above another unit.
    names=('network','point','family','mix')
    cells={key:defaultdict(Counter) for key in names}
    billed=defaultdict(list)
    by_id={q['id']:q for q in raw}
    limit=DESIGN['fleet']['maxUnits']
    goal=DESIGN['money']['targetFen']
    for r in rows:
        if r['exit'] is None:
            continue
        b=by_id[r['id']]
        group=b['units'][0]['carrier']
        mx='PALLET-BAG' if group in DESIGN['fleet']['partition']['classes'] else group
        for method,identifier in zip(names,(0,r['stop'],(r['stop'],group),(r['stop'],mx)),strict=True):
            item=cells[method][identifier]
            billed[method,identifier].append(prices[r['id']])
            item['n']+=len(b['units'])
            item['freightFen']+=prices[r['id']]['freightFen']
            item['netFreightFen']+=prices[r['id']]['netFreightFen']
    results={}
    for method,groups in cells.items():
        totals=list(groups.values())
        minimum=sum(ceil(x['n']/limit) for x in totals)
        rec={'groupCount':len(groups),'minVehicles':minimum}
        for key in ('freightFen','netFreightFen'):
            capped=sum(ticket_bound([b[key] for b in billed[method,ident]],limit,goal) for ident in groups)
            rec[key]=dict(maxAtZero=sum(x[key]//goal for x in totals),ticketCountBound=capped,
                          deficitFen=sum(max(0,ceil(x['n']/limit)*goal-x[key]) for x in totals),
                          maxGroupFen=max(x[key] for x in totals))
        results[method]=rec
    check(results['network']['minVehicles']<=len(trips),'capacity lower bound')
    return results


def derive(sc,payload,items,trace,prices):
    raw=payload['tickets'] if sc['id']=='BASE' else payload['variants'][sc['branch']]
    rows=items['orders']
    clocks,ids=factor_decomposition(rows)
    mass,by_bill=({}, {}) if sc['id'] in ('BASE','GUARD','TIGHT','TRIM') else frame_cases(raw,trace)
    answer=dict(noReceiver=None if sc['id']=='BASE' else without_receiver(rows,sc['factor']),
              bounds=competition(rows,items['trips'],raw,prices),mass=mass,clocks=clocks)
    return answer,dict(clockAffected=ids,weights=by_bill)


def remeasure(payload, trace, profiles):
    """Static alternatives only. Retain F11 membership and all non-geometric screens."""
    from .packing import layout
    likely={q['id'] for q in payload['variants']['return'] if q['reentry']}
    previous=[q for q in payload['variants']['old'] if q['reason']=='FORM_LIMIT']
    truck=payload['vehicles'][DESIGN['fleet']['base']]
    result={}
    for label in ('0','50','100'):
        allowed=set()
        reasons=Counter()
        for q in previous:
            key=q['id']
            if q['hard']:
                reasons['blocked']+=1
                continue
            rec=trace[key]['trace']
            if not rec:
                reasons['noUnit']+=1
                continue
            parts=profiles[key]['base']['parts']
            check(len(parts)==len(rec) and sum(x['net_g'] for x in parts)==q['weightG'],'original parts')
            units=[]
            for part,item in zip(parts,rec,strict=True):
                check(part['mm']==item['oldMm'] and part['tare_g']==item['tareGByFixedPct']['100'],'tare lineage')
                units.append(dict(id=item['id'],carrier=q['hint'],mm=item['newMm'],
                                  grossG=part['net_g']+item['tareGByFixedPct'][label]))
            if layout(units,truck) is None:
                reasons['singleRowInfeasible']+=1
            else:
                allowed.add(key)
        result[label]=dict(tested=len(previous),fit=len(allowed),new=len(allowed-likely),lost=len(likely-allowed),
                           reasons=dict(reasons))
        if label=='50':
            check(allowed==likely,'conditional population')
    return result
