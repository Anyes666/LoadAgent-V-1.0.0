"""Reconcile the frozen case and reproduce the declaration-to-branch transformations."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from decimal import Decimal
import json
import openpyxl
from experiments.linyi_warehouse.batch import FIT,FIT_PIN
from experiments.linyi_operations.semantics import _source,_read_names
from experiments.linyi_operations import income,archive as old
from . import history,cargo,clues,unit_check
from .archive import Run,ROOT,WH,OPS,DESIGN,REV,canonical,read,check,digest,dump


def panels():
    return [dict(id=k,name=title,control=ref,branch=b,closeS=h*3600,mix=m,factor=f,panel=g)
            for k,title,ref,b,h,m,f,g in DESIGN['scenarios']]


def legacy_native(t):
    a,_,_=t.previous('audit',['receipt.json','summaries.json','RETURN.json'])
    receipt=read(a/'receipt.json')
    prev=receipt['panels'][0]
    pub,private,m=old.parent(prev['run'],'native')
    check(digest(pub/'manifest.json')==prev['sha256'] and m['group']=='A'
          and m['input_run']==DESIGN['parents']['inputs'][0],'comparison source')
    outputs=m['native']
    t._track((pub,private,m),[outputs+'/result.json',outputs+'/clock.json'])
    return [read(private/outputs/(k+'.json'))['RETURN'] for k in ['result','clock']]


def recheck(t,bills):
    index={b['id']:b for b in bills}
    fit=read(t.pin('history_fit',FIT/'manifest.json',FIT_PIN,'LY-CARGO-FIT-1.2'))
    source=t.pin('declarations',ROOT.parent/fit['private_output']/'tickets.jsonl',
                 fit['private_hashes']['tickets.jsonl'],'historical name intervals')
    records=[json.loads(line) for line in source.read_text(encoding='utf8').splitlines()]
    fit_by_id={r['ticket']:r for r in records}
    check(1399==len(bills)==len(index)==len(records) and fit_by_id.keys()==index.keys()
          and fit['clock_estimate_seed']==DESIGN['seed'],'reference counts')
    src,refs=_source(t.pin,index)
    names=_read_names(src,refs)
    by_row={r['row']:r['ticket'] for r in refs.values()}
    with closing(openpyxl.load_workbook(src,read_only=True,data_only=True)) as book:
        rows=book.worksheets[0].iter_rows(min_row=1,max_row=max(by_row),min_col=10,max_col=16,values_only=True)
        check(next(rows)==('货物名称','件数','重量','体积',None,None,None),'source schema')
        seen=set()
        for j,row in enumerate(rows,2):
            if j not in by_row:
                continue
            k=by_row[j];b=index[k];r=fit_by_id[k]
            seen.add(k)
            mark=datetime.fromisoformat(r['estimated_times'][0])
            at=(mark-datetime.fromisoformat(DESIGN['day'])).total_seconds()
            check(b['scans'][0]==at and r['scan_estimate']==r['estimated_times'][0]
                  and r['source']=='F11' and r['stop']==b['stop'] and r['lane']==b['lane'],'record lineage')
            check(names[k]==row[0] and row[1]==b['pieces']==r['pieces']
                  and Decimal(str(row[2]))*1000==b['weightG']==r['weight_g']
                  and Decimal(str(row[3]))*10**9==b['declaredMm3']==r['declared_mm3']
                  and row[4:]==(None,None,None),'raw quantities or extra fields')
        check(seen==index.keys(),'rows missing')
    return fit_by_id,clues.inspect_names(names,bills)


def snapshot(t):
    t.note('sealed legacy results and day')
    old_pub,old_dir,_=t.previous('inputs',['payload.json','fees.json','roads.json','reconciliation.json'])
    t.previous('handover')
    t.previous('recount')
    prior,ticks=legacy_native(t)
    check(len(prior['orders'])==1399 and len(prior['trips'])==234 and len(ticks)>0
          and sum(r['exit'] is not None for r in prior['orders'])==248 and not prior['release'],'legacy cohort')
    old_data=read(old_dir/'payload.json')
    cohort=old_data['variants']['return']
    truck=old_data['vehicles'][DESIGN['warehouse']['vehicle']]
    tickets=old_data['tickets']
    fees=read(old_dir/'fees.json')
    check(old_data['day']==DESIGN['day'] and old_data['version']=='LY-OPS-1.0' and len(tickets)==1399 and
          all(not old_data[k] for k in ('optimization','production','realRelease')),'old data scope')
    check([b['id'] for b in cohort]==[b['id'] for b in tickets]==[r['id'] for r in prior['orders']] and
          set(fees)=={b['id'] for b in cohort},'frozen order')
    t.note('independent F11, F09 and F10 reconciliation')
    original,(public,tags)=recheck(t,cohort)
    money,_=income.audit(t.pin,tickets,fees)
    check(money==read(
        old_pub/'reconciliation.json'),'legacy amounts')
    hist,mapping=history.audit(t.pin,cohort)
    check([hist['vehicles']['prior']['fee_fen'][k] for k in ('min','median','max')]==[120000,730000,1350000],
          'historical price envelope')
    items={}
    for b in cohort:
        k=b['id']
        r=original[k]
        origin=mapping['tickets'][k]['same_origin']
        check(r['same_department']==origin and all(type(fees[k][col]) is int and fees[k][col]>=0
              for col in ('freightFen','netFreightFen')),'side assignment or eligible money')
        items[k]=dict(tags[k],ref=r['history']['status'],oldKind=b['kind'],oldReason=b['reason'],
                      oldSignals=b['signals'],oldRoute=b['route'],oldHint=b['hint'],
                      side='A' if origin else 'B',fees=fees[k])
    subset={k for k,v in items.items() if v['oldReason']=='UNRESOLVED'}
    check(len(subset)==public['unresolved']==817 and sum(i['side']=='A' for i in items.values())==829
          and sum(items[k]['side']=='A' for k in subset)==477,'groups')
    dump(t.private/'origin.json',mapping,True)
    dump(t.private/'keys.json',items,True)
    dump(t.private/'roads.json',read(old_dir/'roads.json'),True)
    dump(t.out/'historical.json',hist)
    dump(t.out/'clues.json',public)
    dump(t.out/'income.json',money)
    t.note('fixed cargo conditions and nominal whole-ticket screen')
    branches={};summaries={};profiles={}
    for branch in cargo.BRANCHES:
        records=[];meta={}
        for b in cohort:
            k=b['id'];info=items[k]
            row,profile=cargo.version(b,info,info['ref'],info['side'],branch,truck)
            unit_check.check_bill(row,truck,DESIGN['carrier'])
            records.append(row)
            if profile is not None:
                meta[k]=profile
            check(not row['units'] or (not row['hard'] and not b['hard'] and not info['redFlags'] and
                 (not row['generic'] or (k in subset and branch=='generic'))),'admission boundary')
        branches[branch]=records;profiles[branch]=meta
        sample=[b for b in records if b['id'] in subset]
        all_summary=cargo.tally(records); target=cargo.tally(sample)
        check(all_summary['total']==dict(n=1399,pieces=21450,weightG=741422000,declaredMm3=1986890000000)
              and target['total']==dict(n=817,pieces=12867,weightG=400365000,declaredMm3=1114120000000),
              'declared totals')
        summaries[branch]=dict(full=all_summary,unresolved=target,sourceTotals={
            side:dict(n=len(pool),admit=sum(bool(b['units']) for b in pool),
            freightFen=sum(fees[b['id']]['freightFen'] for b in pool),
            netFreightFen=sum(fees[b['id']]['netFreightFen'] for b in pool))
            for side in ('A','B') for pool in [[b for b in records if b['side']==side]]})
    dump(t.private/'profiles.json',profiles,True)
    legacy=dict(old_data,variants={'return':cohort},
                scenarios=[s for s in old_data['scenarios'] if s['id']=='RETURN'])
    check(len(legacy['scenarios'])==1,'legacy specification')
    engine=dict(version=REV,scenarios=panels(),day=DESIGN['day'],legacy=legacy,params=old_data['params'],
                warehouse=DESIGN['warehouse'],flow=old_data['design']['flow'],vehicle=truck,
                variants=branches,production=False,optimization=False,realRelease=False)
    dump(t.private/'inputs.json',engine,True)
    dump(t.out/'summary.json',dict(version=REV,cases=panels(),sample=817,cohort=len(items),rawColumnsEmpty='N:P',
                registrationEvidence=dict(source='F11',rowMatched=1399,scanMeasured=0,articleMeasured=0),
                legacy=dict(shipped=248,trips=234,ledger=canonical(prior),clock=canonical(ticks)),
                history=Counter(items[k]['ref'] for k in sorted(subset)),branches=summaries))
    t.m.update(inputIdentity=canonical(engine),parent_run=DESIGN['parents']['inputs'][0],
               data_note='Conditional load profiles. No cost, transport outcome or release result in native payload.')
    t.note('inputs checked')


def main():
    deps=['inputs.py','clues.py','history.py','cargo.py','strip.py','unit_check.py',OPS/'semantics.py',OPS/'income.py',
          WH/'road.py',WH/'money.py']
    with Run('inputs','inputs',deps) as t:
        snapshot(t)


if __name__=='__main__':
    main()
