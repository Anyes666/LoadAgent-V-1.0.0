"""Verify sealed floor evidence independently from each search method."""
from copy import deepcopy
import pytest
from experiments.linyi_frontier.hands import fixture
from experiments.linyi_frontier.library import Library
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_tiling import run,certify

CFG=dict(initial=297216,extra=2097152,seed=0,projection=2.0)


def easy():
    lib=Library(fixture(False)[0])
    return lib,dict(file="fake",group=[1,2],columns=[[5,60],[20,60]],area=1500,affects=[])


@pytest.mark.parametrize("bad",[
    [[0,0,60,5]],[[0,0,60,5],[0,4,60,20]],[[0,0,60,5],[0,6,60,20]],
    [[0,0,60,5],[0,5,60,19]],[[0,0,60,5],[0,5,60,20.0]],[[0,0,5,60],[0,5,60,20]],
    [[0,0,60,20],[0,20,60,5]],[[0,0,60,5],[-1,5,60,20]]])
def test_coordinate_rejection(bad):
    lib,e=easy()
    with pytest.raises(ValueError):
        certify.restore(lib,e["group"],e["columns"],bad)


def test_reconstructs_ticket_identities_and_two_supported_layers():
    # At exactly the supporting limit. Default bearing is zero in this fixture.
    c=single_boxes([(40,8,7,50,1562500)]*3,quota=3)
    lib=Library(c)
    q=certify.footprints(lib,(1,2,3))
    assert q==[[8,40]]*2
    a=certify.restore(lib,(1,2,3),q,[[0,0,40,8],[0,8,40,8]])
    assert [x[0] for x in a]==[1,2,3] and [x[5] for x in a]==[0,7,0]
    with pytest.raises(ValueError):
        certify.restore(lib,(1,2),q,[[0,0,40,8],[0,8,40,8]])


@pytest.mark.parametrize("bearing",[0,1562499])
def test_cannot_compress_without_sufficient_support(bearing):
    lib=Library(single_boxes([(40,8,7,50,bearing)]*3))
    assert certify.footprints(lib,(1,2,3))==[[8,40]]*3
    with pytest.raises(ValueError):
        certify.restore(lib,(1,2,3),[[8,40]]*2,[[0,0,40,8],[0,8,40,8]])


def test_all_returned_witnesses_checked_and_order_preserved():
    lib,e=easy()
    with run.corner.Runner() as worker:
        record=run.search(CFG,e,worker)
    assert list(record)==["slicing","corner"]
    assert all(v["placement"] is not None for v in record.values())
    q=run.checked(CFG,"test",e,lib,record)
    assert q["used"]=="slicing"
    change=deepcopy(record)
    change["corner"]["placement"]=[[0,0,60,5],[0,4,60,20]]
    with pytest.raises(ValueError):
        run.checked(CFG,"test",e,lib,change)
    change=deepcopy(record)
    change["slicing"]["stats"]["nodes"]=CFG["initial"]+1
    with pytest.raises(ValueError):
        run.checked(CFG,"test",e,lib,change)
    with pytest.raises(ValueError):
        run.checked(CFG,"test",e,lib,dict(**record,corner_extra=record["corner"]))


def test_missing_is_unknown_and_larger_budget_logged():
    lib,e=easy()
    cfg={**CFG,"initial":0,"extra":0,"projection":0}
    with run.corner.Runner() as worker:
        r=run.search(cfg,e,worker)
    q=run.checked(cfg,"test",e,lib,r)
    assert q["used"] is None and q["layout"] is None
    assert r["projection"]["stats"]["status"]=="UNKNOWN"


@pytest.mark.parametrize("field,bad",[("lower",(2,85)),("lower",(1,90)),("upper",(2,105)),("upper",(3,2))])
def test_refinement_cannot_touch_the_lower_bound_or_worsen_the_objective(field,bad):
    def v(t,w): return {"trips":t,"total_wait_s":w}
    x=dict(reference=v(2,101),scenarios={m:dict(lower=v(1,80),upper=v(2,100)) for m in certify.MODES})
    y=deepcopy(x)
    y["scenarios"]["one"]["upper"]=v(1,200)
    certify.bounds(x,y)
    y["scenarios"]["one"][field]=v(*bad)
    with pytest.raises(ValueError):
        certify.bounds(x,y)
