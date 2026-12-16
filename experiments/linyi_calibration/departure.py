"""Isolated AnyLogic implementation for the calibration extension."""
import sys
from . import native,queue,corridor,lots
from .archive import HERE,Run,read,parent,check,canonical

DEPS=native.DEPS+queue.CORRECT+lots.DEPS+["departure.py","Corridor.java.txt"]

def source():
    template=queue.source()
    start=template.index("    void decide(){")
    end=template.index("    void step(int t)",start)
    result=template[:start]+(HERE/"Corridor.java.txt").read_text(encoding="utf-8")+"\n"+template[end:]
    for old,new in [
        ('templates=data.get("templates");','templates=scenario.get("templates");'),
        ('ready.computeIfAbsent(bill(i).get("stop").asText(),k->new java.util.TreeSet<>()).add(i);','routeReady(i);'),
        ('t>0 && t%decision==0','t>=decision && t%decision==param("offset")')]:
        check(result.count(old)==1,"D1 source context")
        result=result.replace(old,new)
    return result

def run(lots_id,d):
    with Run("departure",f"departure {lots_id} {d}",DEPS,inputs=lots_id,days=d) as r:
        p,v,_=r.source(lots_id,"lots",["model.json","windows.json"])
        data=corridor.window(read(v/"model.json"),d)
        check(canonical(data)==read(p/"windows.json")[str(d)],"D1 model identity")
        native.execute(r,data,dict(inputs=lots_id,days=d,experiment="D1"),source())
    native.close_session(parent(r.out.name,"departure",True)[1])

if __name__=="__main__":
    run(sys.argv[1],int(sys.argv[2]))
