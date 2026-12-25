"""Adversarial research acceptance cases from the independent reviewer."""
from copy import deepcopy
from collections import Counter

import pytest

from experiments.joint_research.independent_audit import Mismatch, check_geometry, window_allows
from workbench.joint_research.execution import Execution, simulate
from workbench.joint_research.packing import check_layout, pack
from workbench.joint_research.policy import decide
from workbench.joint_research.scenarios import make_world


def pallet(hid, node="N"):
    return dict(id=hid,order_id="o",node=node,l=1900,w=1050,h=700,kg=100,
                top_load_kg=120,rotate=False,can_stack=True,group="ordinary",fragile=False)


def stack_world():
    w=make_world(seed=301)
    line=dict(id="L",dock="D",nodes=["N"],travel=[10],prices={"v":1000},
              node_windows={"N":[0,1440]},quote_version="Q1")
    truck=dict(id="v",l=2100,w=1100,h=1600,door_w=1100,door_h=1600,kg=1000,
               price=1000,lead_min=5,quote_version="Q1")
    row=dict(id="o",line="L",node="N",total_hus=2,remaining_hus=2,quantity=2,parts=0,split="never",
             max_parts=1,min_qty=1,due=300,max_gap=100,quantity_unit="HU")
    w.update(lines=[line],vehicles=[truck],orders=[row],hus=[])
    for hid in ("A","B"):
        hu=pallet(hid)
        declared={k:hu[k] for k in ("l","w","h","kg","rotate","can_stack","top_load_kg","group","fragile")}
        w["hus"].append({**hu,"observed":declared,"arrival":0,"ready":1,"known":1,
                         "special_class":"normal","mass_certified":True})
    w["settings"].update(tail_minutes=160,lead_min=5,review_min=5)
    return w


def req(w):
    return dict(now=150,line=w["lines"][0],vehicles=w["vehicles"],orders={"o":w["orders"][0]},
                settings=w["settings"],resources={},hus=[{**h,**h["observed"],"available_at":1} for h in w["hus"]])


def brief(result, t=None):
    # Wall-clock timings and method label are instrumentation; all proposals and actions are compared.
    answer=[]
    for d in result["decisions"]:
        if t is not None and d["at"]>=t:
            continue
        dx=d.get("diagnostics",{})
        answer.append((d["at"],d["line"],d["action"],d["reason"],d.get("vehicle_id"),
                       d.get("hu_ids",[]),d["visible_hus"],dx.get("proposals",[]),dx.get("feedback",[])))
    return answer


def test_t01_future_and_unobserved_truth_do_not_change_prebooking_actions():
    base=make_world(seed=301)
    alternate=deepcopy(base)
    t=130
    for h in alternate["hus"]:
        if h["arrival"]>=t:
            for k in ("arrival","ready","known"):
                h[k]+=175
            h["l"]+=30
    alternate["environment"]={"traffic_delay_by_hour":{"22":180}}
    assert brief(simulate(base,"J"),t)==brief(simulate(alternate,"J"),t)
    observed=stack_world()
    refused=deepcopy(observed)
    for h in refused["hus"]:
        h["fragile"]=True
    a=simulate(observed,"P0D0",{"d0_min":0})
    b=simulate(refused,"P0D0",{"d0_min":0})
    first=lambda r:next(d for d in r["decisions"] if d["action"]=="RELEASE")
    assert first(a)["at"]==first(b)["at"]
    assert first(a)["diagnostics"]["proposals"]==first(b)["diagnostics"]["proposals"]
    assert a["metrics"]["completed_orders"]==1
    assert b["metrics"]["completed_orders"]==0


def test_t02_t10_separate_reception_ready_information_loading_and_fee_clock():
    w=stack_world()
    for h in w["hus"]:
        h["known"]=80
    r=simulate(w,"P0D0",{"d0_min":0})
    p=r["plans"][0]
    assert p["book"]>=80 and p["load_start"]>=p["book"]+5
    assert r["metrics"]["ready_wait_hu_min"]==sum(p["load_start"]-h["ready"] for h in w["hus"])
    rows=[c for c in r["costs"] if c["category"]=="origin_wait"]
    assert len(rows)==1
    assert rows[0]["start"]==p["arrived"] and rows[0]["end"]==p["load_start"]
    assert rows[0]["amount_cents"]==0


def test_t05_two_partial_shipments_share_one_order_deadline_and_revenue():
    w=stack_world()
    w["vehicles"][0]["kg"]=150
    w["orders"][0].update(split="allowed",max_parts=2,revenue_cents=65000)
    w["hus"][1].update(arrival=70,ready=71,known=71)
    r=simulate(w,"P0D0",{"d0_min":0})
    stamps=sorted(e["at"] for e in r["events"] if e["kind"]=="HANDOFF")
    assert len(stamps)==2 and stamps[0]<stamps[1]
    assert len(r["order_results"])==1
    order=r["order_results"][0]
    assert (order["first_handoff"],order["complete_at"],order["parts"],order["earned_revenue_cents"])==(*stamps,2,65000)
    assert r["metrics"]["orders"]==1 and r["metrics"]["delivered_hus"]==2
    assert sum(c["amount_cents"] for c in r["costs"] if c["category"]=="split")==w["settings"]["split_cents"]


def test_t03_t06_t07_post_unload_axle_and_obstruction_cases():
    truck=dict(id="v",l=4000,w=2000,h=1800,door_w=2000,door_h=1800,kg=500)
    tru=[{**pallet(h,n),"l":800,"w":800,"h":700} for h,n in (("A","n1"),("B","n2"))]
    # Equal 100 kg pallets balance at departure. The last pallet remains at 3550 mm (88.75%).
    positions=[dict(id="A",x=200,y=600,z=0,l=800,w=800,h=700,rotated=False),
               dict(id="B",x=3150,y=600,z=0,l=800,w=800,h=700,rotated=False)]
    r=check_layout(tru,truck,["n1","n2"],positions)
    assert not r["ok"] and r["reason"]=="remaining_cg_range" and r["phase"]=="n1"
    positions[0]["x"]=2400;positions[1]["x"]=1200
    r=check_layout(tru,truck,["n1","n2"],positions)
    assert not r["ok"] and r["reason"]=="unload_blocked_without_rehandling"
    huge={**tru[0],"w":3100}
    bad=pack([huge],truck,["n1"],"P1")
    assert bad["status"]=="proven_infeasible"


def test_t11_t12_concurrent_claim_and_stale_repricing_have_no_side_effect():
    w=stack_world(); eng=Execution(w,"P0D0",{"d0_min":0})
    eng.clock=1
    for h in w["hus"]:
        eng.released[h["id"]]=1; eng.announce(h["id"])
    r=eng.request("L"); a=decide(r,"P0D0",{"d0_min":0})
    assert a["action"]=="RELEASE"
    expired={**a,"quote_version":"expired-Q0","idempotency_key":"expired"}
    size=lambda:(len(eng.allocations),len(eng.costs),len(eng.trips),len(eng.ready["L"]))
    before=size()
    assert eng.commit(r,expired)[0] is None and size()==before
    a["idempotency_key"]="book-1"
    t,why=eng.commit(r,a); assert t and not why
    after=size()
    assert eng.commit(r,a)==(t,None) and size()==after
    assert eng.commit(r,{**a,"idempotency_key":"other"})[0] is None and size()==after


def test_t12_real_proposal_cannot_commit_across_price_revision():
    w=stack_world(); eng=Execution(w,"P0D0",{"d0_min":0}); eng.clock=1
    for h in w["hus"]:
        eng.released[h["id"]]=1; eng.announce(h["id"])
    r=eng.request("L"); a=decide(r,"P0D0",{"d0_min":0})
    assert a["action"]=="RELEASE" and r["vehicles"][0]["price"]==1000
    eng.lines["L"]["prices"]["v"]=500000
    eng.lines["L"]["quote_version"]="Q2"
    state=(len(eng.allocations),len(eng.costs),len(eng.trips))
    assert eng.commit(r,a)[0] is None
    assert state==(len(eng.allocations),len(eng.costs),len(eng.trips))
    updated=eng.request("L"); new=decide(updated,"P0D0",{"d0_min":0})
    trip,reason=eng.commit(updated,new)
    assert trip and reason is None
    assert (eng.trips[trip]["vehicle"]["price"],eng.trips[trip]["quote_version"])==(500000,"Q2")


@pytest.mark.parametrize("changed",["route","hu","order"])
def test_t12_real_proposal_rechecks_changed_dependencies(changed):
    w=stack_world(); eng=Execution(w,"P0D0",{"d0_min":0}); eng.clock=1
    for h in w["hus"]:
        eng.released[h["id"]]=1; eng.announce(h["id"])
    r=eng.request("L"); a=decide(r,"P0D0",{"d0_min":0})
    if changed=="route":
        eng.lines["L"]["travel"][0]+=50
    elif changed=="hu":
        eng.observed["A"]["top_load_kg"]+=1
    else:
        eng.orders["o"]["due"]+=30
    assert eng.commit(r,a)[0] is None and not eng.costs and not eng.allocations
    r=eng.request("L"); a=decide(r,"P0D0",{"d0_min":0})
    assert eng.commit(r,a)[0]


def test_t12_cache_respects_fragility_serial_version():
    w=stack_world(); data=req(w); cfg={}
    a=decide(data,"P0D0",cfg)
    assert a["action"]=="RELEASE"
    for h in data["hus"]:
        h["fragile"]=True
    cached=decide(data,"P0D0",cfg); fresh=decide(data,"P0D0",{})
    assert (cached["action"],fresh["action"])==("WAIT","WAIT")


def test_t14_repeated_unresolvable_rule_conflict_is_not_rebooked():
    w=stack_world()
    for h in w["hus"]:
        h["fragile"]=True
    r=simulate(w,"P0D0",{"d0_min":0})
    seen=Counter(e["kind"] for e in r["events"])
    assert seen["LOAD_REJECT"]==1
    assert seen["BOOK"]==1 and seen["CANCEL"]==1
    assert r["metrics"]["completed_orders"]==0 and r["metrics"]["exception_orders"]==1
    assert sum(c["amount_cents"] for c in r["costs"] if c["category"]=="rework")>0


def test_t14_missing_observed_dimensions_and_mandatory_authorization():
    w=stack_world()
    del w["hus"][0]["observed"]["h"]
    w["orders"][0].update(split="unknown")
    r=simulate(w,"P0D0")
    assert r["metrics"]["completed_orders"]==0
    assert not r["plans"]
    assert set(e["hu_id"] for e in r["events"] if e["kind"]=="HU_EXCEPTION")=={"A","B"}


def test_t15_disabled_feedback_reproduces_full_oneway_action_trace():
    world=make_world(seed=507,family="peak")
    common={"call_cap":12,"line_budget_s":1,"trajectory_cap":40000}
    oneway=simulate(world,"P1D1",common)
    disabled=simulate(world,"J",{**common,"feedback":False})
    assert brief(disabled)==brief(oneway)
    assert disabled["costs"]==oneway["costs"]
    assert disabled["allocations"]==oneway["allocations"]
    assert disabled["metrics"]["packing_calls"]==oneway["metrics"]["packing_calls"]


def test_t15_budget_and_overnight_window_boundaries():
    data=req(stack_world()); cfg={"call_cap":0}
    result=decide(data,"J",cfg)
    assert result["action"]=="WAIT" and result["diagnostics"]["pack_calls"]==0
    assert window_allows(1430,1450,(1320,60))
    assert not window_allows(1500,1501,(1320,60))


def test_mutated_recorded_unload_rejected_by_independent_checker():
    w=stack_world(); r=simulate(w,"P0D0",{"d0_min":0}); plan=r["plans"][0]
    log=deepcopy(plan["execution_checks"])
    cg=log["initial"]["cg_mm"]
    cg[0]+=100
    with pytest.raises(Mismatch,match="CG identity"):
        check_geometry({h["id"]:h for h in w["hus"]},w["vehicles"][0],["N"],plan["actual_placements"],log)

