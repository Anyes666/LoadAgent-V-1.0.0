"""Run the project TypeScript check and relevant logistics regression sets in isolation."""
import os,re,subprocess,sys
from .archive import Run,check,read,dump,digest,ROOT,HERE,UI

def run(site,browser):
    tests=sorted(x for name in ("calibration","continuous","service","operations","warehouse")
                 for x in (ROOT/"tests").glob("test_linyi_"+name+"_*.py"))
    src=[*tests,*HERE.glob("*.py"),*HERE.glob("*.txt"),*UI.glob("*.*"),ROOT/"package.json",
         ROOT/"package-lock.json",ROOT/"tsconfig.json"]
    with Run("quality","quality "+site+" "+browser,src,browser=browser,testFiles=len(tests)) as r:
        p,_,m=r.source(site,"site",["build.json"])
        b,_,s=r.source(browser,"browser",["browser.json"])
        proof=read(b/"browser.json")
        check(proof["site"]==site and proof["sha256"]==read(p/"build.json")["sha256"] and
              proof["status"]=="PASS" and not proof["networkOrErrors"] and proof["windows"]==25 and
              proof["carrierCases"]==192 and proof["replayCheckpoints"]==100 and
              all(m["source_hashes"][x.relative_to(ROOT).as_posix()]==digest(x) for x in UI.glob("*.*")) and
              s["source_hashes"][(HERE/"browser.py").relative_to(ROOT).as_posix()]==digest(HERE/"browser.py"),
              "tested file or source drift")
        results={}
        commands=[
         ("types",["node","node_modules/typescript/bin/tsc","--noEmit","--pretty","false"]),
         ("tests",[sys.executable,"-B","-X","utf8","-m","pytest","-q","-p","no:cacheprovider",
                "--basetemp="+str(r.private/"scratch"),"--tb=short",*[t.relative_to(ROOT).as_posix() for t in tests]])]
        for kind,args in commands:
            r.note("Run "+kind)
            proc=subprocess.run(args,cwd=ROOT,env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1"),
                     stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=700)
            log=proc.stdout.decode("utf-8",errors="replace")
            (r.private/(kind+".log")).write_bytes(proc.stdout)
            results[kind]=dict(argv=["python" if x==sys.executable else
                     "--basetemp=<private>/scratch" if x.startswith("--basetemp=") else x for x in args],
                     exit=proc.returncode,sha256=digest(r.private/(kind+".log")))
            if kind=="tests":
                ok=re.search(r"(\d+) passed",log)
                results[kind].update(passed=int(ok[1]) if ok else 0,files=len(tests),
                       skipped=bool(re.search(r"\d+ (?:skipped|xfailed)",log)))
                print("Tests",results[kind]["passed"],"exit",proc.returncode,flush=True)
        dump(r.out/"checks.json",results)
        check(all(t["exit"]==0 for t in results.values()) and results["tests"]["passed"]>0,
              "compile or regression")
if __name__=="__main__":
    run(*sys.argv[1:])
