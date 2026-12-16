"""Two independent reconstructions must agree even when a ceiling is changed by only one fen."""
import gzip
import json
import pytest

from experiments.linyi_viability import bounds,crosscheck
from experiments.linyi_viability.register import SPEC


def case():
    fleet=[dict(mm=[4200,2100,2200],door_mm=[2000,2100],limit_mm3=19404000000,
                cost_fen=566680,payload_g=2000000)]
    profile=dict(net=300001,after=290001,g=675012,v=2300003331,grams=610000,cube=2010000123,
                 areas={2100:[6000000,6000000,6000000,6000000,3000000,2000000]},sender=10,stop="closed")
    # Two complete carrier groups and a subset. Boundary at +48h appears twice.
    rows=[(0,0,True,100,105,0,60000,200,83),(1,0,False,101,106,0,3000,280,-131),
          (2,0,True,172900,172905,1,2000,200,-10),(3,0,True,172900,172907,2,1600,220,-26)]
    data=({0:profile},fleet,rows,{0:(63000,12570,2),1:(2000,12290,1),2:(5900,12560,2)})
    spec=dict(SPEC,vehicleLengths=[4200])
    results,tiles=[],{}
    summary=dict(results=results,windows={})
    for clock in spec["clockBasis"]:
        for scope in spec["sets"]:
            table,raw=bounds.summarize(data,spec,clock,scope)
            code=clock+"_"+scope
            results.extend(table)
            tiles[code]=raw
            summary["windows"][code]=dict(windows=len(raw))
    return json.loads(json.dumps(data)),spec,summary,tiles


def test_closed_prefix_and_independent_meter():
    d,s,summary,tiles=case()
    fetch=lambda code:gzip.compress(json.dumps(tiles[code]).encode())
    r=crosscheck.independent(d,s,summary,fetch)
    assert r["cashWindows"]==3
    assert r["rows"]==48
    assert r["windows"]==sum(len(v) for v in tiles.values())


@pytest.mark.parametrize("fault",["gross","payment","scan","shape","summary"])
def test_fail_closed_on_misalignment(fault):
    d,s,summary,tiles=case()
    row=tiles["EXT_ALL"][-1]
    if fault=="gross":
        row[-2][0][-4]+=1
    if fault=="payment":
        row[-1][0]-=1
    if fault=="scan":
        row[2]+=1
    if fault=="shape":
        row[-2][0][2]=row[-2][0][0]-1
    if fault=="summary":
        summary["results"][0]["cover"]+=1
    with pytest.raises(ValueError):
        crosscheck.independent(d,s,summary,lambda key:gzip.compress(json.dumps(tiles[key]).encode()))
