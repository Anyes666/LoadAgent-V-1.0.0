"""A self-contained React replay. All commercially detailed content stays under controlled storage."""
import base64,gzip,hashlib,json,subprocess,sys
from .archive import HERE,ROOT,UI,Run,read,dump,check,digest
from .data import D,S,LABELS,SHORT,KEYS,resources,rows
from .shared import DESIGN
from .tariff import units

NAME="临沂运输经营模式.html"
DEPS=[*D,"tariff.py","quotes.py","web.py","diagnosis.json","scope.json","verify_contract.py","contract_scope.md"]
COLS="order point channel arrival scan ready handover cutoff loadStart loadEnd exit etaProxy status bus netInput price grams qty base pool limit risk unload call".split()

def export_orders(tickets,buses):
    # Nulls are kept for unserved ticket times, unidentified cargos and missing signatures.
    return dict(t=[[x[k] for k in COLS]+[units(x) if x["status"]==1 else 0] for x in tickets],
                b=[[x["bus"],x["extra"],x["purchase"],x["inc"],x["topup"],x["pool"],*x["load"],
                    x["departure"],x["fullFee"],x["goalBoth"]] for x in buses])

def feed():
    with Run("feed","web feed",DEPS,scope="sealed native ledgers",sources=S) as r:
        cases,extra,risk,spec=resources(r)
        authority=read(HERE/"diagnosis.json")
        quota=read(r.get(authority["rights"],"rights.json","rights"))
        concentration=read(r.get(authority["exposure"],"exposure.json","exposure"))
        scope_id=read(HERE/"scope.json")["scope"]
        summary=read(r.get(scope_id,"contract_scope.json","scope"))
        check(set(summary["cases"])==set(extra["contract"]),"scope coverage")
        for code,rec in extra["contract"].items():
            check(quota[code]["slotShort"]==rec["overPool"] and
                concentration[code]["totals"]["ALL"]["buses"]==rec["used"],"entitlement drift")
            rec.update(quota[code])
            rec["windowTickets"]=concentration[code]["totals"]["ALL"]["overTickets"]
        pools=read(r.get(S["inputs"],"pools.json"))
        rate=read(r.get(S["accounts"],"summary.json"))["rate"]
        dossier=dict(arms={},keys=KEYS,names=SHORT,release=False,revision=2,version=DESIGN["version"],
                     data={},rate=rate,columns=COLS+["billableUnits"],rates=risk["terms"]["30_C4E"]["prices"],
                     pools=[dict(key=x["key"],cap=x["cap"],model=x["model"]) for x in pools],
                     proof=extra["necessary"],origin=risk["historical"],missing=extra["misses"],
                     evidence={**S,"scope":scope_id},supply=spec,settlement=risk["settlement"])
        for label in LABELS:
            case=cases[label]
            dossier["arms"][label]=dict(c=case,cap=extra["capacity"].get(label),rights=extra["contract"].get(label),
                risk=risk["terms"].get(label),quote=risk["quotes"].get(label),scope=summary["cases"].get(label))
            orders,buses=rows(r,label)
            raw=json.dumps(export_orders(orders,buses),separators=(",",":"),allow_nan=False).encode()
            packed=gzip.compress(raw,compresslevel=5,mtime=0)
            check(gzip.decompress(packed)==raw,"corrupt stream")
            dossier["data"][label]=[hashlib.sha256(raw).hexdigest(),base64.b64encode(packed).decode("ascii")]
            if label.endswith("_C4I"):
                r.note("Linked 8 cases through "+label)
        dump(r.private/"feed.json",dossier,True)
        dump(r.out/"receipt.json",dict(hash=digest(r.private/"feed.json"),cases=LABELS,columns=dossier["columns"],
            bytes=(r.private/"feed.json").stat().st_size,orderRows=sum(a["n"] for a in cases.values())))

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
