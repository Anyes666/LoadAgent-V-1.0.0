"""COST_V2_ROLLING_BATCH_V2, an experimental replacement for the four-ticket V2 beam.

The stochastic term is a causal mean arrival estimate, never an executable order or a
customer fee. Actual STARTs require complete, same-route, rule-certified real HUs.
"""
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import json
import math
import sys

from batch_pack import certify_orders, pack_orders

IDENTITY = "COST_V2_ROLLING_BATCH_V2"
EPOCH = datetime(2025, 7, 5, tzinfo=timezone(timedelta(hours=8)))
DAY = 86400
HOUR = 3600
FEED_END = 21 * DAY
WINDOW = 52
SERVICE_TARGET = 12*HOUR
UNANNOUNCED_WEIGHT = .5

def stamp(t):
    return (EPOCH + timedelta(seconds=t)).isoformat()

def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()

def cents(yuan):
    return int((Decimal(str(yuan)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def source_module(name, path):
    spec=spec_from_file_location(name,path)
    module=module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def wait_cents(arrived, started):
    # 120 CNY/h = 10/3 cents/s. The event driver uses decimal half-up per vehicle.
    return (max(0, started - arrived - 1800)*20 + 3)//6

def physical_volume(o):
    return sum(h["l"]*h["w"]*h["h"] for h in o["hus"])

class Policy:
    def __init__(self,native_root,scratch):
        self.root=Path(native_root).resolve()
        s1_root=self.root/"snapshots/S1_CROSS_DAY_V1"
        native=self.root/"snapshots/COST_NATIVE_V2/v2-native/src/loadagent/domain"
        # Batch certification imports the frozen S1 rule engine in this process.
        # Isolate the two V2 pricing modules, including the matching V2 evaluator.
        sys.path.insert(0,str(s1_root))
        self.evaluator=source_module("batch_v2_original_task_responsibility",native/"task_responsibility.py")
        self.pricing=source_module("batch_v2_original_cost_decision",native/"cost_decision.py")
        self.pricing.evaluate_task_responsibility=self.evaluator.evaluate_task_responsibility
        self.hashes={p.name:sha256(p.read_bytes()).hexdigest() for p in
                     (Path(__file__),native/"cost_decision.py",native/"task_responsibility.py",
                      Path(__file__).with_name("batch_pack.py"))}
        self.profile=json.loads((self.root/"inputs/v3/case_LZ.json").read_text("utf8"))["request"]["profile"]
        if self.profile["free_wait_seconds"]!=1800 or self.profile["wait_rate_cents_per_hour"]!=12000:
            raise ValueError("Expected the paired 30-minute, 120-yuan/hour liability")
        self.profile.update(basis_ref="L02_SIMULATED_QUOTE_AND_WAIT",version=IDENTITY)
        self.seq=0
        self.cache=OrderedDict()

    def _pack(self, rows, obs, failures):
        v=obs["vehicle"]
        # IDs alone are insufficient for a proof key. Include the ordered physical HU
        # facts and the vehicle/staging contract; certification is per physical vehicle.
        physical=digest([(o["id"],o["route"],o["pieces"],o["kg"],o["m3"],o["hus"]) for o in rows])
        key=(physical,v["id"],v["kg"],v["m3"],int(obs["resources"]["staging"]))
        if key in self.cache:
            self.cache.move_to_end(key)
            result, attempts=self.cache[key]
            failures.extend(attempts)
            return result
        result=None
        attempts=[]
        remaining=list(rows)
        while remaining:
            ids, raw=pack_orders(remaining,max_hus=min(WINDOW,key[-1]),max_kg=v["kg"],max_m3=v["m3"])
            if not ids:
                break
            selected_ids=set(ids)
            selected=[o for o in remaining if o["id"] in selected_ids]
            try:
                placements,checks=certify_orders(selected,raw,v["id"],self.root)
                result=(ids,placements,checks)
                break
            except ValueError as exc:
                attempts.append(dict(order_ids=ids,reason=str(exc)))
                # A rejected geometry never becomes a START. Bounded fallback to
                # smaller whole-order groups, including singles on difficult shapes.
                if len(ids)==1:
                    remaining=[o for o in remaining if o["id"]!=ids[0]]
                else:
                    keep=set(ids[:max(1,len(ids)//2)])
                    remaining=[o for o in remaining if o["id"] in keep]
        failures.extend(attempts)
        self.cache[key]=(result,attempts)
        if len(self.cache)>48:self.cache.popitem(last=False)
        return result

    def _actual_plan(self,obs,fail):
        rows=sorted(obs["ready"],key=lambda o:(o["ready"],o["id"]))
        now=obs["now"]
        # Only compare a second construction if chronological first-fit left a ticket.
        # Urgent service windows and then completed ticket count dominate ties.
        a=self._pack(rows,obs,fail)
        if not a or len(a[0])==len(rows):return a
        next_service=obs["supply"]["return_seconds"]/max(1,obs["supply"]["fair_vehicle_share"])
        def tier(o):
            age=now-o["ready"]
            if age<2*DAY<=age+next_service:return 0
            if age<DAY<=age+next_service:return 1
            if age>=2*DAY:return 2
            return 3
        b=self._pack(sorted(rows,key=lambda o:(tier(o),len(o["hus"]),o["ready"],o["id"])),obs,fail)
        byid={r["id"]:r for r in rows}
        def rank(plan):
            if not plan:return (-1,)
            # Age reward includes overdue work, preventing young small orders from
            # automatically displacing a much older feasible complete order.
            return (sum(1+min(2,(now-byid[i]["ready"])/DAY) for i in plan[0]),
                    len(plan[0]),sum(len(byid[i]["hus"]) for i in plan[0]))
        return b if rank(b)>rank(a) else a

    def _options(self,obs,immediate,fail):
        now,end=obs["now"],obs["end"]
        v,q,s=obs["vehicle"],obs["queue"],obs["supply"]
        quote=cents(v["quote_yuan"])
        cycle=s["return_seconds"]
        share=max(.25,s["fair_vehicle_share"])
        rows={o["id"]:o for o in obs["ready"]+obs["forecasts"]}
        base=[rows[i] for i in immediate[0]]
        n=len(base);slots=min(WINDOW,obs["resources"]["staging"]);hu=sum(len(o["hus"]) for o in base)
        weight=sum(o["kg"] for o in base);volume=sum(physical_volume(o) for o in base)
        # Actual counts divided by observable exposure, blending recent 24 h with
        # 48 h. Both clocks count unselected route arrivals that were already visible.
        exposure=max(HOUR,min(DAY,now))
        longer=max(HOUR,min(2*DAY,now))
        arrival_rate=(q["arrivals_24h"]/exposure+q["arrivals_48h"]/longer)/2
        capacity=min(WINDOW,slots*n/hu,v["kg"]*n/max(.001,weight),v["m3"]*n/max(.001,volume))
        demand_per_vehicle=(q["ready_count"]+arrival_rate*cycle)/share
        target=max(1.0,min(capacity,demand_per_vehicle))
        pressure=min(1.0,demand_per_vehicle/capacity)
        immediate_fee=wait_cents(v["arrived"],now)
        base_depart=now+hu*obs["hu_seconds"]+obs["close_seconds"]
        service=dict(arrivals_24h=q["arrivals_24h"],arrivals_48h=q["arrivals_48h"],
                     observed_arrivals_per_hour=arrival_rate*HOUR,ready_count=q["ready_count"],
                     beyond_window=q["beyond_window_count"],fair_vehicle_share=share,
                     return_seconds=cycle,market_pressure=pressure,physical_ticket_capacity_estimate=capacity,
                     target_equivalent_tickets=target,eligible_backlogged_routes=s["eligible_backlogged_routes"],
                     protected_service_hours=[24,48],service_target_start_seconds=SERVICE_TARGET,
                     oldest_ready_seconds=q["oldest_ready"],vehicle_arrival_seconds=v["arrived"],
                     fixed_hold_limit_seconds=SERVICE_TARGET//2,unannounced_demand_weight=UNANNOUNCED_WEIGHT,
                     review_cap_seconds=900,cold_start="observed exposure; floor 1h; no synthetic initial orders")
        baseline=dict(delay_s=0,ids=list(immediate[0]),cash_cents=quote+immediate_fee,objective_delta_cents=0.,eligible=True)
        audit=[baseline]
        best=(0.,now,immediate,baseline)
        horizon=min(end, v["arrived"]+SERVICE_TARGET//2, v["arrived"]+int(cycle/share), q["oldest_ready"]+SERVICE_TARGET)
        # Protect 24/48 h performance of known work; source capacity is held over
        # the full assumed vehicle cycle, including when all vehicles are on the road.
        deadlines=[t for o in base for t in (o["ready"]+DAY,o["ready"]+2*DAY) if base_depart<=t]
        ds={300,900,1800,3600,7200,14400,21600}
        ds.update(o["ready"]-now for o in obs["forecasts"] if o["ready"]>now)
        ds.update(x-now for x in (v["arrived"]+1800,horizon) if x>now)
        for delay in sorted(d for d in ds if d>0 and now+d<=horizon):
            start=now+delay
            future=[o for o in obs["forecasts"] if now<o["ready"]<=start]
            plan=immediate
            if future:
                proposed=self._pack(base+sorted(future,key=lambda o:(o["ready"],o["id"])),obs,fail)
                if proposed and set(immediate[0])<=set(proposed[0]):plan=proposed
            committed=[rows[i] for i in plan[0]]
            known_extra=len(committed)-n
            fhu=sum(len(o["hus"]) for o in committed)
            fkg=sum(o["kg"] for o in committed);fv=sum(physical_volume(o) for o in committed)
            speculative_room=max(0.,min((slots-fhu)*n/hu,(v["kg"]-fkg)*n/max(.001,weight),
                                        (v["m3"]-fv)*n/max(.001,volume),target-len(committed)))
            observed_exposure=max(0,min(start,FEED_END)-now)
            # Known announcements replace the first part of estimated new demand;
            # never fabricate IDs, cargo or dispatch records for unannounced demand.
            unknown=min(speculative_room,UNANNOUNCED_WEIGHT*max(0.,arrival_rate*observed_exposure-len(future)))
            depart=start+(fhu+math.ceil(unknown*hu/n))*obs["hu_seconds"]+obs["close_seconds"]
            guarded=any(depart>limit for limit in deadlines)
            ready_others=q["ready_count"]-n
            # No forecasting credit when a visible ready backlog remains undispatched:
            # these tickets already need future service, and more public ones need space.
            if ready_others>0:
                unknown=0.
                depart=start+fhu*obs["hu_seconds"]+obs["close_seconds"]
                guarded=any(depart>limit for limit in deadlines)
            incremental=min(1.,(known_extra+unknown)/target)
            avoided_quote=quote*incremental
            extra_wait=wait_cents(v["arrived"],start)-immediate_fee
            service_delay=quote*(delay/SERVICE_TARGET)*n/target
            held_cycle=quote*pressure*(delay/cycle)
            delta=extra_wait+service_delay+held_cycle-avoided_quote
            admissible=(not guarded and depart<=end and (known_extra>0 or unknown>1e-9))
            option=dict(delay_s=delay,ids=list(plan[0]),known_extra=known_extra,expected_unannounced_tickets=unknown,
                        cash_cents=quote+immediate_fee+extra_wait,extra_wait_cents=extra_wait,
                        avoided_quote_proxy_cents=avoided_quote,
                        service_delay_proxy_cents=service_delay,holding_vehicle_proxy_cents=held_cycle,
                        objective_delta_cents=delta,service_deadline_guard=guarded,expected_departure_s=depart,eligible=admissible)
            audit.append(option)
            if admissible and delta<best[0]-.5:best=(delta,start,plan,option)
        return best,service,audit

    def _native_payable(self,obs,ids,start):
        byid={o["id"]:o for o in obs["ready"]+obs["forecasts"]}
        v=obs["vehicle"];hus={oid:[h["id"] for h in byid[oid]["hus"]] for oid in ids}
        complete=start+obs["setup_seconds"]+sum(map(len,hus.values()))*obs["hu_seconds"]
        tid=f"CP-{self.seq}"
        trip=dict(trip_id=tid,vehicle_id=v["id"],orders=hus,arrival_at=stamp(v["arrived"]),
                  charge_start_at=stamp(v["arrived"]),start_at=stamp(start),commit_at=stamp(start),
                  ready_at={i:stamp(byid[i]["ready"]) for i in ids},cargo_arrival_at={i:stamp(byid[i]["ready"]) for i in ids},
                  end_at=stamp(complete),departure_at=stamp(complete+obs["close_seconds"]-obs["setup_seconds"]),
                  payee="SIM_CARRIER",quote_cents=cents(v["quote_yuan"]))
        record=self.pricing.liability_for_trip(trip,self.profile,scenario_id=IDENTITY,
                          deadline_map={oid:stamp(obs["end"]) for oid in ids},observed_at=stamp(obs["now"]),horizon_end=stamp(obs["end"]))
        pred=record["predicted"]
        expected=trip["quote_cents"]+wait_cents(v["arrived"],start)
        if pred["payable_cents"]!=expected:
            raise AssertionError(("Native predicted cash does not reconcile",pred["payable_cents"],expected))
        return expected,pred["evaluation_sha256"]

    def decide(self,obs):
        return self._decide(obs,False)

    def decide_immediate(self,obs):
        return self._decide(obs,True)

    def _decide(self,obs,force_immediate):
        now=obs["now"];end=obs["end"]
        actual,forecast=obs["ready"],obs["forecasts"];rows=actual+forecast
        if (not 0<=now<end or not actual or len(rows)>WINDOW or len({o["id"] for o in rows})!=len(rows)
            or any(o["route"]!=obs["route"] or o["open"]>now for o in rows)
            or any(o["ready"]>now for o in actual) or any(o["ready"]<=now for o in forecast)
            or obs["vehicle"]["arrived"]>now):
            raise ValueError("Observation is not a causal, arrived, same-direction service window")
        self.seq+=1
        evidence=dict(strategy_identity=IDENTITY,optimizer=IDENTITY,observed_at=now,source_sha256=self.hashes["cost_policy.py"],
                      geometry_sha256=self.hashes["batch_pack.py"],native_pricing_sha256=self.hashes["cost_decision.py"],
                      native_evaluator_sha256=self.hashes["task_responsibility.py"],rolling_staging=True,
                      native_action="NO_PLAN",native_order_ids=[],native_placements=[],status="NO_CERTIFIED_START",observation_hash=digest(obs),
                      window_order_ids=[o["id"] for o in rows],ready_order_ids=[o["id"] for o in actual],
                      force_immediate=force_immediate,geometry_rejections=[])
        did=f"COST2/{self.seq:08}/{evidence['observation_hash'][:12]}"
        out=dict(action="NO_PLAN",native_id=did,order_ids=[],placements=[],predicted_total_yuan=None,native_evidence=evidence)
        immediate=self._actual_plan(obs,evidence["geometry_rejections"])
        if immediate is None:return out
        hu_count=len(immediate[1])
        if now+obs["hu_seconds"]*hu_count+obs["close_seconds"]>end:
            # The common observation horizon is a hard limit for comparing feasible departures.
            # Retain a whole-order, certified subtrip if fewer HUs can finish in time.
            free_hus=(end-now-obs["close_seconds"])//obs["hu_seconds"]
            smaller=[];used=0
            for o in sorted(actual,key=lambda r:(r["ready"],r["id"])):
                if used+len(o["hus"])<=free_hus:
                    smaller.append(o);used+=len(o["hus"])
            immediate=self._pack(smaller,obs,evidence["geometry_rejections"]) if smaller else None
            if immediate is None:
                evidence["status"]="CUTOFF_NO_CERTIFIED_DEPARTURE";return out
        if force_immediate:
            chosen=(0.,now,immediate,dict(delay_s=0))
            evidence["reason"]="EXPLICIT_IMMEDIATE_ABLATION";evidence["options"]=[]
        else:
            chosen,forecast_context,options=self._options(obs,immediate,evidence["geometry_rejections"])
            evidence.update(forecast_context=forecast_context,options=options,
                            reason="LOWER_EXPECTED_ROLLING_OBJECTIVE" if chosen[1]>now else "IMMEDIATE_MINIMUM_OR_SERVICE_GUARD")
        _,start,plan,option=chosen;ids,placements,checks=plan
        action="START" if start==now else "WAIT"
        payable,pred_hash=self._native_payable(obs,ids,start)
        immediate_cost=cents(obs["vehicle"]["quote_yuan"])+wait_cents(obs["vehicle"]["arrived"],now)
        out.update(action=action,order_ids=list(ids),placements=placements,predicted_total_yuan=payable/100,
                   immediate_alternative_order_ids=list(immediate[0]),immediate_alternative_cents=immediate_cost,
                   wait_alternative_cents=payable if action=="WAIT" else None)
        if action=="WAIT":
            reviews=[start,now+900]+[o["ready"] for o in forecast if now<o["ready"]<=start]
            out["review_at"]=min(reviews)
        evidence.update(native_action=action,native_order_ids=list(ids),native_placements=placements,
                        native_candidate_id=did+"/selected",native_trip_id=f"CP-{self.seq}",
                        status="ADVICE_READY",selection=option,predicted_payable_cents=payable,prediction_sha256=pred_hash,
                        geometry_rule_statuses={k["rule_id"]:k.get("status") for k in checks},
                        predicted_start_seconds=start,predicted_known_departure_seconds=start+len(placements)*obs["hu_seconds"]+obs["close_seconds"])
        return out

