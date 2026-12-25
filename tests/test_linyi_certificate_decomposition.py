"""Checks of the post hoc time accounting, independent of any dispatcher."""
from fractions import Fraction

import pytest
from experiments.linyi_transfer_audit.decomposition import row, per_file, summarize, earliest_fixed_list


def sample(*parts):
    timeline=[]
    for k,count,tickets in parts:
        timeline.append(dict(slot=k,boxes=count,sent=tickets,exit=14400*k+2260+30*count))
    return dict(full=True,timeline=timeline,ticket_seconds=sum(e["exit"]*len(e["sent"]) for e in timeline))


def test_same_number_and_equal_timing_can_hide_one_slot_penalty():
    x=sample((1,4,[1,2]),(2,4,[3,4]))
    y=sample((1,4,[1,3]),(2,4,[2,4]))
    r=row(x,y)
    assert r["total"]==r["slots"]==r["boxes"]==0
    assert r["max_lag"]==14400 and r["lag_ticket"]==2
    assert r["from_slot"]==1 and r["to_slot"]==2
    assert r["earlier"]==r["later"]==1


def test_one_more_box():
    x=sample((1,5,[1,2]),(2,7,[3,4,5]))
    y=sample((1,6,[1,3]),(2,6,[2,4,5]))
    r=row(x,y)
    assert r["slots"]==0 and r["boxes"]==r["total"]==30
    assert r["later"]==2 and r["max_lag"]==14430
    assert r["moved_forward"]==r["moved_back"]==1


def test_moving_one_first_load():
    x=sample((2,3,[1,2]),(3,4,[3]))
    y=sample((1,3,[1,2]),(3,4,[3]))
    r=row(x,y)
    assert r["total"]==r["slots"]==28800 and r["boxes"]==0
    assert r["max_lag"]==0 and r["lag_ticket"] is None
    v=summarize({"123B":r},{"n":1,"mean_s":9600,"moves":dict(earlier=2,later=0,max_postponement_s=0)})
    assert v["total"]==9600 and v["worst_case"] is None


def test_source_first_even_if_period_missing():
    d={"1A":dict(n=3,total=31),"1B":dict(n=3,total=0),"2B":dict(n=3,total=1)}
    assert per_file(d,"total")==Fraction(33,12)
    assert per_file({},"total") is None
    no_obs=summarize({},{"n":0,"mean_s":None,"moves":dict(earlier=0,later=0)})
    assert no_obs["total"] is None and no_obs["max_lag"] is None


@pytest.mark.parametrize("mutation",["ticket","duplicate","clock","lost","total"])
def test_wrong_data_is_rejected(mutation):
    x=sample((1,3,[1,2]),(2,1,[3]))
    y=sample((1,3,[1,2]),(2,1,[3]))
    if mutation=="ticket":
        y["timeline"][1]["sent"]=[4]
    elif mutation=="duplicate":
        y["timeline"][1]["sent"]=[1,3]
    elif mutation=="clock":
        y["timeline"][0]["exit"]+=2
    elif mutation=="lost":
        x["full"]=False
    else:
        y["ticket_seconds"]-=3
    with pytest.raises(ValueError):
        row(x,y)


@pytest.mark.parametrize("ready,answer",[
    ([0,3,1],(0,0)),    # ticket 3 first becomes available in slot 1
    ([3,3,1],(2,43200)), # can move both trucks back one slot
])
def test_fixed_lists_with_skip(ready,answer):
    m=sample((0,0,[]),(1,4,[1,3]),(2,1,[2]))
    for e,i in zip(m["timeline"],ready):
        e["ready"]=i
    assert earliest_fixed_list(m)==answer


@pytest.mark.parametrize("ready",[[0,2,1],[2,1,1],[1,3,2]])
def test_bad_ready_count_is_rejected(ready):
    m=sample((0,0,[]),(1,4,[1,3]),(2,1,[2]))
    for e,i in zip(m["timeline"],ready):
        e["ready"]=i
    with pytest.raises(ValueError):
        earliest_fixed_list(m)
