from copy import deepcopy
import pytest
from test_linyi_operations_hub import java,scenario
from test_linyi_operations_integrity import inspect,example
from experiments.linyi_operations.gates import gate_per_arm,report
from experiments.linyi_operations.archive import DESIGN


def test_control_not_accepted_as_new_design():
    reviews={k:{'gates':{'no_risk_release':'PASS','receipt_and_handoff_capacity':'PASS'},'currentRiskReview':'PASS'}
             for k,*_ in DESIGN['arms']}
    reviews['BASE'].update(currentRiskReview='FAIL')
    reviews['BASE']['gates']['receipt_and_handoff_capacity']='NOT_APPLICABLE'
    protocol={'hard_gates':list(reviews['BASE']['gates'])}
    assert set(report(protocol,reviews).values())=={'LIMITED'}
    with pytest.raises(ValueError):
        report(dict(hard_gates=['new_unknown']),reviews)
    reviews['RETURN'].update(currentRiskReview='FAIL')
    with pytest.raises(ValueError):
        report(protocol,reviews)


def test_false_pass_rejected(java):
    p=scenario()
    o=java(p)
    verified=inspect(p,o)
    x,detail=example(p,o)
    p['variants']['old']=deepcopy(p['variants']['return'])
    def check_case():
        return gate_per_arm(p,p['scenarios'][0],o['result'],x,verified,detail['orders'])
    assert check_case()['currentRiskReview']=='PASS'
    p['variants']['old'][0]['hard']=True
    with pytest.raises(ValueError,match='no_risk_release'):
        check_case()
    p['variants']['old'][0]['hard']=False
    detail['orders'][1]['weightG']+=1
    with pytest.raises(ValueError,match='conservation'):
        check_case()
    detail['orders'][1]['weightG']-=1
    p['production']=True
    with pytest.raises(ValueError,match='no_production_or_optimization'):
        check_case()
