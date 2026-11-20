import json

from test_warehouse_execution_a1 import FIXTURE, P0, cli, start
from warehouse_execution.admission import load_p0, read
from warehouse_execution.dual_admission import CORRIDOR, preflight_dual

FIXTURE_B = FIXTURE.with_name("b.json")


def test_dual_dock_run(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    start(first, fixture=FIXTURE_B)
    start(second, fixture=FIXTURE_B)

    for name in ("events.jsonl", "resource_intervals.json", "tasks.json", "b2.json", "state.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes()
    replay = json.loads(cli("replay", "--run", second).stdout)
    summary = read(first / "summary.json")
    assert replay["replay_matches"] and replay["event_sha256"] == summary["event_sha256"]
    assert summary["stage"] == "P1-B" and summary["status"] == "COMPLETE"
    assert summary["received_count"] == 8 and summary["physical_and_external_states"] == {"DEPARTED": 8}
    assert summary["departed_whole_orders"] == 4
    assert summary["high_rack_stored"] == summary["high_rack_picked"] == 2
    assert summary["task_count"] == 24 and summary["open_resources"] == {}
    assert len(summary["vehicle"]) == 2

    scenario = read(FIXTURE_B)
    state = read(first / "state.json")
    assert all(state["pieces"][piece["id"]]["vehicle_id"] == piece["vehicle"] for piece in scenario["pieces"])
    events = [json.loads(line) for line in (first / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    departures = [event for event in events if event["kind"] == "VEHICLE_DEPARTED"]
    assert len(departures) == 2 and all(event["at"] <= event["data"]["cutoff_at"] for event in departures)
    assert len({event["piece_id"] for event in events if event["kind"] == "PIECE_DEPARTED"}) == 8

    intervals = read(first / "resource_intervals.json")["completed"]
    for resource in {row["resource_id"] for row in intervals}:
        times = sorted((row["start_at"], row["end_at"]) for row in intervals if row["resource_id"] == resource)
        assert all(left[1] <= right[0] for left, right in zip(times, times[1:]))
    assert {"B2", CORRIDOR, "FL-01", "FL-02", "FL-03", "DOCK:1", "DOCK:7"} <= {
        row["resource_id"] for row in intervals
    }
    b2 = read(first / "b2.json")
    assert len(b2) == 8 and all(row["status"] == "RELEASED" and
                                row["reserved_at"] < row["actual_arrival_at"] < row["picked_at"] == row["released_at"]
                                for row in b2.values())
    requests = [event for event in events if event["kind"] == "B2_REQUESTED" and event["data"]["load_index"] == 0]
    assert len(requests) == 2 and requests[0]["at"] == requests[1]["at"]
    assert len({event["data"]["vehicle_id"] for event in requests}) == 2
    b2_first, b2_second = sorted((row for row in intervals if row["resource_id"] == "B2"),
                                 key=lambda row: row["start_at"])[:2]
    assert b2_first["start_at"] == requests[0]["at"]
    assert b2_second["start_at"] >= b2_first["end_at"]

    delayed_piece = scenario["delay"]["piece"]
    delayed_task = "LOAD:" + delayed_piece
    delay = next(event for event in events if event["kind"] == "DEVICE_DELAY_STARTED")
    resume = next(event for event in events if event["kind"] == "DEVICE_DELAY_ENDED")
    assert delay["task_id"] == resume["task_id"] == delayed_task
    assert resume["at"] - delay["at"] == 25
    assert b2[delayed_piece]["released_at"] < delay["at"]
    corridor = next(row for row in intervals if row["resource_id"] == CORRIDOR and row["owner"] == delayed_task)
    assert corridor["start_at"] < delay["at"] < resume["at"] < corridor["end_at"]
    assert corridor["end_at"] == delay["data"]["original_corridor_exit"] + 25
    waiting = next(event for event in events if event["kind"] == "SAFE_WAIT_UPDATED" and
                   event["data"].get("holder_revised_corridor_exit") == corridor["end_at"])
    assert waiting["data"]["safe_wait_id"] == "SAFE:FL-01-HUB"
    release = next(event for event in events if event["kind"] == "SAFE_WAIT_CLEARED" and
                   event["task_id"] == waiting["task_id"])
    assert release["at"] == corridor["end_at"]

    placements = {event["task_id"]: event["at"] for event in events if event["kind"] == "CARGO_PLACED"}
    transfer_overlap = set()
    for event in events:
        if event["kind"] == "DOCK_TRANSFER_RECEIVED":
            for row in intervals:
                if row["resource_id"] == CORRIDOR and row["owner"].startswith("FEED:"):
                    if max(row["start_at"], event["at"]) < min(row["end_at"], placements[event["task_id"]]):
                        transfer_overlap.add(event["data"]["from_position"])
    assert transfer_overlap == {"FL-02", "FL-03"}


def test_dual_geometry_has_real_conflict_zones():
    _, geometry = preflight_dual(read(FIXTURE_B), load_p0(P0))
    assert geometry["loaders"][7]["device"] == "FL-03"
    assert geometry["opposing_centerline_xz"] == [(33.0, -15.6), (35.88, -15.6)]
    assert geometry["fl01_fl03_crossing_xz"][0] == 31.5
    assert len(geometry["safe_wait_points"]) == 3
    assert all(area > 0 for area in geometry["pairwise_swept_overlap_m2"].values())
