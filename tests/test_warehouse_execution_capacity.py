"""Focused checks for the P1-D rear-door admission and its checkpoint boundary."""

from copy import deepcopy
from time import perf_counter

from warehouse_execution.__main__ import Journal
from warehouse_execution.capacity import CapacityEngine, pack_floor


def test_center_row_uses_fixed_orientation_and_effective_vehicle_capacity():
    pieces = {
        "front": {"size_m": (1.0,.8,.6), "kg": 100},
        "rear": {"size_m": (.5,1.0,.5), "kg": 100},
    }
    vehicle = {"inner_m": (3,2,2), "max_weight_kg": 200, "effective_volume_m3": 1}
    reason, placed = pack_floor(list(pieces),pieces,vehicle,1.1,.02)
    assert reason is None
    assert placed == {"front":[2.0,.6,0],"rear":[1.48,.5,0]}
    assert pack_floor(list(pieces),pieces,{**vehicle,"max_weight_kg":199},1.1,.02)[0] == "VEHICLE_WEIGHT"
    assert pack_floor(list(pieces),pieces,{**vehicle,"effective_volume_m3":.6},1.1,.02)[0] == "VEHICLE_VOLUME"
    too_long = {**pieces,"front":{"size_m":(1.2,.8,.6),"kg":100}}
    assert pack_floor(list(too_long),too_long,vehicle,1.1,.02)[0] == "DOCK_TRANSFER_ENVELOPE"


def test_expired_execution_slice_preserves_committed_checkpoint(tmp_path):
    inputs = {"start":10,"end":20,"pieces":{},"orders":{},"vehicles":{},
              "equipment_fixture":{"equipment":{"feeder_mps":1}},
              "policy":{"minimum_piece_gap_m":.02}}
    design = {"layout":{"carrier":{"lwh_m":[2.5,1.1,.12]}}}
    paths = {"receiving":{"path_distance_m":1},"b2":{"path_distance_m":1},"bays":{}}
    engine = CapacityEngine(inputs,design,{},paths,{},perf_counter()-1)
    initial = engine.new_state()
    original = deepcopy(initial)
    journal = Journal(tmp_path/"ledger.sqlite3",initial)
    try:
        response = journal.advance(engine,0)
        recovered, events = journal.replay()
        assert response["status"] == "RUNNING"
        assert not events
        assert recovered == {**original,"step":1}
        assert journal.advance(None,0) == response
    finally:
        journal.db.close()

