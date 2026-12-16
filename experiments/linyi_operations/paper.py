"""Rebuild the aggregate paper only, with frozen parents. Never runs a simulation."""
import re
import shutil
import sys
from .archive import HERE,ROOT,Run,check,read,attest_run,dump,parent,digest
from . import figures,tables,reader
from .relaxation import summary_bound

TITLE='临沂零担仓运校准与经营可行性检验'
# The narrative contains historical fixed-cohort numbers. Do not reuse it for a different run.
PINS={'handover':'1e83f7360183586ce3ad86a4f458aaa07955acf6e7aebc7cf33732be53585be0',
      'audit':'37be5b60df2aeece32862be8e3cf9e61990b765d82ca8a7af3a1ff54e5dc291d',
      'readback':'90e7bc358e00ad5199e7e178e684497d468997fc03a66d8113dcec3df6a794ce'}
USED=('RETURN','GUARD','TIGHT')


def publish(destination,app,audit,priv,inbox,diag):
    target=destination/'publication'
    target.mkdir(parents=True,exist_ok=False)
    folder=target/'tables'
    folder.mkdir()
    copies=sorted((app/'tables').glob('*.csv'))
    check(len(copies)==6 and [f.name[:2] for f in copies]==[f'{n:02}' for n in range(1,7)],'aggregate allowlist')
    for f in copies:
        shutil.copyfile(f,folder/f.name)
    ss=read(audit/'summaries.json')
    checks=read(audit/'checks.json')
    paired=read(audit/'matched.json')
    resources=read(audit/'resources.json')
    detail={k:read(priv/(k+'.json')) for k in USED}
    data=read(inbox/'payload.json')
    proof=read(audit/'receipt.json')
    check(proof['controlExact'] and proof['cross']['sameCohort']==list(tables.CARS)
          and proof['gates']['dispatch']=='BLOCKED' and proof['gates']['optimization']=='NOT_RUN',
          'analysis scope')
    ext=summary_bound(data,detail['RETURN'],ss['RETURN'])
    dump(destination/'floor.json',ext)
    d=read(diag/'diagnostics.json')
    figures.make(target/'figures',folder,ss,detail,checks,d,data["variants"]["return"],resources["RETURN"]["fullOperations"])
    values=tables.placeholders(ss,d,paired,checks,resources,data,ext,folder)
    template=(HERE/'study.md').read_text(encoding='utf8')
    check(sorted(re.findall(r'\[\[(\w+)\]\]',template))==sorted(values),'template keys')
    text=re.sub(r'\[\[(\w+)\]\]',lambda m:values[m[1]],template)
    check(text.strip().startswith('# '+TITLE) and not any(
           bad in text for bad in ('[[',']]', '�','\\Users','file:///')),'text integrity')
    for f in re.findall(r'\]\(([^)]+)\)',text):
        check((target/f).is_file() and (target/f).resolve().is_relative_to(target.resolve()),'report path')
    md=target/(TITLE+'.md')
    html=target/(TITLE+'.html')
    md.write_text(text,encoding='utf8',newline='\n')
    html.write_text(reader.html(text,target),encoding='utf8',newline='\n')
    check(len(list(target.rglob('*.svg')))==6 and len(list(target.rglob('*.csv')))==8,'publication extent')
    return html


def main(name):
    deps=['paper.py','relaxation.py','study.md','study.css','reader.py','tables.py','figures.py','export.py',
          ROOT/'experiments/linyi_automation/browser_check.py',ROOT/'tests/test_linyi_operations_relaxation.py']
    with Run('paper','paper '+name,deps,dict(scope='Local, aggregate tables. No new dispatch.',pins=PINS)) as t:
        t.note('attest pinned parents')
        app,_,meta=parent(name,'handover')
        identities={}
        for typ,rid in [('handover',name),('audit',meta['audit']),('readback',meta['readback']),
                        ('inputs',meta['bundle_inputs'])]:
            identities[typ]=attest_run(rid)
            check(typ not in PINS or identities[typ]['sha256']==PINS[typ],'narrative pin '+typ)
        t.source(name,'handover',['tables/'+x.name for x in sorted((app/'tables').glob('*.csv'))]
                  +['delivery.json','browser.json'])
        audit,priv,info=t.source(meta['audit'],'audit',
            ['receipt.json','summaries.json','checks.json','resources.json','matched.json','scope.json',
             *(k+'.json' for k in USED)])
        inp,inbox,im=t.source(meta['bundle_inputs'],'inputs',
            ['payload.json','reconciliation.json','geometry.json','signals.json','bounds.json','inputs.json'])
        diag,_,rm=t.source(meta['readback'],'readback',['diagnostics.json','remeasure.json'])
        check(info['input_run']==rm['input_run']==im['run_id'] and rm['audit_run']==info['run_id'],'branch')
        check(read(app/'browser.json')['status']=='PASS','app test')
        identities['panels']=[attest_run(k) for k in meta['panels']]
        check(identities['panels']==read(audit/'receipt.json')['panels'],'panel hashes')
        dump(t.out/'identity.json',identities)
        t.m.update(handover=name,audit=info['run_id'],readback=rm['run_id'],input_run=im['run_id'])
        t.note('generate paper and permissive floor-space bounds')
        html=publish(t.out,app,audit,priv,inbox,diag)
        t.note('inspect rendered pages at five sizes in local Chrome')
        review=reader.inspect(html,t.out/'editor')
        dump(t.out/'layout.json',review)
        reader.validate(review)
        t.note('confirmed article links, tables, graphics and layout')
        print('md',digest(html.with_suffix('.md')),'html',digest(html),flush=True)


if __name__=='__main__':
    check(len(sys.argv)==2,'expected pinned handover name')
    main(sys.argv[1])
