"""Attest two real native PLE panels and materialize simulation-only ledgers."""
import sys
from experiments.linyi_warehouse import ple
from . import checks, ledger, native, utilization, gates as verdict
from .archive import (Run, HERE, ROOT, BUNDLE, OLD, DESIGN, CONTRACT, attest_run, digest,
                      check, parent, read, dump, canonical, v1)


def freeze(t,inputs):
    protocol=read(t.pin('study protocol',BUNDLE/'inputs/frozen.json',native.LOCK))
    fixed=protocol['datasets'][-1]
    proof=attest_run(inputs)
    pub,ctl,meta=t.source(inputs,'inputs',[
        'payload.json','fees.json','roads.json','bounds.json','reconciliation.json','signals.json',
        'geometry.json','frames.json','inputs.json','field_ledger.json','frame_ledger.json',
        'signal_ledger.json','case_bounds.json','unit_checks.json'])
    check(protocol['design']==digest(CONTRACT) and protocol['contract']==digest(HERE/'contract.md')
          and fixed['source']==inputs and fixed['sha256']==proof['sha256'] and fixed['pinned']==meta['data_hash']
          and protocol['pilot_inputs']==native.PIN==digest(ctl/'payload.json'),'pre-run identities')
    check(protocol['datasets'][0]['sha256']==meta['data_hash']['sem_f11']==meta['data_hash']['inc_F11'],
          'enterprise identities')
    data=read(ctl/'payload.json')
    _,legacy,bind=t.legacy('input',['payload.json','money.json','roads.json','config.json'])
    old=read(legacy/'payload.json')
    check(data['tickets']==old['tickets'] and data['params']==old['params']
          and data['params']['deadlineS']==48*3600 and data['day']==old['day']==DESIGN['day']
          and not any(data[k] for k in ['realRelease','optimization','production'])
          and not {'fees','roads','money'} & data.keys(),'old measurement or scope changed')
    check(read(ctl/'fees.json')==read(legacy/'money.json') and read(ctl/'roads.json')==read(legacy/'roads.json'),
          'cost or road lookup changed')
    check(read(OLD/'scenario.json')==read(v1.BASE/bind['run_id']/'config.json'),'legacy assumption identity')
    return protocol,proof,pub,ctl,data


def replay(t,inputs,name,group,data):
    manifest=attest_run(name)
    _,_,root=parent(name,'native')
    path=root['native']
    pub,private,info=t.source(name,'native',['engine.json','panel.json','Hub.generated.txt',root['model'],
              *[path+'/'+f for f in ('complete.txt','engine.json','result.json','clock.json')]])
    check(info['input_run']==inputs and info['group']==group and info['elapsedSeconds']<360
          and info['environment']['edition']=='AnyLogic Personal Learning Edition'
          and info['environment']['version'].startswith('8.9.10.'),'native panel identity')
    check(all(digest(ROOT/f)==h for f,h in info['source_hashes'].items())
          and native.compile_source()==(pub/'Hub.generated.txt').read_text(encoding='utf8'),'compiled code')
    scope=native.subset(data,group)
    embedded=native.identity(scope)
    check(ple._embedded(private/info['model'])==embedded==(info['embedded_sha256'],info['scenarios'])
          and digest(private/info['model'])==info['model_sha256'],'model/embedded scenario')
    folder=private/path
    ple._verify(folder,*embedded)
    check(read(folder/'engine.json')==read(pub/'engine.json'),'engine copy')
    results,clock=(read(folder/f) for f in ('result.json','clock.json'))
    check(list(results)==list(clock)==embedded[1],'scenario loss')
    if 'BASE' in results:
        _,_,m=v1.parent(DESIGN['cohort']['engine'][0])
        files=[m['native']+'/'+s+'.json' for s in ('result','clock')]
        _,ctl,_=t.legacy('engine',files)
        for actual,f in zip((results,clock),files,strict=True):
            check(canonical(actual['BASE'])==canonical(read(ctl/f)['BASE']),'control changed')
    return manifest,results,clock


def process(t,inputs,a,b):
    t.note('recheck sources, panel model, engine, clock and receipt hashes')
    protocol,ip,pub,private,data=freeze(t,inputs)
    panels=[]
    runs={}
    clocks={}
    for group,name in zip('AB',(a,b),strict=True):
        item,recs,ticks=replay(t,inputs,name,group,data)
        panels.append(item)
        runs.update(recs)
        clocks.update(ticks)
    check(list(runs)==[x[0] for x in DESIGN['arms']] and len(runs)==12,'incomplete study')
    inputs_meta=read(pub/'inputs.json')
    price=read(private/'fees.json')
    road=read(private/'roads.json')
    cfg=read(OLD/'scenario.json')
    validation={}
    scoped={}
    summaries={}
    costs={}
    pairs={}
    details={}
    for sc in data['scenarios']:
        key=sc['id']
        result=runs[key]
        t.note('check clock, custody, locks, workcells, shipment, gates and charges '+key)
        check(result['release'] is False and result['id']==key,'executable trip')
        v=validation[key]=checks.inspect(data,sc,result,clocks[key])
        u=costs[key]=utilization.summarize(data,sc,result)
        x,items=ledger.operating(data,sc,result,price,road,cfg['downstream'])
        check(v['status']=='PASS' and v['orders']==x['n']==1399 and v['shipped']==x['shipped']
              and x['lastOperation']==u['fullOperations']['toS'] and x['trips']==v['trips']
              and x['units']==v['units'] and x['shipped']+x['uncredited']==1399,'aggregate totals')
        if key!='BASE':
            expected=inputs_meta['totals'][sc['branch']]
            check(expected['reenter']==x['reentry'] and expected['admit']==v['shipped'] and x['uncredited']==x['transferred']
                  and expected['hard']==x['heldRisk'] and expected['weightG']==x['measures']['netG']
                  and expected['tareG']==x['measures']['tareG'] and expected['aboveNet']==x['aboveNet']
                  and expected['declaredMm3']==x['measures']['declaredMm3'] and
                  expected['outerMm3']+x['measures']['mountMm3']==x['measures']['outerMm3'],'independent weights')
            for zone,area in items['zones'].items():
                metrics=v['intake']['zones'][zone]
                check(area['peak']==[metrics[k] for k in ('peakMm3','peakG','peakOrders')],'independent occupancy')
            check(v['admission']['waitSumS']==x['allStages']['reservation']['sum'],'independent admission wait')
        scoped[key]=verdict.gate_per_arm(data,sc,result,x,v,items['orders'])
        summaries[key]=x
        details[key]=items
        if sc['control']:
            comp=ledger.match(details[sc['control']],items)
            for label in ('A','S'):
                ch=comp[label]
                check(ch['gained']-ch['lost']+ch['added']-ch['removed']==x['deadline'][label]['onTime']-
                      summaries[sc['control']]['deadline'][label]['onTime'],'paired counts')
            pairs[key]=dict(control=sc['control'],**comp)
        dump(t.private/(key+'.json'),items,True)
    cross=checks.cross(runs)
    gates=verdict.report(protocol,scoped)
    dump(t.out/'scope.json',scoped)
    # Gate states concern measurement and internal invariants, not operational success.
    gates.update(historicalExternalValidity='NOT_VERIFIED',measuredPhysicalSafety='NOT_VERIFIED',
                 observedVehicleMargin='NOT_VERIFIED',realCustomerDelivery='NOT_VERIFIED',
                 simulationAllMeetIncomeFloor='FAIL' if all(x['commercial']['grossZeroQuoteCount']<x['trips']
                       for x in summaries.values()) else 'REVIEW',
                 simulationAllOnTime='FAIL' if all(x['deadline']['S']['onTime']<x['n'] for x in summaries.values())
                       else 'REVIEW',dispatch='BLOCKED',optimization='NOT_RUN')
    elapsed=sum(x['seconds'] for x in panels)
    check(elapsed<protocol['time_budget_seconds'],'engine time budget')
    report=dict(inputs=ip,panels=panels,seconds=elapsed,controlExact=True,cross=cross,gates=gates,
                totals={k:sum(v[k] for v in validation.values()) for k in
                        ('orders','shipped','trips','units','ops','locks','clock_ticks')})
    dump(t.out/'receipt.json',report)
    dump(t.out/'checks.json',validation)
    dump(t.out/'summaries.json',summaries)
    dump(t.out/'resources.json',costs)
    dump(t.out/'matched.json',pairs)
    t.note('12 clocks and ledgers checked')


if __name__=='__main__':
    inputs,a,b=sys.argv[1:]
    deps=['audit.py','gates.py','ledger.py','checks.py','native.py','Hub.java.txt','utilization.py',
          'admission.py','intake_audit.py','calendar_audit.py','packing.py',
          OLD/'oracle.py',OLD/'scenario.json',OLD/'ple.py',OLD/'Ple.java.txt',OLD/'Hub.java.txt',ple.SHELL]
    deps.extend(ROOT.glob('tests/test_linyi_operations_*.py'))
    with Run('audit','audit '+' '.join([inputs,a,b]),deps,dict(source=inputs,A=a,B=b)) as t:
        t.m.update(input_run=inputs,panels=[a,b])
        process(t,inputs,a,b)
