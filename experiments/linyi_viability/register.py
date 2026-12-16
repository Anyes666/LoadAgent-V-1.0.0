"""Pin study rules ahead of optional conditions and keep them unmodified."""
import shutil
from .archive import HERE,STUDY,Run,check,read,dump,digest
SPEC=read(HERE/"design.json")
FIXED=["design.json","protocol.md","register.py"]


def verify(r,tag):
    for key in FIXED:
        check(digest(HERE/key)==digest(r.get(tag,"source/experiments/linyi_viability/"+key,"register")),
              "study contract drift")
    return read(r.get(tag,"lock.json","register"))


def run():
    with Run("register","register",FIXED,design=SPEC) as r:
        before=SPEC["baseline"]
        r.seal(before,SPEC["hash"])
        base=read(r.get(before,"reproduced.json","repro"))
        check(base["old"]["business"]=="NO_GO" and base["old"]["technical"]=="PASS","baseline state")
        orig=read(STUDY/"run_contract.json")
        orig.update(hypothesis="现有装具在同点有限叠放下仍难达标。已预装且准许补货时，同日窗口可能改变五票的局部费用，但无法确认原货权益。",
             changed_variable="分开比较叠放层数与承压、货源的部门归属、固定合同叫车时点",
             datasets=["LY-OWN-1.0", "F09 pre-cutoff", "F11 existing DEV rows"],
             data_split_policy="原开发前缀，禁用独立保留集。不计重复为独立。",
             metrics=dict(primary="同货、同叫车方式下企业经营结余差额（分）",
                          secondary=["逐车目标与盈亏边界","货等车","车等货","扫描至离场","权益与完整履约"]),
             hard_gates=["整票与时钟/资源守恒","原批责任一致","逐车双口径及作业后毛利","时效与覆盖","实物与授权另核"],
             seed_policy="fixed LY-OWN pre-generated DEV stream, seed 20261215",repetitions=1,
             hardware=r.m["environment"]["os"],environment=r.m["environment"],
             commands=[r.m["command"]],failure_statuses=["NO_GO","EXECUTION_FAILED","TIMEOUT","UNVERIFIED"],
             notes=["首日另复跑一次。600 秒为单次原生仿真限时。上界不构造车单。"])
        data=dict(hashes={k:digest(HERE/k) for k in FIXED},study=orig,baseline=before)
        dump(r.out/"lock.json",data)
        dump(STUDY/"inputs/registered.json",orig)
        for key in FIXED[:2]:
            dst=STUDY/"inputs"/key
            check(not dst.exists(),"registration collision")
            shutil.copyfile(HERE/key,dst)


if __name__=="__main__":
    run()
