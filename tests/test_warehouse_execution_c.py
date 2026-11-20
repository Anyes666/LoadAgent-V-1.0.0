"""P1-C fault and recovery gates over the actual journal and fixture runner."""

import json
from collections import Counter
from pathlib import Path

import pytest

from test_warehouse_execution_a1 import FIXTURE, cli, start
from warehouse_execution.__main__ import Journal
from warehouse_execution.admission import read
from warehouse_execution.dual_admission import CORRIDOR
from warehouse_execution.engine import apply, conservation, initial_view

FIXTURE_C = FIXTURE.with_name("c.json")
FIXTURE_CANDIDATE = "HU-7-1"
STABLE_FILES = ("events.jsonl", "tasks.json", "b2.json", "resource_intervals.json", "state.json")


def events_in(path):
    return [json.loads(line) for line in (path / "events.jsonl").read_text(encoding="utf-8").splitlines()]


def matching(reference, other):
    assert all((reference / name).read_bytes() == (other / name).read_bytes() for name in STABLE_FILES)


def cancel_step(journal, events):
    redirected = next(e["sequence"] for e in events if e["kind"] == "B2_REDIRECT_CONFIRMED")
    command, = journal.db.execute(
        "SELECT id FROM command WHERE json_extract(response,'$.event_sequence')=? ORDER BY id LIMIT 1",
        (redirected,),
    ).fetchone()
    return int(command.removeprefix("STEP-"))


@pytest.fixture(scope="module")
def baseline(tmp_path_factory):
    first = tmp_path_factory.mktemp("warehouse-c") / "first"
    start(first, fixture=FIXTURE_C)
    return first


def test_c_exception_and_second_cold_start(baseline, tmp_path):
    second = tmp_path / "second"
    start(second, fixture=FIXTURE_C)
    matching(baseline, second)
    summary = read(baseline / "summary.json")
    assert summary["stage"] == "P1-C" and summary["status"] == "COMPLETE"
    assert summary["received_count"] == 10 and summary["departed_whole_orders"] == 4
    assert summary["physical_and_external_states"] == {"DEPARTED":8,"EXTERNAL_MANUAL":1,"ISOLATED":1,"STORED":1}
    assert summary["open_resources"] == {"SLOT:R03-B13-L1":"HU-C-DAMAGED","SLOT:R03-B14-L1":"HU-C-PRESENT"}
    assert json.loads(cli("replay","--run",second).stdout)["event_sha256"] == summary["event_sha256"]

    events = events_in(baseline)
    kinds = Counter(e["kind"] for e in events)
    for event_type in ("INPUT_DUPLICATE", "INPUT_CONFLICT", "INPUT_LATE", "ORDER_INCOMPLETE", "INTAKE_HELD",
                       "STORAGE_QUARANTINED", "B2_CANCEL_REQUESTED", "B2_REDIRECT_CONFIRMED",
                       "B2_ABORT_CONFIRMED", "TASK_ABORTED", "B2_PICKUP_DELAYED", "DEVICE_DELAY_STARTED"):
        assert kinds[event_type] == 1
    assert kinds["RECEIVING_WAIT"] > 0 and kinds["B2_CAPACITY_WAIT"] > 0
    held = next(e["data"] for e in events if e["kind"] == "INTAKE_HELD")
    assert held["gross_kg"] == 200.01 and held["limit_kg"] == 200
    assert read(FIXTURE_C)["pieces"][0]["kg"] == 180
    assert any(e["kind"]=="PIECE_DEPARTED" and e["piece_id"]=="HU-A1" for e in events)
    assert not any(e["kind"]=="RECEIVED" and e["piece_id"]=="HU-C-OVER" for e in events)
    assert not any("HU-C-PRESENT" in e["data"].get("piece_ids",[]) for e in events if e["kind"]=="TRIP_COMMITTED")
    assert kinds["ARRIVAL_RECORDED"] == 11 and kinds["RECEIVED"] == 10

    intervals = read(baseline / "resource_intervals.json")["completed"]
    for resource in {r["resource_id"] for r in intervals}:
        times = sorted((r["start_at"],r["end_at"]) for r in intervals if r["resource_id"]==resource)
        assert all(left[1]<=right[0] for left,right in zip(times,times[1:]))
    abort = next(e for e in events if e["kind"]=="B2_CANCEL_REQUESTED")
    put_back = next(e for e in events if e["kind"]=="PUTAWAY_PLACED" and e["task_id"]==abort["task_id"])
    confirmation = next(e for e in events if e["kind"]=="B2_ABORT_CONFIRMED")
    assert abort["at"] < put_back["at"] < confirmation["at"]
    first_lease, second_lease = sorted((r for r in intervals if r["resource_id"]=="B2" and
                                       r["owner"]==FIXTURE_CANDIDATE), key=lambda r:r["start_at"])
    assert first_lease["start_at"] < abort["at"] < first_lease["end_at"] == confirmation["at"]
    assert confirmation["sequence"] < first_lease["end_sequence"]
    assert second_lease["start_at"] >= confirmation["at"]
    assert not any(e["kind"]=="B2_DROPPED" and e["task_id"]==abort["task_id"] for e in events)
    state = read(baseline / "state.json")
    assert state["b2_history"]["B2-ABORT:"+FIXTURE_CANDIDATE]["status"] == "CANCELLED"
    assert state["b2"][FIXTURE_CANDIDATE]["status"] == "RELEASED"
    assert sum(e["kind"]=="CARGO_PLACED" and e["piece_id"]==FIXTURE_CANDIDATE for e in events)==1

    late = next(e for e in events if e["kind"]=="B2_PICKUP_DELAYED")
    late_piece = state["b2"][late["piece_id"]]
    assert late_piece["actual_arrival_at"] < late["at"] < late_piece["planned_end"] < late_piece["released_at"]
    assert late_piece["picked_at"]==late_piece["released_at"]==late["data"]["revised_pickup"]
    assert late["data"]["revised_pickup"]-late["data"]["original_pickup"]==40
    delay = next(e for e in events if e["kind"]=="DEVICE_DELAY_STARTED")
    resume = next(e for e in events if e["kind"]=="DEVICE_DELAY_ENDED")
    corridor = next(r for r in intervals if r["resource_id"]==CORRIDOR and r["owner"]==delay["task_id"])
    assert corridor["start_at"]<delay["at"]<resume["at"]<corridor["end_at"]
    assert resume["at"]-delay["at"]==25


def test_c_rejects_unsafe_resource_release(baseline):
    events = events_in(baseline)
    view = initial_view()
    for event in events:
        apply(view,event)
        conservation(view)
        if event["kind"]=="B2_CANCEL_REQUESTED":
            invalid = {**event,"kind":"RESOURCE_RELEASED",
                       "data":{"resource_id":"B2","owner":event["piece_id"]}}
            with pytest.raises(ValueError,match="B2_RELEASE_BEFORE_PHYSICAL_CONFIRMATION"):
                apply(view,invalid)
        if event["kind"]=="DEVICE_DELAY_STARTED":
            invalid = {**event,"kind":"RESOURCE_RELEASED",
                       "data":{"resource_id":CORRIDOR,"owner":event["task_id"]}}
            with pytest.raises(ValueError,match="DELAY_ROUTE_RELEASE"):
                apply(view,invalid)


@pytest.mark.parametrize("fault,code,status", [
    ("before-commit",73,"IN_TRANSIT"),("after-commit",74,"CANCELLING"),
])
def test_c_abort_recovery_at_atomic_boundary(baseline,tmp_path,fault,code,status):
    reference = Journal(baseline/"ledger.sqlite3",read_only=True)
    try:
        step = cancel_step(reference,events_in(baseline))
    finally:
        reference.db.close()
    output = tmp_path/fault
    start(output,"--fault",fault,"--fault-step",step,code=code,fixture=FIXTURE_C)
    journal = Journal(output/"ledger.sqlite3")
    try:
        state,events = journal.replay()
        view = state["view"]
        assert view["b2"][FIXTURE_CANDIDATE]["status"] == status
        assert view["leases"]["B2"] == FIXTURE_CANDIDATE
        assert view["pieces"][FIXTURE_CANDIDATE]["physical"] == "MOVING"
        seen = [e["kind"] for e in events if e["kind"] in {"B2_CANCEL_REQUESTED","B2_REDIRECT_CONFIRMED"}]
        key=f"STEP-{step:06d}"
        if fault=="before-commit":
            assert state["step"]==step and seen==[]
            assert journal.db.execute("SELECT response FROM command WHERE id=?",(key,)).fetchone() is None
        else:
            assert state["step"]==step+1 and seen==["B2_CANCEL_REQUESTED","B2_REDIRECT_CONFIRMED"]
            saved = journal.advance(None,step,command_id=key)
            assert saved["event_sequence"]==len(events)
            with pytest.raises(ValueError,match="COMMAND_CONTENT_CONFLICT"):
                journal.advance(None,step+1,command_id=key)
            assert journal.replay()==(state,events)
    finally:
        journal.db.close()
    cli("resume","--run",output)
    matching(baseline,output)

