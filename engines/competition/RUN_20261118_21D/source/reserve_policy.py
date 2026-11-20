"""One prospective reserve comparison against the S1 batch/oldest-ready reference.

All counts beyond announced whole orders are planning expectations. The only
cash entries are the scenario quote and the statutory-in-scenario truck wait.
"""
import math
from hashlib import sha256
from pathlib import Path

from cost_policy import DAY, FEED_END, HOUR, Policy as BatchPolicy, cents, physical_volume, wait_cents
from s1_policy import THRESHOLDS

IDENTITY = "COST_V2_REFERENCE_RESERVE_V1"


class Policy(BatchPolicy):
    def __init__(self, native_root, scratch):
        super().__init__(native_root, scratch)
        self.own_hash = sha256(Path(__file__).read_bytes()).hexdigest()
        self.reference_hash = sha256(Path(__file__).with_name("s1_policy.py").read_bytes()).hexdigest()
        self.profile["version"] = IDENTITY

    def _decide(self, obs, force_immediate):
        result = super()._decide(obs, force_immediate)
        evidence = result["native_evidence"]
        evidence.update(strategy_identity=IDENTITY, optimizer=IDENTITY,
                        source_sha256=self.own_hash, base_policy_sha256=self.hashes["cost_policy.py"],
                        reference_policy_sha256=self.reference_hash,
                        native_pricing_scenario_identity="COST_V2_ROLLING_BATCH_V2")
        return result

    def _options(self, obs, immediate, failures):
        now, end = obs["now"], obs["end"]
        vehicle, queue, supply = obs["vehicle"], obs["queue"], obs["supply"]
        quote = cents(vehicle["quote_yuan"])
        arrived = vehicle["arrived"]
        age_limit = THRESHOLDS["maximum_dwell_seconds"]
        reference_weight = THRESHOLDS["capacity_fraction"]
        actual = {o["id"]: o for o in obs["ready"]}
        byid = actual | {o["id"]: o for o in obs["forecasts"]}
        base = [actual[i] for i in immediate[0]]
        n = len(base)
        hu = sum(len(o["hus"]) for o in base)
        kg = sum(o["kg"] for o in base)
        vol = sum(physical_volume(o) for o in base)
        reference = max(1., min(THRESHOLDS["tickets"], THRESHOLDS["handling_units"]*n/hu,
            reference_weight*vehicle["kg"]*n/kg, reference_weight*vehicle["m3"]*n/vol))
        rate = .5*(queue["arrivals_24h"]/max(HOUR,min(DAY,now)) +
                   queue["arrivals_48h"]/max(HOUR,min(2*DAY,now)))
        oldest = queue["oldest_ready"]
        reference_stop = min(end, oldest+age_limit)
        market_response = supply["response_seconds"]
        cycle = supply["return_seconds"]
        slots = [cycle + hu*obs["hu_seconds"]+obs["close_seconds"]+market_response]
        if supply["available_yard"]>1:
            slots.append(0)
        if supply["market"]>0:
            slots.append(market_response)
        if supply["next_confirmed_arrival"] is not None:
            slots.append(max(0,supply["next_confirmed_arrival"]-now))
        if supply["next_confirmed_return"] is not None:
            slots.append(max(0,supply["next_confirmed_return"]-now)+market_response)
        physical_gap = min(slots)
        lane_share = max(.25,supply["fair_vehicle_share"])
        regular_gap = cycle/lane_share
        remaining_feed = max(0,min(cycle,FEED_END-now))
        pressure = min(1., (queue["ready_count"]-n + rate*remaining_feed)/(lane_share*reference))
        gap = physical_gap + pressure*max(0.,regular_gap-physical_gap)
        contested = max(1,len(supply["eligible_backlogged_routes"]))
        retain = min(1.,supply["available_yard"]/contested)
        service_unit = quote / (age_limit*reference)
        fee_now = wait_cents(arrived,now)
        immediate_depart = now + hu*obs["hu_seconds"] + obs["close_seconds"]
        reference_started = (n>=reference-1e-9 or now>=reference_stop)
        context = dict(reference_thresholds=THRESHOLDS,reference_equivalent_tickets=reference,
          reference_trigger_now=reference_started, oldest_ready_seconds=oldest,service_limit_seconds=age_limit,
          observed_arrivals_per_hour=rate*HOUR,observation_intake_end=FEED_END,
          physical_next_vehicle_gap_s=physical_gap, regular_vehicle_gap_s=regular_gap,
          estimated_next_opportunity_gap_s=gap,capacity_pressure=pressure,remaining_feed_s=remaining_feed,
          competing_routes=contested,available_yard=supply["available_yard"],estimated_retain_factor=retain,
          service_proxy_cents_per_ticket_second=service_unit,ready_count=queue["ready_count"],
          fair_vehicle_share=lane_share,return_seconds=cycle,hold_deadline_seconds=reference_stop)
        zero = dict(delay_s=0,ids=list(immediate[0]),cash_cents=quote+fee_now,
                    objective_delta_cents=0.,eligible=True)
        best=(0.,now,immediate,zero)
        options=[zero]
        if reference_started:
            return best,context,options

        # The valid reference is the next public S1 threshold (or 12h). We
        # estimate reaching it from announced ETAs and the observed count rate.
        forecasts=sorted(obs["forecasts"],key=lambda o:(o["ready"],o["id"]))
        end_delay=max(0,reference_stop-now)
        def expected_count(d):
            announced=sum(o["ready"]<=now+d for o in forecasts)
            from_rate=rate*max(0,min(now+d,FEED_END)-now)
            return max(float(announced),from_rate)
        lo,hi=1,end_delay
        while lo<hi:
            mid=(lo+hi)//2
            if n+expected_count(mid)>=reference:hi=mid
            else:lo=mid+1
        ref_delay=lo if end_delay else 0
        context["projected_reference_delay_s"]=ref_delay
        candidates={ref_delay, arrived+1800-now}
        candidates.update(o["ready"]-now for o in forecasts)
        deadlines=[o["ready"]+limit for o in base for limit in (DAY,2*DAY) if immediate_depart<=o["ready"]+limit]
        for d in sorted(i for i in candidates if 0<i<=ref_delay):
            start=now+d
            future=[o for o in forecasts if o["ready"]<=start]
            plan=immediate
            if future:
                trial=self._pack(base+future,obs,failures)
                if trial and set(immediate[0]).issubset(trial[0]):
                    plan=trial
            selected=[byid[i] for i in plan[0]]
            actual_extra=len(selected)-n
            fh=sum(len(o["hus"]) for o in selected)
            wk=sum(o["kg"] for o in selected)
            ev=sum(physical_volume(o) for o in selected)
            sv=sum(o["m3"] for o in selected)
            source_volume=sum(o["m3"] for o in base)
            speculative_room=max(0.,min(reference-len(selected),
                (obs["resources"]["staging"]-fh)*n/hu,
                (vehicle["kg"]-wk)*n/kg,(vehicle["m3"]-ev)*n/vol,
                (vehicle["m3"]-sv)*n/source_volume))
            # Announced orders consume the first portion of the forecast. Hidden
            # backlog receives no speculative capacity credit.
            unknown=min(speculative_room,max(0.,expected_count(d)-len(future))) if queue["ready_count"]==n else 0.
            k=actual_extra+unknown
            equivalent_trips=min(1.,k/reference)
            external_wait=wait_cents(arrived,start)-fee_now
            service_cost=n*d*service_unit
            avoided_transport=quote*retain*equivalent_trips
            recovered_service=retain*k*max(0.,gap-d)*service_unit
            delta=external_wait+service_cost-avoided_transport-recovered_service
            depart=start+(fh+math.ceil(unknown*hu/n))*obs["hu_seconds"]+obs["close_seconds"]
            guarded=any(depart>deadline for deadline in deadlines)
            eligible=k>1e-9 and not guarded and depart<=end
            option=dict(delay_s=d,ids=list(plan[0]),known_extra=actual_extra,expected_unannounced_tickets=unknown,
               expected_incremental_trip_equivalents=equivalent_trips,extra_wait_cents=external_wait,
               current_ticket_delay_proxy_cents=service_cost,expected_extra_trip_proxy_cents=avoided_transport,
               next_opportunity_delay_proxy_cents=recovered_service,objective_delta_cents=delta,
               expected_departure_s=depart,service_deadline_guard=guarded,cash_cents=quote+fee_now+external_wait,
               eligible=eligible)
            options.append(option)
            if eligible and delta<best[0]-.5:best=(delta,start,plan,option)
        return best,context,options
