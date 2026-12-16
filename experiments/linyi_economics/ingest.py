"""Pinned snapshots. All per-ticket and any source-label mappings remain external."""
from experiments.linyi_calibration import archive as cal
from .archive import ROOT, check, read, digest
from .register import SPEC, FIXED, verify
from .atoms import check_scope, fleet_rows

REG = "RUN_20261216_011629_register"
REG_SHA = "21f6fa04fd569a757d1d86797af0c63fbf83e7d87199142d24fa2a2ef0182efd"
DEPS = FIXED + ["atoms.py", "ingest.py"]


def dataset(r, fees=False):
    r.seal(REG, REG_SHA)
    verify(r, REG)
    m = SPEC
    paths = {}
    for k in ("model", "profiles", "groups", "anchors", "CONT_vehicles", "history/EXT",
              "history/LOCAL", "history/buses"):
        paths[k] = r.old("data/" + k + ".json")
    for k in ("rate", "ceilings", "coverage", "previous/30/summary"):
        paths[k] = r.old("receipts/" + k + ".json")
    for k in ("EXT", "LOCAL"):
        check(digest(paths["history/" + k]) == digest(r.previous("data/30/tickets/" + k + ".json")),
              "not the same earlier history")
    paths["local_buses"] = r.previous("data/30/carrier/LOCAL.json")
    check(digest(paths["history/buses"]) == digest(r.previous("data/30/carrier/EXT.json")),
          "wrong carrier history")
    if fees:
        parent = read(r.pin("cal_parent", cal.OUT / m["feeSource"] / "manifest.json",
                            m["feeParent"], "LY-CAL DEV only"))
        check(parent["private_hashes"]["fees.json"] == m["feeHash"] and parent["status"] == "SUCCESS",
              "fee batch")
        paths["fees"] = r.pin("cal_fees", cal.CONTROL / m["feeSource"] / "fees.json",
                              m["feeHash"], "earlier F11 development ticket fees")
        dic = r.pin("schema", ROOT / "research/r32_real_data_audit/Data_Dictionary.md",
                    m["dictionary"], "field names only, no other observations")
        text = dic.read_text(encoding="utf-8-sig")
        f11 = text.split("## F11 ")[1].split("## F12 ")[0]
        f09 = text.split("## F09 ")[1].split("## F10 ")[0]
        check("运单号" in f11 and "发货部门" in f11 and "发车批次" not in f11 and
              "任务号" not in f11 and "改配" not in f11 and "运单号" not in f09, "dictionary change")
    return paths


def shared(paths):
    d = {k: read(paths[k]) for k in ("model","profiles","rate","CONT_vehicles")}
    check_scope(SPEC, d["model"], d["profiles"], d["rate"])
    d["trucks"] = fleet_rows(SPEC, d["CONT_vehicles"])
    return d
