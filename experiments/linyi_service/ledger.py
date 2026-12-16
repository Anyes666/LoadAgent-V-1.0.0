"""Analytic ledgers over native custody transitions. Only the admission contract affects movement."""
from collections import Counter
from math import ceil,prod
from statistics import median
from .archive import DESIGN,check
from . import accounts,delays

DUE=DESIGN['warehouse']['deadlineS']


def stats(values):
    arr=sorted(values)
    n=len(arr)
    return dict(n=n,total=sum(arr),mean=sum(arr)/n if n else None,median=median(arr) if n else None,
                p95=arr[ceil(.95*n)-1] if n else None,maximum=arr[-1] if n else None)


def order(b,row,staff,fees,reservation):
    ids=[u['id'] for u in b['units']]
    sent=row['exit'] is not None
    check(sent==bool(ids)==(row['handed'] is None) and row['scan']==b['scans'][0],'ticket closure')
    s=row['scanStart']
    amount=staff[b['id']]+sum(staff[uid] for uid in ids)
    after=row['exit']-s if sent else None
    total=row['exit']-row['scan'] if sent else None
    segments=dict(outside=row['inAt']-row['scan'],receipt=s-row['inAt'],screen=row['decision']-s)
    if sent:
        segments.update(review=row['queueAt']-row['decision'],reserve=row['reserved']-row['queueAt'],
                        make=row['ready']-row['reserved'])
        check(sum(reservation.values())==segments['reserve'],'reservation account')
    else:
        segments.update(reviewWait=row['zoneAt']-row['decision'],put=row['hold']-row['zoneAt'],
                        exam=row['assessed']-row['hold'],window=row['confirm']-row['assessed'],
                        transfer=row['handed']-row['confirm'])
        check(sum(segments.values())==row['handed']-row['scan'],'exception path')
    return dict(row,lane=b['lane'],stop=b['stop'],pieces=b['pieces'],weightG=b['weightG'],declaredMm3=b['declaredMm3'],
                hard=b['hard'],generic=b['generic'],tareG=sum(u['tareG'] for u in b['units']),unitIds=ids,
                **{key:fees[key] for key in accounts.MODES},staffS=amount,leadS=after,leadA=total,
                timeS=after<=DUE if sent else None,timeA=total<=DUE if sent else None,
                receiptProxy=None,actualDelivery=None,confirmedPenaltyFen=None,segments=segments,
                shortage=reservation,released=False)


def trip(v,units,index,staff,projection,road,tail,gate):
    cargo=[units[uid] for uid in v['units']]
    manifest=[index[k] for k in v['orders']]
    split=accounts.allocate(manifest,staff[v['id']])
    tare=sum(u['tareG'] for u in cargo)
    volume=sum(o['declaredMm3'] for o in manifest)
    check(v['grossG']==sum(o['weightG'] for o in manifest)+tare and
          v['outerMm3']==sum(prod(u['mm']) for u in cargo)>=volume
          and v['mixed']==bool(split['A'] and split['B']),'physical account')
    area=sum(u['mm'][0]*u['mm'][1] for u in cargo)
    check(road['n']>0 and 0<road['min_s']<=road['median_s']<=road['max_s']
          and not road['paired_before_cutoff_n'],'post-exit interval')
    unloading=tail['setupS']+tail['receiptS']+len(cargo)*tail['unloadPerUnitS']
    when={tag:v['exit']+road[k+'_s']+unloading for tag,k in
          [('earlyProxy','min'),('receiptProxy','median'),('lateProxy','max')]}
    for o in manifest:
        r=o['segments']
        r.update(collect=v['close']-o['ready'],supply=v['call']-v['close'],approach=v['arrive']-v['call'],
                 gate=v['check']-v['arrive'],dock=v['back']-v['check'],load=v['exit']-v['back'])
        check(all(t>=0 for t in r.values()) and sum(r.values())==o['leadA'] and v['exit']==o['exit']
              and o['leadS']==v['exit']-o['scanStart'],'non-overlapping intervals')
        o['receiptProxy']=when['receiptProxy']
    truck_wait=max(v['ready']-v['check'],0);cargo_wait=max(v['check']-v['ready'],0)
    q=v['check']-v['arrive']-gate
    apron=v['back']-max(v['ready'],v['check'])
    service=v['exit']-v['back']
    check(truck_wait==0 and min(q,apron)>=0 and q+gate+apron+service==v['exit']-v['arrive']
          and v['exit']-v['ready']==cargo_wait+apron+service,'wait split')
    return dict(v,**when,timeS=all(o['timeS'] for o in manifest),timeA=all(o['timeA'] for o in manifest),
         tardyS=sum(not o['timeS'] for o in manifest),tareG=tare,declaredMm3=volume,areaMm2=area,
         projection=projection,account=split,roadPairs=road['n'],roadProxyS=road['median_s'],
         arrivalProxy=v['exit']+road['median_s'],unloadProxyS=unloading,actualArrival=None,promisedArrival=None,
         actualVehicleProfit=None,reportedVehicleMargin=None,actualSafety=None,cargoWaitS=cargo_wait,
         truckWaitS=truck_wait,gateQueueS=q,dockQueueS=apron,loadingS=service,release=False)


def time_breakdown(rows):
    keys=sorted({k for o in rows for k in o['segments']})
    return {k:stats(o['segments'][k] for o in rows) for k in keys}


def describe(sc,raw,trips,orders,use,admission,outside):
    sent=[o for o in orders if o['exit'] is not None]
    late=[o for o in sent if not o['timeS']]
    ext=[o for o in orders if o['handed'] is not None]
    new=[o for o in sent if o['kind']=='NEW']
    check(sent and len(sent)+len(ext)==len(orders) and all(o['timeS'] or not o['timeA'] for o in sent),'cohort')
    staff=sum(o['staffS'] for o in ext)
    work=sum(v['account']['staffS'] for v in trips)
    check(staff+work==use['personS'],'human effort reconciles')
    lead=stats(o['leadS'] for o in sent)
    base=dict(n=len(orders),shipped=len(sent),trips=len(trips),transferred=len(ext),
            newN=len(new),mixed=sum(v['mixed'] for v in trips),onTimeS=sum(o['timeS'] for o in sent),
            onTimeA=sum(o['timeA'] for o in sent),allOnTime=sum(v['timeS'] for v in trips),
            centered=sum(v['projection']['centered'] for v in trips),staffS=staff+work,unshippedS=staff,
            outsidePeak=outside['peakOrders'],grossG=sum(v['grossG'] for v in trips),tareG=sum(o['tareG'] for o in sent),
            outerMm3=sum(v['outerMm3'] for v in trips),declaredMm3=sum(o['declaredMm3'] for o in sent),
            areaMm2=sum(v['areaMm2'] for v in trips),leadMedianS=lead['median'],leadP95S=lead['p95'])
    proxy={field:stats(o[field] for o in trips) for field in ('cargoWaitS','truckWaitS','gateQueueS','dockQueueS','loadingS','roadProxyS')}
    time=dict(leadS=lead,leadA=stats(o['leadA'] for o in sent),
              proxyToReceiptS=stats(o['receiptProxy']-o['scanStart'] for o in sent),
              proxyToReceiptA=stats(o['receiptProxy']-o['scan'] for o in sent),
              toScanAll=stats(o['scanStart']-o['scan'] for o in orders),
              toScanSent=stats(o['scanStart']-o['scan'] for o in sent),
              masked=sum(o['timeS'] and not o['timeA'] for o in sent),
              beforeScanOver48=sum(o['scanStart']-o['scan']>DUE for o in orders),
              isolated=sum(o['hard'] for o in ext),newOnTimeS=sum(o['timeS'] for o in new),
              newOnTimeA=sum(o['timeA'] for o in new),lateBeyondS=stats(o['leadS']-DUE for o in late),
              handoffS=stats(o['handed']-o['scanStart'] for o in ext),
              handoffA=stats(o['handed']-o['scan'] for o in ext),
              pendingBeyondS=sum(o['handed']-o['scanStart']>DUE for o in ext),
              at72=raw['cuts'][-1],lastExit=max(v['exit'] for v in trips),lastHandoff=max(o['handed'] for o in ext),
              ticketStages=time_breakdown(sent),lateStages=time_breakdown(late),exceptionStages=time_breakdown(ext),
              supplyQueue=admission,outside=outside,vehicle=proxy)
    appeals=Counter()
    for v in trips:
        for m in accounts.MODES:
            appeals[m]+=sum(v['account'][k][m] for k in accounts.OWNERS if v['account'][k])
    check(all(appeals[m]==sum(o[m] for o in sent) for m in accounts.MODES),'recognized only once')
    withholding={m:sum(o[m] for o in ext) for m in accounts.MODES}
    arrivals={m:sum(o[m] for o in orders) for m in accounts.MODES}
    check(all(appeals[m]+withholding[m]==arrivals[m] for m in accounts.MODES),'revenue coverage')
    return dict(base=base,alerts=time,recognized=appeals,held=withholding,totalRegistration=arrivals,
                additionalStaffFen=work,unrecognizedExternalCostFen=None,penaltyFen=None,netResultKnown=False,
                gates=dict(realDispatch=False,observedPunctuality=None,actualProfit=None,delivered=None))


def build(engine,sc,raw,checklist,owned,items,roads,tail,charges):
    bills=engine['variants'][sc['branch']]
    units={u['id']:u for b in bills for u in b['units']}
    wh,params=engine['warehouse'],engine['params']
    wait,reasons=delays.admission(raw,bills,wh,sc,params)
    outside=delays.outside(raw,bills,engine['flow'])
    check(outside['peakOrders']==checklist['capacity']['outside']['peakOrders']
          and outside['waitingS']==checklist['capacity']['outside']['waitSumS'],'outside proof')
    rows=[order(b,r,owned['staff'],items[b['id']]['fees'],reasons.get(b['id'],{}))
                for b,r in zip(bills,raw['orders'],strict=True)]
    index={r['id']:r for r in rows}
    fleet=[trip(v,units,index,owned['staff'],owned['projection'][v['id']],roads[v['stop']],tail,
                    params['checkS']) for v in raw['trips']]
    report=describe(sc,raw,fleet,rows,checklist['leases'],wait,outside)
    levels,detail,bounds,groups=accounts.screen(fleet,bills,items,engine['vehicle'],not sc['mix'],
                                               report['base']['unshippedS'],charges)
    report.update(finance=levels,frontier=bounds)
    case=dict(sc,**{k:raw[k] for k in ('ops','stock','locks','cuts','last')},people=wh['people'],orders=rows,
              trips=fleet,units=units,capacity=checklist['capacity'],roles=checklist['leases']['roles'],summary=report['base'])
    return case,report,dict(quotes=detail,groups=groups)
