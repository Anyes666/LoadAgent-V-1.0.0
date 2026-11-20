"""Reconcile native strategy decisions with the whole-ticket admission and its ledger."""
from decimal import Decimal

from constraints import ordered_check
from pricing_gate import PRICES
from loading_sequence import DEFAULT_TRUCK, sequence
from fleet import QUOTES, truck_for


def verify_rule(rows, route, now, wait, lead=0, truck=DEFAULT_TRUCK, quote=None):
    if quote is None: quote=PRICES[route]
    if max(now + lead - row['ready'] for row in rows) >= 72000:
        return 'AGED_SERVICE'
    receipts = sum(int(Decimal(str(row['revenue'])) * 100) for row in rows)
    enough_load = sum(o['m3'] for o in rows) / truck["max_m3"] >= .5 or sum(o['kg'] for o in rows) / truck["max_kg"] >= .5
    if enough_load and receipts - quote - wait >= 300000:
        return 'ECONOMICS_AND_CAPACITY'
    return 'WAIT'


def verify_selection(d, native, orders, top, financial, wait, require, truck=DEFAULT_TRUCK, quote=None):
    chosen, available = top['final_ids'], top['available_ids']
    base = native['native_evidence']['native_order_ids']
    route, now = d['route'], d['t']
    if quote is None: quote=PRICES[route]
    require(top['base_ids'] == base and set(base) <= set(chosen) <= set(available)
            and len(chosen) == len(set(chosen)) and top['route'] == route
            and top['t'] == financial['t'] == now and financial['route'] == route,
            'economic_selection_link', decision=d['decision_id'])
    rows = [orders[i] for i in chosen]
    require(all(o['route'] == route and o['ready'] <= now for o in rows), 'economic_ineligible_member')
    units = sum(len(o['hus']) for o in rows)
    require(units <= top['limit'] <= 80, 'economic_trip_limit')
    extras = set(available) - set(base)
    residual = set(available) - set(chosen)
    reserve = 0 if any(now-orders[i]['ready'] >= 43200 for i in extras) else quote+300000
    def freight(ids):
        return sum(int(Decimal(str(orders[i]['revenue']))*100) for i in ids)
    require(top['reserve_cents'] == reserve and (set(chosen) == set(base) or not residual
            or freight(residual) >= reserve), 'economic_tail_reserve')
    reason = verify_rule(rows,route,now,wait,truck=truck,quote=quote)
    admitted = reason != 'WAIT'
    require(financial['reason'] == reason and financial['quote_cents'] == quote
            and financial['ticket_freight_cents'] == freight(chosen) and financial['wait_cents'] == wait
            and financial['oldest_ready'] == min(o['ready'] for o in rows) and financial['selected']==len(rows)
            and d['action'] == ('START' if admitted else 'WAIT')
            and d['admission'] == ('ACCEPTED' if admitted else 'FINANCIAL_REVIEW')
            and d['order_ids'] == (chosen if admitted else []), 'economic_admission', decision=d['decision_id'])


def verify_path(boxes, hus, truck=DEFAULT_TRUCK):
    ordered_check(boxes, hus, truck)


def expected_yard_vehicle(rows, viable, vehicles, route, now):
    from batch_pack import pack_orders
    from constraints import Rejected
    offers=[]
    by_id={o['id']:o for o in rows}
    for vid,(arrival,cycle) in viable.items():
        truck=truck_for(vid)
        quote=QUOTES[route][truck['type']]
        ids,plan=pack_orders(rows,truck=truck)
        if not ids or verify_rule([by_id[i] for i in ids],route,now,0,truck=truck,quote=quote)=='WAIT':
            continue
        units={h['id']:h for i in ids for h in by_id[i]['hus']}
        try:
            verify_path(sequence(plan,units),units,truck)
        except Rejected:
            continue
        oldest=by_id[ids[0]]
        offers.append((oldest['ready'],oldest['id'],-len(ids),quote,arrival,len(vehicles[vid]['eligible']),cycle,vid))
    return min(offers)[-1] if offers else None
