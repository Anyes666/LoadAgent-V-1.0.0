from copy import deepcopy
from unittest.mock import patch
import pytest

from experiments.linyi_frontier.hands import evaluate, make_base, CLOCK
from experiments.linyi_frontier.refine import run_file
from experiments.linyi_loading_check.checker import Budget


@pytest.mark.parametrize("wave",[True,False])
def test_closes_both_bounds_with_audited_replay(wave):
    r=evaluate(wave)
    with patch("experiments.linyi_frontier.refine.check",side_effect=AssertionError):
        assert r==evaluate(wave,r)


def test_unmatched_trace():
    demo=deepcopy(evaluate(False))
    demo["extra"][0]["tickets"]=[3]
    with pytest.raises(ValueError):
        evaluate(False,demo)


def test_keeps_the_gap_after_budget():
    for cap,time,reason in [(0,True,"COUNT_LIMIT"),(8,False,"TIME_LIMIT")]:
        lib,bases,_=make_base()
        r=run_file(lib,bases,CLOCK,Budget(),cap,lambda:time,lambda x:None)
        assert r["stop"]==reason and r["queries"]==0
        s=r["results"]["toy"]["scenarios"]["one"]
        assert s["lower"]["trips"]==2 and s["upper"]["trips"]==3 and not s["trips_proved"]
