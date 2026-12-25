"""Plot the prespecified trajectory effects and mean cash cost from the frozen tables."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import fontManager


def read(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def draw(batch):
    rows=read(batch/"tables/paired-effects.csv")
    methods=read(batch/"tables/main-methods.csv")
    fonts={f.name for f in fontManager.ttflist}
    chosen=next((v for v in ("Microsoft YaHei","SimHei","Noto Sans CJK SC") if v in fonts),None)
    if not chosen:
        raise ValueError("需要已安装中文字体以导出研究图")
    plt.rcParams.update({"font.family":chosen,"axes.unicode_minus":False,"font.size":10,"axes.spines.top":False,
                         "axes.spines.right":False,"axes.edgecolor":"#9ba6ae","axes.axisbelow":True})
    fig,(a,b)=plt.subplots(1,2,figsize=(11.8,4.5),gridspec_kw={"width_ratios":[1.08,1]})
    colors={"normal":"#17687a","peak":"#b45026"}
    names={"normal":"常态","peak":"到货波峰"}
    for f in ("normal","peak"):
        x=sorted(100*float(r["J_saving_ratio"]) for r in rows if r["family"]==f)
        a.step(x,[100*(i+1)/len(x) for i in range(len(x))],where="post",lw=2,label=names[f],color=colors[f])
    a.axvline(0,lw=1,color="#30373c")
    a.axvline(2,lw=1,color="#737b84",ls="--")
    a.set(title="同一轨迹上，反馈带来的费用变化",xlabel="J 相对最强非反馈对照的节省率（%）",ylabel="累计轨迹占比（%）",ylim=(0,103))
    a.grid(axis="y",alpha=.18); a.legend(loc="lower right",frameon=False)
    for off,f in ((-.12,"normal"),(.12,"peak")):
        vals=[float(r["mean_cost_yuan"])/10000 for r in methods if r["family"]==f]
        b.scatter(vals,[i+off for i in range(len(vals))],s=55,color=colors[f],label=names[f],zorder=3)
    b.set_yticks(range(5),["P0D0","P1D0","P0D1","P1D1","J"]);b.invert_yaxis()
    b.set(title="五种方法的整条轨迹应付费用",xlabel="每条轨迹平均费用（万元）")
    b.grid(axis="x",alpha=.18);b.legend(loc="lower right",frameon=False)
    fig.subplots_adjust(left=.08,right=.98,bottom=.22,top=.82,wspace=.32)
    fig.text(.08,.055,"正值表示 J 节省费用。虚线为预登记 2% 门槛。每个样本对应一次完整四线场站轨迹。",fontsize=9,color="#535c63")
    fig.savefig(batch/"figures/main-comparison.png",dpi=175,bbox_inches="tight",facecolor="white")
    plt.close(fig)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch",type=Path)
    draw(p.parse_args().batch.resolve())

