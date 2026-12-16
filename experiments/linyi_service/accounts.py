"""Assign each recorded proxy once, retain each person's effective seconds and test both operator roles."""
from collections import Counter
from . import frontier,settlement
from .archive import check,DESIGN

TARGET=DESIGN['pricing']['goalFen']
MODES=('netFreightFen','freightFen')
OWNERS=('A','B')


def rate_cases(hist):
    band=hist['vehicles']['prior']['fee_fen']
    check(band['n']==27 and 0<=band['min']<=band['median']<=band['max'],'charge levels')
    return dict(zero=0,low=band['min'],mid=band['median'],high=band['max'])


def allocate(orders,seconds):
    """Amount bases are per-source sums. Shared labor allocated once, with residual assigned to B."""
    check(type(seconds) is int and seconds>=0 and orders and DESIGN['pricing']['fullRunRateFenH']==3600,
          'whole person second assumption')
    check(len(orders)==len({o['id'] for o in orders}),'double count')
    check(all(o['side'] in OWNERS and o['staffS']>=0 and o['declaredMm3']>0 and
              all(type(o[k]) is int and o[k]>=0 for k in MODES) for o in orders),'missing or negative allocation basis')
    total=sum(o['declaredMm3'] for o in orders)
    account=dict(commonS=seconds,staffS=seconds+sum(o['staffS'] for o in orders))
    left=seconds
    for side in OWNERS:
        portion=[o for o in orders if o['side']==side]
        account[side]=None
        if not portion:
            continue
        cell={k:sum(o[k] for o in portion) for k in ('declaredMm3','staffS','weightG',*MODES)}
        share=seconds*cell['declaredMm3']//total if side=='A' else left
        left-=share
        account[side]=dict(cell,n=len(portion),allocatedS=share,costFen=cell['staffS']+share)
    check(left==0 and sum(account[k]['costFen'] for k in OWNERS if account[k])==account['staffS'],'shared allocation')
    return account


def quote_test(account,mode,owner,c):
    a,b=account['A'],account['B']
    actual=owner if a and b else ('A' if a else 'B')
    args=(a[mode] if a else None,b[mode] if b else None,a['costFen'] if a else 0,b['costFen'] if b else 0,c,actual)
    decision=settlement.assess(*args,target=TARGET)
    op=account[actual]; guest=account['B' if actual=='A' else 'A']
    upper=guest[mode]-guest['costFen']-1 if guest else 0
    required=max(TARGET,op['costFen']+1)
    min_additional=max(0,required+c-op[mode]-max(0,upper))+max(0,-upper)
    check((min_additional==0)==decision['feasible'],'revenue deficit')
    total=sum(x[mode] for x in (a,b) if x)
    shared=bool(a and b)
    combined=total-account['staffS']-c
    if decision['feasible']:
        # Demonstrate both endpoints without choosing an operating price.
        for payment in (decision['pMinFen'],decision['pMaxFen']):
            ledger=settlement.book(*args,payment,target=TARGET)
            check(ledger['passes'] and ledger['internalBalanceFen']==0 and
                  ledger['combinedContributionFen']==combined==
                  (ledger['contributionAFen'] or 0)+(ledger['contributionBFen'] or 0),'posting')
        if decision['pMinFen']>0:
            check(not settlement.book(*args,decision['pMinFen']-1,target=TARGET)['passes'],'lower bound')
        if shared:
            check(not settlement.book(*args,decision['pMaxFen']+1,target=TARGET)['passes'],'upper bound')
    headroom=decision['maxCFen']
    if headroom is not None:
        check(settlement.assess(*args[:4],headroom,actual,target=TARGET)['feasible'] and
              not settlement.assess(*args[:4],headroom+1,actual,target=TARGET)['feasible'],'price frontier')
    return dict(decision,additionalFen=min_additional,combinedFen=combined,freightProxyFen=total-c,
                guestMm3=guest['declaredMm3'] if guest else 0)


def uniform(rows):
    eligible=[q for q in rows if q['shared']]
    if not eligible:
        return dict(n=0,feasible=None,minRateFenM3=None,maxRateFenM3=None)
    if not all(q['feasible'] for q in eligible):
        return dict(n=len(eligible),feasible=False,minRateFenM3=None,maxRateFenM3=None)
    band=settlement.uniform_rate_interval((q['guestMm3'],q['pMinFen'],q['pMaxFen']) for q in eligible)
    if band['feasible']:
        for p in (band['minRateFenM3'],band['maxRateFenM3']):
            check(all(q['pMinFen']<=settlement.volume_payment(q['guestMm3'],p)<=q['pMaxFen'] for q in eligible),
                  'per-volume consistency')
    return dict(n=len(eligible),**band)


def count(trips,quotes,unshipped,charge):
    n=len(trips)
    cells=Counter();mix=[]
    for v in trips:
        q=quotes[v['id']]
        base=v['projection']['centered'] and v['timeS']
        joint=base and q['feasible']
        if q['shared']:
            mix.append(q)
        for label,ok in [('finance',q['feasible']),('financeMixed',q['feasible'] and q['shared']),
                         ('eligible',base),('joint',joint),('jointMixed',joint and q['shared']),
                         ('arriveJoint',joint and v['timeA']),('centered',v['projection']['centered']),
                         ('timeS',v['timeS']),('positive',q['combinedFen']>0),
                         ('grossTarget',q['freightProxyFen']>=TARGET)]:
            cells[label+'Trips']+=int(ok)
            cells[label+'Bills']+=len(v['orders'])*int(ok)
        # Exclusive attribution order is declared: projection before timing before economics.
        flag='projectedOut' if not v['projection']['centered'] else 'lateVehicle' if not v['timeS'] else (
            'economicOut' if not q['feasible'] else 'kept')
        cells[flag]+=len(v['orders'])
    for key in ('projectedOut','lateVehicle','economicOut','kept'):
        cells[key]+=0
    values=list(quotes.values())
    net=sum(q['combinedFen'] for q in values)
    check(n==len(values) and cells['kept']==cells['jointBills'] and
          sum(len(v['orders']) for v in trips)==sum(cells[k] for k in ('projectedOut','lateVehicle','economicOut','kept')),
          'eligibility funnel')
    feasible=[q for q in mix if q['feasible']]
    maxima=[q['maxCFen'] for q in values if q['maxCFen'] is not None]
    return dict(cells,chargeFen=charge,vehicleCostFen=charge*n,mixed=len(mix),unshippedCostFen=unshipped,
                dispatchedContributionFen=net,partialOperatingFen=net-unshipped,
                minimumNewRevenueFen=sum(q['additionalFen'] for q in values),
                bestCeilingFen=max(maxima,default=None),uniformAllShared=uniform(mix),
                uniformNegotiableOnly=uniform(feasible))


def screen(trips,bills,keys,vehicle,separate,unshipped,levels):
    public={};details={}
    for mode in MODES:
        public[mode]={};details[mode]={}
        for owner in OWNERS:
            public[mode][owner]={};details[mode][owner]={}
            for level,amount in levels.items():
                quotes={v['id']:quote_test(v['account'],mode,owner,amount) for v in trips}
                details[mode][owner][level]=quotes
                public[mode][owner][level]=count(trips,quotes,unshipped,amount)
                if owner=='B':
                    a=details[mode]['A'][level]
                    check(all(a[k]['combinedFen']==q['combinedFen'] and (q['shared'] or a[k]==q) for k,q in quotes.items()),
                          'swapping owner created outside revenue')
    capacity,groups=frontier.quantity_bound(bills,keys,vehicle,levels,separate=separate,target=TARGET)
    check(capacity['admitted']['minimumVehicles']<=len(trips) and
          capacity['admitted']['bills']==sum(len(v['orders']) for v in trips),'aggregate capacity lower bound')
    return public,details,capacity,groups
