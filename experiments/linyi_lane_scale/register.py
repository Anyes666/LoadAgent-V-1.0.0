"""Bind the study to the previous release and a privacy-preserving network."""
from .archive import (Run, HERE, STUDY, NETWORK, N_SHA, INDEX, VERSION, dump, read, check, digest)


def get_network(data):
    lines=[dict(code=l["id"],name=l["label"],points=[q["id"] for q in l["candidate_stops"]])
           for l in data["lines"]]
    ids={p for l in lines for p in l["points"]}
    check([l["code"] for l in lines]==["L%02d"%i for i in range(1,13)] and len(ids)==25 and
          all(l["points"]==[l["code"]+"-P%02d"%i for i in range(1,len(l["points"])+1)]
              for l in lines),"network")
    return lines


def main():
    cfg=read(HERE/"design.json")
    with Run("freeze","register",priorIndex=INDEX,plan=cfg) as r:
        r.seal(cfg["base"],cfg["sha"],"repro")
        rep=read(r.get(cfg["base"],"comparison.json"))
        check(rep["flow"]==cfg["sources"]["flow"] and rep["business"]=="NO_GO","no promotion")
        network=get_network(read(r.pin("network",NETWORK,N_SHA,"Linyi V2 research lines only")))
        dump(r.out/"network.json",network)
        src={k+".json":digest(r.old(k+".json")) for k in
             ["data/"+x for x in cfg["data"]]+cfg["prior"]}
        lock=dict(plan=digest(HERE/"design.json"),protocol=digest(HERE/"protocol.md"),
                  version=VERSION,index=INDEX,network=digest(r.out/"network.json"),sources=src)
        dump(r.out/"lock.json",lock)
        contract=read(STUDY/"run_contract.json")
        contract.update(hypothesis="同向货量扩大即可让同点整车达标且改善公司收益。提前预留不影响原委托时效与支出。",
            changed_variable="同日重复、可调货谱、车长、报价、目的点限制、班距、退出时点、补购、等待、退款",
            datasets=[{"name":"LY-LOAD-1.0 frozen DEV","sha256":INDEX},{"name":"12/25 network","sha256":N_SHA}],
            data_split_policy="Development only. One day included in the existing 30 days. No holdout.",
            metrics={"primary":"same obligation incremental fen with 3000/truck",
                     "secondary":["eligible tickets per day","revenue ceiling","capacity","deadline","fallback"]},
            hard_gates=["whole orders", "safety verified for dispatch", "scan48", "service","authority",
                        "fleet","profit by truck","positive company increment"],
            time_budget_seconds=600,seed_policy="frozen 20261215, no new draws",repetitions=1,
            hardware="local CPU",environment=r.m["environment"],
            commands=["python -B -X utf8 -m experiments.linyi_lane_scale."+k for k in ("reproduce","register")],
            failure_statuses=["FAILED","NO_GO","UNKNOWN"],
            notes=["诊断性开发分析，已知前次结果，不做独立统计推断。"])
        dump(r.out/"registered.json",contract)
        dump(STUDY/"inputs/registered.json",contract)
        r.note(f"Bound {len(src)} upstream files, public network and scenario constants")


if __name__=="__main__":
    main()
