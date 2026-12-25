"""End-to-end exercise of the exact paired screen and the continuation study."""
import pytest
from experiments.linyi_shadow_fill import fill,study
from experiments.linyi_guarded import experiment
from experiments.linyi_guarded.policy import ARMS
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_six_recheck.journal import journal,read_trace
from experiments.linyi_signal.hands import examples


def test_removed_bottom_is_replaced_but_original_is_preserved():
    layout=[[1,1,1,1,2,0,3,4,5],[2,1,1,1,2,5,3,4,5]]
    [row]=fill.subset(layout,[2])
    assert row==[2,1,1,1,2,0,3,4,5] and layout[1][5]==5
    assert fill.subset(layout,[1,2])==layout


def test_stage_pilot(tmp_path):
    cfg=dict(hands=35,guards=list(ARMS),cap=128)
    pinned=(cfg,(None,None,CLOCK,Budget()),None,None)
    count=study.pilot(tmp_path,pinned,False,lambda s:None)
    assert count==24 and study.pilot(tmp_path,pinned,True,lambda s:None)==count


def test_full_mock_study_and_modified_tables(tmp_path):
    ctrl,prior,shadow=(tmp_path/n for n in ("r","prior","shadow"))
    (ctrl/"traces").mkdir(parents=True)
    prior.mkdir()
    shadow.mkdir()
    data,history={},{}
    names=("low","high","reduce")
    for ix,base in enumerate(names,1):
        case,s=examples()[base+"_wave"]
        for profile,arrivals in (("A",s),("B",(*s[:-1],s[-1]+5400))):
            key=str(ix)+profile
            item=data[key]=case,arrivals,1
            with journal(ctrl/"traces"/(key+"_R.jsonl.gz")) as emit:
                study.base.simulate(*item,CLOCK,"R",emit)
            ref=read_trace(ctrl,key,"R",arrivals,14400)[0]
            timeline=[dict(slot=e["slot"],sent=e["sent"],status=e["action"],exit=e.get("exit")) for e in ref]
            history[key]=dict(methods={"R":dict(timeline=timeline)})
            for arm in ("V","D"):
                study.panel.trace(ctrl,key,arm,item,CLOCK,Budget(),128,True)
    src=(None,data,CLOCK,Budget(),history,None,{"R":ctrl},None)
    settings=dict(max_wall_s=120,cap=128,max_fresh=30,n_series=6)
    fresh=experiment.execute(prior,(settings,src,ctrl,None),False,lambda s:None)
    starts=study.read(prior/"analysis"/"first.json")
    total=len({(k,u[a]) for k,u in starts.items() for a in ARMS if u[a] is not None})
    assert 0<total<fresh
    cfg=dict(guards=list(ARMS),max_wall_s=120,cap=128,combinations=6,max_distinct=total,
             first_changes=fresh,whole=30)
    pinned=(cfg,src,prior,None)
    assert study.study(shadow,pinned,False,lambda s:None)==total
    assert study.study(shadow,pinned,True,lambda s:None)==total
    (shadow/"analysis"/"activation.json").write_text("{}",encoding="utf8")
    with pytest.raises(ValueError,match="reconstructed tables"):
        study.study(shadow,pinned,True,lambda s:None)


def test_changing_activation_boundaries_cannot_borrow_another_prefix():
    with pytest.raises(ValueError,match="exchange diagnostics"):
        study.substitute({"unknown":0,"fallback":0},[dict(unknown=1,fallback=None)],[])
