"""Generate and execute bounded A/B panels with the installed AnyLogic 8.9.10 PLE."""
import hashlib
import json
import re
import sys
from experiments.linyi_warehouse import ple
from .archive import Run, HERE, OLD, BUNDLE, DESIGN, v1, read, dump, digest, check

PRIOR = '6a8179ca9e45101e96cd65ccbd5aab9fe1743e4b00b9ec36454edff9753dac44'
LOCK = 'a69727474afcb4d2a006eebff37fc00289597afe2a7bee8a5135622f3804ccf1'
PIN = '0e6242770c5e4f71df4629e418c0bce08a01035be5bbd75d25196e9e3bcaa953'


def compile_source():
    before=OLD/'Hub.java.txt'
    check(digest(before)==PRIOR,'control source changed')
    old=before.read_text(encoding='utf8')
    text=(HERE/'Hub.java.txt').read_text(encoding='utf8')
    def part(a,b=None):
        i=old.index(a)
        return old[i:old.index(b,i) if b else old.rindex('}')].strip()
    for key,value in dict(PRIOR_CONTROL=re.sub(r'\bHub\b','PriorHub',old),
                          SHARED_TIME=part('    void require(', '    Hub('),
                          SHARED_KEEPER=part('    class Keeper {', '    void step(int time)'),
                          SHARED_WORKCELL=part('    class Unit extends Keeper', '    class Trip extends Keeper'),
                          SHARED_BOOK=part('        void book()', '        void position()'),
                          SHARED_SECURE=part('        void secure()', '        Object row()'),
                          SHARED_RESULT=part('    Object result()')).items():
        field='/*'+key+'*/'
        check(text.count(field)==1,'missing shared methods')
        text=text.replace(field,value)
    check('/*SHARED_' not in text,'unresolved methods')
    return text


def subset(payload,group):
    engine_spec={k:DESIGN[k] for k in ('version','fleet','flow')}
    check(group in ('A','B') and payload['design']==engine_spec and
          [x['id'] for x in payload['scenarios']]==[x[0] for x in DESIGN['arms']],'panel')
    cases=payload['scenarios'][:6] if group=='A' else payload['scenarios'][6:]
    needed={s['branch'] for s in cases if s['id']!='BASE'}
    return dict(payload,scenarios=cases,variants={k:v for k,v in payload['variants'].items() if k in needed})


def identity(panel):
    raw=json.dumps(panel,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest(), [s['id'] for s in panel['scenarios']]


def generate(folder,source,sub,group):
    model=ple.make(folder,source,sub)
    # Heading on our new working copy. Keep the AnyLogic model and package names intact.
    text=model.read_bytes()
    label='临沂整仓作业仿真    /    LoadAgent'.encode()
    check(text.count(label)==1,'model panel heading')
    model.write_bytes(text.replace(label,('临沂仓运校准    /    LY-OPS-1.0    ·    '+group).encode()))
    check(ple._embedded(model)==identity(sub),'embedded input')
    return model


def main(inputs,group):
    files=['native.py','Hub.java.txt',OLD/'Hub.java.txt',OLD/'Ple.java.txt',OLD/'ple.py',ple.SHELL]
    with Run('native','native '+inputs+' '+group,files,dict(group=group)) as t:
        t.pin('plan',BUNDLE/'inputs/frozen.json',LOCK,'pre-run protocol')
        _,v,info=t.source(inputs,'inputs',['payload.json','inputs.json'])
        check(info['private_hashes']['payload.json']==PIN,'input freeze')
        panel=subset(read(v/'payload.json'),group)
        sha,ids=identity(panel)
        t.m.update(group=group,input_run=inputs,embedded_sha256=sha,scenarios=ids)
        t.note('assemble PLE '+group)
        src=compile_source()
        (t.out/'Hub.generated.txt').write_bytes(src.encode())
        model=generate(t.private/'model',src,panel,group)
        t.m.update(model=model.relative_to(t.private).as_posix(),model_sha256=digest(model))
        t.note('native PLE Audit '+group)
        native=ple.launch(model,t.private/'profile',timeout=360)
        t.m.update(native=native.relative_to(t.private).as_posix())
        meta=read(native/'engine.json')
        dump(t.out/'engine.json',meta)
        t.note('native result and clock identities')
        data=read(native/'result.json')
        clock=read(native/'clock.json')
        check(list(data)==list(clock)==ids and all(x['release'] is False and len(x['orders'])==1399
            for x in data.values()),'coverage or safety flags')
        if group=='A':
            _,_,old=v1.parent(DESIGN['cohort']['engine'][0])
            rel=old['native']
            _,prior,_=t.legacy('engine',[rel+'/result.json',rel+'/clock.json'])
            for current,key in [(data,'result'),(clock,'clock')]:
                previous=read(prior/rel/(key+'.json'))['BASE']
                check(current['BASE']==previous and v1.canonical(current['BASE'])==v1.canonical(previous),'control '+key)
            t.m.update(base_exact=True)
        dump(t.out/'panel.json',{k:dict(ticks=len(clock[k]),last=x['last'],jobs=len(x['ops']),
             leases=len(x['locks']),trips=len(x['trips']),orders=len(x['orders']),cuts=x['cuts']) for k,x in data.items()})
        t.note('completed panel '+group)


if __name__=='__main__':
    main(*sys.argv[1:])
