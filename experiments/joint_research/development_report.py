"""Build the development candidate ledger from the confirmed same-model runs."""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from .main_analysis import table
from .runner import load


def generate(root):
    rows=[]
    for stage in ("calibration","dev","r3","r4","r5","validation"):
        groups=defaultdict(list)
        for j in load(root/("confirmed-"+stage+".json")):
            w,s=j["spec"]["world"],j["spec"]
            m=load(root/"raw"/j["id"]/"metrics.json")
            key=(w["family"],s["method"],json.dumps(s["config"],sort_keys=True))
            groups[key].append((j["id"],m))
        for (family,method,cfg),traces in groups.items():
            row={"stage":stage,"family":family,"method":method,"config":cfg,"traces":len(traces),
                 "ids":"|".join(cid for cid,_ in traces)}
            for key in ("cash_cents","orders","completed_orders","on_time_orders","trips",
                        "feedback_calls","packing_calls","timeout_count"):
                row[key]=sum(m[key] for _,m in traces)
            row["worst_wait_min"]=max(m["max_wait_min"] for _,m in traces)
            rows.append(row)
    table(root/"tables/development-ledger.csv",rows)
    hybrid=[]
    for job in load(root/"hybrid.json"):
        m=load(root/"raw"/job["id"]/"metrics.json")
        hybrid.append({"method":job["spec"]["method"],"case":job["id"],**{k:m[k] for k in
            ("orders","hus","completed_orders","on_time_orders","cash_cents","trips","max_wait_min",
             "volume_utilization","packing_calls","feedback_calls","cycle_ms_p95","peak_rss_bytes")}})
    table(root/"tables/historical-transfer.csv",hybrid)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch",type=Path)
    generate(parser.parse_args().batch.resolve())

