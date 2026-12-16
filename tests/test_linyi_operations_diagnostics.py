import pytest
from experiments.linyi_operations.diagnostics import without_receiver, competition, frame_cases, factor_decomposition


def test_no_receiver_limits_combined():
    rows=[dict(handed=16000,confirm=14400,assessed=1,declaredMm3=25*10**9,weightG=10**6,zone='ISO',exit=None,reentry=False)
          for _ in range(5)]
    rows.append({'handed':None})
    x=without_receiver(rows,1)
    assert x['minimumOutside']==3 and x['waves']==x['minWaves']==1
    assert without_receiver(rows,2)['minimumOutside']==4
    rows[0]['assessed']=14400
    with pytest.raises(ValueError):
        without_receiver(rows,1)


def test_compatibility_not_a_freight_redistribution():
    rows=[dict(id=str(i),stop='Z',exit=12,units=[dict(carrier=c)]*3)
          for i,c in enumerate(('PALLET','BAG','PANEL'))]
    prices={q['id']:dict(freightFen=160000,netFreightFen=120000) for q in rows}
    x=competition(rows,[1,2,3],rows,prices)
    assert x['network']['minVehicles']==2 and x['family']['minVehicles']==3
    assert x['family']['freightFen']['maxAtZero']==0
    assert x['mix']['freightFen']['maxAtZero']==1 and x['mix']['netFreightFen']['maxAtZero']==0


def test_mass_sensitivity_and_pairs():
    row=dict(id='Q',weightG=10,units=[dict(id='Q.1',carrier='BAG',mm=[10,10,4],tareG=14)])
    t={'Q':{'trace':[dict(id='Q.1',oldMm=[10,18,4],tareGByFixedPct={'0':10,'50':14,'100':18})]}}
    x,detail=frame_cases([row],t)
    assert x['ALL']['heavyMin']==0 and x['BAG']['heavyCentral']==1
    assert detail['Q']['oldVolume']==720 and detail['Q']['volume']==400
    row['units'][0]['tareG']=15
    with pytest.raises(ValueError):
        frame_cases([row],t)


def test_counterfactual_clock():
    q=dict(id='Q',scan=1,scanLagS=80,inAt=41,leadA=172840,exit=172841,onTimeS=True,onTimeA=False)
    x,ids=factor_decomposition([q,dict(q,id='R',inAt=5),dict(q,id='S',exit=None)])
    assert set(ids)=={'Q','R'}
    assert x['dependsOn']=={'outsideSufficient':1,'needsGateLag':1}


def test_higher_income_bound_is_only_necessary():
    from experiments.linyi_operations.diagnostics import ticket_bound
    assert ticket_bound([500]*8,7,3000)==1
    assert ticket_bound([350]*20,7,3000)==0
    assert ticket_bound([1500]*10+[100],7,3000)==5
    assert ticket_bound([8000,200],7,3000)==2  # no proof of a feasible partition
    assert ticket_bound([10000],7,3000)==1
    assert ticket_bound([0,0],7,3000)==0
    with pytest.raises(ValueError):
        ticket_bound([-100],7,3000)
