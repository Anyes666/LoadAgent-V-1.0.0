"""Execute the bounded calendar in a private AnyLogic 8.9.10 PLE workspace."""
import sys
from pathlib import Path
import psutil
from experiments.linyi_warehouse import ple
from . import inputs
from .archive import DESIGN, HERE, Run, base, canonical, check, dump, read, parent

DEPS=["native.py","Cal.java.txt","inputs.py","flow.py","pack.py","evidence.py","events.md"]

def source():
    return (HERE/"Cal.java.txt").read_text(encoding="utf-8").replace("/*BAY*/",
         (base.HERE/"Bay.java.txt").read_text(encoding="utf-8"))

def project(folder,data,java=None):
    path=ple.make(folder,source() if java is None else java,data)
    s=path.read_bytes().decode("utf-8")
    clock=data["horizon"]
    s=s.replace("临沂整仓作业仿真","临沂经营场景校准").replace("临沂整仓离散事件","临沂经营离散事件")
    s=s.replace("观察 72 小时后继续清场",f"连续收货 {clock//86400} 天后继续清场")
    s=s.replace("now >= 259200",f"now >= {clock}").replace("pleDue >= 259200",f"pleDue >= {clock}")
    s=s.replace("at 72 h.","at the fixed cutoff.").replace("<FinalTime>259200</FinalTime>",f"<FinalTime>{clock}</FinalTime>")
    s=s.replace(f"<FinalDate>{ple.ORIGIN_MS+259200000}</FinalDate>",f"<FinalDate>{ple.ORIGIN_MS+1000*clock}</FinalDate>")
    path.write_bytes(s.encode("utf-8"))
    check(ple._embedded(path)[1]==[p["id"] for p in data["scenarios"]],"case order")
    return path

def close_session(v):
    """Release only our completed Audit process with both exact workspace and project match."""
    target=str((v/"profile").resolve()).lower()
    path=str((v/"project"/(ple.MODEL+".alp")).resolve()).lower()
    for process in psutil.process_iter(["pid","name"]):
        if process.info["name"]!="AnyLogic.exe":
            continue
        try:
            args=[s.lower() for s in process.cmdline()]
            if target not in args or "audit" not in args or path not in args:
                continue
            check(Path(process.exe()).resolve()==(ple.PLE/"AnyLogic.exe").resolve(),"launcher identity")
            children=process.children(recursive=True)
            if not all(x.name().lower() in ("java.exe","javaw.exe","chrome.exe","crashpad_handler.exe",
                                             "conhost.exe","anylogic.exe") for x in children):
                continue
            process.terminate()
            for child in reversed(children):
                try:
                    if child.is_running():
                        child.terminate()
                except psutil.NoSuchProcess:
                    pass
            print("Audit workspace released",v.name,"remaining",
                  len(psutil.wait_procs([process,*children],timeout=5)[1]),flush=True)
        except psutil.NoSuchProcess:
            continue

def execute(r,data,info,java=None):
    r.note("Generating local project and launching Audit")
    path=project(r.private/"project",data,java)
    native=ple.launch(path,r.private/"profile",DESIGN["ple_timeout_s"])
    r.note("Verify native hashes, time and complete schedules")
    result=read(native/"result.json")
    header=read(native/"engine.json")
    for key,row in result.items():
        check(len(row["events"])==len(data["stream"])==row["own"]+row["external"]
              and row["last"]==max(a[2] for a in row["events"]),"terminal state "+key)
    dump(r.out/"engine.json",dict(**info,orders=len(data["stream"]),inputHash=canonical(data),
         model=path.relative_to(r.private).as_posix(),run=native.relative_to(r.private).as_posix(),
         evidence=header,status="NATIVE_ONLY_PENDING_INDEPENDENT_REVIEW"))

def run(ident,days):
    with Run("native",f"native {ident} {days}",DEPS,inputs=ident,days=days) as r:
        p,v,_=r.source(ident,"inputs",["model.json","windows.json"])
        data=inputs.window(read(v/"model.json"),days)
        check(canonical(data)==read(p/"windows.json")[str(days)]["sha256"],"input drift")
        execute(r,data,dict(inputs=ident,days=days))
    close_session(parent(r.out.name,"native",True)[1])

if __name__=="__main__":
    run(sys.argv[1],int(sys.argv[2]))
