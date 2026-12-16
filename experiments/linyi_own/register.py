"""Before playing any arm: pin the questions, fees, failure states and source manifest."""
import shutil
from .archive import HERE, STUDY, OUT, Run, read, dump, digest, check

DESIGN=read(HERE/"design.json")
POLICY=["register.py","protocol.md","design.json"]


def verify(r,tag):
    for k in POLICY:
        check(digest(r.get(tag,"source/experiments/linyi_own/"+k,"register"))==digest(HERE/k),"design drift")
    return read(r.get(tag,"lock.json","register"))


def run():
    with Run("register","register",POLICY,design=DESIGN) as r:
        origin=DESIGN["origin"]
        check(digest(OUT/origin/"manifest.json")==DESIGN["originSha"],"audit identity")
        info=read(r.get(origin,"origin.json","origin"))
        check(info["verified"]["business"]=="NO_GO","unexpected upstream")
        raw=read(STUDY/"run_contract.json")
        raw.update(hypothesis="仅本仓难以支撑整车。可选择预装整批有机会覆盖整车开销，净增收仍取决于同货补装与回退成本。",
            changed_variable="控制权、货源合同、预留承诺及等效截面。每个配对只解释明确改变的因素。",
            datasets=["LY-CAL-1.0_D2","LY-MODE-1.0_DEV_F11","LY-MODE-1.0_masked_F09"],
            data_split_policy="既用开发前缀 1/7/14/30 天。禁止使用独立保留集。",
            metrics=dict(primary="同基础货条件下企业结余差额（分）",
                 secondary=["本仓自组票数","48h 超时票数","逐车双口径达标数","配额缺口","负担余量"]),
            hard_gates=["整票与资源守恒","真实模拟上车非空","时效","双口径金额","外部合同证据独立判断"],
            seed_policy="20261215, fixed nested prefixes",repetitions=1,
            hardware=r.m["environment"]["os"],environment=r.m["environment"],
            commands=["python -B -X utf8 -m experiments.linyi_own.register"],
            failure_statuses=["NO_GO","FAILED","TIMEOUT"],
            notes=["首日另跑一次，不当独立样本。600 秒限每次原生回放。无策略搜索。"])
        dump(r.out/"lock.json",dict(origin=origin,hashes={k:digest(HERE/k) for k in POLICY},study=raw))
        dump(STUDY/"inputs/preregistered.json",raw)
        for file in ("design.json","protocol.md"):
            target=STUDY/"inputs"/file
            check(not target.exists(),"pre-registration already exists")
            shutil.copyfile(HERE/file,target)

if __name__=="__main__":
    run()
