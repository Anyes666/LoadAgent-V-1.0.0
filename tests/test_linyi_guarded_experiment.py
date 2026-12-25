"""Identical decisions on unbranched paths and review of the incremental route."""
from copy import deepcopy
import pytest

from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_transfer import policy as original
from experiments.linyi_six_recheck.journal import journal,read_trace
from experiments.linyi_signal.hands import examples
from experiments.linyi_guarded import policy,experiment,review


def setup(tmp_path,key):
    case,s=examples()[key]
    (tmp_path/"traces").mkdir()
    (tmp_path/"screen").mkdir()
    with journal(tmp_path/"traces"/(key+"_R.jsonl.gz")) as emit:
        original.simulate(case,s,1,CLOCK,"R",emit)
    ref,candidates=read_trace(tmp_path,key,"R",s,CLOCK["step"])
    return (case,s,1),ref,candidates


@pytest.mark.parametrize("key",["low_quiet","low_wave","high_quiet","high_wave","q8_empty","reduce_wave"])
def test_screening_agrees_with_unconditional_simulation(tmp_path,key):
    data,ref,candidates=setup(tmp_path,key)
    for arm in policy.ARMS:
        def run(verify):
            return experiment.run_arm(tmp_path,key,data,CLOCK,Budget(),128,arm,ref,candidates,verify,0,1,None)
        es,z,first,n=run(False)
        assert (es,z,first,n)==run(True)
        path=tmp_path/"traces"/("direct_"+arm+".jsonl.gz")
        with journal(path) as emit:
            at,direct=policy.play(*data,CLOCK,arm,emit,ref)
        assert at==first and n==int(at is not None)
        assert [experiment.identity(e) for e in direct]==[experiment.identity(e) for e in es]
        assert [e["why"] for e in direct]==[e["why"] for e in es]
        post,queries=read_trace(tmp_path,"direct",arm,data[1],14400)
        assert review.validate(*data,CLOCK,arm,post,queries,Budget(),128,ref)["waits"]==z["waits"]


def test_prefix_independent_of_future_shadow(tmp_path):
    data,ref,candidates=setup(tmp_path,"high_wave")
    altered=deepcopy(ref)
    for r in altered[1:]:
        r["sent"]=[] if r["sent"] else [19]
    for a in policy.ARMS:
        def first_two(feed):
            return [experiment.identity(e) for e in policy.play(
                *data,CLOCK,a,lambda *_:None,feed)[1][:2]]
        assert first_two(ref)==first_two(altered)


def test_prevents_partial_run_when_limit_is_reached(tmp_path):
    data,ref,candidates=setup(tmp_path,"high_wave")
    with pytest.raises(ValueError,match="activation limit"):
        experiment.run_arm(tmp_path,"high_wave",data,CLOCK,Budget(),128,"V1",ref,candidates,False,1,1,None)


def test_same_observed_trigger_without_any_shadow_borrow(tmp_path):
    data,ref,candidates=setup(tmp_path,"low_quiet")
    engine=policy.Guard("D1",data[0].vehicle,data[0].kinds,CLOCK,lambda *_:None)
    traffic=policy.states(*data,CLOCK,ref)
    next(traffic)
    k,st,lead=traffic.send(ref[0])
    assert lead==0 and k==1
    assert engine.inspect(st,ref[k],1)["why"]=="LEAD"
    assert engine.queries==[]
    assert engine.inspect(st,ref[k],0)["why"]=="ADVANCE"


@pytest.mark.parametrize("bearing,okay",[(0,False),(5555555,False),(5555556,True)])
def test_bearing_and_compression(bearing,okay):
    # 500 kg * 100 * 100000 / (60*15).
    c=single_boxes([(60,15,10,500,bearing)]*2,quota=2)
    jobs=tuple(Ticket(i,0,d,*c.ledger[i]) for i,d in c.customers.items())
    assert policy.area_passes(jobs,c.vehicle,c.kinds)==okay


def test_full_synthetic_stage(tmp_path):
    pinned=({"synthetic_cases":35,"cap":128},(None,None,CLOCK,Budget()),None,None)
    n=experiment.pilot(tmp_path,pinned,False,lambda _:None)
    assert 0<n<175
    assert experiment.pilot(tmp_path,pinned,True,lambda _:None)==n


def test_mock_paired_panel_screen_and_replay(tmp_path):
    ctrl,old,out=(tmp_path/p for p in ("controller","old","out"))
    out.mkdir()
    for p in (ctrl,old):
        (p/"traces").mkdir(parents=True)
    items,raw={},{}
    for n,kind in enumerate(("low","high"),1):
        # Use an equal set of tickets with alternative registration clocks.
        c,s=examples()[kind+"_wave"]
        for profile,scans in (("A",s),("B",(1000,13500,31000))):
            key=str(n)+profile
            data=items[key]=c,scans,1
            with journal(ctrl/"traces"/(key+"_R.jsonl.gz")) as emit:
                original.simulate(c,scans,1,CLOCK,"R",emit)
            reference=read_trace(ctrl,key,"R",scans,14400)[0]
            rows=[dict(slot=e["slot"],sent=e["sent"],status=e["action"],exit=e.get("exit")) for e in reference]
            raw[key]=dict(methods={"R":dict(timeline=rows)})
            for arm in ("V","D"):
                experiment.prior.trace(old,key,arm,data,CLOCK,Budget(),128,True)
    src=(None,items,CLOCK,Budget(),raw,None,{"R":ctrl},None)
    settings=dict(max_wall_s=120,cap=128,max_fresh=20,n_series=4)
    pinned=settings,src,old,None
    n=experiment.execute(out,pinned,False,lambda _:None)
    assert 0<n<20
    assert experiment.execute(out,pinned,True,lambda _:None)==n
    (out/"analysis"/"ledger.json").write_text("{}",encoding="utf8")
    with pytest.raises(ValueError,match="tables"):
        experiment.execute(out,pinned,True,lambda _:None)
