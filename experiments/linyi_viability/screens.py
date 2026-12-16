"""One-sided revenue and cash tests on two archived scan clocks."""
import gzip
import json
from experiments.linyi_own import relax
from experiments.linyi_modes.layout import eligible
from . import bounds
from .archive import Run, check, read, dump, canonical, ROOT
from .audit import FROZEN
from .inputs import SPEC, DEPS, bind

FILES=DEPS+["layer.py","release.py","bounds.py","screens.py","runs.json",
            ROOT/"tests/test_linyi_viability_bounds.py",ROOT/"tests/test_linyi_viability_layer.py",
            ROOT/"tests/test_linyi_viability_release.py"]


def compact(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()


def run():
    with Run("screens","screens",FILES,scope=SPEC["sets"],rates=SPEC["rates"],v=SPEC["sides"]) as r:
        senders=bind(r)["sender"]
        source=FROZEN["inputs"]
        r.seal(source,FROZEN["pins"][source])
        model=read(r.get(source,"model.json","inputs"))
        def old(key):
            return read(r.old(key+".json"))
        ps=old("data/profiles")
        vehicles=old("data/CONT_vehicles")
        legal=[p for p in ps if eligible(p)]
        check(len(legal)==197 and all(t["eligible"]==eligible(p) for p,t in zip(ps,model["templates"],strict=True)),
              "strict cohort")
        economy=old("data/CONT_economics")
        check([economy[k] for k in ["labor_fen_per_person_hour","freight_wait_fen_per_ticket_hour",
              "vehicle_wait_fen_per_truck_hour","handover_fen_per_ticket"]]==[3600,200,6000,2000],"accounting units")
        book=old("receipts/scope")["capacity"]
        raw=old("AnyLogic/30/result")
        rows={}
        for k in SPEC["clockBasis"]:
            rows[k]=old("data/30/tickets/"+k)
            verified=relax.audit(ps,model["stream"],vehicles,raw[k]["events"])["summary"]
            check(verified==book[k] and
                  all(e[6]+8==a["scan"] for a,e in zip(rows[k],raw[k]["events"],strict=True)),
                  "rebuild LY-OWN "+k)
        del raw
        data=bounds.inventory(ps,model,vehicles,senders,rows,old("data/30/carrier/EXT"),SPEC)
        geom=bounds.geometry(data)
        geom.update(measuredTop=sum(p["recipe"]["measuredTopG"] is not None for p in legal),
                    verifiedUnitStack=sum(p["recipe"]["crossUnitStack"] is True for p in legal),
                    actualApproval=sum(p["recipe"]["actualApproval"] is True for p in legal),
                    prohibited=sum(p["recipe"]["topProhibited"] is True for p in legal))
        check(geom["instances"]==book["EXT"]["tickets"]==book["LOCAL"]["tickets"],"strict volume")
        dump(r.out/"geometry.json",geom)
        dump(r.private/"sufficient.json",data,True)
        table=[]
        files={}
        for clock in SPEC["clockBasis"]:
            for scope in SPEC["sets"]:
                key=clock+"_"+scope
                r.note("Calculating closed windows "+key)
                sheet,detail=bounds.summarize(data,SPEC,clock,scope)
                check(len(sheet)==40 and all(row["windows"]==len(detail) for row in sheet),"screen shape")
                if scope=="ALL":
                    check(len(detail)==book[clock]["windowCount"],"window identity")
                    for row in sheet:
                        if row["side"] in ("ONE","FREE"):
                            old_side="floor" if row["side"]=="ONE" else "unlimited"
                            ref=book[clock]["byVehicle"][str(row["length"])]
                            check(row["maxA"]<=ref["maxFen"][old_side] and
                                  row["target"]<=ref["passingWindowCount"][old_side],"not nested")
                files[key]={"windows":len(detail),"input":canonical(detail)}
                path=r.private/(key+".json.gz")
                with path.open("xb") as f:
                    f.write(gzip.compress(compact(detail),compresslevel=6,mtime=0))
                table+=sheet
        check(len(table)==240,"full factor coverage")
        dump(r.out/"ceilings.json",dict(results=table,windows=files,previous=book,
             previousMatched=True,upperOnly=True,feeDirect=bounds.TRIP,feeCash=bounds.CASH))


if __name__=="__main__":
    run()
