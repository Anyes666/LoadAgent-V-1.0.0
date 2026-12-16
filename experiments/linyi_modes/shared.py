"""Pinned contract and common definitions."""
from .archive import STUDY, HERE, read, check, ROOT, digest

DESIGN=read(HERE/"design.json")
PLAN_HASH="b45e3b1b66c32ec35e63198cf2dd40684a94455245ff0e415353d962a1a21927"
BASE=["shared.py","protocol.md","design.json"]
LAYOUT=["layout.py","fixed_space.py",ROOT/"experiments/linyi_service/strip.py"]
DELAY=DESIGN["tenderBeforeS"]
DEADLINE=DESIGN["scanDeadlineS"]
GOAL=DESIGN["targetFen"]
MODES=[s[0] for s in DESIGN["scenarios"]]
BILL=16*10**9

def lock(r):
    frozen=read(r.pin("plan",STUDY/"inputs/planned.json",PLAN_HASH,"registered operating assumptions"))
    check(all(digest(HERE/k)==sha for k,sha in frozen["inputs_sha256"].items()),"study drift")
    base=DESIGN["source"]
    r.get(base,"evidence.json","grounds")
    check(r.m["data_hash"][base]==frozen["evidence_sha256"],"historic evidence drift")

def ceildiv(num,den):
    return -(-num//den)

def warehouse(r,days,arm):
    ledger=read(r.frozen(f"统一实验数据集/D2/{days}_{arm}.json"))
    actual=read(r.frozen(f"经营证据/原生运行/D2_{days}天/result.json"))[arm]
    check(not ledger["trips"] and not actual["trips"] and actual["own"]==0,"self service newly active")
    return ledger["ledger"],actual["events"]
