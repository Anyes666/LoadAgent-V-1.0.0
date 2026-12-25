"""Unit timing record checks. No solver and no experiment input."""
import pytest
from experiments.linyi_transfer_audit.micro import summarize, PROTOCOL


def timing():
    rows=[]
    for i,trial in enumerate(PROTOCOL["phases"]):
        for v in trial if i else PROTOCOL["warmup_order"]:
            rows.append(dict(phase=i,variant=v,wall_ns=10**10 if i==0 else (20 if v=="A" else 5),
                             cpu_ns=0,name="test",arm="G2",slot=1,checks=1,release=[1,2],chosen=0,reason="test"))
    return rows


def test_paired_saving_ignores_first_round():
    s=summarize(timing())
    assert s["states"]==1 and s["faster_rounds"]==s["timed_rounds"]==6
    assert s["median_paired_saving"]==0.75 and s["median_A_ms"]==20/1e6


@pytest.mark.parametrize("field",["checks","variant","slot","phase","wall_ns","chosen","order"])
def test_no_incomplete_or_modified_timing_rows(field):
    data=timing()
    if field=="order":
        data[2],data[3]=data[3],data[2]
    elif field=="variant":
        data[-1][field]="B"
    elif field=="wall_ns":
        data[1][field]=0
    else:
        data[0][field]=4
    with pytest.raises((AssertionError,ValueError,RuntimeError)):
        summarize(data)
