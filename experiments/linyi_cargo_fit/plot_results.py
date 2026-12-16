import argparse
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.font_manager import FontProperties

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / 'artifacts/linyi_cargo_fit/RUN_20261214_160935_fit'
OUT = ROOT / 'docs/research/临沂货物适配_LY-CARGO-FIT-1.2/figures'
FONT = Path('C:/Windows/Fonts/msyh.ttc')
if not FONT.exists():
    raise FileNotFoundError(f'需要本机中文字体 {FONT}')
matplotlib.rcParams.update({'font.family': FontProperties(fname=str(FONT)).get_name(), 'svg.fonttype': 'path', 'axes.unicode_minus': False})

p = argparse.ArgumentParser(description='从汇总结果绘制单日货物适配图')
p.add_argument('batch_dir', nargs='?', type=Path, default=DEFAULT)
a = p.parse_args()
s = json.loads((a.batch_dir / 'summary.json').read_text(encoding='utf-8'))
c, d, sen = s['cells'], s['diagnostics']['nominal_coordinate_distribution'], s['sensitivity']
pool, nominal, strict = [c[k]['tickets'] for k in ('NARROW_BUILT', 'NARROW_NOMINAL', 'NARROW_STRICT')]
only_label, only_grab, both = c['LABEL_ONLY_FAIL']['tickets'], c['INDEX_ONLY_FAIL']['tickets'], c['BOTH_FAIL']['tickets']
assert strict == d['ok_ok'] and sum((strict, only_label, only_grab, both)) == nominal
levels = (90, 100, 110)
grid = {(r['depth_pct'], r['width_pct']): r['nominal']['tickets'] for r in sen['grid']}
assert set(grid) == {(i,j) for i in levels for j in levels} and grid[(100,100)] == nominal
assert sen['pool']['tickets'] == pool
navy, teal, muted, amber = '#173a5b', '#187b78', '#617f96', '#b77926'
fig = plt.figure(figsize=(18, 9.4), facecolor='white')
ax = fig.add_axes([0,0,1,1]); ax.set_xlim(0,1800); ax.set_ylim(940,0); ax.axis('off')
def txt(x,y,t,size=20,color=navy,weight='normal',**kw):
    ax.text(x,y,t,fontsize=size,color=color,fontweight=weight,va='center',**kw)
def box(x,y,w,h,fc,ec,rad=15):
    ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle=f'round,pad=0,rounding_size={rad}',facecolor=fc,edgecolor=ec,linewidth=1.5))
txt(72,65,'单日货物适配研究结果',27,weight='bold')
txt(72,108,'普通核查池中的条件筛选与形状敏感性',17,muted)
ax.plot([72,1728],[145,145],color='#d5e2e9',lw=1.2)
txt(72,190,'筛选与坐标核对',22,weight='bold')
txt(935,190,'形状比例敏感性',22,weight='bold')
txt(72,229,'单日普通核查池',16,muted)
# Count cards
for x,w,n,label,fc,ec in [(72,220,pool,'普通核查','#f2f7fa','#c6dae5'),(345,220,nominal,'名义通过','#eef8f6','#b5ddd6'),(618,220,strict,'两项坐标均通过','#eef8f6','#b5ddd6')]:
    box(x,257,w,132,fc,ec)
    txt(x+w/2,302,str(n),31,teal if x>72 else navy,'bold',ha='center')
    txt(x+w/2,352,label,16,navy,ha='center')
for x in (302,575):
    ax.add_patch(FancyArrowPatch((x,323),(x+32,323),arrowstyle='-|>',mutation_scale=19,linewidth=1.8,color=muted))
txt(72,435,f'名义通过 {nominal} 票的坐标核对构成',17,weight='bold')
# segmented counts use full 74 denominator
x0,y0,w,h=72,467,766,67
segments=[(strict,'两项通过',teal),(only_label,'仅贴标', '#dfa953'),(only_grab,'仅抓放','#c98d3c'),(both,'共同','#a9672f')]
x=x0
for n,label,col in segments:
    width=w*n/nominal
    ax.add_patch(Rectangle((x,y0),width,h,facecolor=col,edgecolor='white',linewidth=2))
    txt(x+width/2,y0+34,str(n),19,'white','bold',ha='center')
    x+=width
# separate legend avoids narrow-bar truncation
for x,n,label,col in [(72,strict,'两项通过',teal),(263,only_label,'仅贴标不通过','#dfa953'),(465,only_grab,'仅抓放不通过','#c98d3c'),(670,both,'两项均不通过','#a9672f')]:
    ax.add_patch(Rectangle((x,560),13,13,facecolor=col,edgecolor='none'))
    txt(x+21,567,f'{label} {n}',13,navy)
box(72,615,766,105,'#fff8ed','#efc997')
txt(94,650,'坐标结果来自仿真核验',17,amber,'bold')
txt(94,686,'不代表实物设备故障或现场放行结果',15,navy)
# heatmap rows depth, columns width
vals=np.array([[grid[(depth,width)] for width in levels] for depth in levels])
cmap=LinearSegmentedColormap.from_list('restrained',['#f1f7f6','#b0d8d1','#3d918b'])
norm=Normalize(vmin=0,vmax=pool)
hx,hy,cell=1090,280,127
txt(hx+cell*1.5,247,'宽 / 高比例 →',16,navy,'bold',ha='center')
txt(1005,220,'长 / 高比例 ↓',15,navy,'bold',ha='center')
for j,v in enumerate(levels): txt(hx+cell*(j+.5),268,f'{v}%',13,muted,ha='center')
for i,v in enumerate(levels):
    txt(hx-20,hy+cell*(i+.5),f'{v}%',13,muted,ha='right')
    for j in range(3):
        ax.add_patch(Rectangle((hx+j*cell,hy+i*cell),cell,cell,facecolor=cmap(norm(vals[i,j])),edgecolor='white',linewidth=3))
        txt(hx+(j+.5)*cell,hy+(i+.5)*cell,str(vals[i,j]),26,navy,'bold',ha='center')
        if i==1 and j==1:
            ax.add_patch(Rectangle((hx+j*cell+4,hy+i*cell+4),cell-8,cell-8,fill=False,edgecolor=amber,linewidth=2.5))
# restrained color scale, fixed complete sample range
sm=plt.cm.ScalarMappable(norm=norm,cmap=cmap); cbax=fig.add_axes([0.852,0.297,0.012,0.405]); cb=fig.colorbar(sm,cax=cbax,ticks=[0,pool]); cb.outline.set_visible(False); cb.ax.tick_params(labelsize=11,length=0,colors=muted); cb.ax.set_title('票',fontsize=12,color=muted,pad=8)
txt(935,720,f'分母 {pool} 票    基准 {sen["baseline"]["tickets"]} 票    九格交集 {sen["intersection"]["tickets"]} 票    并集 {sen["union"]["tickets"]} 票',14,navy)
box(72,784,1656,90,'#f4f7f9','#f4f7f9')
txt(96,816,'名义通过包含整票暂存和车型必要条件，不含贴标与抓放坐标要求。',15,navy)
txt(96,851,'敏感性结果仅描述九种设定，不推断真实包装分布或实际装车、设备放行。',15,muted)
OUT.mkdir(parents=True,exist_ok=True)
fig.savefig(OUT/'fit_results.svg',facecolor='white')
fig.savefig(OUT/'fit_results.png',dpi=100,facecolor='white')
