"""Re-open, authenticate and reconcile the actual local deliverables without re-running PLE."""
from collections import Counter
from pathlib import Path
import re
import sys

from experiments.linyi_operations import reader
from experiments.linyi_warehouse import ple
from . import history, cross_tables
from .archive import (Run, HERE, OPS, WH, ROOT, UI, STUDY, RECEIPT, DOC, OUT, PLAN, DESIGN, batch, attest,
                      read, check, digest, dump, walk, parent)


def source_files():
    return sorted({p for d in (HERE, UI) for p in d.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".log")} |
                  set(ROOT.glob("tests/test_linyi_service_*.py")) |
                  {PLAN, OPS/"reader.py", WH/"ple.py", OPS/"income.py", WH/"money.py", WH/"road.py",
                   ROOT/"experiments/linyi_automation/browser_check.py"})


def archive(t, selected, originals, replaced):
    result = []
    for path in sorted(OUT.glob("RUN_*/manifest.json")):
        name = path.parent.name
        m = read(path)
        stamp = attest(name, success=False)
        if m["status"] != "SUCCESS":
            use = "FAILED_RETAINED"
        elif name in originals:
            use = "RETIRED_COLUMN_SERVICE"
        elif name in replaced:
            use = "RETIRED_CSV_HEADING"
        elif name in selected:
            use = "C1_EVIDENCE"
        elif m["mode"] == "acceptance":
            use = "PRIOR_CHECK"
        else:
            use = "NOT_SELECTED"
        t.pin("manifest/"+name, path, stamp["sha256"], "archive")
        result.append(dict(stamp, role=use, start=m["start_time"], end=m["end_time"], command=m["command"],
                           git=m["git_commit"], exit=m["exit_code"]))
    check(selected <= {v["run"] for v in result if v["role"] == "C1_EVIDENCE"}, "missing current source")
    dump(t.out/"archive.json", result)
    return result


def raw(t, first, seal):
    reg = t.pin("FIT", batch.FIT/"manifest.json", batch.FIT_PIN, "upstream source")
    hashes = read(reg)["data_hash"]
    inventory = {r["source"]: r for r in read(t.pin("registry", ROOT/history.INVENTORY, hashes["r32_inventory"]))}
    chosen = [f"F{i:02d}" for i in (1,2,3,4,5,6,7,9,10,11)]
    for k in chosen:
        file = (batch.ENTERPRISE/inventory[k]["file"]).resolve()
        check(file.is_relative_to(batch.ENTERPRISE.resolve()) and inventory[k]["sha256"] == hashes[k], "source scope")
        t.pin(k, file, hashes[k], "enterprise file, SHA-256 only")
    for k in ("F09","F10","F11"):
        check(hashes[k] == first["data_hash"]["inc_"+k] == first["data_hash"]["hist_"+k], "different input")
    check(hashes["F11"] == first["data_hash"]["sem_f11"] and
          seal["payload"] == first["private_hashes"]["inputs.json"], "frozen payload")
    return {key: hashes[key] for key in chosen}


def validate_frozen(t, first, verified):
    path = STUDY/"inputs"
    seal = read(t.pin("design_freeze", path/"frozen.json", verified["protocol_sha256"]))
    for k, file in (("protocol","protocol.json"),("contract","contract.md"),("design","design.json"),("preflight","suite01.log")):
        t.pin("freeze_"+k, path/file, seal[k], "before original PLE")
    check(seal["inputManifest"] == digest(OUT/first["run_id"]/"manifest.json") and
          seal["inputs"] == first["run_id"] and seal["frozen"] < verified["start_time"], "pre-run identity")
    c1, _, spec = t.source(verified["revision"], "spec", ["permission.json"])
    perm = read(c1/"permission.json")
    check(perm["sources"] == spec["source_hashes"] and perm["lock"] == verified["protocol_sha256"] and
          perm["protocol"] == "C1" and perm["fault"] == verified["originalFault"], "correction identity")
    check(all(digest(ROOT/f) == h for snap in (seal["sources"],perm["sources"]) for f,h in snap.items()),
          "working source drift")
    return seal,perm,spec


def check_budget(first, receipt, spec, seal, perm, history_rows):
    native = [parent(r["run"], "native")[2] for r in history_rows if r["mode"] == "native"]
    limits = DESIGN["budget"]
    check(len(native)==2*limits["rawRuns"]==4 and all(m["input_run"]==first["run_id"] and
          m["elapsedSeconds"]<=limits["timeoutS"] and m["nativeAttempted"] for m in native), "native attempts")
    authorized=set()
    for ref in receipt["panels"]:
        corrected = parent(ref["run"],"native")[2]
        group = corrected["group"]
        reason = perm["panels"][group]
        old = parent(reason["parent"],"native")[2]
        check(reason["scientificAcceptance"]=="FAIL" and reason["missing"]>0 and
              seal["frozen"] < old["start_time"] < spec["start_time"] < corrected["start_time"] and
              corrected["correction"]=="C1" and corrected["revision"]==spec["run_id"] and
              old["scenarios"]==corrected["scenarios"]==ref["scenarios"] and
              corrected["environment"]["version"].startswith("8.9.10."), "retest outside scope")
        authorized.update((old["run_id"],ref["run"]))
    total = sum(m["elapsedSeconds"] for m in native)
    check(authorized == {x["run_id"] for x in native} and total<=limits["allNativeS"] and
          abs(total-receipt["originalPlusRetestS"])<.00001 and receipt["controlExact"] and
          receipt["cases"]==8 and receipt["panels"][0]["legacyEvents"]==14165, "clock or budget")
    return dict(physicalInvocations=len(native), withdrawn=2, retained=2, seconds=round(total,6),
                correctedSeconds=round(receipt["seconds"],6), ceiling=limits["allNativeS"], scenarios=9)


def tests(t):
    answers={}
    for key,name in (("pytest","suite02"), ("types","tsfinal"), ("install","install01")):
        path=t.pin("qa_"+key, RECEIPT/"check"/(name+".log"), origin="check")
        answers[key]=path.read_text(encoding="utf8").strip().splitlines()[-1]
    check(re.fullmatch(r"\d+ passed in [\d.]+s", answers["pytest"]) and
          answers["types"]=="TypeScript-PASS" and answers["install"].startswith("published locally "), "no pass receipt")
    return answers


def validate_site(t, paper, hp, hv, hm):
    p,_,pm = t.source(paper,"paper",["publication.json","layout.json","evidence.json"])
    doc = read(p/"publication.json")
    expected = doc["files"]
    check(doc["handover"]==hm["run_id"]==pm["delivered"] and walk(p/"publication")==walk(DOC)==expected,
          "report readback")
    for filename,h in expected.items():
        t.pin("article/"+filename,DOC/filename,h,"installed local edition")
    check(len(doc["supplements"])==9 and len(expected)==17, "appendix coverage")
    source = hv/"交付"
    check(hm["deliveryHashes"] == walk(source), "controlled inventory")
    inventory = read(source/"校验清单.json")
    check(inventory["inventory"] == {k:v for k,v in hm["deliveryHashes"].items() if k!="校验清单.json"}
          and not inventory["certifiesCargoSafety"] and not inventory["optimization"] and not inventory["realDispatch"]
          and inventory["run"]==hm["run_id"] and inventory["controls"]=="C1", "delivery scope")
    for k,sha in hm["deliveryHashes"].items():
        t.pin("sealed/"+k,source/k,sha,"controlled, not copied")
    browser,build = (read(hp/(name+".json")) for name in ("browser","build"))
    check(browser["status"]=="PASS" and not browser["errors"] and not browser["warnings"] and
          not browser["network"] and browser["badChecksum"]=="REJECTED" and
          browser["file"]==build["sha256"]==digest(source/"临沂承运与结算.html"), "offline application")
    x = read(hp/"exports.json")
    for letter,model in x["models"].items():
        file = source/"AnyLogic"/letter/"LinyiWarehouseDES.alp"
        check(model["name"] in hm["panels"] and model["sha256"]==digest(file) and
              ple._embedded(file)==(model["embedded_sha256"],model["scenarios"]), "model readback")
    check(read(source/"数据表校验.json")==x["ledgers"], "wrong ledger set")
    t.note("offline check on installed research article")
    layout=reader.inspect(DOC/doc["html"], t.out/"installed")
    reader.validate(layout)
    dump(t.out/"installed.json",layout)
    return x, dict(docs=len(expected), articleSha256=expected[doc["markdown"]], htmlSha256=expected[doc["html"]],
                   supplements=len(doc["supplements"]), delivery=len(hm["deliveryHashes"]),
                   applicationSha256=build["sha256"], allLocal=True, engineModels=len(x["models"]),
                   appViewports=len({x[0] for x in browser["layouts"]}), workflowCases=len(browser["tests"]),
                   articleViewports=len(layout["layouts"]), tables=layout["layouts"]["1440"]["tables"],
                   illustrations=layout["layouts"]["1440"]["graphics"])


def main(paper, superseded):
    with Run("acceptance","acceptance "+paper+" "+superseded,source_files(),
             dict(scope="checks of existing C1 output only, no PLE invocation")) as t:
        t.note("authenticate original study freeze and C1 authorization")
        _,_,pm=parent(paper,"paper")
        hp,hv,hm=t.source(pm["delivered"],"handover",["exports.json","replay.json","browser.json","build.json"])
        vp,_,vm=t.source(hm["verified"],"verify",["receipt.json","checks.json"])
        ip,_,im=t.source(hm["input_run"],"inputs",["summary.json"])
        rp,_,rm=t.source(hm["review"],"review",["summary.json"])
        check(hm["verified"] == rm["verified"] and im["run_id"]==vm["input_run"]==rm["input_run"] and
              read(ip/"summary.json")["registrationEvidence"]==dict(source="F11",rowMatched=1399,
              scanMeasured=0,articleMeasured=0), "unobserved dimensions or wrong group")
        seal,perm,spec=validate_frozen(t,im,vm)
        rawfiles=raw(t,im,seal)
        t.note("authenticate superseded output, retained failures and all selected evidence")
        op,ov,om=t.source(superseded,"handover",["exports.json","browser.json","build.json"])
        check(om["verified"]==hm["verified"] and digest(hp/"build.json")==digest(op/"build.json"),
              "handover changed the underlying model")
        changes=[k for k in hm["deliveryHashes"] if hm["deliveryHashes"][k]!=om["deliveryHashes"][k]]
        check(set(changes)=={"使用说明.md","校验清单.json","数据表校验.json","数据表/06_逐车经营结算.csv",
                             "数据表/07_向外部采购舱位.csv"}, "unexpected changed file")
        prior_header=next(cross_tables.records(ov/"交付/数据表",read(op/"exports.json")["ledgers"][5]))
        check("合计代理收入分" in prior_header and "合并收入减车费分" not in prior_header,"wrong predecessor")
        original={q["parent"] for q in perm["panels"].values()}
        chosen=({paper,hm["preview"],hm["browser"]}|set(pm["runs"].values()))-original
        retired={superseded}|{p.parent.name for p in OUT.glob("RUN_*_paper*/manifest.json")
                              if read(p).get("delivered")==superseded}
        stamps=archive(t, chosen, original, retired)
        current={}
        for name in sorted(chosen):
            _,_,run=parent(name)
            for f,h in run["source_hashes"].items():
                check(current.setdefault(f,h)==h,"diverging current programs")
        check(all(digest(ROOT/f)==sha for f,sha in current.items()),"current source drift")
        budget=check_budget(im,read(vp/"receipt.json"),spec,seal,perm,stamps)
        t.m.update(paper=paper,handover=hm["run_id"],superseded=superseded,review=hm["review"],verified=hm["verified"],
                   inputs_run=im["run_id"],evidence=hm["evidence"],reference=pm["runs"]["车费替代核对"])
        proof=tests(t)
        check(paper in proof["install"],"wrong installed report")
        exports,site=validate_site(t,paper,hp,hv,hm)
        t.note("read all ten tables, reconstruct billing and join visits to operations")
        rows=cross_tables.audit(hv/"交付/数据表",exports["ledgers"],read(rp/"summary.json"),read(vp/"checks.json"))
        dump(t.out/"cross_tables.json",rows)
        result=rows["cases"]["CHECK"]
        check(result==dict(ordered=1399, isolated=321, onTime=304, screened=205, joint=0)
              and all(k["joint"]==0 for k in rows["cases"].values()), "unexpected scientific result")
        summary=dict(status="PASS", scope="LY-SVC-1.0 C1 internal checks on one fixed simulated day",
            economicBaseline="NO_GO", realWorldValidity="NOT_VERIFIED", realDispatch="BLOCKED", algorithmComparison=False,
            archiveCounts=dict(Counter(r["role"] for r in stamps)), frozenSourceCount=len(seal["sources"]),
            c1SourceCount=len(perm["sources"]), currentSourceCount=len(current), control=verified_summary(vm),
            rawHashes=rawfiles, budget=budget, tests=proof, site=site, tables=rows, supersededExport=superseded,
            solution="C1 physical results unchanged. Columns separate revenue, revenue less charge, combined contribution; "
                     "outside income at buyer limit and at illustrative payment are separate.")
        dump(t.out/"acceptance.json",summary)
        t.note("technical PASS, combined profitable operating baseline NO_GO, real dispatch blocked")


def verified_summary(vm):
    return dict(run=vm["run_id"], correction=vm["correction"], panels=vm["panels"],
                frozen=vm["protocol_sha256"], spec=vm["revision"], fault=vm["originalFault"])


if __name__ == "__main__":
    main(*sys.argv[1:])
