"""Run independent-entry and frozen replay checks following the scheduled matrix."""
import argparse
import os
from pathlib import Path

from .budget import ROOT,timed
from .runner import load,save


def verify(root, archive):
    frozen=load(root/"freeze.json")
    if not all((root/"raw"/cid/"manifest.json").is_file() for cid in frozen["cases"]):
        raise ValueError("冻结轨迹尚未全部结案")
    r=str(root); group="postflight"
    def one(label,args,guard=180):
        if timed(root,label,group,args,guard=guard,final=True)!=0:
            raise RuntimeError("验收失败，请保留 "+label+" 日志")
    one("main-statistics",["-m","experiments.joint_research.main_analysis",r])
    one("main-figure",["-m","experiments.joint_research.figure",r])
    one("current-legacy-entry",["-m","experiments.joint_research.original",str(archive),
                                str(root/"raw/current-legacy-entry"),"--prepare-current"],220)
    one("repro-check",["-m","experiments.joint_research.reproduce",r,
                       "final-four-normal-41001-accurate-mixed-j",str(root/"review/frozen-repeat")])
    dev=root/"raw/confirm-dev-four-normal-301-accurate-mixed-j"
    one("proposal-trace",["-m","experiments.joint_research.proposal_trace","--archive",str(dev),
                          "--trip","TR000011","--output",str(root/"review/proposal-trace-example.json")])
    os.environ["JOINT_REPLAY_DEV_CASE"]=str(root/"raw/r4-normal-301-j")
    tests=[str(p) for p in sorted((ROOT/"tests").glob("test_joint_*.py"))]+["tests/test_competition_geometry.py"]
    one("final-affected-tests",["-m","pytest","-p","no:cacheprovider","-q","-rs",*tests])
    public=load(root/"raw/current-legacy-entry/parity.json")
    repeat=load(root/"review/frozen-repeat/comparison.json")
    trace=load(root/"review/proposal-trace-example.json")
    evidence=dict(required={"legacy_real_entry":all(public["byte_parity"].values()),
                            "frozen_replay":repeat["source_matches"] and repeat["business_outputs_match"],
                            "proposal_trace":trace["comparison"]["all_identical"],
                            "main_statistics":(root/"tables/conclusion.json").is_file(),
                            "chart":(root/"figures/main-comparison.png").is_file(),
                            "all_affected_tests":True},
                  test_log="logs/final-affected-tests.log",legacy="raw/current-legacy-entry/parity.json",
                  replay_business="review/frozen-repeat/comparison.json",proposal="review/proposal-trace-example.json")
    save(root/"review/postflight.json",evidence)
    return all(evidence["required"].values())


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch",type=Path)
    p.add_argument("old_archive",type=Path)
    a=p.parse_args()
    raise SystemExit(0 if verify(a.batch.resolve(),a.old_archive.resolve()) else 1)

