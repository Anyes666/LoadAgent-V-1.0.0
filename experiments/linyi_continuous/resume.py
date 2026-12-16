"""Resume only incomplete windows. Close the verified local PLE audit sessions we launch."""
import sys
from pathlib import Path
import psutil
from experiments.linyi_warehouse import ple
from .repeat import invoke
from .archive import DESIGN, STUDY, read, dump, parent, check


def close_audit(name):
    p,v,m=parent(name,"native",True)
    check(read(p/"engine.json")["evidence"]["experiment"]=="Audit","Audit only")
    target=str((v/"profile").resolve()).lower()
    for process in psutil.process_iter(["pid","name"]):
        if process.info["name"]!="AnyLogic.exe":
            continue
        args=[s.lower() for s in process.cmdline()]
        if target not in args or "audit" not in args or str((v/"project"/(ple.MODEL+".alp")).resolve()).lower() not in args:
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
        print("Isolated Audit closed",name,"remaining",len(psutil.wait_procs([process,*children],timeout=5)[1]),flush=True)


def resume(existing):
    ident=read(STUDY/"inputs/correction.json")["dataset"]
    windows=[]
    for i,d in enumerate(DESIGN["days"]):
        if i < len(existing):
            name=existing[i]
            info=read(parent(name,"native",True)[0]/"engine.json")
            check(info["inputs"]==ident and info["days"]==d,"resume window mismatch")
        else:
            name=invoke("native",ident,str(d))
            close_audit(name)
        windows.append(name)
    review=invoke("review",ident,*windows)
    dump(STUDY/"raw/rerun.json",dict(inputs=ident,native=windows,review=review))


if __name__=="__main__":
    resume(sys.argv[1:])
