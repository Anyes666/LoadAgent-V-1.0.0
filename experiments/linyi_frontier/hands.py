"""Five whole tickets and a one-ticket continuation for the new action set."""
from dataclasses import asdict

from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_loading_check.checker import Budget,check
from experiments.linyi_public_fifo.inputs import require
from .library import Library
from .refine import run_file

CLOCK=dict(response=1800,gate=45,work=415,each=30,ready=1800,step=14400,due=172800)


def fixture(wave=False):
    widths=[5,20,7,5,13]+([12] if wave else [])
    case=single_boxes([(60,w,30,1000) for w in widths],quota=3,catalog=[(60,12,30,1000)])
    scans=(0,)*5+((18000,) if wave else ())
    loads=[(1,3,4),(2,),(5,6) if wave else (5,)]
    return case,scans,loads


def make_base(wave=False,recorded=None):
    case,scans,loads=fixture(wave)
    lib=Library(case)
    committed=[]
    original=[None]*len(scans)
    for slot,g in enumerate(loads,1):
        status=(asdict(check([lib.jobs[i] for i in g],case.kinds,case.vehicle))
                if recorded is None else recorded[slot-1])
        require(status["verdict"]=="PLACED","toy original")
        lib.add(g,status,["test",slot])
        committed.append(status)
        for i in g:
            original[i-1]=slot*CLOCK["step"]+2260+30*len(g)
    return lib,{"toy":(scans,1,tuple(original),3)},committed


def evaluate(wave,previous=None):
    lib,bases,original=make_base(wave,previous["original"] if previous else None)
    saved=[] if previous is None else previous["extra"]
    result=run_file(lib,bases,CLOCK,Budget(),64,lambda:True,saved.append,
                    saved if previous else None,previous["outcome"]["stop"] if previous else None)
    rows=result["results"]["toy"]["scenarios"]
    require(all(r["both_proved"] for r in rows.values()),"toy interval")
    require([v["upper"]["trips"] for v in rows.values()]==([3,3,3,3] if wave else [3,3,2,2]),
            "hand-worked result")
    if not wave:
        for grade in ("one","due"):
            outcome=rows[grade]["upper"]
            require(outcome["max_extra_wait_s"]==14400 and outcome["late_departures"]==2 and
                    outcome["saved_ticket_s"]==-60 and outcome["saved_trips"]==1,
                    "expected trade")
    return dict(original=original,extra=saved,outcome=result)
