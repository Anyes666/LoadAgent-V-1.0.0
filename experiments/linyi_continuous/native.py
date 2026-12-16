"""Use AnyLogic PLE to advance the actual operating state independently for every rule."""
import argparse
from experiments.linyi_warehouse import ple
from .archive import DESIGN, HERE, Run, check, dump, read

DEPS=["native.py","Hub.java.txt","Bay.java.txt"]


def source():
    java=(HERE/"Hub.java.txt").read_text(encoding="utf-8")
    return java.replace("/*BAY*/",(HERE/"Bay.java.txt").read_text(encoding="utf-8"))


def scenario(folder,days):
    check(days in DESIGN["days"], "invalid study window")
    data=read(folder/"model.json")
    rows=read(folder/"orders.json")
    index={b["id"]:i for i,b in enumerate(read(folder/"templates.json"))}
    data.update(horizon=days*86400,
                stream=[[s["arrival_s"],index[s["base"]]] for s in rows if s["day"]<days])
    check(all(0<=t<days*86400 for t,_ in data["stream"]) and data["scenarios"]==DESIGN["scenarios"],
          "inconsistent window")
    return data


def project(folder,data):
    path=ple.make(folder,source(),data)
    s=path.read_bytes().decode("utf-8")
    clock=data["horizon"]
    s=s.replace("临沂整仓作业仿真","临沂连续经营基准").replace("临沂整仓离散事件","临沂连续经营离散事件")
    s=s.replace("观察 72 小时后继续清场",f"连续收货 {clock//86400} 天后继续清场")
    s=s.replace("now >= 259200",f"now >= {clock}").replace("pleDue >= 259200",f"pleDue >= {clock}")
    s=s.replace("at 72 h.","at the fixed cutoff.").replace("<FinalTime>259200</FinalTime>",f"<FinalTime>{clock}</FinalTime>")
    s=s.replace(f"<FinalDate>{ple.ORIGIN_MS+259200000}</FinalDate>",f"<FinalDate>{ple.ORIGIN_MS+1000*clock}</FinalDate>")
    path.write_bytes(s.encode("utf-8"))
    check(ple._embedded(path)[1]==[p["id"] for p in DESIGN["scenarios"]],"case order")
    return path


def run(ident,days):
    with Run("native",f"native {ident} {days}",DEPS,inputs=ident,days=days) as r:
        _,v,_=r.source(ident,"inputs",["model.json","orders.json","templates.json"])
        data=scenario(v,days)
        r.note(f"Build {days}d model, {len(data['stream'])} orders")
        path=project(r.private/"project",data)
        r.note("Audit via AnyLogic 8.9.10 PLE")
        native=ple.launch(path,r.private/"profile",DESIGN["ple_timeout_s"])
        r.note("Hash, event clock and terminal checks")
        results=read(native/"result.json")
        engine=read(native/"engine.json")
        for case,row in results.items():
            check(len(row["tickets"])==len(data["stream"])==row["sent"]+row["handed"] and
                  row["last"]==max(a[8] for a in row["tickets"]), "uncleared "+case)
        dump(r.out/"engine.json",dict(days=days,inputs=ident,orders=len(data["stream"]),
             model=path.relative_to(r.private).as_posix(),run=native.relative_to(r.private).as_posix(),
             evidence=engine, status="NATIVE_ONLY_PENDING_INDEPENDENT_REVIEW"))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("ident")
    parser.add_argument("days",type=int,choices=DESIGN["days"])
    a=parser.parse_args()
    run(a.ident,a.days)
