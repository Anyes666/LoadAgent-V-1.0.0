"""Verify the round-two independent receipts without invoking a solver or modifying any run."""
import argparse
import hashlib
import json
from pathlib import Path


ROOT=Path(__file__).resolve().parents[2]


def verify(run):
    def read(rel):
        return json.loads((run/rel).read_text(encoding="utf-8-sig"))
    sources=read("raw/opportunity/sources.json")
    for path,expected in sources.items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==expected
    data=read("raw/opportunity/results.json")
    for kind in ("single52","split53"):
        assert data["boundary"][kind]["saving_ceiling_cents"]==0
    assert data["boundary"]["single53"]["saving_ceiling_cents"] is None
    checks=read("reviewer/recount.json")
    lanes=data["four_lane"]
    for name,arm in lanes.items():
        independent=checks["four_lanes"]["lanes"][name]
        assert independent["orders"]==arm["tickets"]==arm["equal"]
        assert arm["other_cash_cents"]==sum(independent["candidate_fee_cents"].values())
        assert arm["base_cash_cents"]==sum(independent["control_fee_cents"].values())
        assert not independent["altered_departures"]
    assert sum(x["saving_cents"] for x in lanes.values())==939000
    assert sum(x["earlier"] for x in data["course"].values())==44
    assert sum(x["saving_cents"] for x in data["course"].values())==536300
    blind=read("certificate/blind-repair-01/comparison.json")
    independent=read("reviewer/blind-recount.json")
    assert blind["delta_cents"]==235000 and blind["blind_improvement_room_cents"]==0
    assert blind["exact_order_departures_equal"] and independent["same_departures"]
    assert independent["static_accepted"]==9 and independent["renamed_and_dates_repriced_same_solver_problem"]
    for rel,count in [("certificate/verified/manifest.json",31),("certificate/manifest-v2/manifest.json",16)]:
        manifest=read(rel)
        assert manifest["cases"]==manifest["matched_expected"]==count
    causes=read("simulation/probe-03/tables/counts.json")
    assert len(causes)==len({c["failure"] for c in causes})==11
    assert all(0<=c["detected"]<=c["denominator"] for c in causes)
    cohort=read("raw/cohort/results.json")
    positives=sum(r["certificate"]=="GEOMETRY_CERTIFIED" for s in cohort["screening"].values() for r in s["cases"])
    proofs=read("raw/cohort-proofs/results.json")["empty_proposal_proofs"]
    assert positives==93 and len(proofs)==3 and all(r["code"]!="UNRESOLVED" for r in proofs.values())
    booking=read("raw/booking-screen/results.json")
    assert len(booking["sample"])==16 and sum(len(x["alternatives"]) for x in booking["sample"])==43
    assert sum(v["with_call_event"] for v in booking["archive"].values())==127
    fixed=read("raw/booking-commitment-trace-v2/results.json")["fixed_call_strict_gate"]
    assert fixed["minimum_delay_s"]==480 and fixed["original_tickets_delayed_if_all_remain_on_trip"]==23
    commitment=read("raw/commitment/results.json")["summary"]
    assert [commitment[k]["best_max_regret_cents"] for k in ("3300","5100")]==[235000,0]
    ai=read("ai/main/summary.json")
    assert ai["questions"]=={"correct":12,"total":13}
    assert [ai["claims"][k]["false_reject"][0] for k in ("presence","binding","template")]==[4,8,5]
    assert [ai["claims"][k]["false_accept"][0] for k in ("presence","binding","template")]==[18,0,0]
    print(json.dumps(dict(status="PASS",archived_cost_inputs=len(sources),cause_domains=len(causes),
                          certified_sample=positives,analytically_refuted=len(proofs),
                          independent_geometry_resource_cases=31,source_bound_manifest_cases=16,
                          four_lane_ticket_count=sum(x["tickets"] for x in lanes.values()),
                          booking_count=127,screened_model_pairs=43),indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("run",type=Path)
    verify(p.parse_args().run.resolve())
