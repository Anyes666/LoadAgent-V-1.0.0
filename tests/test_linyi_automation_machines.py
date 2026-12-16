"""Assembly geometry tests for the warehouse simulation's shared assets."""

import json
from pathlib import Path

import pytest

from experiments.linyi_automation.machines import machines


@pytest.fixture(scope="module")
def scene():
    path = Path(__file__).resolve().parents[1] / "experiments/linyi_automation/scene.json"
    return json.loads(path.read_text(encoding="utf-8"))


def bounds(part, offset=(0, 0, 0)):
    x, y, z, w, d, h, _, _ = part
    dx, dy, dz = offset
    return ((x + dx - w / 2, x + dx + w / 2),
            (y + dy - d / 2, y + dy + d / 2),
            (z + dz, z + dz + h))


def intersects(a, b):
    return all(max(start_a, start_b) < min(end_a, end_b)
               for (start_a, end_a), (start_b, end_b) in zip(a, b, strict=True))


@pytest.mark.parametrize("detail", [False, True])
def test_part_contract(scene, detail):
    assets = machines(scene, detail)
    assert set(assets) == {
        "cart", "deck", "fork", "liftGuide", "carriage", "trolley", "head",
        "left", "right", "pallet", "tray", "beam0", "beam1",
        *(f"truck_{trip['id']}" for trip in scene["trips"]),
    }
    for name, parts in assets.items():
        assert parts, name
        for part in parts:
            assert len(part) == 8 and all(type(n) is int for n in part[:7]), name
            _, _, _, w, d, h, rgb, kind = part
            assert min(w, d, h) > 0 and 0 <= rgb <= 0xFFFFFF, name
            assert kind in {"box", "x", "y", "z"}, name
            if kind != "box":
                assert {"x": d == h, "y": w == h, "z": w == d}[kind], name


@pytest.mark.parametrize("detail", [False, True])
def test_pallet_contacts_and_fork_clearance(scene, detail):
    g = scene["geom"]
    a = machines(scene, detail)
    deck_parts = [bounds(v) for v in a["deck"] if v[2] + v[5] == 0]
    for kind in ("pallet", "tray"):
        payload_base = [v for v in a[kind] if v[2] == 0]
        assert len(payload_base) == 3
        for v in payload_base:
            # Each foot has a coplanar contact region with the lift table.
            x, y, _ = bounds(v)
            assert any(max(x[0], x0) < min(x[1], x1) and
                       max(y[0], y0) < min(y[1], y1)
                       for (x0, x1), (y0, y1), _ in deck_parts)
        pallet = list(map(bounds, a[kind]))
        tines = [v for v in a["carriage"] if v[1] == 88 and v[2:6] == [67, 115, 1282, 48]]
        assert sorted(v[0] for v in tines) == [-230, 230]
        for dy in range(0, g["forkReach"] + 1, 25):
            for tine in tines:
                beam = bounds(tine, (0, dy, -g["insertClearance"]))
                assert all(not intersects(beam, solid) for solid in pallet)
        for side, arm in ((-1, "left"), (1, "right")):
            fingers = [v for v in a[arm] if v[2] == 67 and v[3:6] == [254, 115, 48]]
            assert len(fingers) == 2
            for gap in range(g["jawIn"], g["jawOut"] + 1):
                for finger in fingers:
                    beam = bounds(finger, (side * gap, 0, 0))
                    assert all(not intersects(beam, solid) for solid in pallet)
            for finger in fingers:
                x, _, z = bounds(finger, (side * g["jawIn"], 0, 0))
                assert z[1] == g["underDeck"]
                assert -500 < x[1] and x[0] < 500


@pytest.mark.parametrize("detail", [False, True])
def test_body_and_interlock_envelopes(scene, detail):
    a = machines(scene, detail)
    g = scene["geom"]
    for part in a["cart"]:
        x, y, z = bounds(part)
        assert max(map(abs, x)) <= g["cartWidth"] / 2
        assert max(map(abs, y)) <= 490
        assert 0 <= z[0] < z[1] <= 140
    for part in a["fork"]:
        x, y, z = bounds(part)
        assert max(map(abs, x)) <= 520
        assert 650 <= y[0] < y[1] <= 2380
        assert 0 <= z[0] < z[1] <= 2200
    for trip in scene["trips"]:
        truck = a[f"truck_{trip['id']}"]
        length, width, _height = trip["box"]
        assert [0, -length // 2, -49, width, length, 49] in [p[:6] for p in truck]
        assert any(p[1] == -170 and p[2] == -520 for p in truck)
        for side in (-1, 1):
            shift = side * g["offset"]
            rail_positions = [bounds(part) for part in a["liftGuide"] if part[3] == 1056]
            receivers = [bounds(part, (shift, 0, 0))
                         for part in a["carriage"] if part[3] == 155]
            assert all(max(map(abs, bounds(part, (shift, 0, 0))[0])) < trip["door"][0] / 2
                       for part in a["carriage"])
            assert all(any(intersects(rail, receiver) for receiver in receivers) for rail in rail_positions)
