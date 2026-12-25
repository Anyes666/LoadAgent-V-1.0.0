"""Finalize manifests and the claim index after all required evidence has been verified."""
import argparse
import json
import shutil
from collections import Counter
from pathlib import Path

from .budget import ROOT,now,read_jsonl
from .main_analysis import table
from .runner import encoded,filehash,load,sha


def close(root):
    f=load(root/"freeze.json")
    main=load(root/"tables/conclusion.json")
    audited=load(root/"review/final-audit.json")
    checks=load(root/"review/postflight.json")
    if audited["status"]!="PASS" or any(not x for x in checks["required"].values()):
        raise ValueError("部分验收尚未通过")
    ledger=read_jsonl(root/"budget.jsonl")
    done=[r for r in ledger if r["event"]=="end"]
    if {r["id"] for r in ledger if r["event"]=="start"}!={r["id"] for r in done}:
        raise ValueError("仍有未结算进程")
    final_done={r["id"] for r in done if r["id"] in f["cases"] and r["status"]=="SUCCESS"}
    if final_done!=set(f["cases"]):
        raise ValueError("冻结名单和成功退出记录不一致")
    per_batch=Counter()
    for row in ledger:
        per_batch[row["batch"]]+=row.get("seconds",0)
    if max(per_batch.values())>3600 or sum(per_batch.values())>43200:
        raise ValueError("累计预算边界不匹配")
    manifest=load(root/"manifest.json")
    inputs={p.stem:filehash(p) for p in (root/"inputs").glob("*.json")}
    sums=dict(total_charged_s=sum(per_batch.values()),by_batch_s=dict(sorted(per_batch.items())),
              recorded_child_process_s=sum(r["seconds"] for r in done),
              external_recorded_or_conservative_s=sum(r.get("seconds",0) for r in ledger if r["event"]=="external"),
              total_cap_s=43200,unspent_s=43200-sum(per_batch.values()),
              note="同一模拟子步骤只计一次。外部角色短测的实测或保守汇总另列。阅读、编码和等待的墙钟另记。")
    (root/"tables/budget-summary.json").write_text(json.dumps(sums,ensure_ascii=False,indent=2),encoding="utf-8")
    manifest.update(status="SUCCESS",end=now(),mode="SIMULATION",git_dirty=True,
        data_hash=sha(encoded(inputs)),input_sha256=inputs,source_identity=f["source"],
        source_snapshot="source/"+f["source"]+"/files.json",config_hash=filehash(root/"freeze.json"),
        verification="review/final-audit.json",postflight_checks="review/postflight.json",
        config="freeze.json",random_seed="freeze.json, specs/*",environment="environment.json",
        budget="tables/budget-summary.json",frozen_method_runs=len(f["cases"]),independent_main_pairs=main["pairs"],exit_code=0,
        report="report/EXPERIMENT_REPORT.md",command="python -B -X utf8 -m experiments.joint_research.frozen_run <batch> --guard 90",
        source_bundle="delivery/joint-research-source.zip",scope="限定模拟合同的工程及实验交付；企业现场有效性未知")
    (root/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    contract=load(root/"run_contract.json");contract["status"]="COMPLETED";contract["end"]=manifest["end"]
    (root/"run_contract.json").write_text(json.dumps(contract,ensure_ascii=False,indent=2),encoding="utf-8")
    claims=[
        ("B0","VERIFIED","原三日基线及当前准备入口与历史输出逐文件一致","raw/original-3d/parity.json;raw/current-legacy-entry/parity.json"),
        ("G1","VERIFIED","四线路、24月台合成输入及模板来源可核对，三日历史输入为构造物性","tables/historical-transfer.csv;inputs/hybrid-three-day.json"),
        ("G2","VERIFIED","原票/HU、交接、物理、资源及现金通过冻结轨迹独立复算","review/final-audit.json"),
        ("G3","LIMITED","五方法交互与反馈的现金点估计、服务门槛与区间仅针对冻结生成器","tables/conclusion.json;tables/paired-effects.csv"),
        ("G4-S","LIMITED","四线/24月台结构、目标及紧张画像的服务、费用和计算分开报告","tables/scale-frozen-runs.csv;tables/scale-frozen-lines.csv"),
        ("G4-F","LIMITED","隐藏世界相同的尺寸制度和整数拆分测试具有模型内证据","tables/field-frozen-runs.csv;tables/field-frozen-splits.csv"),
        ("G5","VERIFIED","区间、业务复现、真实后端只读回放和源码交付经过实际核验","review/postflight.json;delivery/source-files.json;tables/budget-summary.json"),
    ]
    table(root/"claims.csv",[dict(id=k,status=s,claim=c,evidence_paths=p) for k,s,c,p in claims])
    return sums


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch",type=Path)
    print(json.dumps(close(p.parse_args().batch.resolve()),ensure_ascii=False))

