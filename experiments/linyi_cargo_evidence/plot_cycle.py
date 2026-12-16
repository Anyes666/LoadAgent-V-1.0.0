"""Plot an anonymized single-piece cycle from verified native traces.

Usage: python -B experiments/linyi_cargo_evidence/plot_cycle.py [BATCH] [--output-dir DIR]
The batch manifest locates the private derived files relative to the workbench parent.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
from matplotlib.patches import FancyBboxPatch, Rectangle

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BATCH = ROOT / 'artifacts/linyi_cargo_evidence/RUN_20261214_162745_evidence'
DEFAULT_OUT = ROOT / 'docs/research/临沂货物适配_LY-CARGO-FIT-1.2/figures'
parser = argparse.ArgumentParser()
parser.add_argument('batch', nargs='?', type=Path, default=DEFAULT_BATCH)
parser.add_argument('--output-dir', type=Path, default=DEFAULT_OUT)
args = parser.parse_args()
manifest = json.loads((args.batch / 'manifest.json').read_text(encoding='utf-8'))
private = ROOT.parent / manifest['private_output']
files = ('unit/native_traces.jsonl.gz', 'unit/unit_probe.json')
for name in files:
    actual = hashlib.sha256((private / name).read_bytes()).hexdigest()
    if actual != manifest['private_hashes'][name]:
        raise ValueError(f'SHA-256 mismatch: {name}')
probe = json.loads((private / files[1]).read_text(encoding='utf-8'))
with gzip.open(private / files[0], 'rt', encoding='utf-8') as stream:
    traces = [json.loads(line) for line in stream]
if len(probe['cases']) != len(traces):
    raise ValueError('Trace and probe case counts differ')
for case, trace in zip(probe['cases'], traces):
    if case['pieces'] != trace['lot']['pieces'] or case['article_mm'] != trace['lot']['article']:
        raise ValueError('Trace and probe ordering mismatch')
selected = [t for c, t in zip(probe['cases'], traces) if c['status'] == 'PASS' and c['pieces'] == 1]
if len(selected) != 7:
    raise ValueError('Expected seven passing single-piece model cases')
signature = lambda t: [(x[0], x[1], x[2], x[9]) for x in t['legs']]
if any(signature(t) != signature(selected[0]) for t in selected[1:]):
    raise ValueError('Selected action sequences differ')
t = selected[0]
ops = [(x[1], x[2], x[3]) for x in t['ops']]
if ops != [('ISSUE', 0, 21), ('ASSEMBLE', 21, 40), ('RECYCLE', 40, 74), ('FILM', 74, 141)]:
    raise ValueError('Unexpected cycle stages')
lookup = {(a,b,c,d) for a,b,c,d in signature(t)}
required = [('GRIP',21,25,'RESET'),('GRIP',25,27,'ENGAGE'),('GRIP',27,29,'LIFT_CASE'),('GRIP',29,32,'CARRY_CASE'),('GRIP',32,34,'SET_CASE'),('GRIP',34,36,'OPEN_GRIP'),('GRIP',36,40,'HOME_GRIP'),('UNIT#0',27,29,'LIFT_CASE'),('UNIT#0',29,32,'CARRY_CASE'),('UNIT#0',32,34,'SET_CASE'),('FILM',133,135,'CUT_FILM'),('FILM',135,141,'RING_STOP'),('LABEL',133,134,'LABEL_INDEX'),('LABEL',134,136,'LABEL_APPROACH'),('LABEL',136,138,'PRINT_PRESS'),('LABEL',138,140,'LABEL_RETRACT'),('LABEL',140,141,'LABEL_HOME')]
if not set(required).issubset(lookup):
    raise ValueError('Required action intervals are missing')
font = Path('C:/Windows/Fonts/msyh.ttc')
if not font.exists():
    raise FileNotFoundError(font)
matplotlib.rcParams.update({'font.family':FontProperties(fname=str(font)).get_name(), 'svg.fonttype':'path', 'axes.unicode_minus':False})
navy, teal, slate, amber = '#173a5b','#187b78','#617f96','#b77926'
fig=plt.figure(figsize=(18,11.6),facecolor='white')
ax=fig.add_axes([0,0,1,1]); ax.set_xlim(0,1800); ax.set_ylim(1160,0); ax.axis('off')
def text(x,y,s,size=18,color=navy,weight='normal',**kw): ax.text(x,y,s,fontsize=size,color=color,fontweight=weight,va='center',**kw)
def box(x,y,w,h,fc,ec): ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle='round,pad=0,rounding_size=15',facecolor=fc,edgecolor=ec,linewidth=1.3))
def bar(x,y,w,h,color): ax.add_patch(Rectangle((x,y),w,h,facecolor=color,edgecolor='white',linewidth=2))
text(72,65,'单件模型工况操作时序',27,weight='bold')
text(72,108,'七个匿名通过工况的动作顺序一致 · 相对时间以秒计',17,slate)
ax.plot([72,1728],[145,145],color='#d5e2e9',lw=1.2)
text(72,185,'连续工序',21,weight='bold')
text(1728,185,'全程 141 秒',17,teal,'bold',ha='right')
x0, width, top, height = 160,1490,225,72
stages=[('发托',0,21,'#527a97'),('码放',21,40,'#187b78'),('空托盘回收',40,74,'#6a9c9b'),('缠膜与贴标',74,141,'#d19b50')]
for name,start,end,col in stages:
    x=x0+width*start/141; w=width*(end-start)/141
    bar(x,top,w,height,col); text(x+w/2,top+35,name,17,'white','bold',ha='center')
for sec in [0,21,40,74,141]:
    x=x0+width*sec/141; ax.plot([x,x],[top+height,top+height+10],color=slate,lw=1); text(x,top+height+28,str(sec),14,slate,ha='center')
text(1670,top+height+28,'秒',14,slate)
text(72,383,'码放动作展开',21,weight='bold')
text(1728,383,'21–40 秒',16,teal,'bold',ha='right')
box(72,411,1656,300,'#f3f8f8','#c2dfdb')
startx,endx=250,1670
sx=lambda v: startx+(v-21)/(40-21)*(endx-startx)
text(218,480,'吸具',17,navy,'bold',ha='right'); text(218,565,'货物',17,navy,'bold',ha='right')
for v in [21,25,27,29,32,34,36,40]:
    x=sx(v); ax.plot([x,x],[442,626],color='#d5e5e3',lw=1); text(x,652,str(v),14,slate,ha='center')
for a,b,label,col in [(21,25,'对位','#527a97'),(25,27,'下探','#527a97'),(27,29,'提升',teal),(29,32,'横移',teal),(32,34,'下放',teal),(34,36,'松开','#527a97'),(36,40,'回位','#527a97')]:
    bar(sx(a),455,sx(b)-sx(a),50,col); text((sx(a)+sx(b))/2,480,label,14,'white','bold',ha='center')
for a,b,label in [(27,29,'提升'),(29,32,'横移'),(32,34,'下放')]:
    bar(sx(a),540,sx(b)-sx(a),50,'#56aaa1'); text((sx(a)+sx(b))/2,565,label,14,'white','bold',ha='center')
text(970,684,'27–34 秒吸具与货物同步运动',16,teal,'bold',ha='center')
text(72,759,'缠膜末段与贴标并行',21,weight='bold')
text(1728,759,'133–141 秒',16,amber,'bold',ha='right')
box(72,787,1656,235,'#fff8ed','#efd2a9')
tx=lambda v: startx+(v-133)/8*(endx-startx)
for v in range(133,142):
    x=tx(v); ax.plot([x,x],[805,960],color='#eedfc9',lw=1); text(x,989,str(v),14,slate,ha='center')
text(218,840,'缠膜机构',16,navy,'bold',ha='right'); text(218,920,'贴标机构',16,navy,'bold',ha='right')
for a,b,label,col in [(133,135,'切膜','#b77926'),(135,141,'停环','#c7944a')]:
    bar(tx(a),817,tx(b)-tx(a),46,col); text((tx(a)+tx(b))/2,840,label,15,'white','bold',ha='center')
for a,b,label in [(133,134,'定位'),(134,136,'靠近'),(136,138,'打印压贴'),(138,140,'退回'),(140,141,'复位')]:
    bar(tx(a),897,tx(b)-tx(a),46,teal); text((tx(a)+tx(b))/2,920,label,14,'white','bold',ha='center')
text(72,1072,'两个机构在同一时间轴并行，时长不重复相加。',16,navy)
text(72,1110,'基于隔离的低精度刚体运动模型轨迹，不代表现场实测或设备放行。',15,slate)
args.output_dir.mkdir(parents=True,exist_ok=True)
fig.savefig(args.output_dir/'cycle.svg',facecolor='white')
fig.savefig(args.output_dir/'cycle.png',dpi=100,facecolor='white')
print('Verified hashes and identical action sequences for seven cases; wrote cycle.svg and cycle.png')
