"""Test one first-booking choice against three prespecified hidden arrivals."""
import argparse
from collections import Counter
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import traceback
from unittest.mock import patch

from .dispatch_manifest import check_dispatch_manifest
from .manifest_run import adapt_world

ROOT = Path(__file__).resolve().parents[2]
R04 = ROOT / "artifacts/research-initiative/RUN_20261201_234735_price-reference/raw/pairs-01/kg400-lag0"
ENGINE = ROOT / "warehouse_execution/competition_docks/economic_20h"
END = 172800
ARRIVALS = {"F0": None, "F1": 37000, "F2": 43800}
ARMS = ("normal", "first_cheapest")
LANE = "兰州"
sys.path.insert(0, str(ENGINE))
import shared_sim as sim
from s1_policy import Policy


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(item):
    return sha(json.dumps(item, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode())


def load(path):
    return json.loads(path.read_bytes())


def save(path, item):
    path.write_text(json.dumps(item, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def rows(path):
    if path.suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def create_inputs(base, delay):
    orders = deepcopy(base)
    if delay is not None:
        h = base[0]["hus"][0]
        boxes = [{**deepcopy(h), "id": f"K3-{i:02}"} for i in range(7)]
        orders.append({**deepcopy(base[0]), "id": "K3", "open": delay, "ready": delay,
                       "pieces": 7, "kg": 2800, "m3": sum(b["l"]*b["w"]*b["h"] for b in boxes),
                       "revenue": 18000, "hus": boxes})
    return orders


def freeze(out):
    old = R04 / "orders.json"
    base = load(old)
    cfg = load(R04 / "normal/config.json")
    assert {o["id"] for o in base} == {"K1", "K2"} and len(base) == 2
    assert all(o["open"] == o["ready"] == 0 and o["route"] == LANE and len(o["hus"]) == 13 for o in base)
    assert all(h["kg"] == 400 for o in base for h in o["hus"])
    assert cfg["order_sha256"] == sha(old.read_bytes())
    assert cfg["engine_sha256"] == sha((ENGINE/"shared_sim.py").read_bytes())
    assert cfg["policy_sha256"] == sha((ENGINE/"s1_policy.py").read_bytes())
    assert cfg["dispatch_rule"] == sim.GATE_MODE == "ECONOMIC_20H_V1"
    assert cfg["scenario"] == sim.UNLIMITED and cfg["strategy"] == "S1"
    assert "experiment_factors" not in cfg and "factor" not in sim.World.vehicle_calls.__globals__
    native = Path(cfg["native_root"]) / "snapshots/S1_CROSS_DAY_V1/src/loadagent/domain"
    sources = [old, R04/"normal/config.json", R04/"comparison.json", Path(__file__).resolve(),
        *sorted(ENGINE.glob("*.py")), *sorted((native/"rules").rglob("*.py")),
        native/"packing/loading_sequence.py",
        *[Path(__file__).with_name(name) for name in ("independent_certificate.py", "dispatch_manifest.py",
                                                     "manifest_run.py", "certificate_run.py")]]
    out.mkdir(parents=True, exist_ok=False)
    design = dict(frozen_utc=utc(), cutoff_s=END, scenarios=ARRIVALS, arms=ARMS,
        intervention="Only first real near_start tender; protect original oldest ticket; then lowest quote",
        side_effect_guard="Selector reads immutable original offer-menu serialization; no World object",
        prefix="all native quote polls and observed public events, plus the full explicit public snapshot",
        excluded="pool, future event queue, order count in initial midnight/progress and synthetic suffix id",
        score="finite full cash and individual ready/departure times; no directional effect assumption",
        maximum_runs=6, source_sha256={p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in sources})
    save(out / "design-freeze.json", design)
    worlds = {}
    for name, delay in ARRIVALS.items():
        item = out / (name + ".json")
        fixture = create_inputs(base, delay)
        save(item, fixture)
        worlds[name] = dict(name=item.name, sha256=sha(item.read_bytes()), tickets=len(fixture),
                            k3_open_s=delay, k3_ready_s=delay)
    save(out/"input-manifest.json", dict(frozen_utc=utc(), worlds=worlds, cutoff_s=END,
        design_sha256=sha((out/"design-freeze.json").read_bytes()), complete_arms=len(ARMS)*len(worlds)))
    print(json.dumps(worlds, ensure_ascii=False))


def described_menu(offers, route):
    return [dict(index=i, fifo_priority=list(rank[:2]), rank=list(rank), vehicle_id=v["id"],
                 stage=v["status"], model=sim.truck_for(v["id"])["type"], quote_cents=rank[4],
                 route=route, ticket_ids=list(ids), units=len(plan), positions=plan)
            for i,(rank,v,ids,plan) in enumerate(offers)]


def public_fields(world, route, disclosed, menu):
    assert all(o["ready"] <= world.t and o["open"] <= world.t for o in disclosed)
    return dict(t=world.t, cutoff_s=world.end, route=route, call_mode=world.call_mode, strategy=world.strategy,
         ready=sorted(disclosed,key=lambda o:(o["ready"],o["id"])),
         announced=[dict(id=o["id"],open_s=o["open"],fixed_eta=o["open"]+120)
                    for o in sorted(world.announced[route].values(),key=lambda o:(o["open"],o["id"]))],
         vehicle_states=world.vehicles, resources_available=world.free(route),
         resource_holds=world.held, public_tariffs=sim.QUOTES[LANE], menu=menu)


def choose(menu, arm):
    """The only treatment reads solely the same frozen public menu."""
    if arm == "normal":
        return 0
    first = menu[0]["fifo_priority"]
    allowed = [r for r in menu if r["fifo_priority"] == first and r["stage"] == "MARKET"]
    return min(allowed, key=lambda r:(r["quote_cents"], r["rank"]))["index"]


def real_tender(world, ready, menu, lead):
    return (lead == sim.RESP and menu and menu[0]["stage"] == "MARKET"
            and (len(ready) >= sim.NEAR_TICKETS or sum(len(o["hus"]) for o in ready) >= sim.NEAR_HUS
                 or world.t - min(o["ready"] for o in ready) >= sim.NEAR_AGE
                 or world.end - world.t <= sim.BATCH_HOURS))


def arm_run(input_path, out, arm):
    cfg = load(R04/"normal/config.json")
    orders = load(input_path)
    out.mkdir(parents=True, exist_ok=False)
    save(out/"config.json", cfg | dict(horizon_seconds=END, service_deadline_seconds=END,
         order_sha256=sha(input_path.read_bytes()), first_appointment_rule=arm))
    w = sim.World(orders, Policy(Path(cfg["native_root"]), out), cfg["scenario"], cfg["strategy"], out,
                  end=END, call_mode=cfg["call_mode"])
    assert not hasattr(w,"reservations")
    first = {}
    prefix = []
    choices = []
    offer = w.offers
    log = w.log
    with (out/"public-quotation.jsonl").open("x", encoding="utf-8") as audit:
        def trace_log(table, event):
            if not first and table == "events":
                # ORDER_OPEN, ORDER_READY and actually observed resource/vehicle events carry no total-order count.
                prefix.append(dict(kind="PUBLIC_EVENT", t=w.t, event=deepcopy(event)))
            return log(table, event)

        def trace_offers(route, vehicles, ready, lead):
            original = offer(route, vehicles, ready, lead)
            menu = described_menu(original, route)
            snap = public_fields(w, route, ready, menu)
            view = dict(kind="NATIVE_QUOTE_POLL", phase="reservation" if lead else "yard", **snap)
            if not first:
                prefix.append(deepcopy(view))
            first_tender = not first and real_tender(w, ready, menu, lead)
            index = choose(menu, arm) if first_tender else 0
            audit.write(json.dumps(view | {"selected_index": index, "is_first_tender": bool(first_tender)},
                                   ensure_ascii=False, separators=(",", ":"), allow_nan=False)+"\n")
            if first_tender:
                first.update(t=w.t, pre_action_snapshot=deepcopy(snap), snapshot_sha256=digest(snap),
                             public_prefix_sha256=digest(prefix), public_prefix_records=len(prefix),
                             selected_index=index, selected_menu_entry=deepcopy(menu[index]))
                save(out/"first-public-prefix.json", prefix)
                save(out/"first-action.json", first)
                choices.append(index)
            if index:
                return [original[index], *[o for i,o in enumerate(original) if i != index]]
            return original

        try:
            with patch.object(w, "offers", trace_offers), patch.object(w, "log", trace_log):
                result = w.run()
            save(out/"run_status.json", result)
        except Exception as exc:
            save(out/"run_status.json", dict(status="FAILED", clock=w.t, reason=f"{type(exc).__name__}:{exc}",
                                             traceback=traceback.format_exc()))
            w.export()
        finally:
            w.close()
    return audit_arm(out, orders, first, choices)


def cents(row):
    return (row["vehicle_id"], int(row["cycle"]), row["trip_id"] or "", row["component"],
            int(row["start"]), int(row["end"]), int(row["amount_cents"]))


def audit_arm(out, orders, first, choices):
    state = load(out/"run_status.json")
    if state["status"] != "COMPLETE":
        return dict(status="FAILED", process=state, first_choice=first)
    evs = rows(out/"events.jsonl")
    calls = [e for e in evs if e["kind"] == "CALLED"]
    assert len(choices) == 1 and calls[0]["t"] == first["t"] == 36000
    assert calls[0]["vehicle_id"] == first["selected_menu_entry"]["vehicle_id"]
    assert calls[0]["booking_order_ids"] == first["selected_menu_entry"]["ticket_ids"]
    assert calls[0]["offered_quote_cents"] == first["selected_menu_entry"]["quote_cents"]
    assert all(e["t"] <= first["t"] for e in load(out/"first-public-prefix.json"))
    assert all("K3" not in json.dumps(e,ensure_ascii=False) for e in load(out/"first-public-prefix.json"))
    by_id = {o["id"]:o for o in orders}
    cash = Counter(cents(e) for e in evs if e["kind"] == "COST_BOOKED")
    assert cash == Counter(cents(e) for e in rows(out/"costs.csv"))
    cfg = load(out/"config.json")
    fees = Counter()
    for item, multiplicity in cash.items():
        fees[item[-4]] += item[-1]*multiplicity
    manifest = {}
    try:
        manifest = check_dispatch_manifest(**adapt_world(out, orders))
    except (ValueError, KeyError, TypeError) as error:
        manifest = dict(status="NOT_CERTIFIED", reason=str(error))
    save(out/"departure-certificate.json", manifest)
    tours = rows(out/"trips.csv")
    order_csv = rows(out/"orders.csv")
    actual = {}
    for record in order_csv:
        tid = record["id"]
        dispatch = int(record["depart"]) if record["depart"] else None
        age = dispatch - by_id[tid]["ready"] if dispatch is not None else None
        actual[tid] = dict(open_s=by_id[tid]["open"], ready_s=by_id[tid]["ready"], departing_s=dispatch,
            trip=record["trip_id"], status=record["status"], delay_s=age,
            within_24h=age is not None and age <=86400, within_48h=age is not None and age <=172800)
    assert actual.keys() == by_id.keys()
    vehicle_state = load(out/"terminal_vehicles.json")
    last = evs[-1]
    assert last["kind"] == "HORIZON_END" and last["t"] == END
    active = {k:v["status"] for k,v in vehicle_state.items() if v["status"] != "DISPATCHED"}
    by_call = {e["vehicle_id"]:e for e in calls}
    quote_held = sum(by_call[k]["offered_quote_cents"] for k in active)
    group_cash = []
    for t in tours:
        if t["status"] != "DEPARTED":
            continue
        vid, cycle, tid, typ = t["vehicle_id"], int(t["cycle"]), t["trip_id"], t["vehicle_type"]
        arrived, start, dep = (int(t[k]) for k in ("arrived", "start", "depart"))
        locked = int(t["locked_quote_cents"])
        wait = (max(0,start-arrived-cfg["free_seconds"])*cfg["wait_cents_per_hour"]+1800)//3600
        assert locked == by_call[vid]["offered_quote_cents"] == cfg["tariff"]["quotes_cents"][LANE][typ]
        assert cash[vid,cycle,tid,"VEHICLE_WAIT",arrived,start,wait] == 1
        assert cash[vid,cycle,tid,"TRANSPORT",dep,dep,locked] == 1
        group_cash.append(dict(model=typ, ticket_ids=json.loads(t["orders_json"]),
            called=int(t["called"]), arrival=arrived, start=start, depart=dep,
            transport_cents=locked, wait_cents=wait))
    return dict(status=manifest["status"], cash_cents=sum(fees.values()), fees=dict(fees),
        first_action=first["selected_menu_entry"]["model"], first_action_timestamp=first["t"],
        snapshot_sha256=first["snapshot_sha256"], public_prefix_sha256=first["public_prefix_sha256"],
        order_outcomes=actual, tours=group_cash, called=len(calls),
        terminal=dict(active_vehicle_states=active, held_resources=last["active_holds"],
            unpaid_locked_quote_cents=quote_held, order_states=last["orders_by_state"]),
        within_24h=sum(o["within_24h"] for o in actual.values()), within_48h=sum(o["within_48h"] for o in actual.values()))


def run(frozen, release, out):
    manifest = load(frozen/"input-manifest.json")
    note = load(release)
    assert note["input_manifest_sha256"]==sha((frozen/"input-manifest.json").read_bytes())
    assert manifest["design_sha256"] == sha((frozen/"design-freeze.json").read_bytes())
    design = load(frozen/"design-freeze.json")
    assert all(sha((ROOT/p).read_bytes())==value for p,value in design["source_sha256"].items())
    assert all(sha((frozen/val["name"]).read_bytes()) == val["sha256"] for val in manifest["worlds"].values())
    out.mkdir(parents=True, exist_ok=False)
    save(out/"run-gate.json", dict(at_utc=utc(), release_sha256=sha(release.read_bytes()),
                                  input_manifest_sha256=note["input_manifest_sha256"]))
    results = {}
    observed_prefixes = {}
    for name in ARRIVALS:
        values = manifest["worlds"][name]
        folder = out/name
        folder.mkdir()
        outcomes = {}
        for arm in ARMS:
            ptr = folder/arm
            try:
                outcomes[arm] = arm_run(frozen/values["name"], ptr, arm)
            except Exception as error:
                outcomes[arm] = dict(status="EVIDENCE_AUDIT_FAILURE", reason=f"{type(error).__name__}:{error}",
                                     traceback=traceback.format_exc())
            save(folder/(arm+"-summary.json"), outcomes[arm])
            if "public_prefix_sha256" in outcomes[arm]:
                observed_prefixes[name+"/"+arm] = dict(snapshot=outcomes[arm]["snapshot_sha256"],
                                                        history=outcomes[arm]["public_prefix_sha256"])
        a,b = (outcomes[key] for key in ARMS)
        entry = dict(arms=outcomes)
        if all(r["status"]=="DEPARTURE_MANIFEST_CERTIFIED" for r in (a,b)):
            entry.update(price_delta_cents=b["cash_cents"]-a["cash_cents"],
                by_ticket_delta_s={k:b["order_outcomes"][k]["departing_s"]-v["departing_s"]
                                   for k,v in a["order_outcomes"].items()})
        results[name] = entry
    same_prefix = len(observed_prefixes) == 6 and len({(p["snapshot"],p["history"])
                                                      for p in observed_prefixes.values()}) == 1
    price_changes = [r["price_delta_cents"] for r in results.values() if "price_delta_cents" in r]
    save(out/"comparison.json", dict(completed_utc=utc(), attempted=6, all_public_prefixes_equal=same_prefix,
        observed_prefixes=observed_prefixes, sign_reversal_between_prespecified_futures=(
            min(price_changes)<0<max(price_changes) if len(price_changes)==3 else None),
        comparisons=results))
    print(json.dumps(dict(same_prefix=same_prefix, deltas=price_changes),ensure_ascii=False))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--freeze", type=Path)
    cli.add_argument("--frozen", type=Path)
    cli.add_argument("--release", type=Path)
    cli.add_argument("--out", type=Path)
    option=cli.parse_args()
    if option.freeze:
        freeze(option.freeze.resolve())
    else:
        run(option.frozen.resolve(), option.release.resolve(), option.out.resolve())
