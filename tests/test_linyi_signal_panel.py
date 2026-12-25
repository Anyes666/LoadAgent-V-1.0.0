"""Check the complete evidence contract with synthetic registration clocks."""
from experiments.linyi_signal import panel,hands,score
from experiments.linyi_frontier.hands import CLOCK
from experiments.linyi_loading_check.checker import Budget
import pytest


def test_legacy_departure_fields_are_optional_only_on_a_nondeparture():
    a=[dict(slot=0,status="EMPTY",sent=[],exit=None),dict(slot=1,status="SEND",sent=[2],exit=17530)]
    b=[dict(slot=0,action="EMPTY",sent=[]),dict(slot=1,action="SEND",sent=[2],exit=17530)]
    compare=panel.reference_matches
    assert compare(a,b)
    assert not compare(a,[dict(b[0],action="WAIT"),b[1]])
    assert not compare(a,[b[0],dict(b[1],exit=18000)])
    assert not compare(a,[b[0],dict(b[1],exit=17530.0)])
    assert not compare([dict(a[0],exit=0),a[1]],[dict(b[0],exit=0),b[1]])
    assert not compare([a[0],dict(a[1],exit=None)],[b[0],dict(slot=1,action="SEND",sent=[2])])
    with pytest.raises(ValueError):
        compare(a,b[:1])


def test_synthetic_nonempty_scoring_and_empty_guards(tmp_path):
    p=tmp_path
    (p/"traces").mkdir()
    w,z={},{}
    for i,(k,(case,s)) in enumerate(hands.examples().items(),1):
        rows,records={},{}
        for m in panel.ARMS:
            es,b=panel.trace(p,k,m,(case,s,1),CLOCK,Budget(),128,True)
            assert panel.trace(p,k,m,(case,s,1),CLOCK,Budget(),128,False)==(es,b)
            ledger,_=panel.notes(k,m,es,(case,s,1),CLOCK)
            assert len(ledger)==len(es)
            rows[m]=es
            records[m]=b
        z[k]=rows
        panel.disagreements(rows)
        if not s:
            assert k=="q8_empty"
            with pytest.raises(ValueError):
                score.analyze({"1A":records,"1B":records},p)
        else:
            w[str(i)+"A"]=records
            w[str(i)+"B"]=records
    hands.assertions(z)
    (p/"sum").mkdir()
    output=score.analyze(w,p/"sum")
    assert len(output["evaluated_combinations"])==68
    dest=p/"complete"
    with pytest.raises(ValueError):
        panel.render(dest,{}, {}, {},[],{},w)
    assert not dest.exists()
    report=panel.render(dest,{}, {}, {},[dict(trial=1)],{m:[1,3,2] for m in panel.ARMS},w)
    assert report==output and (dest/"forecasts.csv").is_file()
    assert (dest/"summary.json").read_bytes()==(p/"sum"/"summary.json").read_bytes()
    with pytest.raises(FileExistsError):
        panel.render(dest,{}, {}, {},[dict(trial=1)],{},w)
