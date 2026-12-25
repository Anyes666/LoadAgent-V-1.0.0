"""Synthetic boundary cases only. Never read enterprise files from a unit test."""
import pytest

from experiments.linyi_backlog.bounds import capacity, window
from experiments.linyi_backlog.calendar import (byday, fixed, intervals, load_visible, make_trip, optimistic, paired,
                                               split_wait, up, validate)
from experiments.linyi_backlog.history import extract_note


def fixture():
    item = dict(i=0,scan=0,pieces=1,mm=[500,500,500],grams=10000,mass=[10000],per_register=1,
                columns=[dict(id="0.0",first=0,end=1)])
    fleet = [dict(response_s=1800,turn_s=172800,cost_fen=x) for x in [730000,823048]]
    s = dict(dock=415,gate=45,unit=30,fleet=fleet,price=dict(freight_wait_fen_per_ticket_hour=200,
             vehicle_wait_fen_per_truck_hour=6000,loading_workers=1,vehicle_check_person_s=90,
             labor_fen_per_person_hour=3600))
    t = make_trip([item],s,(0,0),[0],[["0.0",6250,975,0]],14400,0,1800)
    rec = dict(delay=1800,step=14400,trips=[t],extra=0,unresolved=[],policy="fixed")
    return [item],s,rec


def test_calendar_gap():
    assert up(14400,14400)==14400 and up(14401,14400)==28800
    assert capacity(0,172800,14400)["max_area"]==141000000
    assert capacity(0,172800+14400,14400)["total"]==5
    assert capacity(0,48*3600,3600)["total"]==4
    assert capacity(0,49*3600,3600)["total"]==5
    assert capacity(3600,0,3600)["total"]==0
    assert capacity(0,0,14400)["max_area"]==40537500


def test_all_possible_positions_in_short_calendars():
    # Check the first/last partial cycle analytically for several discontinuities.
    for slots in [1,2,3,4,12,13,14,15,16,17,25,26,27]:
        v = capacity(0,(slots-1)*14400,14400)
        st = [i for i in range(slots) if i%13<4]
        assert v["total"]==len(st)
        assert v["long_at_most"]==sum(i%13<2 for i in st)


def test_door_close_time_inclusive():
    q=dict(scan=2290,pieces=1)
    assert window(q,14400)==(14400,172800)
    q["pieces"]=2
    assert window(q,14400)[1]==158400


def test_no_queue_jump_with_empty_prefix():
    class Engine:
        def prefix(self,queue,m):return 0
    assert load_visible(Engine(),[dict(i=0),dict(i=1)],[(0,0)],5) is None


def test_only_following_five_allowed():
    class Engine:
        def prefix(self,queue,m):return 1
        def test(self,ids,m):return (ids, "ok")
    group=[dict(i=i) for i in range(10)]
    assert load_visible(Engine(),group,[(1,1),(0,1)],5)==((0,1),[0,2,3,4,5,6],1)
    assert load_visible(Engine(),group[:2],[(0,1)],5)[1]==[0]


def test_wait_types():
    z = [dict(call=2,free=12,vehicle=[1,0]),dict(call=4,free=11,vehicle=[1,1]),
         dict(call=5,free=8,vehicle=[0,0]),dict(call=6,free=9,vehicle=[0,1])]
    assert split_wait(intervals(z),1,12,2)==[2,5,4]
    assert split_wait(intervals(z),1,12,3)==[2,0,9]
    assert split_wait(intervals(z),5,5,1)==[0,0,0]


def test_fixed_manifest_and_ideal_clock():
    rows,s,rec=fixture()
    first=fixed(rows,s,rec,3600)
    assert first["trips"][0]["call"]==3600
    assert optimistic(rows,rec)[0]["earliest_exit"]==4090
    score,ledger=validate(rows,first,[],{0:3})
    assert score["timely"]==1 and score["wait_s"]==1800
    assert byday(rows,ledger,[])[0]["open_total"]==0
    assert paired(ledger,ledger)["timely_timely"]==1


@pytest.mark.parametrize("problem",["charge","floor","clock","held","readiness","missing","weight"])
def test_corruption_rejected(problem):
    rows,_,rec=fixture()
    t=rec["trips"][0]
    if problem=="charge":t["cost"]["transport"]+=1
    if problem=="floor":t["positions"][0][1]=149
    if problem=="clock":t["free"]-=1
    if problem=="held":rec["unresolved"]=[0]
    if problem=="readiness":rows[0]["scan"]=14400
    if problem=="missing":rec["trips"]=[]
    if problem=="weight":rows[0]["mass"][0]+=1
    with pytest.raises(ValueError):validate(rows,rec,[],{0:3})


def test_no_different_population():
    with pytest.raises(ValueError):paired([dict(i=0,status="held")],[dict(i=0,status="timely")])


def test_restricted_text_extraction():
    assert extract_note("13.75米合同车其他")==(13750,"合同车")
    assert extract_note("13米外调车")==(13000,"外调车")
    assert extract_note("约13米") is None and extract_note("13米合同") is None
    assert extract_note(None) is None
