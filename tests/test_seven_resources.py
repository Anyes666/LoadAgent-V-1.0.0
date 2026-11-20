from collections import defaultdict
from copy import deepcopy

import pytest

from warehouse_execution.seven_baseline import SLA, status, vehicles, wait_fee
from warehouse_execution.seven_packing import BODY_WIDTH, pack, straight_access, verify
from warehouse_execution.seven_resources import ResourceModel, Site


def demand(n=1):
    return [dict(id='A',m3=.216*n,hu_rule='ACCEPTED',
                 hus=[dict(id=f'H{i}',l=.6,w=.6,h=.6,kg=100,pieces=1) for i in range(n)])]


def test_cost_and_deadline_boundaries():
    assert status(10,10+SLA,10+SLA)=='ON_TIME'
    assert status(10,11+SLA,11+SLA)=='LATE'
    assert status(10,11+SLA,10+SLA)=='PENDING'
    assert [wait_fee(0,x) for x in (1800,1860)]==[0,200]


def test_rules_and_corrupt_coordinates():
    batch=demand(10);truck=vehicles()[0];p=pack(batch,truck)
    assert verify(batch,truck,p)==pytest.approx(2.16)
    p2=deepcopy(p);p2[0]['z']=1
    with pytest.raises(ValueError):verify(batch,truck,p2)
    batch[0]['hu_rule']='INDIVISIBLE_PIECE_OVER_HU_LIMIT'
    assert pack(batch,truck) is None


def test_forklift_width_and_previously_loaded_cargo_are_hard_constraints():
    truck=vehicles()[0];wide_batch=demand(8);positions=pack(wide_batch,truck)
    assert positions and straight_access(positions,truck)
    unsafe=deepcopy(positions)
    unsafe[0]['y']=0
    assert unsafe[0]['w']<BODY_WIDTH
    assert not straight_access(unsafe,truck)
    a=deepcopy(positions[0]);a.update(x=1.,y=.9,z=0.)
    b={**a,'x':3.}
    assert not straight_access([a,b],truck)
    assert straight_access([b,a],truck)


def test_busy_handoff_retimes_the_whole_proposal():
    model=ResourceModel(Site.load(),3)
    places=pack(demand(1),vehicles()[0])
    args=(5,9000,100,places,{'H0':0})
    first=model.proposal(*args)
    handoff=next(span for span in first['spans'] if span[0]=='HANDOFF-5')
    model.calendar.put([handoff])
    second=model.proposal(*args)
    assert next(s for k,s,e in second['spans'] if k=='HANDOFF-5')>=handoff[2]
    model.calendar.put(second['spans'])


def test_execution_blocks_delay_future_bookings():
    from warehouse_execution.seven_resources import Calendar
    calendar=Calendar()
    calendar.put([('FL-01',100,200),('FL-01',300,400)])
    calendar.block_known([('FL-01',150,350)])
    assert calendar.gap(['FL-01'],220,20)==400
    assert calendar.gap(['FL-02'],220,20)==220


def test_seven_door_calendar_fault_and_parking():
    site=Site.load();model=ResourceModel(site,5,fault=('FL-02',0,3600))
    model.resize(0,9000);p=pack(demand(8),vehicles()[0]);visits=[]
    for dock in range(1,8):
        t=model.proposal(dock,1800,1800,p,{f'H{i}':(dock-1)*8+i for i in range(8)},detail=True,just_in_time=True)
        assert t is not None and t['tasks']
        model.calendar.put(t['spans'])
        assert all(tr['start']>=3600 for tr in t['tasks'] if tr['device']=='FL-02')
        visits.append(t)
    assert {t['dock'] for t in visits}==set(range(1,8))
    assert any(a['docked']<b['depart'] and b['docked']<a['depart'] for i,a in enumerate(visits) for b in visits[i+1:])
    tasks=defaultdict(list)
    for trip in visits:
        for task in trip['tasks']:tasks[task['device']].append(task)
    for device,items in tasks.items():
        items.sort(key=lambda r:r['start'])
        assert items[-1]['kind']=='PARK'
        assert items[0]['path'][0]==items[-1]['path'][-1]==site.station(int(device[3:]))
        for a,b in zip(items,items[1:]):
            assert a['end']<=b['start'] and a['path'][-1]==b['path'][0]
    for seq in model.calendar.booked.values():
        assert all(a[1]<=b[0] for a,b in zip(seq,seq[1:]))
