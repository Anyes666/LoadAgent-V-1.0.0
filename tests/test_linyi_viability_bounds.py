from itertools import combinations
import pytest
from experiments.linyi_viability import bounds as b, release
from experiments.linyi_viability.register import SPEC


def tiny():
    # Two buses; one can be withdrawn in full, the other keeps an unseen order.
    facts={}
    for j,(v,g,area,amt) in enumerate(((730000001,853020,910001,70445),
          (800000000,404033,430381,52876),(980000002,399993,330002,32002),
          (490009300,433909,388888,-41))):
        facts[j]=dict(net=amt,after=amt-1400,grams=g-5500,cube=v-5000,g=g,v=v,
                      areas={2100:[6*area]*4+[3*area,2*area]},sender=j//2,stop="x")
    truck=dict(mm=[1300,1100,2400],door_mm=[1000,2100],payload_g=1432030,limit_mm3=1900000000,cost_fen=41000)
    rows=[(i,i,i!=3,i*8000,i*9000,i//2,2000+5500*i,250*(i+1),900-i*530) for i in range(4)]
    return facts,[truck],rows,{0:(9500,12840,2),1:(40000,14240,3)}


def test_closed_inclusive_ties():
    assert list(b.windows([(i,None) for i in [0,0,1,172800,172801,172801,400000]]))==[
        (0,0,2),(1,0,3),(172800,0,4),(172801,2,6),(400000,6,7)]


def test_units_in_fen_per_capacity():
    rates,prices=b.tariffs(SPEC)
    assert b.dot(10**6,10**9,rates)[1]==5000*b.SCALE
    assert b.dot(10**6,10**9,rates)[-1]==27500*b.SCALE
    assert prices[0]*6*10**6==2500*b.SCALE
    assert b.cap([b.SCALE-1],0,[0])==0


def test_bound_dominates_every_tiny_subset_and_complete_bus():
    data=tiny()
    facts,(t,),rows,buses=data
    _,_,_,(res,),(cash,)=list(b.enumerate_windows(data,SPEC,"EXT","ALL"))[-1]
    for n in range(1,len(rows)+1):
        for chosen in combinations(rows,n):
            m=[facts[row[1]] for row in chosen]
            if sum(p["g"] for p in m)>t["payload_g"] or sum(p["v"] for p in m)>t["limit_mm3"]:
                continue
            ids={r[5] for r in chosen}
            saved=sum(release.exact(buses[j],[(r[6],r[7]) for r in chosen if r[5]==j]) for j in ids)
            assert saved+sum(r[8] for r in chosen)-b.CASH<=cash
            for k,name in enumerate(SPEC["sides"]):
                if k<6 and sum(p["areas"][2100][k] for p in m)>6*1300*1100:
                    continue
                assert sum(p["net"] for p in m)<=res[name][0]
                if name!="BARE":
                    assert sum(p["after"] for p in m)-b.TRIP<=res[name][1]


def test_firsts_and_groups_do_not_count_as_independent_days():
    data=tiny()
    for basis,scope,count,n in (("EXT","ALL",4,4),("LOCAL","FIRST",3,3),("EXT","SENDER",4,2)):
        sheet,rows=b.summarize(data,SPEC,basis,scope)
        assert len(sheet)==8 and sheet[-1]["targetDirect"] is None
        assert len(rows)==count and rows[-1][3]==n
        assert ("gainMax" in sheet[-2])==(basis=="EXT" and scope=="ALL")


def test_cash_and_trip_charges_are_lower_bounds():
    ceil=lambda x,r:(x*r+3599)//3600
    for loads in [(1,1,1),(118,240,83),(1012,),(520,1311)]:
        q=415+sum(loads)
        stop=ceil(45,6000)+ceil(q,6000)+len(loads)*ceil(q+1845,200)
        own=sum(b.variable(dict(pack=0,paid=0,load=s)) for s in loads)
        assert b.TRIP+own+4*sum(loads)<=4*q+stop
        assert b.CASH+own+2*sum(loads)<=2*q+stop


def test_carrier_must_partition_and_reconcile():
    rows=[dict(i=0,bus=3,price=800,work=100,trip=-1)]
    bus=dict(bus=3,ids=[0],extra=12290,purchase=800,topup=11490)
    assert b.audit_bus(rows,[bus])=={3:(800,12290,1)}
    for other in ([dict(bus,ids=[0,0])],[dict(bus,extra=12291)],[],[bus,bus]):
        with pytest.raises(ValueError):
            b.audit_bus(rows,other)


def test_rates_reject_negative_coefficients():
    with pytest.raises(ValueError):
        b.tariffs(dict(rates={**SPEC["rates"],"mixed":[[-100,0]]}))
