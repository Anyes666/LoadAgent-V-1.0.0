"""After-run lower bounds on floor space. No assignment or new dispatch is computed."""
from collections import Counter
from .archive import check


def ceildiv(a,b):
    check(type(a) is int and a>=0 and type(b) is int and b>0,'positive integer capacity')
    return (a+b-1)//b


def capacity_bound(tickets, vehicles):
    """Floor area is invariant to rotation in the plane.

    A dedicated fixture claims its projection in full. Each ordinary pallet is
    charged only half its area, including any unpaired tail on the same ticket.
    This grants more freedom than TIER. A second relaxation lets every unit
    share a second layer, which is outside the current loading rules.
    """
    check(vehicles and tickets,'empty bound')
    seen=set()
    counts=Counter()
    for bill in tickets:
        check(bill['kind'] in ('AUTO','FORM','HOLD'),'unknown class')
        check((bill['kind']=='HOLD')== (not bill['units']),'hold vs unit ownership')
        for u in bill['units']:
            check(u['id'] not in seen and len(u['mm'])==3 and
                  all(type(a) is int and a>0 for a in u['mm']), 'unit geometry or identity')
            seen.add(u['id'])
            is_pallet=u['carrier']=='PALLET'
            check(is_pallet==(bill['kind']=='AUTO'),'wrong handling class')
            x,y,_=u['mm']
            counts['pallet' if is_pallet else 'fixture']+=x*y
            counts['row']+=x
    check(seen,'no units')
    p,f=counts['pallet'],counts['fixture']
    profile={}
    for k,v in sorted(vehicles.items(), key=lambda kv: kv[1]['mm'][0]):
        x,y,z=v['mm']
        check(all(type(a) is int and a>0 for a in (x,y,z)),'vehicle geometry')
        cap=x*y
        profile[k]=dict(floorMm2=cap, oneLayer=ceildiv(p+f,cap),
            palletPairsFree=ceildiv(p+2*f,2*cap), unlimitedPairs=ceildiv(p+f,2*cap),
            singleRowFree=ceildiv(counts['row'],x),doubleRowFree=ceildiv(counts['row'],2*x))
    return dict(units=len(seen),palletMm2=p,fixtureMm2=f,allMm2=p+f,
                rowMm=counts['row'],vehicles=profile,method='post-hoc inequalities only',
                fixedOrientationForRow=True,anyInPlaneRotationForArea=True,
                noUnitLimit=True,noSeparations=True,noStopRestriction=True,
                noFees=True,dispatch=False)


def summary_bound(data,ledger,summary):
    basis=data['variants']['return']
    departed=[x for x in ledger['orders'] if x['exit'] is not None]
    check(len(departed)==summary['shipped'] and
          {x['id'] for x in departed}=={x['id'] for x in basis if x['kind']!='HOLD'},'cohort disagreement')
    r=capacity_bound(basis,data['vehicles'])
    check(r['units']==summary['units'] and r['rowMm']==summary['measures']['lengthMm'],'linked totals')
    money=summary['commercial']['targetFen']
    ceiling={}
    for key in ('freightFen','netFreightFen'):
        value=summary['commercial']['attached'][key]
        check(all(type(x[key]) is int and x[key]>=0 for x in departed)
              and sum(x[key] for x in departed)==value and money>0,'revenue basis')
        ceiling[key]=value//money
    r.update(targetFen=money,incomeCeilings=ceiling)
    return r
