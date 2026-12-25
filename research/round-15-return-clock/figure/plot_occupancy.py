"""Plot fleet commitments using the archived events, including their order within a second."""
import argparse
import csv
from decimal import Decimal, ROUND_CEILING
import json
from pathlib import Path
import sys

import matplotlib as mpl
mpl.use("Agg")
from matplotlib import pyplot as plt, font_manager as fm


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = ROOT / "artifacts/four-lane-task-plan/RUN_20261119_201332_f075"
ROUND = ROOT / "artifacts/research-initiative/RUN_20261202_014000_return-clock"
TRACKS = (("original", "原 48 小时返场"), ("min_s", "单程样本最短"),
          ("median_s", "单程样本中位"), ("max_s", "单程样本最长"))


def get_series():
    ledger = [json.loads(x) for x in (BASE / "raw/world/events.jsonl").read_bytes().splitlines()]
    basis = json.loads((BASE / "inputs/timing_basis.json").read_text(encoding="utf8"), parse_float=Decimal)
    calls, departures, returns = {}, {}, {}
    for line, e in enumerate(ledger, 1):
        if e["kind"] == "CALLED":
            calls[e["vehicle_id"],e["cycle"]] = (e["t"], line)
        elif e["kind"] == "DISPATCH":
            departures[e["trip_id"]] = (calls[e["vehicle_id"],e["cycle"]], e["t"], e["route"])
        elif e["kind"] == "VEHICLE_RETURN":
            returns[e["trip_id"]] = e["t"], line
    first = min(calls.values())[0]
    curves = {}
    for key, _ in TRACKS:
        events = []
        for tid, (call, depart, route) in departures.items():
            release = returns[tid]
            if key != "original":
                duration = Decimal(basis["terminal_transit"][route][key])
                arrival = depart + int(duration.to_integral_value(rounding=ROUND_CEILING))
                if arrival > release[0]:
                    release = arrival, -1
            events.extend([(*call, 1, tid), (*release, -1, tid)])
        points = [(first-3600, 0, 0, "")]
        for second, line, delta, tid in sorted(events):
            points.append((second, line, points[-1][2]+delta, tid))
        assert points[-1][2] == 0 and min(n for _,_,n,_ in points) == 0
        curves[key] = points
    checked = json.loads((ROUND/"reviewer/recount.json").read_text(encoding="utf8"))
    assert max(n for _,_,n,_ in curves["original"]) == checked["original_clock_peak"]
    for k in ("min", "median", "max"):
        assert max(n for _,_,n,_ in curves[k+"_s"]) == checked["projections"][k]["peak_anonymous_d0"]
    return curves, first


def make_plot(destination, audit_package):
    sys.path.insert(0,str(audit_package))
    from audit_panel_alignment import require_matplotlib_panel_alignment
    curves, start = get_series()
    destination.mkdir(parents=True, exist_ok=True)
    with (destination/"车次占用事件.csv").open("w",encoding="utf-8-sig",newline="") as fp:
        writer=csv.writer(fp)
        writer.writerow(["时钟口径","模拟秒","同秒行序_合成释放为负一","占车数","触发车次"])
        for key,_ in TRACKS:
            writer.writerows((key,*p) for p in curves[key][1:])
    mpl.rcParams.update({"pdf.fonttype":42,"font.size":9,"axes.spines.top":False,
                         "axes.spines.right":False,"axes.linewidth":0.6,"axes.unicode_minus":False})
    fonts = Path("C:/Windows/Fonts")
    head = fm.FontProperties(fname=str(fonts/"msyhbd.ttc"))
    normal = fm.FontProperties(fname=str(fonts/"simsun.ttc"))
    fig,axes=plt.subplots(4,1,figsize=(7.7,5.55),sharex=True,sharey=True)
    fig.subplots_adjust(left=.215,right=.97,bottom=.123,top=.837,hspace=.27)
    fig.text(.04,.954,"同一批 23 趟运输的车队占用",ha="left",va="top",fontproperties=head,fontsize=17)
    fig.text(.04,.883,"虚线标出现有的 16 辆车，橙色标出同时需要第 17 辆车的时段。",ha="left",
             va="center",fontproperties=normal,fontsize=10.5)
    max_x=0
    for axis,(key,title) in zip(axes,TRACKS):
        pts=curves[key]
        xs=[(t-start)/3600 for t,_,_,_ in pts]; ys=[n for _,_,n,_ in pts]
        max_x=max(max_x,max(xs))
        axis.axhline(16,color="#667480",lw=.8,dashes=(4,3),zorder=1)
        axis.step(xs,ys,where="post",lw=1.5,color="#204f65",zorder=2)
        for i,(lo,hi) in enumerate(zip(xs,xs[1:])):
            if ys[i]>16:
                axis.fill_between([lo,hi],[16]*2,[ys[i]]*2,color="#d45b2b",alpha=.4,zorder=3)
                axis.hlines(ys[i],lo,hi,color="#a23e19",lw=2.25,zorder=4)
        peak=max(ys)
        axis.text(-.245,.70,title,transform=axis.transAxes,fontproperties=head,fontsize=10.5,va="center")
        axis.text(-.245,.32,f"峰值 {peak} 辆",transform=axis.transAxes,fontproperties=normal,
                  fontsize=10,color="#90370f" if peak>16 else "#40535b",va="center")
        axis.set_yticks([0,8,16])
        axis.set_ylim(-.7,19.5)
        axis.tick_params(labelsize=8,length=2,pad=3)
        axis.spines["left"].set_color("#90999b");axis.spines["bottom"].set_color("#90999b")
    axes[-1].set_xlim(-1,max_x+1.5); axes[-1].set_xticks(list(range(0,int(max_x)+1,12)))
    axes[-1].set_xlabel("自第一趟叫车起（小时）",fontproperties=normal,fontsize=10.5,labelpad=5)
    fig.canvas.draw()
    require_matplotlib_panel_alignment(fig,json_out=destination/"alignment.json",strict=True)
    fig.savefig(destination/"车次占用时间线.pdf")
    fig.savefig(destination/"车次占用时间线.png",dpi=220)
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=HERE)
    parser.add_argument("--audit-package",type=Path,required=True,help="Directory containing audit_panel_alignment.py")
    args=parser.parse_args()
    make_plot(args.out,args.audit_package)
