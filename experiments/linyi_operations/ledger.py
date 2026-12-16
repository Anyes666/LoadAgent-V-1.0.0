"""Ticket, truck and custody ledgers. Integer seconds, mm, grams, fen.

The transport stage is a retrospective, one-stop diagnostic only. No monetary or
road fields reach the scheduler. None of the reconstructed values is a release.
"""
from collections import Counter, defaultdict
from math import prod, ceil
from statistics import median
from .archive import check, DESIGN

DAY=86400
FEE_KEYS=('freightFen','netFreightFen','settledLineFen','reportedTicketFen')
TARGET=DESIGN['money']['targetFen']


def ratio(num,den):
    return num/den if den else None


def stats(numbers):
    xs=sorted(numbers)
    n=len(xs)
    return dict(n=n,sum=sum(xs) if n else None,mean=ratio(sum(xs),n),p50=median(xs) if n else None,
                p95=xs[ceil(.95*n)-1] if n else None,max=xs[-1] if n else None)


def fees(rows):
    """Do not silently replace a missing fee with zero or assign a statement to another truck."""
    check(rows and all(r.keys()>=set(FEE_KEYS) for r in rows),'fee join')
    answer={}
    for key in FEE_KEYS:
        xs=[r[key] for r in rows]
        check(all(x is None or type(x) is int for x in xs),'currency precision')
        answer[key]=sum(xs) if None not in xs else None
        answer[key+'Missing']=xs.count(None)
    for key in ('freightFen','netFreightFen'):
        check(answer[key] is not None and all(r[key]>=0 for r in rows),'missing or negative income proxy')
    return answer


def income(rows):
    value=fees(rows)
    return {**value,'thresholdFen':TARGET,'grossRoomFen':value['freightFen']-TARGET,
            'netRoomFen':value['netFreightFen']-TARGET,'reportedVehicleMarginFen':None,'actualQuoteFen':None,
            'recognizedRevenueFen':None,'actualDirectMarginFen':None,'historicalVehicleId':None,
            'actualPenaltyFen':None,'clearedForRelease':False}


def vehicle(trip,prices,road,units,vehicles,gate,downstream):
    """Audit the two waits at check-in, separately record waits before gate service."""
    key=trip.get('vehicle',DESIGN['fleet']['base'])
    truck=vehicles[key]
    cargo=[units[i] for i in trip['units']]
    decks,panels=trip.get('decks',[]),trip.get('dividers',[])
    tier=DESIGN['fleet']['tier']
    part=DESIGN['fleet']['partition']
    fitting_g=len(decks)*tier['beamG']+len(panels)*part['tareG']
    fitting_mm3=len(decks)*prod(tier['beamMm'])+len(panels)*prod(part['mm'])
    net=sum(x['netG'] for x in cargo)
    tare=sum(x['tareG'] for x in cargo)
    declared=sum(x['declaredMm3'] for x in cargo)
    length=sum(u['mm'][0] for i,u in enumerate(cargo,1) if i not in decks)
    gross=net+tare+fitting_g
    envelope=sum(prod(x['mm']) for x in cargo)+fitting_mm3
    check(gross==trip['grossG'] and envelope==trip['outerMm3'] and length==trip.get('lengthMm',length),
          'fittings, vehicle or weight')
    check(0<gross<=truck['payload_g'] and envelope<=truck['limit_mm3'] and length<=truck['mm'][0],'vehicle limit')
    early=trip['arrive']
    checkin=trip['check']
    ready=trip['ready']
    outside=checkin-early-gate
    waiting=ready-checkin
    truck_wait=max(waiting,0)
    cargo_wait=max(-waiting,0)
    dock=trip['back']-max(checkin,ready)
    service=trip['exit']-trip['back']
    check(min(outside,dock,service)>=0 and cargo_wait*truck_wait==0 and service>0 and
          trip['exit']-early==outside+gate+truck_wait+dock+service and
          trip['exit']-ready==cargo_wait+dock+service,'wait intervals')
    check(road['paired_before_cutoff_n']==0 and road['n'] and
          0<road['min_s']<=road['median_s']<=road['max_s'],'road window')
    # One receiving station with no downstream queue. Never feed future records into booking.
    rig_s=len(decks)*(tier['mountS']+tier['extraS'])+len(panels)*part['mountS']
    dest_s=downstream['setupS']+len(cargo)*downstream['unloadPerUnitS']+rig_s
    after=dest_s+downstream['receiptS']
    estimates={label:trip['exit']+road[stat+'_s']+after
               for label,stat in (('earlyProxy','min'),('receiptProxy','median'),('lateProxy','max'))}
    money=income([prices[k] for k in trip['orders']])
    return dict(trip,**money,**estimates,vehicle=key,lengthMm=length,dividers=panels,decks=decks,
                unitCount=len(cargo),ticketCount=len(trip['orders']),declaredMm3=declared,netG=net,
                tareG=tare,mountG=fitting_g,mountMm3=fitting_mm3,truckMm=truck['mm'],
                limitMm3=truck['limit_mm3'],payloadG=truck['payload_g'],
                lengthShare=length/truck['mm'][0],outerShare=envelope/truck['limit_mm3'],
                declaredShare=declared/truck['limit_mm3'],massShare=gross/truck['payload_g'],
                outsideS=outside,checkS=gate,truckWaitS=truck_wait,cargoWaitS=cargo_wait,dockQueueS=dock,
                serviceS=service,afterCloseS=trip['call']-trip['close'],atSiteS=trip['exit']-early,
                beforeCheckinCargoS=max(0,early-ready),laneServiceS=dest_s,receiptS=downstream['receiptS'],
                mountServiceS=rig_s,roadPairs=road['n'],roadProxyS=road['median_s'],
                arrivalProxy=trip['exit']+road['median_s'],actualArrival=None,actualReceipt=None,
                promisedArrival=None,onTimeDelivery=None,actualCenterOfMass=None,actualAxleLoads=None)


def ticket(row,raw,truck,scan_start,fee,legacy):
    """One exclusive sequence of ticket states, independent of the reservation accounts."""
    a=row['scan']
    s=scan_start
    leave=row['exit']
    handed=row.get('handed')
    hold=row['kind']=='HOLD'
    reenter=row.get('reentry',False)
    check(s>=a and (leave is None)==hold and (handed is not None)==(hold and not legacy),'terminal custody')
    # Segment lengths include queuing. They are not individual labor times.
    seq=[]
    mark=a
    def to(key,when):
        nonlocal mark
        check(type(when) is int and when>=mark,'ticket clock '+key)
        seq.append([key,mark,when])
        mark=when
    if not legacy:
        to('upstream',row['inAt'])
    to('unloadQueue',s)
    to('screen',row['screen'])
    to('review',row['decision'])
    if (hold or reenter) and not legacy:
        to('zoneQueue',row['zoneAt'])
        to('put',row['hold'])
        to('examine',row['assessed'])
        if reenter:
            to('repack',row['queueAt'])
        else:
            to('awaitReceiver',row['confirm'])
            to('handoff',handed)
    extras={}
    if not hold:
        check(truck and row['trip']==truck['id'] and row['exit']==truck['exit'],'trip ticket')
        to('reservation',row['reserved'])
        if not legacy:
            to('rejoin' if reenter else 'feed',row['zoneOut'] if reenter else row['inOut'])
        to('workcell',row['ready'])
        to('collect',truck['ready'])
        to('waitVehicle',max(truck['check'],truck['ready']))
        to('waitBay',truck['back'])
        to('dock',leave)
        extras=dict(vehicle=truck['vehicle'],close=truck['close'],call=truck['call'],check=truck['check'],
                    closingAfterReserveS=truck['close']-row['reserved'],receiptProxy=truck['receiptProxy'],
                    earlyProxy=truck['earlyProxy'],lateProxy=truck['lateProxy'],receiptLeadProxyS=truck['receiptProxy']-a)
    check(mark==(leave if not hold else row['decision'] if legacy else handed)
          and sum(v-u for _,u,v in seq)==mark-a,'ticket time balance')
    return dict(row,**extras,**fee,scanStart=s,reentry=reenter,handed=handed,segments=seq,
                externalState=('NO_OUTCOME' if hold and legacy else 'OUTSIDE_UNCONFIRMED' if hold else 'DEPARTED'),
                risk=bool(raw['flags'] or raw.get('hard')),generic=raw.get('generic'),lane=raw['lane'],stop=raw['stop'],
                unitCount=len(raw['units']),pieces=raw['pieces'],weightG=raw['weightG'],declaredMm3=raw['declaredMm3'],
                tareG=sum(x['tareG'] for x in raw['units']) if not hold else None,
                leadA=None if hold else leave-a,leadS=None if hold else leave-s,scanLagS=s-a,
                backedByFieldScan=False,confirmedPenaltyFen=None,customerDelivered=None)


def cut(tickets,t,deadline):
    """Physical state counts and uncredited external responsibility are deliberately separate."""
    current=[q for q in tickets if q['scan']<=t]
    counts=Counter()
    states=Counter()
    for q in current:
        sent=q['exit'] is not None and q['exit']<=t
        returned=q.get('handed') is not None and q['handed']<=t
        sitting=q.get('hold') is not None and q['hold']<=t and q.get('zoneOut') is None
        if sent:
            status='departed'
        elif returned:
            status='handed'
        elif sitting:
            status='legacyHold'
        else:
            status=next((key for key,b,e in q['segments'] if b<=t<e),None)
        check(status,'unlocated order')
        states[status]+=1
        counts['shipped' if sent else 'external' if returned else 'legacy' if sitting else 'inProcess']+=1
        for name,origin in (('A',q['scan']),('S',q['scanStart'])):
            if origin>t:
                counts[name+'NotStarted']+=1
                continue
            excess=(q['exit'] if sent else t)-origin-deadline
            if sent:
                phase='Late' if excess>0 else 'OnTime'
            elif excess<=0:
                phase='Pending'
            else:
                phase='ExternalOver' if returned else 'LegacyOver' if sitting else 'OpenOver'
            counts[name+phase]+=1
            if excess>0:
                counts[name+'Exposure']+=1
                counts[name+'ExcessS']+=excess
    base={k:counts[k] for k in ('shipped','external','legacy','inProcess')}
    check(sum(base.values())==len(current),'snapshot discrepancy')
    for name in 'AS':
        fields=('OnTime','Late','ExternalOver','LegacyOver','OpenOver','Pending','NotStarted')
        check(sum(counts[name+k] for k in fields)==len(current)
              and counts[name+'Late']+counts[name+'OnTime']==counts['shipped'],'deadline denominator')
        for field in (*fields,'Exposure','ExcessS'):
            base[name+field]=counts[name+field]
    return dict(base,at=t,n=len(current),states=dict(states))


def stages(rows):
    values=defaultdict(list)
    for q in rows:
        for k,b,e in q['segments']:
            values[k].append(e-b)
    return {k:stats(v) for k,v in values.items()}


def occupied(rows,raw,sc):
    """Capacity reservations, not a double count of physical inventory during PUT."""
    if sc['id']=='BASE':
        return None
    usage={}
    for name in ('IN','WAIT','ISO'):
        eligible=rows if name=='IN' else [q for q in rows if q['zone']==name]
        caps=DESIGN['flow']['limits'][name]
        div=1 if name=='IN' else sc['factor']
        cap=(caps[0]*10**9//div,caps[1]*10**6//div,caps[2]//div)
        keys=('inAt','inOut') if name=='IN' else ('zoneAt','zoneOut')
        changes=defaultdict(lambda:[0,0,0])
        for q in eligible:
            d=raw[q['id']]
            volume=(d['declaredMm3']*6+4)//5
            for sign,key in zip((1,-1),keys):
                for i,v in enumerate((volume,d['weightG'],1)):
                    changes[q[key]][i]+=sign*v
        latest=[0,0,0]
        peak=[0,0,0]
        integral=[0,0,0]
        timeline=[]
        before=0
        for sec,delta in sorted(changes.items()):
            for i in range(3):
                integral[i]+=latest[i]*(sec-before)
                latest[i]+=delta[i]
                check(0<=latest[i]<=cap[i],'capacity')
                peak[i]=max(peak[i],latest[i])
            timeline.append([sec,*latest])
            before=sec
        check(not any(latest),'capacity not returned')
        usage[name]=dict(cap=cap,peak=peak,integral=integral,timeline=timeline)
    return usage

def commercial(trucks,raw,prices):
    """Optimistic ceilings use no actual quotes. Every ticket consumes >= 1 of 7 slots."""
    carried=[k for tr in trucks for k in tr['orders']]
    check(len(set(carried))==len(carried) and set(carried)=={k for k,q in raw.items() if q['units']},'money population')
    bills=[prices[k] for k in carried]
    total=fees(bills)
    all_costs=fees(list(prices.values()))
    for key in FEE_KEYS:
        if total[key] is not None:
            check(total[key]==sum(t[key] for t in trucks),'vehicle fee bridge')
    upper={}
    for field in FEE_KEYS[:2]:
        col={}
        for method in ('all','lane','stop','family','mix'):
            groups=defaultdict(list)
            for i in carried:
                q=raw[i]
                carrier=q['units'][0]['carrier']
                mix='PB' if carrier in ('PALLET','BAG') else carrier
                k=dict(all=1,lane=q['lane'],stop=q['stop'],family=(q['stop'],carrier),mix=(q['stop'],mix))[method]
                groups[k].append(prices[i][field])
            maximum=DESIGN['fleet']['maxUnits']
            ceiling=max(sum(sorted(vals,reverse=True)[:maximum]) for vals in groups.values())
            col[method]=dict(groups=len(groups),tenableWithPooling=sum(sum(vals)//TARGET for vals in groups.values()),
                             sevenTicketCeilingFen=ceiling,notExcludedByTicketBound=ceiling>=TARGET,
                             groupsPassingCeiling=sum(sum(sorted(vals,reverse=True)[:maximum])>=TARGET for vals in groups.values()))
        upper[field]=col
    return dict(targetFen=TARGET,attached=total,researchCohort=all_costs,thresholdSumFen=len(trucks)*TARGET,
                grossZeroQuoteCount=sum(t['grossRoomFen']>=0 for t in trucks),
                netZeroQuoteCount=sum(t['netRoomFen']>=0 for t in trucks),
                grossShortfallFen=sum(max(0,-t['grossRoomFen']) for t in trucks),
                netShortfallFen=sum(max(0,-t['netRoomFen']) for t in trucks),
                bestGrossRoomFen=max(t['grossRoomFen'] for t in trucks),bestNetRoomFen=max(t['netRoomFen'] for t in trucks),
                oneSidedBounds=upper,actualMarginCoverage=0,actualQuoteCoverage=0,actualPenaltyCoverage=0,
                historicallyLinkedTickets=0,netMethodKnown=False)


def operating(payload,sc,result,prices,roads,downstream):
    params=payload['params']
    base=sc['id']=='BASE'
    cohort=payload['tickets'] if base else payload['variants'][sc['branch']]
    raw={q['id']:q for q in cohort}
    check(raw.keys()==prices.keys() and len(raw)==len(cohort),'required income coverage')
    units={u['id']:u for q in cohort for u in q['units']}
    trips=[vehicle(tr,prices,roads[tr['stop']],units,payload['vehicles'],params['checkS'],downstream) for tr in result['trips']]
    lookup={tr['id']:tr for tr in trips}
    scan={who:start for who,op,_,start,*_ in result['ops'] if op=='SCAN'}
    rows=[ticket(q,raw[q['id']],lookup.get(q['trip']),scan[q['id']],prices[q['id']],base)
          for q in result['orders']]
    sent=[q for q in rows if q['exit'] is not None]
    held=[q for q in rows if q['exit'] is None]
    transfer=[q for q in held if q['handed'] is not None]
    deadline=params['deadlineS']
    stop=params['horizonS']
    cuts=[cut(rows,i*DAY,deadline) for i in (1,2,3)]
    for snap,native in zip(cuts,result['cuts'],strict=True):
        check([snap['at'],snap['shipped'],snap['n']-snap['shipped'],snap['AExposure']]==native[:4],'snapshot against native')
        if not base:
            check([snap['external'],snap['states'].get('upstream',0)]==native[4:],'new cut columns')
    use=occupied(rows,raw,sc)
    areas=({k:{f:v for f,v in x.items() if f!='timeline'} for k,x in use.items()} if use else None)
    latest=max(tr['exit'] for tr in trips)
    end=max(latest,max((q['handed'] for q in transfer),default=0),max(x[4] for x in result['ops']))
    clocks={}
    for k in 'AS':
        elapsed=[q['lead'+k] for q in sent]
        clocks[k]=dict(onTime=sum(t<=deadline for t in elapsed),late=sum(t>deadline for t in elapsed),
                       neverShipped=len(held),pAll=ratio(sum(t<=deadline for t in elapsed),len(rows)),
                       pSent=ratio(sum(t<=deadline for t in elapsed),len(sent)),
                       lateSeconds=sum(max(0,t-deadline) for t in elapsed),lead=stats(elapsed))
    issue=sum(q['leadA']>deadline and q['leadS']<=deadline for q in sent)
    check(clocks['S']['onTime']-clocks['A']['onTime']==issue,'deadline monotonicity')
    car={k:stats(tr[k] for tr in trips) for k in ('outsideS','truckWaitS','cargoWaitS','dockQueueS','serviceS','afterCloseS',
           'atSiteS','laneServiceS','receiptS','roadProxyS','mountServiceS','ticketCount','unitCount')}
    car.update(waitForCargo=sum(v['truckWaitS']>0 for v in trips),waitForTruck=sum(v['cargoWaitS']>0 for v in trips),
               single=sum(v['ticketCount']==1 for v in trips),decks=sum(len(v['decks']) for v in trips),
               dividers=sum(len(v['dividers']) for v in trips),byType=Counter(v['vehicle'] for v in trips),
               bookingLate=sum(v['afterCloseS']>0 for v in trips))
    measures={k:sum(tr[k] for tr in trips) for k in ('declaredMm3','outerMm3','limitMm3','netG','tareG','mountG','grossG',
                  'payloadG','lengthMm','mountMm3')}
    measures['availableLengthMm']=sum(q['truckMm'][0] for q in trips)
    for label,value,cap in [('netShare','netG','payloadG'),('grossShare','grossG','payloadG'),
            ('declaredShare','declaredMm3','limitMm3'),('outerShare','outerMm3','limitMm3'),
            ('lengthShare','lengthMm','availableLengthMm')]:
        measures[label]=ratio(measures[value],measures[cap])
    for q in rows:
        q['deadlineA']=q['scan']+deadline
        q['deadlineS']=q['scanStart']+deadline
        q['onTimeA']=None if q['exit'] is None else q['exit']<=q['deadlineA']
        q['onTimeS']=None if q['exit'] is None else q['exit']<=q['deadlineS']
    summary=dict(id=sc['id'],name=sc['name'],control=sc['control'],n=len(rows),shipped=len(sent),uncredited=len(held),
                 nonShipmentReasons=Counter(x['reason'] for x in held),heldRisk=sum(q['risk'] for q in held),
                 genericShipped=sum(bool(q['generic']) for q in sent) if not base else None,
                 untrackedOverflow=sum(q['holdArea']=='OVERFLOW' for q in rows) if base else None,
                 transferred=len(transfer) if not base else None,reentry=sum(q['reentry'] for q in sent),
                 automatic=sum(q['kind']=='AUTO' for q in sent),assisted=sum(q['kind']=='FORM' for q in sent),
                 processedPieces=sum(q['pieces'] for q in sent),registeredPieces=sum(q['pieces'] for q in rows),
                 trips=len(trips),units=len(units),aboveNet=sum(q['tareG']>q['weightG'] for q in sent),
                 deadline=clocks,changedByClock=issue,scanLag=stats(q['scanLagS'] for q in rows),
                 snapshots=cuts,lastExit=latest,lastTransfer=max((q['handed'] for q in transfer),default=None),
                 lastOperation=end,lastEvent=result['last'],scanStartedAfter72=sum(q['scanStart']>stop for q in rows),
                 allStages=stages(rows),departedStages=stages(sent),heldStages=stages(held),areas=areas,
                 vehicles=car,measures=measures,commercial=commercial(trips,raw,prices),
                 retrospective=dict(confirmedDeliveries=0,proxyLead=stats(q['receiptLeadProxyS'] for q in sent),
                       short=stats(q['earlyProxy']-q['scan'] for q in sent),long=stats(q['lateProxy']-q['scan'] for q in sent),
                       oneBatchTickets=sum(lookup[q['trip']]['roadPairs']==1 for q in sent),
                       actualDeadline=None,actualOnTime=None))
    return summary,dict(orders=rows,trips=trips,zones=use)


def match(reference,trial,deadline=48*3600):
    """Controlled comparison by stable ticket id. Vehicle numbers are local to an arm."""
    before={q['id']:q for q in reference['orders']}
    after={q['id']:q for q in trial['orders']}
    check(before.keys()==after.keys() and all(before[k]['scan']==v['scan'] for k,v in after.items()),'identity in comparison')
    both=[];added=[];removed=[]
    for k,a in before.items():
        b=after[k]
        if a['exit'] is not None and b['exit'] is not None:
            both.append((a,b))
        elif a['exit'] is not None:
            removed.append(a)
        elif b['exit'] is not None:
            added.append(b)
    early=sum(y['exit']<x['exit'] for x,y in both)
    late=sum(y['exit']>x['exit'] for x,y in both)
    def pair(name):
        return dict(gained=sum(a['lead'+name]>deadline>=b['lead'+name] for a,b in both),
                    lost=sum(a['lead'+name]<=deadline<b['lead'+name] for a,b in both),
                    added=sum(v['lead'+name]<=deadline for v in added),
                    removed=sum(v['lead'+name]<=deadline for v in removed))
    changes=Counter()
    for a,b in both:
        for sign,q in ((-1,a),(1,b)):
            for k,u,v in q['segments']:
                changes[k]+=sign*(v-u)
    delta=sum(y['exit']-x['exit'] for x,y in both)
    check(delta==sum(changes.values()),'time decomposition residual')
    return dict(common=len(both),added=len(added),removed=len(removed),earlier=early,later=late,
                equal=len(both)-early-late,A=pair('A'),S=pair('S'),stageDeltaS=dict(changes),leadDeltaS=delta,
                within72Delta=sum((b['exit']<=72*3600)-(a['exit']<=72*3600) for a,b in both))
