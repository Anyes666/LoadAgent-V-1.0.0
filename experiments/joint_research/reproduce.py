"""Reproduce one archived research trajectory into a fresh directory and compare business outputs."""
import argparse
import csv
import json
import shutil
from pathlib import Path

from .budget import timed
from .runner import encoded,load,read_rows,save,sha,source_snapshot


def business(obj):
    if isinstance(obj,list):
        return [business(v) for v in obj]
    if isinstance(obj,dict):
        return {k:business(v) for k,v in obj.items() if k not in {
            "ms","elapsed_ms","simulation_seconds","cycle_ms_p50","cycle_ms_p95","cycle_ms_max","peak_rss_bytes"}}
    return obj


def run(reference, cid, new):
    reference=reference.resolve()
    new=new.resolve()
    src=reference/"raw"/cid
    meta=load(src/"manifest.json")
    spec=load(reference/"specs"/(cid+".json"))
    new.mkdir(parents=True,exist_ok=False)
    for name in ("raw","inputs","logs","specs"):
        (new/name).mkdir()
    identity=source_snapshot(new)
    frozen=reference/"freeze.json"
    if meta["scenario"].get("period")=="holdout":
        if not frozen.is_file() or meta["source_digest"]!=identity:
            raise ValueError("复现实验需要相同的冻结求解快照")
        shutil.copyfile(frozen,new/"freeze.json")
    save(new/"specs"/(cid+".json"),spec)
    args=["-m","experiments.joint_research.runner","case",str(new),cid,str(new/"specs"/(cid+".json")),
          "--input",str(reference/"inputs"/(meta["data_hash"]+".json"))]
    if timed(new,cid,"reproduction",args,guard=240,final=True):
        raise RuntimeError("复现失败，详情见新目录下的日志")
    dest=new/"raw"/cid
    checks={}
    for label in ("events","allocations","plans","decisions","order_results"):
        checks[label]=business(read_rows(src/(label+".jsonl.gz")))==business(read_rows(dest/(label+".jsonl.gz")))
    checks["costs"]=(src/"costs.csv").read_bytes()==(dest/"costs.csv").read_bytes()
    checks["metrics"]=business(load(src/"metrics.json"))==business(load(dest/"metrics.json"))
    checks["input"]=meta["data_hash"]==load(dest/"manifest.json")["data_hash"]
    report={"reference":str(src),"new":str(dest),"source_matches":identity==meta["source_digest"],
            "business_outputs_match":all(checks.values()),"checks":checks}
    save(new/"comparison.json",report)
    return report


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("reference",type=Path)
    p.add_argument("case")
    p.add_argument("new",type=Path)
    a=p.parse_args()
    result=run(a.reference,a.case,a.new)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result["business_outputs_match"] else 1)

