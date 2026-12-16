"""Generate a sealed static React business ledger. Nothing is sent to the workbench."""
import base64,gzip,hashlib,json,subprocess,sys
from .archive import HERE,ROOT,UI,OUT,Run,read,dump,check,digest
from .cohort import SOURCE, AUDITS, ARMS, SEALED, cohorts
from .register import DESIGN
from .ledger import ORDER_COST

NAME="临沂自主组车经营台账.html"
DEPS=SOURCE+["web.py","sources.json","terms.py","qualify.py","relax.py","bridge.py"]
LOCK=read(HERE/"sources.json")
TAGS=LOCK["tags"]
COLS=["order","base","point","qty","net","arrival","scan","ready","call","loadStart","loadEnd",
      "exit","trip","bus","prepared","preWait","readyWait","postWait","price","transfer","packing",
      "grams","cube","unload","handover","cutoff","paidS","etaProxy","channel","kind"]


def proof(r):
    for k,h in LOCK["receipts"].items():
        check(digest(OUT/k/"manifest.json")==h,"operating evidence drift")
    bridge=read(r.get(TAGS["bridge"],"bridge.json","bridge"))["results"]
    terms=read(r.get(TAGS["terms"],"terms.json","terms"))
    levels=read(r.get(TAGS["qualify"],"scope.json","qualify"))
    return bridge,terms,levels


def feed():
    with Run("feed","web feed",DEPS,receipt=LOCK) as r:
        comp,terms,levels=proof(r)
        book=dict(version="LY-OWN-1.0",release=False,revision=1,terms=terms,levels=levels,
               comp=comp,arms=DESIGN["scenarios"],inputs=SEALED,windows={},columns=COLS,records={},
               deadlines={k:read(r.get(AUDITS[30],f"necessary/{k}.json")) for k in ("EXT","LOCAL")})
        count=0
        for d,cases in cohorts(r).items():
            r.note(f"Prepare controlled replay rows · {d} d")
            data={}
            for k in ARMS:
                tag=AUDITS[d]
                rows=read(r.get(tag,f"tickets/{k}.json"))
                raw=json.dumps([[int(x[c]) if c=="prepared" else x[c] for c in COLS] for x in rows],
                                ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
                sha=hashlib.sha256(raw).hexdigest()
                if sha not in book["records"]:
                    packed=gzip.compress(raw,compresslevel=4,mtime=0)
                    check(gzip.decompress(packed)==raw,"entry corruption")
                    book["records"][sha]=base64.b64encode(packed).decode("ascii")
                count+=len(rows)
                obj=dict(summary=cases[k],hash=sha,trips=read(r.get(tag,f"own/{k}.json")))
                if k in {"ROOM","WROOM"}:
                    obj["exposure"]=read(r.get(TAGS["terms"],f"exposure/{d}_{k}.json"))
                    p=read(r.get(TAGS["bridge"],f"matches/{d}_{k}.json"))
                    obj.update(focus=p["focus"],visits=p["visits"])
                data[k]=obj
                del rows
            book["windows"][d]=data
        check(count==9*sum(DESIGN["rows"]),"row count")
        dump(r.private/"feed.json",book,True)
        dump(r.out/"receipt.json",dict(count=count,columns=COLS,sets=len(book["records"]),windows=list(AUDITS),
             arms=ARMS,hash=digest(r.private/"feed.json"),bytes=(r.private/"feed.json").stat().st_size))


def build(ref):
    with Run("site","web site "+ref,[*DEPS,"bundle.mjs",*UI.glob("*.*"),ROOT/"package.json",
                       ROOT/"package-lock.json",ROOT/"tsconfig.json"],feed=ref) as r:
        src=r.get(ref,"feed.json","feed")
        tsc=["node",str(ROOT/"node_modules/typescript/bin/tsc"),"--noEmit","--pretty","false"]
        cmds={"component":[*tsc,"--ignoreConfig","--jsx","react-jsx","--target","ES2022","--module","ESNext",
                         "--moduleResolution","bundler","--lib","ES2022,DOM","--strict","--skipLibCheck",
                         str(UI/"main.tsx"),str(UI/"ambient.d.ts")],
              "workspace":tsc,
              "build":["node",str(HERE/"bundle.mjs"),str(src),str(r.private/"交付")]}
        for label,cmd in cmds.items():
            r.note(label)
            with (r.private/(label+".log")).open("xb") as log:
                subprocess.run(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=240,check=True)
        proof=read(r.private/"交付/build.json")
        check(digest(r.private/"交付"/NAME)==proof["sha256"] and digest(src)==proof["payload"],"site drift")
        dump(r.out/"build.json",dict(**proof,types="PASS",workspace="PASS"))
if __name__=="__main__":
    {"feed":feed,"site":build}[sys.argv[1]](*sys.argv[2:])
