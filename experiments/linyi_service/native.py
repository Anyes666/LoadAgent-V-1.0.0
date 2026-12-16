"""Rebuild two bounded AnyLogic 8.9.10 PLE experiments. Each run gets a fresh, private workspace."""
import sys
import hashlib
from experiments.linyi_operations import native as old
from experiments.linyi_warehouse import ple
from .inputs import panels,legacy_native
from .archive import (Run,WH,OPS,HERE,ROOT,STUDY,DESIGN,REV,check,digest,read,dump,canonical,OUT)

FILES=['native.py','Hub.java.txt','inputs.py','cargo.py','clues.py','history.py','unit_check.py','strip.py',
        WH/'Hub.java.txt',WH/'Ple.java.txt',WH/'ple.py',WH/'money.py',WH/'road.py',
        OPS/'Hub.java.txt',OPS/'native.py',OPS/'semantics.py',OPS/'income.py',ple.SHELL]
LOCK_FILE=STUDY/'inputs/frozen.json'


def compile_source():
    """Reuse the exact timing, locks, buffer areas and workcells checked in the preceding stage."""
    text=(HERE/'Hub.java.txt').read_text(encoding='utf8')
    payload=old.compile_source()
    flow=payload[payload.index('class Flow {'):]
    def part(a,b=None):
        i=flow.index(a)
        return flow[i:flow.index(b,i) if b else flow.rindex('}')].strip()
    unit=part('    class Unit extends Keeper','    void step(int time)')
    actions='''
        void startNew(){
            job("GAUGE",sec("GAUGE"),"BENCH GAUGE HAND","BENCH GAUGE HAND","GAUGE HAND",()->
                job("BUILD",sec("BUILD"),"PACKBOT","BENCH PACKBOT","PACKBOT",this::bind));
        }
        void bind(){
            String accessory=carrier.equals("TOTE")?"LID":carrier.equals("LOOSE")?"CARTON":"HOIST";
            job("BIND",sec("BIND"),accessory,"BENCH "+accessory,accessory,()->
                job("DOLLY",sec("DOLLY"),"DOLLY","BENCH DOLLY","BENCH DOLLY",bill::put));
        }
    '''
    unit=unit.replace('final int length,width,height;','final int length,width,height,lift;')
    unit=unit.replace('bill=parent;', 'bill=parent;lift=raw.get("liftMm").asInt();require(lift>0,"missing lift");')
    unit=unit.replace('void begin(){',actions+'    void begin(){\n            if(bill.kind.equals("NEW")){startNew();return;}')
    check(unit.count('startNew();')==1 and unit.count('lift=raw.')==1,'workcell transplant')
    fragments=dict(LEGACY=flow,TIME=part('void require(', '    Flow('),
        KEEPER=part('class Keeper {','// The old and target'),ZONES=part('class Area {','    class Bill'),
        IDENTITY=part('super(r.get("id").asText());','            hard=r.get('),
        INTAKE=part('int duration(String code)','        void put()'),
        WORKCELL=unit,REPLENISH=part('void confirmTransfers()','    String family('),
        BOOK=part('void book()','        void prepare()'),SECURE=part('void secure()','        Object row()'),
        RESULT=part('Object result()'))
    for key,value in fragments.items():
        field='/*'+key+'*/'
        check(text.count(field)==1,'missing shared component')
        text=text.replace(field,value)
    check('/*LEGACY*/' not in text and text.count('class Terminal {')==1,'unresolved component')
    return text


def subset(payload,panel):
    check(panel in ('A','B') and payload['scenarios']==panels() and payload['version']==REV
          and payload['warehouse']==DESIGN['warehouse'],'panel design')
    cases=[s for s in panels() if s['panel']==panel]
    branches={s['branch'] for s in cases}
    result=dict(payload,scenarios=cases,variants={b:v for b,v in payload['variants'].items() if b in branches})
    if 'legacy' not in branches:
        del result['legacy']
    check(set(result['variants'])==branches-{'legacy'},'missing inputs')
    return result


def generate(directory,source,panel,group):
    model=ple.make(directory,source,panel)
    original=model.read_bytes()
    before='临沂整仓作业仿真    /    LoadAgent'.encode()
    check(original.count(before)==1,'descriptive heading')
    edited=original.replace(before,('临沂承运与结算    /    '+REV+'    ·    '+group).encode())
    model.write_bytes(edited)
    check(ple._embedded(model)==old.identity(panel),'embedded condition set')
    return model


def run(group,lock_hash):
    with Run('native','native '+group+' '+lock_hash,FILES,dict(panel=group)) as t:
        lock=read(t.pin('frozen',LOCK_FILE,lock_hash,'pre-run protocol'))
        name=lock['inputs']
        t.note('check frozen input and budget')
        root,v,m=t.source(name,'inputs',['inputs.json','summary.json'])
        source=compile_source()
        check(digest(root/'manifest.json')==lock['inputManifest'] and
              m['private_hashes']['inputs.json']==lock['payload'] and lock['design']==t.m['design'] and
              lock['contract']==t.m['protocol'] and lock['hub']==hashlib.sha256(source.encode()).hexdigest(),'freeze')
        check(all(digest(ROOT/k)==h for k,h in lock['sources'].items()),'pre-run source revisions')
        prior=[read(f) for f in sorted(OUT.glob('RUN_*_native*/manifest.json'))]
        same=[x for x in prior if x.get('input_run')==name]
        used=sum(x['elapsedSeconds'] for x in same if x.get('nativeAttempted'))
        budget=DESIGN['budget']
        check(sum(x['status']=='SUCCESS' for x in same)<budget['rawRuns'] and
            all(x['status']!='SUCCESS' or x['group']!=group for x in same)
            and budget['allNativeS']-used>=budget['timeoutS'],'native execution budget')
        payload=read(v/'inputs.json')
        view=subset(payload,group)
        sha,ids=old.identity(view)
        t.m.update(group=group,input_run=name,embedded_sha256=sha,scenarios=ids,
                   consumedBefore=used,lock=lock_hash)
        t.note('build '+group)
        (t.out/'Hub.generated.txt').write_bytes(source.encode())
        model=generate(t.private/'model',source,view,group)
        t.m.update(model=model.relative_to(t.private).as_posix(),model_sha256=digest(model))
        t.note('run AnyLogic PLE Audit '+group)
        t.m.update(nativeAttempted=True)
        native=ple.launch(model,t.private/'profile',timeout=budget['timeoutS'])
        t.m.update(native=native.relative_to(t.private).as_posix())
        t.note('check event files')
        meta=read(native/'engine.json')
        dump(t.out/'engine.json',meta)
        data,clock=(read(native/(k+'.json')) for k in ('result','clock'))
        check(list(data)==list(clock)==ids and all(x['id']==k and x['release'] is False and len(x['orders'])==1399
              and clock[k][-1]==x['last'] for k,x in data.items()),'native coverage')
        if group=='A':
            original,ticks=legacy_native(t)
            check(canonical(data['RETURN'])==canonical(original) and data['RETURN']==original
                  and canonical(clock['RETURN'])==canonical(ticks) and clock['RETURN']==ticks,'RETURN mismatch')
            t.m.update(return_exact=True)
        dump(t.out/'panel.json',{k:dict(ticks=len(clock[k]),last=x['last'],ops=len(x['ops']),
             leases=len(x['locks']),trips=len(x['trips']),orders=len(x['orders']),cuts=x['cuts']) for k,x in data.items()})
        t.note('native panel '+group+' complete')


if __name__=='__main__':
    run(*sys.argv[1:])
