"""Produce a new controlled folder from the certified, corrected panels and re-verify the precise entry."""
from shutil import copyfile
import sys
from experiments.linyi_warehouse import ple
from .archive import (Run,ROOT,WH,HERE,read,dump,attest,digest,walk,check,parent)
from . import browser,preview,exports


def main(evidence,screens):
    files=[*preview.files(),'handover.py','handbook.md','browser.py','exports.py','box_cycles.py','native.py',
           WH/'ple.py',ROOT/'experiments/linyi_automation/browser_check.py']
    with Run('handover','handover '+evidence+' '+screens,files,dict(correction='C1',controlled=True)) as t:
        ep,_,em=t.source(evidence,'evidence',['certificate.json','effects.json','metrics.json','snapshots.json'])
        check(all(q['replacement']['status']=='PASS' for q in read(ep/'effects.json').values()),'withdrawn operations')
        _,_,_m=t.source(em['limits'],'limits',['limits.json'])
        vp,vc,vm=t.source(em['verified'],'verify',['checks.json','receipt.json','cycles.json'])
        receipt=read(vp/'receipt.json')
        check(receipt['correction']=='C1' and vm['panels']==em['panels'],'C1 engine')
        ip,iv,im=t.source(em['inputs_run'],'inputs',['profiles.json','summary.json'])
        check(im['run_id']==vm['input_run']==_m['inputs_run'] and read(ip/'summary.json')['registrationEvidence']['rowMatched']==1399,
              'sample identity')
        sp,_,bm=t.source(screens,'browser',['browser.json'])
        bp,sb,pm=t.source(bm['preview'],'preview',['replay.json','build.json','site/'+preview.NAME])
        check(pm['review']==em['review'] and bm['status']=='SUCCESS' and read(sp/'browser.json')['status']=='PASS',
              'tested preview')
        t.m.update(evidence=evidence,browser=screens,preview=bm['preview'],limits=em['limits'],correction='C1')
        out=t.private/'交付'
        v,rp,dp,_=preview.build(t,em['diagnosed'],out)
        check(digest(out/preview.NAME)==digest(sb/'site'/preview.NAME)==read(sp/'browser.json')['file']
             and read(bp/'replay.json')==read(t.out/'replay.json') and read(bp/'build.json')==read(out/'build.json'),
             'reproducible bundle')
        book=read(v/'study.json')
        check(book['receipt']==receipt and not read(rp/'result.json')['boundary']['release'],'no production')
        t.note('compare both embedded PLE sources and original inputs')
        models={}
        for name,expected in zip(em['panels'],receipt['panels'],strict=True):
            _,_,m=parent(name,'native')
            _,priv,m=t.source(name,'native',[m['model'],'cycles.json','engine.json'])
            check(m['correction']=='C1' and attest(name)['sha256']==expected['sha256'],'withdrawn or drifted panel')
            target=out/'AnyLogic'/m['group']/'LinyiWarehouseDES.alp'
            target.parent.mkdir(parents=True,exist_ok=False)
            copyfile(priv/m['model'],target)
            check(digest(target)==m['model_sha256'] and ple._embedded(target)==(m['embedded_sha256'],m['scenarios']),
                  'editable model')
            models[m['group']]=dict(name=name,scenarios=m['scenarios'],sha256=digest(target),
                                     embedded_sha256=m['embedded_sha256'])
        t.note('export the controlled ticket, position, carton, hire and capacity ledgers')
        reviews={k:read(v/(k+'.json')) for k in book['arms']}
        purchases={k:read(dp/(k+'.json')) for k in book['arms']}
        logs=exports.generate(out,book,read(iv/'profiles.json'),read(vc/'cycles.json'),reviews,purchases)
        copyfile(HERE/'handbook.md',out/'使用说明.md')
        dump(t.out/'exports.json',dict(models=models,ledgers=logs,release=False))
        t.note('open the final protected HTML and validate interaction, mobility, price, CSV and invalid bytes')
        checks=browser.verify(out/preview.NAME,t.private/'browser',book)
        dump(t.out/'browser.json',checks)
        check(checks['status']=='PASS' and not checks['errors'] and not checks['warnings']
              and not checks['network'] and checks['badChecksum']=='REJECTED'
              and checks['file']==digest(out/preview.NAME),'delivery workflow')
        mapping=walk(out)
        check(len(mapping)==len(logs)+6 and all('.log' not in p and 'test' not in p for p in mapping),
              'scope of delivery')
        for rel,h in mapping.items():
            check(digest(out/rel)==h,'readback')
        dump(out/'校验清单.json',dict(inventory=mapping,certifiesCargoSafety=False,realDispatch=False,
              run=t.m['run_id'],inputs=t.m['input_run'],verified=em['verified'],review=em['review'],diagnostics=em['diagnosed'],
              controls=receipt['correction'],evidence=evidence,optimization=False,provenance='Private research, derived records'))
        t.m.update(delivery='交付',deliveryHashes=walk(out))
        t.note('controlled delivery and final browser verification complete')


if __name__=='__main__':
    main(*sys.argv[1:])
