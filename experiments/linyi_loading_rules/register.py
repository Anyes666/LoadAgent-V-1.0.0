import shutil
from .archive import HERE,STUDY,Run,digest,check,dump,read
from .inputs import SEALS,paths,SPEC,REPRO


def run():
    with Run("freeze","register",[*SEALS,"register.py"],design=SPEC) as r:
        r.note("Checking both input ledgers and locking the study")
        data=paths(r)
        original=read(STUDY/"run_contract.json")
        check(original["status"]=="PLANNED","not a blank contract")
        original.update(hypothesis="并排可改变部分装入判定。仅改变摆法不能使相同日组盈利。货权不变时三种采购的收益必须按同一底货义务核对。",
          metrics=dict(primary="同货公司结余增量，分",secondary=["原组时钟和装入","新增通过与退步","底列与具间静态压力",
                 "购位与补差","毛利 A 与登记 B","48 小时离场","按同原货的增量及费用余量"]),
          datasets=["LY-ECO-1.0 main and supplement","LY-VIA-1.0 accepted H09 DEV receipts"],
          changed_variable="按设计表逐项改变摆法、包装假设、采购或允许列数。多因素变化独立列示。",
          data_split_policy="只复用旧 1,399 票模板和 41,334 票扩展事件，未使用独立样本，不再抽样。",
          hard_gates=["整票、时间和现金守恒","不得混入额外原货收入","物理审批和固定凭据未知不放行","不得以窗口推断车次"],
          repetitions=1,seed_policy="sealed stream 20261215 / no new sampling",time_budget_seconds=600,
          hardware=r.m["environment"]["os"],environment=r.m["environment"],commands=[r.m["command"]],
          failure_statuses=["UNKNOWN","NO_GO","EXECUTION_FAILED","TIMEOUT"],
          notes=["预先知道上版结果和部分描述统计。本轮属于开发诊断，不做盲测或算法比较。"])
        payload=dict(files={k:digest(HERE/k) for k in SEALS},inputs={k:digest(p) for k,p in data.items()},
                    contract=original,reproduction=REPRO)
        dump(r.out/"lock.json",payload)
        dump(STUDY/"inputs/registered.json",original)
        for k in ("protocol.md","design.json","contract.md"):
            with (STUDY/"inputs"/k).open("xb") as f:f.write((HERE/k).read_bytes())
        r.note("Registered matched development slice and comparison assumptions")


if __name__=="__main__":
    run()
