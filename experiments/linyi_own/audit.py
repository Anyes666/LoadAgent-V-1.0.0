"""No new simulation here. Verify and price sealed native outputs only."""
import sys
from experiments.linyi_warehouse import ple
from .archive import Run, parent, read, dump, canonical, check, digest
from . import inputs, native, ledger, necessary
from .register import DESIGN

DEPS=native.DEPS+["audit.py","ledger.py","external.py","sweep.py","witness.py","necessary.py"]


def load_native(r,key):
    meta=read(r.get(key,"engine.json","native"))
    def get(name):
        return r.get(key,meta["run"]+"/"+name,"native")
    path=r.get(key,meta["model"],"native")
    proof=read(get("engine.json"))
    folder=get("complete.txt").parent
    raw=read(get("result.json"))
    clock=read(get("clock.json"))
    ple._verify(folder,*ple._embedded(path))
    check(proof==meta["evidence"] and digest(path)==meta["identity"],"native receipt drift")
    return meta,raw,clock


def context(r,w):
    def data(name):
        return read(r.sealed("data/"+name+".json"))
    return dict(inputs.expanded(w),profiles=data("profiles"),orders=data("orders")[:len(w["stream"])],
        road=data("road_posthoc"),pools=data("pools"),eco=data("CONT_economics"),
        anchors={a["ref"]:a for a in data("anchors")},
        rate=read(r.sealed("evidence/summary.json"))["rate"])


def run(tag,*redo):
    with Run("audit","audit "+" ".join([tag,*redo]),DEPS,native=tag,redo=redo) as r:
        meta,out,clock=load_native(r,tag)
        name=meta["inputs"]
        d=meta["days"]
        r.note(f"Verifying {d} d, native receipt, upstream appointments and claim boundaries")
        check((d==1 and len(redo)==1 or d!=1 and not redo) and not meta["repeat"],"missing repeat")
        repeat=None
        if redo:
            other,b,t=load_native(r,redo[0])
            check(other["repeat"] and (other["days"],other["inputs"])==(1,name) and
                  meta["inputHash"]==other["inputHash"] and b==out and t==clock,"replay mismatch")
            repeat=dict(payloadEqual=True,clockEqual=True,resultCanonical=canonical(b),
                rawMatch={k:other["evidence"][k]==meta["evidence"][k] for k in
                         ("input_sha256","clock_sha256","result_sha256")})
        w=inputs.window(read(r.get(name,"model.json","inputs")),d)
        check(canonical(w)==meta["inputHash"],"input identity")
        ctx=context(r,w)
        ext=read(r.sealed(f"data/upstream/D2/{d}/result.json"))["EXT"]
        check(all(out["EXT"][k]==v for k,v in ext.items()),"D2 equivalence")
        old=read(r.sealed("evidence/supplement.json"))["cases"][f"{d}_C4E"]
        cases={}
        for a in ctx["scenarios"]:
            code=a["id"]
            r.note(f"Auditing {code} vehicle, side payments, inventory and declared service")
            stats,res,rows,buses,runs=ledger.ledger(ctx,a,out[code],clock[code])
            if code=="EXT":
                ledger.verify_reference(read(r.sealed(f"data/orders/{d}_C4E.json")),
                     read(r.sealed(f"data/buses/{d}_C4E.json")),rows,buses,stats["finance"],old["account"])
            for sub,x in (("tickets",rows),("carrier",buses),("own",runs)):
                dump(r.private/(sub+"/"+code+".json"),x,True)
            dump(r.out/f"usage/{code}.json",res)
            cases[code]=stats
            del rows,buses,runs
        if d==30:
            r.note("Auditing the two aggregate exceptions and every point's inclusive scan windows")
            vehicle=read(r.sealed("data/CONT_vehicles.json"))
            for code in ("EXT","LOCAL"):
                z=necessary.audit(ctx["profiles"],ctx["stream"],vehicle,out[code]["events"])
                dump(r.private/f"necessary/{code}.json",z["private"])
                dump(r.out/f"necessary/{code}.json",z["summary"])
        dump(r.out/"summary.json",dict(inputs=name,native=tag,days=d,repeat=repeat,
              originalC4=dict(validated=True,total=old["total"],account=old["account"]),
              evidence="NO_PHYSICAL_OR_CONTRACT_RELEASE",cases=cases))


if __name__=="__main__":
    run(*sys.argv[1:])
