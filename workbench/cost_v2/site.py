"""Compile a frozen COST_V2 site configuration without rewriting imported plans."""
from collections import defaultdict
from datetime import datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path

from dispatch_inputs import explicit_flag

FILE=Path(__file__).resolve().parents[2]/'reference/cost_v2_site.json'
TRADE_DEMO_SHA256='e5834f0c2187101c6e04cb193d184d8399a25ea6a59b176e7beba578ff7c1b8f'
TRADE_DEMO_PROFILE='SHOWCASE-TRADE-2000-SIM'
TRADE_HANDLED_REQUIREMENTS=frozenset({'常规装载','可堆叠','禁止重压','易碎轻放','禁止倒置','不可倒置','重货底层'})

RULE_FIELDS=('易碎','允许堆叠','允许旋转','承压状态')
TEXT_FLAGS={
    '易碎': ('易碎轻放、禁止倒置','普通搬运'),
    '允许堆叠': ('允许堆叠','禁止堆叠'),
    '允许旋转': ('允许旋转','禁止旋转'),
    '承压状态': ('可承压','禁止承压'),
}


def available_profiles():
    profiles=[]
    for source in (FILE, FILE.with_name('cost_v2_dual_dock.json'), FILE.with_name('cost_v2_piece_calendar.json'),
                   FILE.with_name('cost_v2_piece_balanced.json'), FILE.with_name('cost_v2_trade_2000.json')):
        raw=source.read_bytes()
        profiles.append({**json.loads(raw.decode('utf-8-sig')),'sha256':sha256(raw).hexdigest()})
    profiles.append({'id':'LOADING-UNITS-V2-SIM','version':1,'label':'三类打包单元 · 六规格仿真','description':'正立、承压、2000kg叉车、一名共享辅助员；仿真人工60元/小时，按实际工序计费','input_contract':'loading-unit-plan-v2'})
    return profiles


def cargo_rules(row):
    tokens=set(row.get('requirements','').split('；'))
    result={}
    for field in RULE_FIELDS:
        value=row['raw'].get(field)
        if value not in (None,''):
            result[field]=explicit_flag(value,field)
            continue
        true_token,false_token=TEXT_FLAGS[field]
        present={t for t in (true_token,false_token) if t in tokens}
        if '合成演示属性' not in tokens or len(present)!=1:
            raise ValueError(f"{row['id']} 的{field}缺少明确仿真规则")
        result[field]=true_token in present
    # Preserve stricter source instructions when the native geometry model only
    # has a single rotation flag and cannot express forbidding inversion alone.
    if '易碎轻放、禁止倒置' in tokens:
        result['允许旋转']=False
    if not result['承压状态']:
        result['允许堆叠']=False
    return result


def build_site_config(plan, profile_id):
    if profile_id=='LOADING-UNITS-V2-SIM':return build_loading_unit_config(plan)
    from dispatch_config import preset
    from cost_input import SCENARIO

    profile=next((row for row in available_profiles() if row['id']==profile_id),None)
    if profile is None:
        raise ValueError('站点配置不存在')
    if plan.get('source_kind')!='SYNTHETIC_DEMO' or any(c.get('dimension_source')!='synthetic' for c in plan['cargo']):
        raise ValueError('该站点配置用于已登记的合成计划')
    trade_demo=profile['id']==TRADE_DEMO_PROFILE
    if trade_demo != (plan['sha256']==TRADE_DEMO_SHA256):
        raise ValueError('请为该工作簿选择对应的已登记站点配置')
    rows=plan['cargo']+plan['vehicles']
    days={datetime.fromisoformat(row['arrival']).date() for row in rows}
    if len(days)!=1:
        raise ValueError('单日站点配置要求订单与车辆属于同一仿真日')
    from cost_equipment import aisle_positions
    from dispatch_inputs import cargo_size

    aisle_positions(max(max(cargo_size(row)[0][:2]) for row in plan['cargo']))
    config=preset(plan,'COST_V2')
    cost=config['cost']
    end=datetime.combine(next(iter(days))+timedelta(days=1),time.min,
                         tzinfo=datetime.fromisoformat(cost['start_at']).tzinfo).isoformat()
    basis=f"{profile['id']}-v{profile['version']}"
    cost.update(evidence_ref=basis,horizon_end=end,
                readiness_rule='整票最后一件到场为就绪下限，实际就绪以收货与暂存完成为准')
    if trade_demo:
        # Explicit conservative operating assumptions for this synthetic file only.
        # Text constraints not represented by the packing contract stay in inventory.
        cost['handling_by_cargo']={r['id']:{'易碎':True,'允许堆叠':False,'允许旋转':False,'承压状态':False}
                                   for r in plan['cargo']}
        cost['manual_hold_orders']={r['order']:r['requirements'] for r in plan['cargo']
                                    if r['requirements'] not in TRADE_HANDLED_REQUIREMENTS}
    else:
        cost['handling_by_cargo']={r['id']:cargo_rules(r) for r in plan['cargo']}
    cost['site_profile']={**profile,'dataset_sha256':plan['sha256'],'source_cost_version':cost['profile']['version']}
    cost['profile']['limits'].update(profile['rolling_search'])
    quote=cost['profile']['trip_defaults_cents'][profile['trip_quote_class']]
    windows=[{'start':cost['start_at'],'end':end}]
    for terms in cost['vehicles'].values():
        terms.update(quote_cents=quote,quote_ref=basis+'/TRIP_RATE',payee='SIM-CARRIER',window_end=end)
    by_order=defaultdict(list)
    for row in plan['cargo']:
        by_order[row['order']].append(row)
    destinations=sorted({(r['lane'],r['province']) for r in plan['cargo']})
    if any(not lane or not province or province=='待确认省份' for lane,province in destinations):
        raise ValueError('站点配置要求明确专线及目的地省份')
    codes={pair:f'SIM-DEST-{n}' for n,pair in enumerate(destinations,1)}
    for oid,group in by_order.items():
        pairs={(r['lane'],r['province']) for r in group}
        if len(pairs)!=1:
            raise ValueError(f'订单 {oid} 的专线或目的地不一致')
        pair=next(iter(pairs))
        cost['orders'][oid].update(province_id=pair[1],destination_id=codes[pair],customer_id=codes[pair],
                                   deadline=end,fulfillment_evidence=basis+'/VIRTUAL_INSPECTION')
    policy=cost['pooling_policy']
    policy.update(valid_to=end,permission_version=basis)
    policy['scope']['scenario_ids']=[SCENARIO]
    policy['permission_source']['ref']=basis+'/VIRTUAL_DESTINATIONS'
    policy['destination_catalog'].update(version=basis,nodes=[
        {'destination_id':code,'province_id':pair[1],'local_template_rank':1} for pair,code in codes.items()])
    policy['route_template'].update(ordered_nodes=list(codes.values()),version=basis)
    ops=cost['operations']
    ops['resource_windows']={lane:windows for lane in ops['resource_windows']}
    ops['resource_profile']['evidence_ref']=basis
    for pool in ops['resource_profile']['pools']:
        pool['windows']=windows
    if docks:=profile.get('working_docks'):
        config['warehouse']['forklifts']=len(docks)+1
        resources=ops['resource_profile']
        resources['pools']=[{**pool,'id':f"{pool['id']}-D{dock}"}
                            for dock in docks for pool in resources['pools']]
        resources['requirements']={lane:[{**row,'pool_id':f"{row['pool_id']}-D{docks[0]}"}
                                         for row in rows] for lane,rows in resources['requirements'].items()}
        ops['working_docks']=docks
    return config


def build_loading_unit_config(plan):
    from dispatch_config import preset
    from dispatch_loading_units import VERSION,PROFILE_ID,profile_hash,PROFILES
    from copy import deepcopy
    if plan.get('contract')!=VERSION or not plan.get('can_run') or plan.get('packaging_snapshot',{}).get('sha256')!=profile_hash():
        raise ValueError('请导入通过校验的 loading-unit-plan-v2 模板')
    if plan['packaging_snapshot'].get('profiles')!=PROFILES:raise ValueError('冻结规格与本版本不一致')
    config=preset(plan,'COST_V2',_packaged=True);cost=config['cost'];basis=PROFILE_ID+'-v1'
    end=max(str(c['raw']['截止时间']) for c in plan['cargo']);end=datetime.fromisoformat(end)
    if end.tzinfo is None:end=end.replace(tzinfo=datetime.fromisoformat(cost['start_at']).tzinfo)
    end=end.isoformat();cost.update(horizon_end=end,evidence_ref=basis,loading_unit_assumptions_confirmed=True,
        loading_unit_snapshot=deepcopy(plan['packaging_snapshot']),readiness_rule='整单全部单元到场并暂存完成；一单多单元整单同车',
        site_profile={'id':PROFILE_ID,'version':1,'input_contract':VERSION,'dataset_sha256':plan['sha256'],'profile_hash':profile_hash(),'staging_layout':'three-access-aisles-v1','lateral_balance':True})
    cost['profile']['limits'].update(orders=6,vehicles=3,seconds=5)
    cost['pooling_policy'].update(valid_to=end,permission_version=basis)
    cost['pooling_policy']['permission_source']['ref']=basis
    windows=[{'start':cost['start_at'],'end':end}]
    by_order={}
    for row in plan['cargo']:by_order.setdefault(row['order'],[]).append(row)
    dests=sorted({(c['lane'],c['province']) for c in plan['cargo']});codes={pair:f'UNIT-DEST-{n}' for n,pair in enumerate(dests,1)}
    for oid,rows in by_order.items():
        c=rows[0];deadline=datetime.fromisoformat(str(c['raw']['截止时间']))
        if deadline.tzinfo is None:deadline=deadline.replace(tzinfo=datetime.fromisoformat(cost['start_at']).tzinfo)
        code=codes[c['lane'],c['province']]
        cost['orders'][oid].update(destination_id=code,customer_id=code,province_id=c['province'],deadline=deadline.isoformat(),unload_seq=int(c['raw']['卸货顺序']),fulfillment_evidence=basis)
    policy=cost['pooling_policy']
    policy['destination_catalog'].update(version=basis,nodes=[{'destination_id':code,'province_id':pair[1],'local_template_rank':1} for pair,code in codes.items()])
    policy['route_template'].update(ordered_nodes=list(codes.values()),version=basis)
    for v in cost['vehicles'].values():v.update(window_end=end,quote_ref=basis+'/SIM-REGIONAL')
    ops=cost['operations'];ops['resource_windows']={lane:deepcopy(windows) for lane in ops['resource_windows']}
    # Human assistance is reserved by the explicit shared calendar, once only.
    ops['resource_profile']['pools']=[{'id':'HANDLER','kind':'EQUIPMENT','capacity':1,'windows':deepcopy(windows)}]
    ops['resource_profile']['requirements']={lane:[{'pool_id':'HANDLER','units':1,'release_at':'VEHICLE_DEPARTED'}] for lane in ops['resource_windows']}
    ops['manual_assist']={'mode':'SIMULATION','capacity':1,'unit_review_seconds':10,'securing_seconds':60,'rate_cents_per_hour':6000,'cost_scope':'ACTIVE_REVIEW_AND_SECURING_ONLY','forklift_max_kg':2000}
    return config
