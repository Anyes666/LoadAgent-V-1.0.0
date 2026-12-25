"""A miniature two-route contract, independent of saved research runs."""

import copy
import unittest

from experiments.serviceability.finite_fleet_certificate import EvidenceError, validate_fleet


def example(*, horizon=100, include_return=True):
    spec = dict(type="box", length_cm=600, width_cm=240, height_cm=240,
                max_kg=10000, rated_m3=35, max_m3=34.56)
    profile = dict(home="A", eligible=["A", "B"], model="box")
    contract = dict(scenario="test", route_ring=["A", "B"], vehicles_per_home=1,
                    horizon_seconds=horizon, response_seconds=10, return_seconds=60,
                    roster={"V": profile}, truck_specs={"box": spec},
                    quotes_cents={"A": {"box": 10000}, "B": {"box": 12000}})
    config = {key: copy.deepcopy(contract[key]) for key in
              ("scenario", "route_ring", "vehicles_per_home", "horizon_seconds",
               "response_seconds", "return_seconds", "truck_specs")}
    config["service_deadline_seconds"] = horizon
    initial = {"V": dict(id="V", home="A", eligible=["A", "B"], status="MARKET",
                         cycle=0, called=None, arrived=None, trip_id=None)}
    events = [
        dict(kind="CALLED", t=0, vehicle_id="V", demand_route="A", eligible=["A", "B"],
             vehicle_type="box", cycle=1, scheduled_arrival=10, offered_quote_cents=10000),
        dict(kind="VEHICLE_ARRIVED", t=10, vehicle_id="V", cycle=1, eligible=["A", "B"]),
        dict(kind="START_LOADING", t=12, vehicle_id="V", cycle=1, trip_id="T",
             route="B", locked_quote_cents=12000),
        dict(kind="LOADING_COMPLETED", t=25, vehicle_id="V", trip_id="T"),
        dict(kind="DISPATCH", t=30, vehicle_id="V", cycle=1, route="B", trip_id="T", return_due=90),
    ]
    terminal = copy.deepcopy(initial)
    terminal["V"].update(cycle=1, called=0)
    if include_return:
        events.append(dict(kind="VEHICLE_RETURN", t=90, vehicle_id="V", cycle=1, trip_id="T"))
    else:
        terminal["V"].update(status="IN_TRANSIT", arrived=10, trip_id="T")
    events.append(dict(kind="HORIZON_END", t=horizon, vehicle_state={"V": terminal["V"]["status"]}))
    trips = [dict(trip_id="T", vehicle_id="V", cycle="1", route="B", vehicle_type="box",
                  called="0", arrived="10", start="12", locked_quote_cents="12000",
                  load_end="25", depart="30", return_due="90", status="DEPARTED")]
    return contract, config, events, terminal, trips, initial


class FiniteFleetCertificateTests(unittest.TestCase):
    def test_cross_route_contract_and_cleared_return(self):
        report = validate_fleet(*example())
        self.assertEqual(report["status"], "FULL_FLEET_CLEARED")
        self.assertEqual(report["observed_return_count"], 1)
        self.assertEqual(report["cycles"][0]["route"], "B")

    def test_correct_open_cutoff(self):
        report = validate_fleet(*example(horizon=85, include_return=False))
        self.assertEqual(report["status"], "OPEN_AT_CUTOFF")
        self.assertEqual(report["outstanding"]["V"]["due"], 90)

    def test_missing_due_return_at_boundary(self):
        with self.assertRaisesRegex(EvidenceError, "MISSING_DUE_EVENT"):
            validate_fleet(*example(horizon=90, include_return=False))

    def test_early_return_and_second_call_while_in_transit(self):
        ledger = example()
        ledger[2][-2]["t"] = 89
        with self.assertRaisesRegex(EvidenceError, "RETURN_CLOCK"):
            validate_fleet(*ledger)
        ledger = example()
        ledger[2].insert(5, dict(ledger[2][0], t=50, cycle=2, scheduled_arrival=60))
        with self.assertRaisesRegex(EvidenceError, "TRUCK_UNAVAILABLE"):
            validate_fleet(*ledger)

    def test_horizon_must_be_unique_and_match_roster(self):
        ledger = example()
        horizon = ledger[2].pop()
        with self.assertRaisesRegex(EvidenceError, "MISSING_HORIZON_END"):
            validate_fleet(*ledger)
        ledger[2].extend([horizon, horizon.copy()])
        with self.assertRaisesRegex(EvidenceError, "EVENT_AFTER_HORIZON_END"):
            validate_fleet(*ledger)
        ledger[2].pop()
        horizon["vehicle_state"]["V"] = "IN_TRANSIT"
        with self.assertRaisesRegex(EvidenceError, "HORIZON_FLEET_STATE"):
            validate_fleet(*ledger)

    def test_cannot_expand_model_or_enlarge_eligibility(self):
        ledger = example()
        ledger[1]["truck_specs"]["box"]["width_cm"] += 1
        with self.assertRaisesRegex(EvidenceError, "MODEL_LIMIT"):
            validate_fleet(*ledger)
        ledger = example()
        ledger[2][2]["route"] = "C"
        with self.assertRaisesRegex(EvidenceError, "START_INELIGIBLE"):
            validate_fleet(*ledger)

    def test_source_roster_and_quotes_are_independent(self):
        ledger = example()
        ledger[5]["V"]["eligible"].append("C")
        with self.assertRaisesRegex(EvidenceError, "INITIAL_BINDING"):
            validate_fleet(*ledger)
        ledger = example()
        ledger[2][0]["vehicle_id"] = "other"
        with self.assertRaisesRegex(EvidenceError, "UNKNOWN_VEHICLE"):
            validate_fleet(*ledger)
        ledger = example()
        ledger[2][0]["offered_quote_cents"] -= 1
        with self.assertRaisesRegex(EvidenceError, "CALL_CONTRACT"):
            validate_fleet(*ledger)


if __name__ == "__main__":
    unittest.main()
