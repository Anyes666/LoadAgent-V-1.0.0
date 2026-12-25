"""Compare two synthetic continuations. Run with pytest -s to see all ten schedules."""
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_transfer.hands import examples
from experiments.linyi_transfer.policy import ARMS
from experiments.linyi_transfer.replay import one


def test_same_visible_cargo_different_future(tmp_path):
    clock = dict(ready=1800, step=14400, due=172800, response=1800, gate=45, work=415, each=30)
    (tmp_path / "traces").mkdir()
    fixtures = examples()
    first_loads = {}
    for key in ("pair_quiet", "pair_wave"):
        case, scans = fixtures[key]
        assert case.count == 3
        for arm in ARMS:
            args = (tmp_path, key, arm, (case, scans, 1), clock, Budget(), 128)
            events, stats = one(*args)
            # Read the recorded schedule through the independent validator again.
            assert one(*args, replay=True) == (events, stats)
            loads = [(row["slot"], row["sent"]) for row in events if row["sent"]]
            unsent = stats["unsent"]
            print(key, arm, "slot/tickets", loads, "unsent", unsent)
            assert first_loads.setdefault(arm, loads[0]) == loads[0]
            assert sorted([i for _, tickets in loads for i in tickets] + unsent) == list(
                range(1, len(scans) + 1)
            )
            exchange = arm in ("G2", "E2")
            assert loads[0] == (1, [1, 3] if exchange else [1, 2])
            assert stats["trips"] == (2 if exchange and key == "pair_quiet" else 3)
            assert unsent == ([6] if exchange and key == "pair_wave" else [])
