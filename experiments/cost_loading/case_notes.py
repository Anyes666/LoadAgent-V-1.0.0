"""Post-run attribution from completed traces, with no changes to frozen policies."""
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from checks import lines, table
from run import GROUPS, digest, read, save
from analysis_tables import write_table

def booking_overlap(events):
    active={}
    output=[]
    for e in lines(events):
        if e['kind']=='CALLED':
            members=set(e['booking_order_ids'])
            related=sorted((len(members & previous),vid) for vid,(lane,previous) in active.items()
                           if lane==e['demand_route'] and members & previous)
            if related:
                count,vid=related[-1]
                output.append(dict(time=e['t'],route=e['demand_route'],vehicle=e['vehicle_id'],previous=vid,common=count,planned=len(members)))
            active[e['vehicle_id']]=(e['demand_route'],members)
        elif e['kind']=='START_LOADING':
            active.pop(e['vehicle_id'])
    return output

def decomposition(run):
    tables=run/'tables';summary=read(run/'summary.json')['groups']
    config=read(run/'baseline/21d/world/config.json')
    native=next(lines(run/'baseline/21d/world/native.jsonl'))['native_evidence']
    engine_text=(run/'base_engine/freight_selection.py').read_text(encoding='utf-8')
    import ast
    solver={}
    for node in ast.walk(ast.parse(engine_text)):
        if (isinstance(node,ast.Assign) and len(node.targets)==1
                and isinstance(node.targets[0],ast.Attribute)
                and ast.unparse(node.targets[0]).startswith('solver.parameters.')):
            solver[node.targets[0].attr]=ast.literal_eval(node.value)
    save(run/'tables/effective-parameters.json',dict(
        source='baseline/21d/world/config.json, baseline native decision and base_engine/freight_selection.py',
        baseline_config_sha256=digest(run/'baseline/21d/world/config.json'),
        s1=native['thresholds'],cp_sat=solver,simulation={key:config[key] for key in
          ('scenario','dispatch_rule','tariff','truck_specs','target_fill','oldest_service_hours','minimum_contribution_cents',
           'trip_hu_search_limit','public_order_limit','reserved_transfer_bays_per_trip','resource_profile','horizon_seconds',
           'response_seconds','free_seconds','wait_cents_per_hour','near_start_min_orders','near_start_min_hus','near_start_age_seconds')},
        candidate_parameters={k:read(run/'frozen-config.json')[k] for k in
                              ('lookahead','b_trials','b_incoming_pool','b_outgoing_pool')},
        candidate_parameter_manifest='frozen-config.json'))
    traces=table(tables/'trip-crosswalk.csv')
    route_data={(r['group'],r['route']):r for r in table(tables/'route-analysis.csv')}
    by_model=Counter((r['group'],r['route'],r['model']) for r in traces)
    summary_rows=[];cases=[];overlaps={};search=[]
    for group in GROUPS:
        if group not in summary:continue
        matches=booking_overlap(run/'factorial/1'/group/'world/events.jsonl')
        overlaps[group]=len(matches)
        cases.extend(dict(group=group,**r) for r in matches)
        factor_log=run/'factorial/1'/group/'world/factor.jsonl'
        counts=Counter()
        if factor_log.exists():
            for event in lines(factor_log):
                if event['kind']=='A_COMPARE':
                    counts['comparisons']+=1
                    counts['screened']+=len(event['lower_candidates'])
                    counts['finalists']+=len(event['finalists'])
                elif event['kind']=='B_REPAIR':
                    counts['repairs']+=1
                    counts['proposals']+=event['generated']
                    counts['trials']+=len(event['attempts'])
                    counts['budget_hits']+=event['stop']=='BUDGET_EXHAUSTED'
        search.append(dict(group=group,**{k:counts[k] for k in ('comparisons','screened','finalists','repairs','proposals','trials','budget_hits')}))
        for route,quotes in config['tariff']['quotes_cents'].items():
            total=0
            for model,price in quotes.items():
                before=by_model['control',route,model];after=by_model[group,route,model]
                delta=(after-before)*price;total+=delta
                summary_rows.append(dict(group=group,route=route,component=model,baseline_trips=before,current_trips=after,price_cents=price,delta_cents=delta))
            base=route_data['control',route]; current=route_data[group,route]
            assert total==int(current['transport_cents'])-int(base['transport_cents'])
            change=int(current['wait_cents'])-int(base['wait_cents'])
            summary_rows.append(dict(group=group,route=route,component='车辆等待',baseline_trips='',current_trips='',price_cents='',delta_cents=change))
        assert sum(r['delta_cents'] for r in summary_rows if r['group']==group)==summary[group]['cost_cents']-summary['control']['cost_cents']
    write_table(tables/'route-model-cost-bridge.csv',summary_rows)
    write_table(tables/'search-work.csv',search)
    write_table(tables/'overlapping-bookings.csv',cases,['group','time','route','vehicle','previous','common','planned'])
    text=['# 车型、预约与订单变动的逐项核算','',
          '每线的运输费用差等于各车型车次增减数乘该线冻结报价，再加车辆等待费差，就能还原整线可核算费用差。所有线路相加已逐组对平结算账本。','',
          '| 组别 | 13.75 米及 17.5 米趟数 | 其余车型趟数 | 重叠叫车次数 | 运输费差（元） | 等待费差（元） |','|---|---:|---:|---:|---:|---:|']
    for group,r in summary.items():
        big=sum(r['models'].get(tag,0) for tag in ('13.75米','17.5米'))
        text.append(f"| {group} | {big} | {r['trips']-big} | {overlaps[group]} | {(r['transport_cents']-summary['control']['transport_cents'])/100:+,.2f} | {(r['waiting_cents']-summary['control']['waiting_cents'])/100:+,.2f} |")
    text+=['','重叠叫车按预约时刻统计。同线路新车的试装清单与尚未开装前车有共同订单，即记一次。一个预约与多辆前车重叠仍只记一次。','']
    for r in sorted([r for r in cases if r['group']=='control'],key=lambda x:-x['common'])[:2]:
        text.append(f"- 基线{r['route']}的 {r['vehicle']} 试装 {r['planned']} 票，与尚未开装的 {r['previous']} 共享 {r['common']} 票。")
    groups=[g for g in summary if g!='control']
    best=min(groups,key=lambda g:(summary[g]['cost_cents'],-summary[g]['volume_pct'])) if groups else None
    if best:
        text+=['',f'费用最低候选 {best} 的逐线路变化为','']
        for route in config['tariff']['quotes_cents']:
            actual=[r for r in summary_rows if r['group']==best and r['route']==route]
            breakdown=[f"{r['component']} {r['current_trips']-r['baseline_trips']:+d} 趟" for r in actual if r['component']!='车辆等待' and r['current_trips']!=r['baseline_trips']]
            text.append(f"- {route}车型趟数"+('变化为'+'、'.join(breakdown) if breakdown else '与基线一致')+f"，运输费与等待费合计变化 {sum(r['delta_cents'] for r in actual)/100:+,.2f} 元。")
        current_orders=table(run/'factorial/1'/best/'world/orders.csv')
        base_orders={r['id']:r for r in table(run/'baseline/21d/world/orders.csv')}
        by_members=defaultdict(set)
        for r in current_orders:by_members[r['trip_id']].add(r['id'])
        base_trips={r['trip_id']:r for r in table(run/'baseline/21d/world/trips.csv')}
        current_trips=table(run/'factorial/1'/best/'world/trips.csv')
        examples=[]
        for t in current_trips:
            ids=by_members[t['trip_id']]
            old,count=Counter(base_orders[i]['trip_id'] for i in ids).most_common(1)[0]
            bt=base_trips[old]
            differs=(t['vehicle_type']!=bt['vehicle_type'],int(t['start'])-int(t['arrived'])!=int(bt['start'])-int(bt['arrived']),set(json.loads(bt['orders_json']))!=ids)
            if any(differs):examples.append((differs,count,t['trip_id'],old,t,bt))
        for _,count,tid,old,t,bt in sorted(examples,key=lambda x:(x[0],x[1],x[2]),reverse=True)[:3]:
            wait=lambda r:(int(r['start'])-int(r['arrived']))/3600
            text.append(f"- {best} {t['route']}的 {tid}（{t['vehicle_type']}）与基线 {old}（{bt['vehicle_type']}）共有 {count} 票，两车到场至开装分别为 {wait(t):.2f} 和 {wait(bt):.2f} 小时。")
    swaps=table(tables/'swapped-orders.csv')
    if swaps:
        e=max(swaps,key=lambda r:int(r['extra_wait_vs_control_sec']))
        text+=['',f"换出票相对基线最大的等待增量出现在 {e['group']} 的 {e['order']}，被换出 {e['swap_count']} 次，最后在 {e['final_trip']} 发车，相对基线时间差 {int(e['extra_wait_vs_control_sec'])/3600:+.2f} 小时。此差值含后续调度影响。"]
    text+=['','## 候选数量与完整试装次数','','以下是第一次正式重复中的实际操作计数。A 的入围候选可复用试装缓存，因此入围数与实际几何求解次数口径不同。','',
           '| 组别 | A 比较次数 | A 报价候选数 | A 入围候选数 | B 触发次数 | B 生成组合数 | B 完整试装次数 | B 达到 8 次上限的次数 |','|---|---:|---:|---:|---:|---:|---:|---:|']
    for s in search:
        text.append('| '+' | '.join(str(v) for v in s.values())+' |')
    notes=run/'report/逐车费用解释.md';notes.write_text('\n'.join(text)+'\n',encoding='utf-8')
    return notes

if __name__=='__main__':
    run=Path(sys.argv[1]).resolve()
    print(decomposition(run))

