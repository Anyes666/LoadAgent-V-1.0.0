import pytest
from experiments.linyi_service import timeline


def test_saturated_wait():
    q=[['a','step',0,0,4,['P.1']],['b','step',0,4,7,['Q.1']],['c','step',1,7,9,['P.1','Q.1']]]
    locks=[['a','P.1',0,4],['b','Q.1',4,7],['c','P.1',7,9],['c','Q.1',7,9]]
    q[1][2]=4
    assert timeline.check_queues(q,locks,{'P':1,'Q':1})==dict(delayedOperations=1,operationQueueS=6)
    with pytest.raises(ValueError,match='unexplained'):
        timeline.check_queues(q,locks,{'P':1,'Q':2})
    q[0][4]=locks[0][3]=3
    with pytest.raises(ValueError,match='unexplained'):
        timeline.check_queues(q,locks,{'P':1,'Q':1})


def test_cuts():
    r=dict(scan=1,inAt=2,scanStart=10,exit=172810,reserved=30,floorOut=172807,handed=None)
    a=dict(r,exit=None,reserved=None,floorOut=None,handed=28800)
    b=dict(r,exit=172811)
    assert timeline.snapshot([r,b,a],172810,172800)==[172810,1,2,3,1,0,3,0,0,0]
    assert timeline.snapshot([r,b,a],172811,172800)==[172811,2,1,3,1,0,3,1,0,0]
    assert timeline.snapshot([r,b,a],9,172800)==[9,0,3,0,0,0,0,0,0,0]
