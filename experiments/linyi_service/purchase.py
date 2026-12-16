"""Exploratory service purchase instead of sourcing a full truck.

The original A/B orders on each simulated vehicle are now *one* purchasing business.
The carrier and its other business are unobserved. A positive buyer balance does
not attest spare space, carrier accounts, a shipment or the original joint endpoint.
"""
from fractions import Fraction
from math import prod
from collections import Counter

from .archive import check

BASES=('declared','envelope','mass','floor','block','binding')
MODES=('netFreightFen','freightFen')


def basis(v,units,truck):
    """Fractions of different non-additive full-truck resources."""
    floor=(truck['mm'][0]-300)*(truck['door_mm'][0]-100)
    area=sum(prod(units[uid]['mm'][:2]) for uid in v['units'])
    check(area==v['areaMm2'] and floor>0,'area share')
    ratios=dict(declared=Fraction(v['declaredMm3'],truck['limit_mm3']),
                envelope=Fraction(v['outerMm3'],truck['limit_mm3']),
                mass=Fraction(v['grossG'],truck['payload_g']),floor=Fraction(area,floor),
                block=Fraction(v['depthMm'],truck['mm'][0]-300))
    ratios['binding']=max(ratios[q] for q in ('mass','envelope','floor'))
    check(all(0<r<=1 for r in ratios.values()) and ratios['declared']<=ratios['envelope']
          and ratios['floor']<=ratios['block'],'share identity')
    return ratios


def solve(v,ratios,field,c,target=300000):
    """Price if all carrier revenue is apportioned to one basis, not a market offer."""
    a=v['account']
    intake=sum(a[k][field] for k in ('A','B') if a[k])
    budget=intake-a['staffS']-1
    required=c+target
    cap=budget if budget>=0 else None
    cells={}
    for label,x in ratios.items():
        pay=(required*x.numerator+x.denominator-1)//x.denominator
        margin=intake-a['staffS']-pay
        check(pay<=required and (margin>0)==(pay<=budget),'buyer cap')
        cells[label]=dict(chargeFen=pay,buyerFen=margin,buyerPositive=margin>0,
                          remainingRevenueFen=required-pay)
    return dict(incomeFen=intake,maximumBidFen=cap,
                outsideRequirementFen=max(0,required-budget) if cap is not None else None,
                sellerRevenueNeededFen=required,sellerProfit=None,
                availableSpace=None,buyerAndSellerVerified=None,bases=cells)


def audit(arm,truck,quotes):
    vals={};overview={}
    for v in arm['trips']:
        ratios=basis(v,arm['units'],truck)
        vals[v['id']]=dict(shares={k:[f.numerator,f.denominator] for k,f in ratios.items()},
            cases={mode:{q:solve(v,ratios,mode,c) for q,c in quotes.items()} for mode in MODES})
    for m in MODES:
        overview[m]={}
        for q in quotes:
            case={v['id']:vals[v['id']]['cases'][m][q] for v in arm['trips']}
            visible={}
            for title in BASES:
                selected=[v for v in arm['trips'] if case[v['id']]['bases'][title]['buyerPositive']]
                screened=[v for v in selected if v['timeS'] and v['projection']['centered']]
                visible[title]=dict(positive=len(selected),bills=sum(len(v['orders']) for v in selected),
                    positiveAfterScreen=len(screened),billsAfterScreen=sum(len(v['orders']) for v in screened),
                    originalArrivalAlso=sum(len(v['orders']) for v in screened if v['timeA']),
                    totalChargeFen=sum(row['bases'][title]['chargeFen'] for row in case.values()),
                    totalBuyerFen=sum(row['bases'][title]['buyerFen'] for row in case.values()))
            buyers=[r for r in case.values() if r['maximumBidFen'] is not None]
            overview[m][q]=dict(buyerHasFunds=len(buyers),unfunded=len(case)-len(buyers),
              sumMaximumBidFen=sum(v['maximumBidFen'] for v in buyers),
              sumMinimumOtherRevenueFen=sum(v['outsideRequirementFen'] for v in buyers),
              sellerEconomicsVerified=None,inventoryVerified=None,bases=visible)
    return overview,vals
