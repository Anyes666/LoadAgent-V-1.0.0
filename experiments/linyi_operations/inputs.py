"""Pin LY-WH-1.0, read the underlying enterprise exports and prepare fixed-policy branches."""
from collections import Counter
from copy import deepcopy
from math import prod
from experiments.linyi_mech.supply import fixed_world
from experiments.linyi_warehouse import oracle
from .archive import Run, ROOT, OLD, HERE, DESIGN, read, check, digest, dump, attest, v1
from . import frames, semantics, footprint, ceilings, income, packing

MECH=HERE.parent/'linyi_mech'
V21=HERE.parent/'linyi_v21'
BRANCHES=('old','trim','scaled','return','strict')


def switches(design=DESIGN):
    return [dict(id=i,name=name,branch=('strict' if i=='STRICT' else b),control=control,
                 factor=2 if i=='TIGHT' else 1, closeS=14400 if i in ('JOIN','FOUR') else 7200,
                 hetero=i in ('JOIN','FLEET'), mix=i in ('JOIN','MIX'), tier=i in ('JOIN','TIER'),
                 strict=i=='STRICT',review=2,clock=0,forms=True,precision=True)
            for i,name,control,b in design['arms']]


def intake_n(t):
    num=DESIGN['flow']['batch']
    def up(x,d):
        check(type(x) is int and x>0 and d>0,'piece or batch data')
        return (x+d-1)//d
    return max(up(t['pieces'],num['pieces']),up(t['weightG'],num['kg']*1000),
               up(t['declaredMm3'],num['m3']*10**9))


def version(ticket, variants, signal, branch):
    check(branch in BRANCHES, 'unknown geometry')
    hard=bool(ticket['flags']) or signal['stop']
    check(bool(ticket['flags'])==('LEGACY_RISK' in signal['signals']),'missing risk')
    out=dict(ticket,hard=hard,signals=signal['signals'],generic=signal['generic'],intakeN=intake_n(ticket),
             reentry=False,originalKind=ticket['kind'],initialReason=ticket['reason'])
    if hard or (branch=='strict' and signal['generic']):
        out.update(kind='HOLD',units=[],reason=ticket['reason'] or ('SIGNAL' if hard else 'GENERIC'))
    elif branch in ('return','strict') and variants['recheck']:
        check(ticket['reason']=='FORM_LIMIT' and ticket['route']=='FORM' and ticket['kind']=='HOLD'
              and not ticket['units'],'unexpected re-entry')
        out.update(reentry=True,kind='FORM',units=variants['recheck'],reason=None)
    else:
        out['units']=variants[branch if branch in ('old','trim') else 'scaled']
    check(out['kind']=='HOLD' if out['hard'] else True,'risk')
    check((out['kind']=='HOLD')==(not out['units'])==bool(out['reason']),'disposition')
    oracle._units(out)
    return out


def screened(cohort, variants, signals, branch, truck):
    rows=[version(b,variants[b['id']],signals[b['id']],branch) for b in cohort]
    out=[b for b in rows if b['units']]
    for b in out:
        check(packing.layout(b['units'],truck) is not None,'cannot fit entire order')
    counts=Counter(b['kind'] for b in rows)
    units=[u for b in out for u in b['units']]
    return rows,dict(kinds=counts,admit=len(out),reenter=sum(b['reentry'] for b in out),
                     hard=sum(b['hard'] for b in rows),generic=sum(b['generic'] for b in rows),
                     eligibleGeneric=sum(b['generic'] for b in out),
                     stopCounts=Counter(b['reason'] for b in rows if b['kind']=='HOLD'),
                     units=len(units),pieces=sum(b['pieces'] for b in out),
                     weightG=sum(b['weightG'] for b in out),declaredMm3=sum(b['declaredMm3'] for b in out),
                     tareG=sum(u['tareG'] for u in units),outerMm3=sum(prod(u['mm']) for u in units),
                     lengthMm=sum(u['mm'][0] for u in units),aboveNet=sum(
                         sum(u['tareG'] for u in b['units'])>b['weightG'] for b in out))


def bounds_summary(bills, fees, vehicles):
    private=ceilings.bounds(bills,fees,vehicles)
    # No small per-destination cells in the shared summaries.
    def reduce(x):
        if isinstance(x,list):
            return [reduce(v) for v in x]
        if isinstance(x,dict):
            return {k:reduce(v) for k,v in x.items() if k!='groups'}
        return x
    return reduce(private),private


def prepare(t):
    t.note("sealed cohort and independent legacy checks")
    _,prior,pm=t.legacy("input",["payload.json","fixture_profiles.json","money.json","roads.json","summary.json"])
    old_out,old_path,om=t.legacy("engine",["native.json","engine.json"])
    checked,_,vm=t.legacy("verify",["verification.json","summary.json"])
    for name,expected in DESIGN["cohort"].values():
        item=attest(v1.BASE/name/"manifest.json")
        check(item[-1]==expected,"legacy readback")
    check(om["parent_run"]==pm["run_id"] and read(checked/'verification.json')["versions"][-1]==om["run_id"],
          "wrong legacy chain")
    raw=read(prior/"payload.json")
    cohort=raw["tickets"]
    fees=read(prior/'money.json')
    old_data=read(old_path/om["native"]/"result.json")["BASE"]
    old_ticks=read(old_path/om['native']/"clock.json")['BASE']
    audit=oracle.verify(raw,raw["scenarios"][0],old_data,old_ticks)
    check(audit["status"]=='PASS' and audit['orders']==len(cohort)==1399 and audit["shipped"]==241
          and audit["trips"]==221 and len({b["id"] for b in cohort})==1399 and not raw['optimization']
          and len(fees)==1399 and raw["day"]==DESIGN["day"],"cohort")
    m=read(t.pin('fixed_world',MECH/'settings.json',pm['data_hash']['workbench_site']))
    nodes, vehicles, _=fixed_world(m)
    scope=read(t.pin('scope',V21/'scope.json',pm["data_hash"]["scope"]))
    for i, (rel,h) in enumerate(scope["files"].items()):
        t.pin("scope_"+str(i),ROOT/rel,h)
    source=ROOT/'artifacts/linyi_v21'/m['source']['parent_run']
    t.pin('fleet_catalog',source/'vehicles.json',pm['data_hash']['reference_vehicles'])
    t.pin('fleet_source',source/'manifest.json',pm['data_hash']['reference_manifest'])
    check(set(DESIGN['fleet']['pattern'])==vehicles.keys() and raw['params']['stopLanes']==nodes
          and len(DESIGN['fleet']['pattern'])==raw['params']['offers']==6 and
          all(raw['params']['truck'][k]==v for k,v in vehicles['9.6米'].items()),'fleet switch')
    t.note("independent enterprise amounts and name screening")
    money, detail=income.audit(t.pin,cohort,fees)
    screen, tags=semantics.audit(t.pin,cohort)
    check(money['f11']['n']==len(cohort) and len(tags)==len(cohort),'registration count')
    dump(t.private/'field_ledger.json',detail,True)
    dump(t.private/'signal_ledger.json',tags,True)
    dump(t.private/'fees.json',fees,True)
    dump(t.private/'roads.json',read(prior/'roads.json'),True)
    dump(t.out/'reconciliation.json',money)
    dump(t.out/'signals.json',screen)
    t.note("held-out gates, static geometry and weight at fixed contents")
    variants, static=frames.build(cohort,read(prior/'fixture_profiles.json'))
    dump(t.private/'frame_ledger.json',variants,True)
    dump(t.out/'frames.json',static)
    records={}
    geometry={}
    proof={}
    assessments={}
    bounds={}
    totals={}
    for b in ('prior',*BRANCHES):
        if b=='prior':
            rows=cohort
        else:
            rows,totals[b]=screened(cohort,variants,tags,b,vehicles["9.6米"])
            records[b]=rows
        geometry[b],proof[b]=footprint.review(rows)
        check(not geometry[b]['failedTickets'] and not geometry[b]['failedUnits'],'fixture issue on '+b)
        bounds[b],assessments[b]=bounds_summary(rows,fees,vehicles)
    prior_bounds=bounds['prior']['single_row_by_vehicle']['9.6米']
    check([prior_bounds[z]["minimum_vehicles"] for z in ("network","by_point","by_point_family")]==[87,97,138],
          'legacy necessary conditions')
    regular=lambda b:{x['id'] for x in records[b] if x['units']}
    check(regular('trim')==regular('old')==regular('scaled') and regular('old')<=regular('return')
          and regular('strict')<=regular('return'), 'cohort change')
    original_keys={u["id"] for u in cohort if u["units"]}
    check(regular('old')<=original_keys and len(regular('old'))+sum(
        x["hard"] and x["id"] in original_keys for x in records["old"])==len(original_keys),'old mask')
    dump(t.private/'unit_checks.json',proof,True)
    dump(t.private/'case_bounds.json',assessments,True)
    dump(t.out/'bounds.json',bounds)
    dump(t.out/'geometry.json',geometry)
    t.note("write operational inputs without prices or retrospective road times")
    data=dict(raw,version=DESIGN['version'],scenarios=switches(),variants=records,vehicles=vehicles,
              design={k:v for k,v in DESIGN.items() if k in ('flow','fleet','version')})
    dump(t.private/'payload.json',data,True)
    mapping={name:digest(t.private/(name+'.json')) for name in (
        'payload','case_bounds','fees','roads','field_ledger','signal_ledger','frame_ledger','unit_checks')}
    t.m.update(processed_ticket_count=len(cohort),lineage=pm["run_id"],native_receipt=om["run_id"])
    dump(t.out/'inputs.json',dict(hashes=mapping,baseline=audit,totals=totals,vehicles=vehicles,scenarios=switches(),
         candidatesOnly=True,sourceSha256=pm['data_hash'].get('money_f11'),
         baselineClock=digest(old_path/om["native"]/"clock.json"),baselineResult=digest(old_path/om["native"]/"result.json")))
    print('cohort and conditional candidates',len(cohort),{k:q['admit'] for k,q in totals.items()},flush=True)


if __name__=="__main__":
    files=['inputs.py','income.py','frames.py','frames.json','semantics.py','footprint.py','ceilings.py',
           'packing.py',OLD/'carriers.json',OLD/'oracle.py',OLD/'money.py',MECH/'supply.py',
           V21/'verify.py', V21/'resources.py']
    files+=[ROOT/'tests'/('test_linyi_operations_'+x+'.py') for x in
            ('income','frames','semantics','footprint','ceilings','packing')]
    with Run('inputs','inputs',files) as t:
        prepare(t)
