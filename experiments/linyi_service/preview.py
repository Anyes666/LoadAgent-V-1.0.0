"""Offline asset build and comparison, in new controlled folders only."""
import subprocess
import sys
from .archive import Run,ROOT,UI,DESIGN,read,dump,digest,attest,check,parent

NAME='临沂承运与结算.html'


def files():
    rig=UI.parent/'linyiOperations/rig'
    return ['preview.py','bundle.mjs','crosscheck.mjs',ROOT/'tsconfig.json',ROOT/'package.json',ROOT/'package-lock.json',
       *(p for p in UI.rglob('*') if p.is_file() and p.suffix in ('.ts','.tsx','.css')),
       *[rig/k for k in ('Cargo.tsx','Truck.tsx','Solids.tsx','geometry.ts')]]


def build(t,diagnose,out):
    t.note('controlled source files and study')
    _,_,m=parent(diagnose,'diagnose')
    detail=[s[0]+'.json' for s in DESIGN['scenarios'][1:]]
    root,dp,_=t.source(diagnose,'diagnose',['recount.json','purchase.json',*detail])
    rp,v,m=t.source(m['review'],'review',['study.json','summary.json','result.json',*detail])
    check(read(root/'recount.json')['verifiedReview']==attest(m['run_id']),'review lineage')
    t.m.update(diagnosed=diagnose,review=m['run_id'],input_run=m['input_run'],panels=m['panels'],
               verified=m['verified'],diag_fingerprint=attest(diagnose)['sha256'])
    t.note('strict TypeScript, entry, slot charge, transfer, operation and position checks')
    def run(label,cmd):
        with (t.private/(label+'.log')).open('xb') as log:
            rc=subprocess.run(['node',*map(str,cmd)],cwd=ROOT,stdout=log,stderr=log,timeout=150,check=False)
        check(rc.returncode==0,'see controlled '+label+' log')
    run('typescript',['node_modules/typescript/bin/tsc','--noEmit','--pretty','false'])
    run('check-js',['experiments/linyi_service/crosscheck.mjs',v,dp,t.private/'replay.json'])
    dump(t.out/'replay.json',read(t.private/'replay.json'))
    t.note('bundle offline React and embedded input')
    run('offline',['experiments/linyi_service/bundle.mjs',v/'study.json',out])
    report=read(out/'build.json')
    check(report['payload']==digest(v/'study.json')==m['private_hashes']['study.json']
          and digest(out/NAME)==report['sha256'],'export identity')
    dump(t.out/'build.json',report)
    return v,rp,dp,root


def main(source):
    with Run('preview','preview '+source,files(),dict(fromRun=source)) as t:
        build(t,source,t.private/'site')
        t.note('preview checked')


if __name__=='__main__':
    main(*sys.argv[1:])
