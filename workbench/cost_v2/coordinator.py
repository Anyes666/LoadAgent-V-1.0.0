"""Coordinate bounded COST_V2 lane windows over a single native inventory."""
from collections import defaultdict
from time import monotonic

from src.loadagent.domain.cost_decision import at

def coordinate(snapshot, request, optimize, *, lane_attempts=None, **services):
    now=at(request['observed_at'])
    horizon=at(request['horizon_end'])
    limits=request['profile']['limits']
    deadline=monotonic()+limits['seconds']
    forecasts={x['order_id']:x for x in request['forecasts'] if at(x['visible_at'])<=now}
    actual=request['actual_ready_at']
    windows=defaultdict(list)
    excluded={}
    for oid in request['order_ids']:
        order=snapshot['orders'][oid]
        if order['status'] not in ('OPEN','RESERVED'):
            continue
        if at(request['deadlines'][oid])<=now:
            excluded[oid]='DEADLINE_ELAPSED'
        elif oid not in actual and (oid not in forecasts or at(forecasts[oid]['ready_at'])<=now):
            excluded[oid]='READINESS_UNCONFIRMED'
        else:
            windows[order['lane']].append(oid)

    used={vid for s in snapshot['shipments'].values() if s['status'] in ('LOCKED','DEPARTED')
          for vid in s['vehicle_ids']}
    fleet=defaultdict(list)
    for v in request['vehicles']:
        vid=v['vehicle_id']
        if vid in used or at(v['window_end'])<=now:
            continue
        fact=snapshot.get('vehicle_facts',{}).get(vid)
        if not fact and (at(v['forecast_visible_at'])>now or at(v['expected_arrival_at'])<now):
            continue
        fleet[v['lane']].append(v)

    winners=[]
    evaluations=[]
    active_lanes={lane for lane in windows if fleet[lane] and
                  (lane_attempts is None or any(o in actual for o in windows[lane]))}
    lane_order=sorted(windows,key=lambda lane:(lane not in active_lanes,
        min(at(request['deadlines'][o]) for o in windows[lane]),
        lane in lane_attempts if lane_attempts is not None else False,
        lane_attempts.get(lane,now) if lane_attempts is not None else now,lane))
    for index,lane in enumerate(lane_order):
        orders=sorted(windows[lane],key=lambda oid:(at(request['deadlines'][oid]),oid not in actual,
                      at(actual[oid] if oid in actual else forecasts[oid]['ready_at']),oid))
        eligible=sorted(fleet[lane],key=lambda v:(v['vehicle_id'] not in snapshot.get('vehicle_facts',{}),
                        at(v['expected_arrival_at']),v['quote_cents'],v['vehicle_id']))
        selected=orders[:min(limits['orders'],4*len(eligible))]
        vehicles=eligible[:limits['vehicles']]
        row=dict(lane=lane,orders=selected,vehicles=[v['vehicle_id'] for v in vehicles],
                 deferred=orders[len(selected):],deferred_vehicles=[v['vehicle_id'] for v in eligible[len(vehicles):]])
        evaluations.append(row)
        if not vehicles:
            row['status']='NO_LANE_VEHICLE'
            continue
        if lane not in active_lanes:
            row['status']='NO_ACTUAL_READY_ORDER'
            continue
        remaining=deadline-monotonic()
        if remaining<=0:
            row['status']='COORDINATOR_BUDGET_EXHAUSTED'
            continue
        share=remaining/(len(active_lanes)-index)
        if lane_attempts is not None:
            share=min(remaining,max(.8,share))
            lane_attempts[lane]=now
        lane_deadline=min(deadline,monotonic()+share)
        if lane_attempts is not None:
            conditional=[o for o in orders if o not in actual and
                         any(snapshot['orders'][a]['destination']==snapshot['orders'][o]['destination']
                             for a in selected if a in actual)]
            if conditional and len(selected)>1 and not any(o in conditional for o in selected):
                selected=[*selected[:-1],conditional[0]]
                row.update(orders=selected,deferred=[o for o in orders if o not in selected])
            row['budget_seconds']=round(share,3)
        local={**request,'order_ids':selected,'vehicles':vehicles,
               'forecasts':[forecasts[o] for o in selected if o in forecasts]}
        if request.get('rolling_staging') and lane_attempts is None and len(selected)>1:
            first_deadline=monotonic()+(lane_deadline-monotonic())*.75
            advice=optimize(snapshot,local,wall_deadline=first_deadline,**services)
            if not advice.get('recommendation') and monotonic()<lane_deadline:
                row['window_status']=advice['status']
                advice=optimize(snapshot,{**local,'order_ids':selected[:1]},wall_deadline=lane_deadline,**services)
                row['fallback_orders']=selected[:1]
        else:
            advice=optimize(snapshot,local,wall_deadline=lane_deadline,**services)
        row.update(status=advice['status'],search=advice.get('search'),rejections=advice.get('rejection_counts',{}),
                   resource_gaps=advice.get('resource_gaps',[]),equipment_conflicts=advice.get('equipment_conflicts',[]))
        if advice.get('short_wait_comparison'):
            row['short_wait_comparison']=advice['short_wait_comparison']
        rec=advice.get('recommendation')
        if rec:
            trip=rec['trips'][0]
            row.update(action=rec['action'],candidate=rec['id'],start=trip['start_at'],departure=trip['departure_at'])
            if rec['action']=='START':
                rank=(0,min(at(request['deadlines'][o]) for o in trip['order_ids']),
                      at(trip['departure_at']),rec['increment_cents'],lane)
            else:
                rank=(1,at(rec['wait']['review_at']),at(trip['departure_at']),rec['increment_cents'],lane)
            winners.append((rank,lane,advice))

    evidence=dict(scope='MULTI_LANE_ROLLING',lane_windows=evaluations,excluded=excluded,
                  rule='START first by deadline then departure; WAIT by review time')
    if winners:
        _,lane,advice=min(winners,key=lambda row:row[0])
        return {**advice,'coordination':{**evidence,'selected_lane':lane}}
    return dict(schema='loadagent-cost-advice-v1',status='SEARCH_UNKNOWN',scenario_id=request['scenario_id'],
                snapshot_revision=snapshot['revision'],observed_at=now.isoformat(),horizon_end=horizon.isoformat(),
                service_set=sorted(o for orders in windows.values() for o in orders),protected_orders=[],
                candidates=[],rejections=[],recommendation=None,economic_winner=None,coordination=evidence)
