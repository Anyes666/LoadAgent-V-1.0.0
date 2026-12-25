"""The controller must never release predicted cargo or lose the prior proof."""
from dataclasses import replace
from unittest.mock import patch
import pytest

from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_signal import policy
from experiments.linyi_signal.hands import examples,actions,assertions
from experiments.linyi_transfer.policy import simulate as original
from experiments.linyi_loading_check.checker import Result
from experiments.linyi_public_fifo.verify import check_layout


def go(name,arm,limit=128):
    case,scans=examples()[name]
    return policy.simulate(case,scans,1,CLOCK,arm,lambda *x:None,cap=limit)


def test_handout():
    subset=list(examples())[-7:]
    data={k:{a:go(k,a) for a in policy.ARMS} for k in subset}
    assertions(data)


@pytest.mark.parametrize("name",list(examples()))
def test_all_synthetic_inputs_and_old_anchor(name):
    case,scans=examples()[name]
    old=original(case,scans,1,CLOCK,"R",lambda *args:None)
    assert actions(old)==actions(go(name,"R"))
    for a in policy.ARMS:
        es=go(name,a)
        sent=set()
        for e in es:
            if e["sent"]:
                assert e["slot"]*14400<e["exit"]<(e["slot"]+1)*14400
                assert max(e["sent"])<=len(scans)
                assert not (set(e["sent"])&sent)
                assert all(scans[i-1]+1800<=e["slot"]*14400 and e["exit"]<=scans[i-1]+172800 for i in e["sent"])
                check_layout(case,e["sent"],e["layout"])
                sent.update(e["sent"])


@pytest.mark.parametrize("arm,name",[("L","reduce_quiet"),("J","reduce_quiet"),("D","low_wave"),("J","low_wave")])
def test_abandon_on_unresolved(arm,name):
    unknown=Result("UNRESOLVED","UNRESOLVED","CP_SAT",{},None,0,{}, {})
    with patch.object(policy,"check",return_value=unknown):
        attempted=go(name,arm)
    assert attempted[1]["why"]=="UNKNOWN"
    assert actions(attempted)==actions(go(name,"R"))
    for cap in (0,1):
        limited=go(name,arm,cap)
        assert limited[1]["why"]=="CAP"
        assert actions(limited)==actions(go(name,"R"))


def test_synthetic_query_does_not_leak_to_commitment_or_cache():
    e=go("low_wave","D")
    assert e[1]["queries"][0]["tickets"]==[1,2,policy.VIRTUAL+1]
    assert e[1]["queries"][1]["tickets"]==[2,policy.VIRTUAL+1]
    assert e[1]["sent"]==[1] and e[2]["sent"]==[2,3]
    assert all(i<policy.VIRTUAL for item in e for i in item["sent"])


@pytest.mark.parametrize("name",["reduce_quiet","reduce_wave","protect_wave"])
def test_expiration_time_of_deferred_tickets(name):
    base=go(name,"R")
    trial=go(name,"L")
    former=set(base[1]["sent"])-set(trial[1]["sent"])
    assert former=={3,4} and former<=set(trial[2]["sent"])
    assert trial[2]["exit"]==base[1]["exit"]+14400
