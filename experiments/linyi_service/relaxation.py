"""Post-hoc necessary conditions only. No dispatch, assignment, selection or quotation."""
from collections import defaultdict
from itertools import accumulate
from math import prod
from .archive import check

FIELDS=('netFreightFen','freightFen','settledLineFen')
LEVELS=('stop','lane','pool')
METRICS=('registration','units','single')


def ceildiv(n,d):
    check(type(n) is int and type(d) is int and n>=0 and d>0,'integer dimensions')
    return (n+d-1)//d


def upper(values,capacity):
    # Any k bills consume >= the sum of k smallest entries on an axis.
    # Different axes can use different orders. This does not give a manifest.
    check(all(type(z) is int and z>0 for z in values) and capacity>=0,'load for count bound')
    return sum(x<=capacity for x in accumulate(sorted(values)))


def group(rows,capacity,field,quotes,target):
    revenue=sum(x['fees'][field] for x in rows)
    axes={k:[r[k] for r in rows] for k in capacity}
    need={k:ceildiv(sum(xs),capacity[k]) for k,xs in axes.items()}
    low=max(need.values())
    costs={}
    for key,price in quotes.items():
        rhs=price+target
        n=revenue//rhs
        limits={k:upper(xs,n*capacity[k]) for k,xs in axes.items()}
        count=min(limits.values())
        costs[key]=dict(fundableVehicles=n,shortFen=max(0,rhs*low-revenue),
            maxBills=count,ruledOutForAnyVehicle=n==0,oneVehicleGapFen=max(0,rhs-revenue))
        check(0<=count<=len(rows) and (n<low)==(count<len(rows)),'count bound')
    return dict(bills=len(rows),revenueFen=revenue,minimum=low,axes=need,quotes=costs)


def summarize(groups,quotes,target):
    n=sum(z['bills'] for z in groups)
    revenue=sum(z['revenueFen'] for z in groups)
    total=sum(z['minimum'] for z in groups)
    cost={}
    for key,q in quotes.items():
        failed=[z for z in groups if z['quotes'][key]['shortFen']>0]
        rows=[z['quotes'][key] for z in groups]
        possible=sum(z['maxBills'] for z in rows)
        cost[key]=dict(requiredFen=(q+target)*total,
           globalGapFen=max(0,(q+target)*total-revenue),sumGroupGapFen=sum(z['shortFen'] for z in rows),
           groupsShort=len(failed),billsInShortGroups=sum(z['bills'] for z in failed),
           groupsNoVehicle=sum(z['ruledOutForAnyVehicle'] for z in rows),
           billsNoVehicle=sum(z['bills'] for z in groups if z['quotes'][key]['ruledOutForAnyVehicle']),
           fundableVehicles=sum(z['fundableVehicles'] for z in rows),
           possibleBillsUpper=possible,excludedAtLeast=n-possible)
    return dict(groups=len(groups),bills=n,revenueFen=revenue,requiredVehicles=total,
          highestGroupFen=max(z['revenueFen'] for z in groups),quotes=cost)


def records(arm,keys):
    values=[]
    for o in arm['orders']:
        source=keys[o['id']]['fees']
        check(all(type(source[k]) is int and source[k]>=0 for k in FIELDS),'incomplete revenue')
        check(all(source[k]==o[k] for k in FIELDS[:2]),'book identity')
        row=dict(id=o['id'],stop=o['stop'],lane=o['lane'],fees={f:source[f] for f in FIELDS},
                 weightG=o['weightG'],declaredMm3=o['declaredMm3'],shipped=bool(o['trip']))
        if o['trip']:
            units=[arm['units'][k] for k in o['unitIds']]
            row.update(grossG=sum(u['grossG'] for u in units),outerMm3=sum(prod(u['mm']) for u in units),
                       areaMm2=sum(prod(u['mm'][:2]) for u in units))
            check(row['grossG']>=o['weightG'] and row['outerMm3']>=o['declaredMm3'],'no hidden compression')
        values.append(row)
    check(len({x['id'] for x in values})==len(values)==len(keys),'distinct tickets')
    check(len({(x['lane'],x['stop']) for x in values})==len({x['stop'] for x in values}),'stop-to-lane nesting')
    return values


def bound(rows,vehicle,quotes,*,target=300000):
    check(rows and len({r['id'] for r in rows})==len(rows),'empty or duplicate')
    check(type(target) is int and target>0 and quotes and all(type(q) is int and q>=0 for q in quotes.values()),'price')
    payload=vehicle['payload_g'];volume=vehicle['limit_mm3']
    footprint=(vehicle['mm'][0]-300)*(vehicle['door_mm'][0]-100)
    tests={'registration':dict(weightG=payload,declaredMm3=volume),
           'units':dict(grossG=payload,outerMm3=volume),
           'single':dict(grossG=payload,outerMm3=volume,areaMm2=footprint)}
    summary={};detail=[]
    for subset in ('sent','all'):
        chosen=[r for r in rows if subset=='all' or r['shipped']]
        by_level=summary[subset]={}
        for level in LEVELS:
            part=defaultdict(list)
            for r in chosen:
                part[r[level] if level!='pool' else 'ALL'].append(r)
            cases=by_level[level]={}
            for test,capacity in tests.items():
                if subset=='all' and test!='registration':
                    continue
                by_field=cases[test]={}
                for field in FIELDS:
                    groups={k:group(rs,capacity,field,quotes,target) for k,rs in part.items()}
                    detail.extend(dict(sample=subset,level=level,basis=test,field=field,key=k,**a) for k,a in groups.items())
                    total=summarize(list(groups.values()),quotes,target)
                    by_field[field]=total
                    check(total['bills']==len(chosen),'coverage')
                    if test!='registration':
                        check(total['requiredVehicles']>=cases[METRICS[METRICS.index(test)-1]][field]['requiredVehicles'],
                              'load relaxation')
                    if level!='stop':
                        before=by_level[LEVELS[LEVELS.index(level)-1]][test][field]
                        check(total['requiredVehicles']<=before['requiredVehicles'] and
                              total['highestGroupFen']>=before['highestGroupFen'],'aggregation order')
                        for k,cell in total['quotes'].items():
                            check(cell['possibleBillsUpper']>=before['quotes'][k]['possibleBillsUpper'],'weaker grouping')
    return dict(capacity=tests,quotesFen=quotes,targetFen=target,frontiers=summary),detail


def compatibility(arm,detail,keys):
    """The fourth amount is reported separately. None never becomes a zero amount."""
    data=[keys[o['id']]['fees'] for o in arm['orders']]
    sent=[keys[o['id']]['fees'] for o in arm['orders'] if o['trip']]
    def fields(rows):
        return {k:dict(filled=sum(z[k] is not None for z in rows),
                   sumKnownFen=sum(z[k] for z in rows if z[k] is not None)) for k in rows[0]}
    def cross(rows):
        return dict(aboveTotal=sum(z['settledLineFen']>z['freightFen'] for z in rows),
            equalNet=sum(z['settledLineFen']==z['netFreightFen'] for z in rows))
    for k,f in enumerate(FIELDS[:2]):
        for subset,group in [('sent',sent),('all',data)]:
            check(detail['frontiers'][subset]['pool']['registration'][f]['revenueFen']==fields(group)[f]['sumKnownFen'],
                  'fee conservation')
    return dict(all=fields(data),sent=fields(sent),lineAll=cross(data),lineSent=cross(sent),
          maxFixedTripFen={f:max(sum(keys[z]['fees'][f] for z in t['orders']) for t in arm['trips']) for f in FIELDS},
          measure='Alternative ledgers only. Neither receipt nor ownership is established.')
