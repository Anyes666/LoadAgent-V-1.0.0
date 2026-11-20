"""Whole-ticket top-up after a native START, using only the live ready queue."""
from collections import Counter
from decimal import Decimal
from ortools.sat.python import cp_model
from batch_pack import _boxes, _layout, certify_orders
from fleet import QUOTES, truck_for
from constraints import ordered_check
from loading_sequence import DEFAULT_TRUCK, sequence



def time_order(o):
    return o['ready'], o['id']

def units(rows):
    return sum(len(o['hus']) for o in rows)

def cents(o):
    return int(Decimal(str(o['revenue'])) * 100)

def factors(rows, now, truck, quote):
    mass = sum(o['kg'] for o in rows)/truck["max_kg"]
    volume = sum(o['m3'] for o in rows)/truck["max_m3"]
    return dict(due=sum(now-o['ready']>=43200 for o in rows),
                freight=sum(cents(o) for o in rows)/quote,
                paired=min(mass,volume), mean=(mass+volume)/2,
                age=sum(min(12.,(now-o['ready'])/3600)/12 for o in rows))

def quality(rows, now, truck, quote):
    f = factors(rows,now,truck,quote)
    # One truck quote, ten tenths of both capacities and four ticket-days
    # give comparable utility. These are sensitivity assumptions, not tariffs.
    return f['due'], round(f['freight']+2*f['paired']+f['mean']+.02*f['age'],8)

def solve_mix(base, choices, limit, now, reserve_cents, truck, quote):
    if not choices or units(base)>=limit:
        return [], 'NO_ROOM'
    model=cp_model.CpModel()
    xs=[model.NewBoolVar(f'select_{i}') for i in range(len(choices))]
    def scale(o,k,scale):
        return int((Decimal(str(o[k]))*scale).to_integral_value())
    def total(k,scale_by):
        return sum(scale(o,k,scale_by) for o in base)+sum(scale(o,k,scale_by)*x for o,x in zip(choices,xs))
    model.Add(units(base)+sum(len(o['hus'])*x for o,x in zip(choices,xs))<=limit)
    if reserve_cents:
        sweep=model.NewBoolVar('clear_ready_queue')
        model.Add(sum(xs)==len(choices)).OnlyEnforceIf(sweep)
        model.Add(sum(cents(o)*(1-x) for o,x in zip(choices,xs))>=reserve_cents).OnlyEnforceIf(sweep.Not())
    mass=total('kg',1000)
    vol=total('m3',1000)
    model.Add(mass<=int(truck["max_kg"]*1000))
    model.Add(vol<=round(truck["max_m3"]*1000))
    fill_w=model.NewIntVar(0,10000,'weight_fill')
    fill_v=model.NewIntVar(0,10000,'volume_fill')
    used_weight=model.NewIntVar(0,int(truck["max_kg"]*1000),'selected_weight_grams')
    used_volume=model.NewIntVar(0,round(truck["max_m3"]*1000),'selected_volume_litres')
    model.Add(used_weight==mass)
    model.Add(used_volume==vol)
    model.AddDivisionEquality(fill_w, used_weight*10000, int(truck["max_kg"]*1000))
    model.AddDivisionEquality(fill_v, used_volume*10000, round(truck["max_m3"]*1000))
    paired=model.NewIntVar(0,10000,'paired')
    model.AddMinEquality(paired,[fill_w,fill_v])
    ticket=sum((round(20000*cents(o)/quote)+round(400*min(now-o['ready'],43200)/43200))*x for o,x in zip(choices,xs))
    due=sum(x for o,x in zip(choices,xs) if now-o['ready']>=43200)
    due_priority=1+60000+sum(round(20000*cents(o)/quote)+400 for o in choices)
    model.Maximize(due_priority*due+ticket+4*paired+fill_w+fill_v)
    solver=cp_model.CpSolver()
    solver.parameters.num_search_workers=1
    solver.parameters.random_seed=0
    solver.parameters.max_deterministic_time=.15
    invalid=model.Validate()
    if invalid:
        raise ValueError(invalid)
    status=solver.Solve(model)
    if status not in (cp_model.OPTIMAL,cp_model.FEASIBLE):
        return [],solver.StatusName(status)
    return [o for o,x in zip(choices,xs) if solver.Value(x)],solver.StatusName(status)

def fifo(base, choices, limit, truck):
    count=units(base)
    mass=sum(o['kg'] for o in base)
    volume=sum(o['m3'] for o in base)
    picked=[]
    for o in choices:
        if count+len(o['hus'])<=limit and mass+o['kg']<=truck['max_kg'] and volume+o['m3']<=truck['max_m3']:
            picked.append(o)
            count+=len(o['hus'])
            mass+=o['kg']
            volume+=o['m3']
    return picked

def top_up(world, route, v, decision, ids, placements, horizon, feed, cycle, close):
    truck=truck_for(v["id"])
    quote=QUOTES[route][truck["type"]]
    ready=world.ready[route]
    base=[ready[i] for i in ids]
    selected=set(ids)
    choices=sorted((o for o in ready.values() if o['id'] not in selected),key=time_order)
    now=world.t
    limit=min(horizon,80)
    for o in base:
        for deadline in (86400,172800):
            remaining=o['ready']+deadline-now-feed-close
            if remaining>=len(placements)*cycle:
                limit=min(limit,remaining//cycle)
    options=[('FIFO',fifo(base,choices,limit,truck))]
    reserve_cents=quote+300000
    if any(now-o['ready']>=43200 for o in choices):
        reserve_cents=0
    available_cents=sum(cents(o) for o in choices)
    status='UNUSED'
    if choices and options[0][1]:
        added,status=solve_mix(base,choices,limit,now,reserve_cents,truck,quote)
        if added:
            options.append(('CP_SAT',added))
    winner, best_ids, best_placements='ORIGINAL',list(ids),placements
    best=(quality(base,now,truck,quote),())
    rejected=Counter()
    seen=set()
    native=getattr(world.policy,'native_root',None) or world.policy.root
    for name,addon in options:
        while addon:
            if reserve_cents and len(addon)<len(choices) and available_cents-sum(cents(o) for o in addon)<reserve_cents:
                rejected['INSUFFICIENT_NEXT_TRIP_FREIGHT']+=1
                addon=addon[:-1]
                continue
            rows=base+addon
            key=tuple(sorted(o['id'] for o in addon))
            if key in seen:
                addon=addon[:-1]
                continue
            seen.add(key)
            rank=(quality(rows,now,truck,quote),tuple(reversed(key)))
            if rank<=best:
                break
            plan=_layout(_boxes(rows),truck)
            if plan is None:
                rejected['NO_3D_LAYOUT']+=1
            else:
                try:
                    plan,_=certify_orders(rows,plan,v['id'],native,truck)
                    hu={h['id']:h for o in rows for h in o['hus']}
                    plan=sequence(plan,hu)
                    ordered_check(plan,hu,truck)
                except ValueError as exc:
                    rejected[str(exc).split(':')[0]]+=1
                else:
                    winner,best_ids,best_placements,best=name,[o['id'] for o in rows],plan,rank
                    break
            addon=addon[:-1]
    world.log('topups',dict(decision=decision,route=route,now=now,
              available_ids=sorted(ready),base_ids=ids,final_ids=best_ids,limit=limit,
              solver=status,selector=winner,rejected=dict(rejected), reserve_cents=reserve_cents,finance_observation='historical_ticket_freight'))
    return best_ids,best_placements

