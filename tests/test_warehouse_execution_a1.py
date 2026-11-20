import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from warehouse_execution.__main__ import Journal
from warehouse_execution.admission import load_p0, preflight, read

ROOT=Path(__file__).resolve().parents[1]
P0=ROOT/"artifacts/warehouse-rack-p0/20261112-011041"
FIXTURE=ROOT/"tests/fixtures/warehouse_execution/a1.json"


def cli(*args, code=0):
    result=subprocess.run([sys.executable,"-B","-m","warehouse_execution",*map(str,args)],
                          cwd=ROOT,capture_output=True,text=True,encoding="utf-8",timeout=20)
    assert result.returncode==code,(result.stdout,result.stderr)
    return result


def start(folder,*extra,code=0,fixture=FIXTURE):
    return cli("run","--scenario",fixture,"--p0",P0,"--output",folder,*extra,code=code)


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    root=tmp_path_factory.mktemp("warehouse-a1")
    run=root/"run"
    start(run)
    return run


def test_a1_resources_and_reproducibility(reference,tmp_path):
    other=tmp_path/"other"
    start(other)
    summary=read(reference/"summary.json")
    assert summary["status"]=="COMPLETE" and summary["physical_and_external_states"]=={"DEPARTED":4}
    assert summary["departed_whole_orders"]==2 and summary["high_rack_stored"]==summary["high_rack_picked"]==1
    assert summary["open_resources"]=={} and summary["task_count"]==12
    assert (reference/"events.jsonl").read_bytes()==(other/"events.jsonl").read_bytes()
    assert read(reference/"state.json")==read(other/"state.json")
    assert json.loads(cli("replay","--run",other).stdout)["replay_matches"]
    b2=read(reference/"b2.json")
    assert len(b2)==4 and all(row["status"]=="RELEASED" and row["reserved_at"]<row["actual_arrival_at"]
                             <row["picked_at"]==row["released_at"] for row in b2.values())
    for name in {"B2","FL-01","FL-02","CONFLICT:SPINE-B2-DOCK1","DOCK:1"}:
        intervals=sorted((r["start_at"],r["end_at"]) for r in read(reference/"resource_intervals.json")["completed"]
                         if r["resource_id"]==name)
        assert intervals and all(a[1]<=b[0] for a,b in zip(intervals,intervals[1:]))

@pytest.mark.parametrize("fault,code,retained",[("before-commit",73,"IN_TRANSIT"),("after-commit",74,"OCCUPIED")])
def test_resume_around_b2_confirmation(reference,tmp_path,fault,code,retained):
    with sqlite3.connect(reference/"ledger.sqlite3") as db:
        seq=db.execute("SELECT MIN(seq) FROM event WHERE json_extract(body,'$.kind')='B2_OCCUPIED'").fetchone()[0]
        cmd=db.execute("""SELECT id FROM command WHERE json_extract(response,'$.event_sequence')=?
                          ORDER BY id LIMIT 1""",(seq,)).fetchone()[0]
    step=int(cmd.removeprefix("STEP-"))
    output=tmp_path/"crashed"
    start(output,"--fault",fault,"--fault-step",step,code=code)
    journal=Journal(output/"ledger.sqlite3")
    try:
        state,events=journal.replay()
        assert state["view"]["b2"]["HU-A1"]["status"]==retained
        assert state["view"]["leases"]["B2"]=="HU-A1"
        if fault=="after-commit":
            saved=journal.advance(None,step)
            assert saved["command_id"]==cmd and saved["event_sequence"]==seq
            assert len(journal.replay()[1])==len(events)
        else:
            assert all(e["kind"]!="B2_OCCUPIED" for e in events)
    finally:
        journal.db.close()
    cli("resume","--run",output)
    assert (reference/"events.jsonl").read_bytes()==(output/"events.jsonl").read_bytes()
    assert read(reference/"resource_intervals.json")==read(output/"resource_intervals.json")
    assert read(reference/"state.json")==read(output/"state.json")

def test_tare_and_manual_hold(tmp_path):
    scenario=read(FIXTURE)
    p0=load_p0(P0)
    scenario["pieces"][0]["kg"]=180
    preflight(scenario,p0)
    scenario["pieces"][0]["kg"]=180.01
    with pytest.raises(ValueError,match="PAYLOAD_EXCEEDED"):
        preflight(scenario,p0)
    scenario=read(FIXTURE)
    scenario["pieces"][0]["manual"]=True
    file=tmp_path/"scenario.json"
    file.write_text(json.dumps(scenario),encoding="utf-8")
    run=tmp_path/"manual"
    start(run,code=2,fixture=file)
    state=read(run/"state.json")
    assert state["pieces"]["HU-A1"]["external"]=="EXTERNAL_MANUAL"
    assert state["pieces"]["HU-A1"]["physical"] is None
    assert state["trip"] is None
    assert read(run/"summary.json")["departed_whole_orders"]==0

