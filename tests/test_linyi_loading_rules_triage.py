import copy
import json
import unittest

from experiments.linyi_loading_rules.triage import classify


def case(j, kind="LOOSE", pieces=1, cohort="STRICT", evidence=(), *, single_layer=False):
    raw = [10_000_000 * pieces, 20_000 * pieces, 1]
    strict = cohort == "STRICT"
    recipe = None
    units = []
    template = dict(eligible=strict, stop="privacy-stop", net=1500)
    packed = [0, 0, 1]
    if strict:
        tare, cost = {"LOOSE": (1100, 300), "BUNDLE": (3000, 500),
                      "SKID": (27000, 3500), "FRAME": (60000, 3500)}[kind]
        z = 1 if single_layer else 3
        recipe = dict(source="CONDITIONAL_FACTORY_BOX_AND_RESTRAINT", actualApproval=False,
                      measuredTopG=None, measuredMm=None, crossUnitStack=False,
                      crossOrderStack=False, orientation="XYZ", grid=[1, 1, z],
                      mm=[200, 200, 250], tareG=tare, maxTopG=100_000,
                      maxPieces=z, topProhibited=z == 1)
        units = [dict(carrier=kind, pieces=pieces, first=1, last=pieces,
                      proof="CAL_SCENARIO_ONLY", articleMm=recipe["mm"],
                      mm=[240, 240, 250 * pieces + 40], grid=[1, 1, pieces],
                      tareG=tare, netG=raw[1], declaredMm3=raw[0], grossG=raw[1] + tare)]
        packed = [240 * 240 * (250 * pieces + 40), raw[1] + tare, 1]
        template.update(g=packed[1], v=packed[0], pack=cost)
    profile = dict(
        id=f"privacy-id-{j}", stop=template["stop"], kind=kind,
        channel=cohort if cohort in ("ISO", "EXPERT") else "STANDARD",
        solo=cohort not in ("ISO", "EXPERT"), hard=cohort == "ISO",
        requiresDeclaration=cohort not in ("STRICT", "ISO", "EXPERT"),
        reason=dict(IDENTITY="IDENTITY_REQUIRED", PHYSICAL="PHYSICAL_EVIDENCE_REQUIRED",
                    STANDARD="CONTENTS_AND_PACKAGING_REQUIRED").get(cohort, "EXAMPLE"),
        physicalAuthority=False, realClearance=False, actualDeclaration=None,
        actualIdentity=None, actualRestraint=None, measuredRestraint=None,
        shapeReview=False, formSignals=[], evidence=list(evidence), recipe=recipe,
        raw=raw, packed=packed, units=units, pieces=pieces, weightG=raw[1],
        declaredMm3=raw[0], netFreightFen=template["net"],
    )
    label = dict(j=j, cohort=cohort, authorization=None, prohibition=None)
    return profile, label, template


def fixture(*cases):
    profiles, labels, templates = map(list, zip(*cases))
    plain = [dict(raw=p["raw"]) for p in profiles]
    return profiles, labels, dict(templates=templates, plain=plain * 2)


class TriageTests(unittest.TestCase):
    def test_gate_partition_and_unknowns(self):
        args = fixture(
            case(0, evidence=("CASE",)),
            case(1, pieces=2),
            case(2, "BUNDLE"),
            case(3, "BUNDLE", pieces=2),
            case(4, "SKID", single_layer=True),
            case(5, "FRAME", single_layer=True),
            case(6, cohort="PHYSICAL"),
            case(7, cohort="IDENTITY"),
            case(8, cohort="STANDARD", evidence=("PALLET_HINT",)),
            case(9, "FORM", cohort="EXPERT"),
            case(10, "RISK", cohort="ISO", evidence=("FRAGILE", "GLASS_TERM")),
        )
        summary, rows = classify(*args)
        self.assertEqual([r["j"] for r in rows], list(range(11)))
        self.assertEqual([r["gate"] for r in rows],
                         ["L1", "LM", "B1", "BM", "K", "F",
                          "PHYSICAL", "IDENTITY", "STANDARD", "EXPERT", "ISO"])
        self.assertEqual(summary["all"]["n"], 11)
        self.assertEqual(summary["all"]["modeled"], 6)
        self.assertEqual(summary["strict"]["pieces"], 8)
        self.assertEqual(summary["strict"]["modelPackFen"], 8600)
        self.assertEqual(summary["strict"]["topProhibited"], 2)
        self.assertEqual(summary["strict"]["stackCandidates"], 4)
        self.assertEqual(summary["strict"]["stackedWithinUnit"], 2)
        self.assertEqual(summary["clues"]["fragileHint"]["all"], 1)
        self.assertEqual(summary["clues"]["palletHint"]["strict"], 0)
        self.assertEqual(summary["clues"]["caseHint"]["strict"], 1)
        self.assertEqual(summary["examples"]["oneLayerSkid"], [4])
        self.assertEqual(summary["examples"]["palletClueOutsideStrict"], [8])
        self.assertEqual(summary["examples"]["candidateWithoutInternalStack"], [0, 2])
        self.assertIsNone(summary["byGate"]["EXPERT"]["modelPackFen"])
        self.assertIsNone(rows[8]["units"])
        self.assertIsNone(rows[8]["topProhibited"])
        self.assertIsNone(rows[8]["tareG"])
        for row in rows:
            self.assertIsNone(row["actualPalletRequired"])
            self.assertIsNone(row["actualPalletWaivable"])
            self.assertIsNone(row["actualTopLoadG"])
            self.assertIsNone(row["actualCertification"])
        self.assertNotIn("privacy-", json.dumps((summary, rows)))

    def test_fail_closed_on_input_changes(self):
        args = fixture(case(0), case(1, cohort="STANDARD"))
        mutations = (
            lambda p, l, m: l.reverse(),
            lambda p, l, m: l[1].update(cohort="PHYSICAL"),
            lambda p, l, m: p[1].update(id=p[0]["id"]),
            lambda p, l, m: m["templates"][0].update(pack=0),
            lambda p, l, m: p[0]["recipe"].update(actualApproval=True),
            lambda p, l, m: p[0]["recipe"].update(topProhibited=True),
            lambda p, l, m: p[0]["recipe"].pop("source"),
            lambda p, l, m: p[0]["units"][0].update(last=2),
            lambda p, l, m: p[0].update(actualRestraint=True),
            lambda p, l, m: p[0].pop("physicalAuthority"),
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                altered = copy.deepcopy(args)
                mutation(*altered)
                with self.assertRaisesRegex(ValueError, "包装证据"):
                    classify(*altered)


if __name__ == "__main__":
    unittest.main()
