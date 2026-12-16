"""Compare the embedded Java Bay directly with loading.plan on synthetic C1 templates."""
import json
import os
from pathlib import Path
from random import Random
import subprocess

import pytest

from experiments.linyi_continuous import loading


TRUCK = dict(mm=[3000, 2000, 1600], door_mm=[1800, 1500], payload_g=10_000,
             limit_mm3=8_000_000_000)

HARNESS = """
public class Hub {
    /*BAY*/
    public static void main(String[] args) throws Exception {
        var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        var inputs = mapper.readTree(System.in);
        var before = inputs.deepCopy();
        var output = mapper.createArrayNode();
        for (var in : inputs) {
            var bills = new java.util.ArrayList<com.fasterxml.jackson.databind.JsonNode>();
            in.get("bills").forEach(bills::add);
            try {
                var bay = new Hub().new Bay(bills, in.get("truck"));
                var row = output.addArray();
                row.add(bay.count).add(bay.massG).add(bay.volumeMm3).add(bay.areaMm2)
                    .add(bay.loadS).add(bay.cycles);
                var positions = row.addArray();
                for (var s : bay.slots) positions.addArray().add(s.x).add(s.y).add(s.loadS).add(s.cycles);
            } catch (IllegalArgumentException ex) {
                output.add(ex.getMessage());
            }
        }
        if (!before.equals(inputs)) throw new AssertionError("mutated template");
        mapper.writeValue(System.out, output);
    }
}
"""


@pytest.fixture(scope="module")
def java(tmp_path_factory):
    folder = tmp_path_factory.mktemp("bay")
    source = Path(loading.__file__).with_name("Bay.java.txt").read_text(encoding="utf8")
    (folder / "Hub.java").write_text(HARNESS.replace("/*BAY*/", source), encoding="utf8")
    repo = Path.home() / ".m2/repository/com/fasterxml/jackson/core"
    jars = [repo / f"jackson-{a}/2.15.4/jackson-{a}-2.15.4.jar"
            for a in ("annotations", "core", "databind")]
    cp = os.pathsep.join([".", *map(str, jars)])
    subprocess.run(["javac", "-encoding", "UTF-8", "-cp", cp, "Hub.java"],
                   check=True, cwd=folder, timeout=45)

    def evaluate(cases):
        inputs = [dict(bills=bills, truck=truck) for bills, truck in cases]
        result = subprocess.run(["java", "-cp", cp, "Hub"], input=json.dumps(inputs).encode(),
                                stdout=subprocess.PIPE, check=True, cwd=folder, timeout=30)
        return json.loads(result.stdout)
    return evaluate


def unit(mass=100, mm=(500, 800, 600), i=1):
    return dict(id=f"unit.{i}", mm=list(mm), grossG=mass, liftMm=100, carrier="PALLET",
                first=i, last=i, pieces=1, times=dict(POSITION=8, PRESENT=23, LOAD=41))


def bill(*units, kind="AUTO"):
    return dict(id="repeated", units=list(units), kind=kind, pieces=sum(u["pieces"] for u in units))


def expected(bills, truck):
    # Java sees reused templates. Python receives the corresponding unique shipment IDs.
    p = loading.plan([dict(b, id=str(i)) for i, b in enumerate(bills)], truck)
    if p is None:
        return [0, 0, 0, 0, 0, 0, []]
    return [p["count"], p["mass_g"], p["volume_mm3"], p["area_mm2"], p["load_s"], p["cycles"],
            [[s["x_mm"], s["y_mm"], s["load_s"], s["cycles"]] for s in p["placements"]]]


def test_boundaries_and_no_partial_bills(java):
    a, b = bill(unit(25)), bill(unit(8))
    cases = [
        ([], TRUCK), ([a, b], TRUCK), ([a, b, a], TRUCK), ([a, bill(unit(9))], TRUCK),
        ([bill(unit(25), unit(8, i=2))], TRUCK),
        ([bill(unit(mm=(500, 825, 1400)))] * 11, dict(TRUCK, payload_g=1000, limit_mm3=5_775_000_000)),
        ([bill(unit(mm=(501, 825, 600)))], dict(TRUCK, mm=[2001, 2000, 1600])),
        ([bill(unit(mm=(500, 825, 600)))], dict(TRUCK, mm=[2001, 2000, 1600])),
    ]
    for head in [dict(a, hard=True), dict(a, kind="HOLD"), bill(), bill(unit(mm=(500, 800, 1401))),
                 bill(unit(mm=(500, 1701, 600))), bill(unit(mm=(2701, 500, 600)))]:
        cases.append(([head, a], TRUCK))
    for change in [dict(payload_g=299), dict(limit_mm3=719_999_999), dict(mm=[1349, 2000, 1600])]:
        cases.append(([bill(unit()), bill(unit(), unit(i=2)), a, {}], dict(TRUCK, **change)))
    for heavy in (1, 5):
        for mass in (47, 48):
            units = [unit(mass if i == heavy else 2, (500, 1000, 600), i) for i in range(1, 6)]
            cases.append(([bill(*units)], TRUCK))
    assert java(cases) == [expected(*c) for c in cases]


def loose(n):
    return dict(unit(), carrier="LOOSE", last=n, pieces=n, articleMm=[400] * 3,
                mm=[440, 440, 400*n + 40], grid=[1, 1, n],
                times=dict(POSITION=8, PRESENT=26, LOAD=40 + 24*n))


def test_mixed_recipes_and_variable_depth(java):
    form = dict(unit(), carrier="DRUM", last=4, pieces=4,
                times=dict(POSITION=9, FORM_PRESENT=30, FORM_LOAD=70))
    cases = [([bill(loose(n), kind="NEW"), bill(form, kind="FORM")], TRUCK) for n in (1, 2, 3)]
    rng = Random(1337)
    for _ in range(40):
        bills = []
        for _ in range(8):
            units = [unit(rng.randint(1, 150), (rng.randint(300, 900), rng.randint(250, 950), 600), i)
                     for i in range(1, rng.randint(2, 4))]
            bills.append(bill(*units))
        cases.append((bills, TRUCK))
    assert java(cases) == [expected(*c) for c in cases]


def test_reject_invalid_templates(java):
    cases = [([b], TRUCK) for b in (
        bill(unit(), dict(unit(i=2), id="unit.1")), bill(unit(i=2)), dict(bill(unit()), pieces=2),
        bill(dict(unit(), netG=90, tareG=11)), bill(dict(loose(3), grid=[1, 1, 2]), kind="NEW"),
        bill(dict(unit(), grossG=1.25)),
    )]
    cases.append(([bill(unit())], dict(TRUCK, door_mm=[1799, 1500])))
    assert java(cases) == ["Invalid C1 " + key for key in
                           ("unit.id", "first", "bill.pieces", "grossG", "loose package geometry",
                            "grossG", "door_mm")]
