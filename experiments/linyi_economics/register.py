"""Pin study rules ahead of optional conditions and keep them unmodified."""
import shutil
from .archive import HERE,STUDY,Run,check,read,dump,digest
SPEC=read(HERE/"design.json")
FIXED=["design.json","protocol.md","register.py"]


def verify(r,tag):
    for key in FIXED:
        check(digest(HERE/key)==digest(r.get(tag,"source/experiments/linyi_economics/"+key,"register")),
              "study contract drift")
    return read(r.get(tag,"lock.json","register"))


def run():
    with Run("register","register",FIXED,design=SPEC) as r:
        before=SPEC["baseline"]
        r.seal(before,SPEC["hash"])
        base=read(r.get(before,"reproduced.json","repro"))
        check(base["old"]["business"]=="NO_GO" and base["old"]["technical"]=="PASS","baseline state")
        orig=read(STUDY/"run_contract.json")
        orig.update(hypothesis="同名同点不能识别改配权。制备退回增支涉及非材料成本。仅凭计费吨超过运价分界不能证明自主组车可行。",
             changed_variable="各模块分别考察货类证据、是否制备、同组委托结算与一辆整车的比较",
             datasets=["LY-VIA-1.0", "LY-OWN-1.0 EXT & LOCAL", "LY-CAL-1.0 F11 DEV fees"],
             data_split_policy="仅原开发范围，首日为30天前缀，不作独立重复，不读取留出数据。",
             metrics=dict(primary="同货同收入经营支出差额，分",
                          secondary=["权属未知数","计费吨与费用分界","48小时与3,000元目标","费用分解余差"]),
             hard_gates=["整票守恒","原始班次和时钟核对","分账余额无差","不以反事实放行"],
             seed_policy="sealed DEV 20261215, no resampling",repetitions=1,
             hardware=r.m["environment"]["os"],environment=r.m["environment"],
             commands=[r.m["command"]],failure_statuses=["NO_GO","EXECUTION_FAILED","TIMEOUT","UNVERIFIED"],
             notes=["仅原有事件和确定性核算。单次核心研究命令预算600秒。"])
        data=dict(hashes={k:digest(HERE/k) for k in FIXED},study=orig,baseline=before)
        dump(r.out/"lock.json",data)
        dump(STUDY/"inputs/registered.json",orig)
        for key in FIXED[:2]:
            dst=STUDY/"inputs"/key
            check(not dst.exists(),"registration collision")
            shutil.copyfile(HERE/key,dst)


if __name__=="__main__":
    run()
