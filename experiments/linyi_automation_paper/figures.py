"""Generate the LY-AUTO-2.0 chapter figures from local simulation records.
Python 3.10, Matplotlib 3.9, NumPy 2, fontTools 4.62. Noto Sans SC variable font.
Run :: python figures.py --root CHAPTER --out NEW_DIRECTORY --cache SCRATCH
Supply --font if the Windows font path differs. Use --audit with a local QA script directory.
"""
import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path
import os
from datetime import datetime, timezone

import matplotlib as mpl
mpl.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Polygon, Circle
from matplotlib.font_manager import FontProperties
import numpy as np
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont


app=argparse.ArgumentParser(description=__doc__)
app.add_argument('--root',type=Path,required=True)
app.add_argument('--out',type=Path,required=True)
app.add_argument('--cache',type=Path,required=True)
app.add_argument('--font',type=Path,default=Path('C:/Windows/Fonts/NotoSansSC-VF.ttf'))
app.add_argument('--audit',type=Path)
app.add_argument('--only',default='12345678')
app.add_argument('--draft',action='store_true')
args=app.parse_args()
P=args.root
cache=args.cache
save=args.out
save.mkdir(exist_ok=True,parents=True)
cache.mkdir(exist_ok=True,parents=True)
if args.audit:
    sys.path.insert(0,str(args.audit))
    from audit_panel_alignment import require_matplotlib_panel_alignment
def read(f): return json.loads((P/f).read_text('utf-8-sig'))
def csvrows(f):
    with (P/'data'/(f+'.csv')).open(encoding='utf-8-sig',newline='') as h: return list(csv.DictReader(h))
cfg=read('source/parameters.json')
r=read('source/NORMAL.json')
trips=csvrows('trips')
summ=csvrows('scenarios')
g=cfg['geom']
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
os.environ['SOURCE_DATE_EPOCH']='1797206400'

def ttf(weight):
    loc=cache/('frozen-'+digest(args.font)[:10]+'-'+str(weight)+'.ttf')
    if not loc.exists():
        font=TTFont(str(args.font))
        names={a.axisTag for a in font['fvar'].axes}
        if 'wght' not in names:raise ValueError('Supply a Noto Sans SC variable TTF')
        instantiateVariableFont(font,{'wght':weight},inplace=True,updateFontNames=True)
        # Keep wall-clock metadata out of the embedded subset as well as the outer PDF.
        font.recalcTimestamp=False
        font['head'].modified=2082844800+int(os.environ['SOURCE_DATE_EPOCH'])
        font.save(loc)
    return str(loc)
regular,bold=ttf(400),ttf(700)
mpl.rcParams.update({'font.family':'sans-serif','font.sans-serif':['Noto Sans SC','Arial','DejaVu Sans'],
    'pdf.fonttype':42,'ps.fonttype':42,'svg.fonttype':'none','svg.hashsalt':'ly-auto-lab',
    'font.size':7.6,'axes.linewidth':0.65,'xtick.direction':'out','ytick.direction':'out',
    'savefig.facecolor':'white','figure.facecolor':'white','figure.dpi':144})
width_mm=183
CW=width_mm*72/25.4
M=1.5*72/25.4
W=CW-2*M
INK='#142F44'
SUB='#425768'
TEAL='#006B63'
NAVY='#27587F'
RUST='#A64613'
PLUM='#674C83'
LIGHT='#DAE2E8'
MUTE='#8097A9'
BACK='#F3F6F8'
PAL={TEAL:'#E5F3EF',NAVY:'#E9F1F8',RUST:'#FBEEE3',PLUM:'#F2EDF7',SUB:'#F0F3F5',INK:'#E8EDF0'}
def font(size=7.6,strong=False):
    return FontProperties(fname=bold if strong else regular,weight='bold' if strong else 'normal',size=size)
def new(h):
    fig=plt.figure(figsize=(CW/72,h/72))
    ax=fig.add_axes([M/CW,0,W/CW,1])
    ax.set_xlim(0,W);ax.set_ylim(h,0);ax.axis('off')
    return fig,ax
def label(ax,x,y,txt,sz=7.6,c=INK,strong=False,ha='left',angle=0,**kw):
    return ax.text(x,y,txt,fontproperties=font(sz,strong),color=c,ha=ha,va='center',
                   rotation=angle,rotation_mode='anchor',linespacing=1.3,zorder=10,**kw)
def block(ax,x,y,w,h,fc='white',ec='none',lw=.55,z=1):
    ax.add_patch(Rectangle((x,y),w,h,fc=fc,ec=ec,lw=lw,zorder=z,joinstyle='miter'))
def line(ax,pts,c=SUB,w=.8,ls='-',z=3):
    ax.plot(*zip(*pts),color=c,lw=w,ls=ls,solid_capstyle='butt',solid_joinstyle='miter',zorder=z)
def arrow(ax,pts,c=SUB,w=.85,dash=False,l=4.2,z=4):
    v=np.array(pts[-1],float)-np.array(pts[-2],float)
    v=v/np.linalg.norm(v)
    n=np.array([-v[1],v[0]])
    b=np.array(pts[-1])-v*l
    line(ax,list(pts[:-1])+[b+v*.4],c,w,(0,(3,2)) if dash else '-',z)
    ax.add_patch(Polygon([pts[-1],b+n*l*.47,b-n*l*.47],closed=True,fc=c,ec='none',zorder=z))
def dot(ax,x,y,c,s=2,z=5):
    ax.add_patch(Circle((x,y),s,facecolor=c,edgecolor='white',lw=.6,zorder=z))
def node(ax,x,y,w,h,head,info='',c=TEAL):
    block(ax,x,y,w,h,PAL[c],c,.62,2)
    label(ax,x+w/2,y+h/2-(5.4 if info else 0),head,8,c,True,'center')
    if info:label(ax,x+w/2,y+h/2+5.9,info,7.2,SUB,False,'center')
def panel(ax,letter,x,y,heading):
    label(ax,x,y,letter,9.2,INK,True)
    label(ax,x+14,y,heading,8.5,INK,True)
def publish_svg(path):
    # Matplotlib's viewBox unit is 1 pt. Keep live text, with explicit presentation
    # attributes to avoid CSS shorthand ambiguities in editors and XML importers.
    xml=path.read_text(encoding='utf-8')
    xml=re.sub(r'<!DOCTYPE svg PUBLIC[^>]+>\s*','',xml)
    def unpack(m):
        attr,weight,pt,family=m.groups()
        extra=family.replace("'Arial'", "'Microsoft YaHei', 'PingFang SC', 'Arial'")
        return (f'<text font-size="{pt}" font-weight="{weight or 400}" '
                f'font-family="{extra}" style="{attr}')
    xml=re.sub(r'<text style="([^"]*?)font: (?:(\d{3}) )?([0-9.]+)px ([^;"]+); ?',unpack,xml)
    if 'font: 'in xml:raise ValueError('Unknown SVG font declaration in '+str(path))
    path.write_text(xml,encoding='utf-8',newline='\n')

def emit(fig,name,panels=None):
    fig.canvas.draw()
    if panels is not None and args.audit:
        review=require_matplotlib_panel_alignment(fig,axes=panels,
            panel_ids=list('abcdefgh')[:len(panels)],
            row_groups=[list(x)for x in ('ab','cd','ef','gh')] if len(panels)==8 else [],
            column_groups=[list('aceg'),list('bdfh')] if len(panels)==8 else [list('abcdefgh')[:len(panels)]],
            json_out=cache/(name+'.alignment.json'),overlay_svg=cache/(name+'.axes.svg'))
        print(name,'axes',review.get('verdict','checked'))
    if args.draft:fig.savefig(cache/(name+'.png'),dpi=320)
    if not args.draft:
        fig.savefig(save/(name+'.pdf'),dpi=425,metadata={'Title':name,'Creator':'LY-AUTO-2.0 / Matplotlib',
            'CreationDate':datetime(2026,12,14,tzinfo=timezone.utc)})
        fig.savefig(save/(name+'.svg'),dpi=425,metadata={'Title':name,'Date':'2026-12-14'})
        publish_svg(save/(name+'.svg'))
        fig.savefig(save/(name+'.png'),dpi=600)
        fig.savefig(cache/(name+'.tiff'),dpi=600,
                    pil_kwargs={'compression':'tiff_lzw'})
    plt.close(fig)
    print(name,'rendered',flush=True)

def framework():
    fig,ax=new(257)
    # Data provenance and mechanism are distinct. Connect comparable outputs once.
    panel(ax,'a',6,9,'输入与边界')
    panel(ax,'b',6,87,'事件生成与复核')
    panel(ax,'c',6,184,'可观测量与解释范围')
    for x,c,title,a,b in [(6,NAVY,'历史资料','12 条候选专线 · 25 个点','限定地理范围与命名'),
                           (176,TEAL,'构造的班次输入','40 票 · 46 托 · 8 趟车','冻结归属、装载顺序及位置'),
                           (346,PLUM,'规则与工程假设','作业节拍 · 容量 · 互锁','时间窗与异常触发条件')]:
        block(ax,x,21,158,47,PAL[c])
        block(ax,x,21,2.2,47,c)
        label(ax,x+10,31,title,8.2,c,True)
        label(ax,x+10,44,a)
        label(ax,x+10,56,b,7.3,SUB)
    # Both implementations consume identical parameters. Historical records only frame scenario.
    arrow(ax,[(164,44),(176,44)],NAVY)
    line(ax,[(255,68),(255,76),(425,76),(425,68)],SUB)
    line(ax,[(313,76),(313,93),(126,93),(126,98)],SUB)
    arrow(ax,[(126,93),(126,101)])
    arrow(ax,[(313,93),(382,93),(382,101)])
    dot(ax,313,76,SUB,1.8)
    dot(ax,313,93,SUB,1.8)
    label(ax,324,85,'共享同版输入',7.1,SUB)
    for x,c,title,desc in [(6,NAVY,'AnyLogic 8.9.10 · 离散事件','任务状态、资源预约、运动段与承托区间'),
                            (265,TEAL,'TypeScript · 独立事件实现','按规则重算，React 与 Three.js 呈现三维过程')]:
        node(ax,x,101,239,33,title,desc,c)
    arrow(ax,[(125.5,134),(125.5,156),(150,156)],NAVY)
    arrow(ax,[(384.5,134),(384.5,156),(360,156)],TEAL)
    node(ax,150,142,210,28,'交叉核对 9 个工况','逐项比较账本、机构位置和载荷挂接',INK)
    line(ax,[(255,170),(255,177),(425,177)],SUB)
    for x,head,desc,c in [(6,'流程与资源','票、托、车守恒及设备占用',NAVY),
                         (176,'服务时间','出闸、签收与未完成记录',TEAL),
                         (346,'装载与经济性','包络、质量及毛利双口径',PLUM)]:
        arrow(ax,[(x+79,177 if x!=6 else 191),(x+79,199)])
        node(ax,x,199,158,32,head,desc,c)
    # Route the left branch below the section heading.
    line(ax,[(255,177),(255,191),(85,191)],SUB)
    dot(ax,255,177,SUB,1.8)
    line(ax,[(6,240),(504,240)],LIGHT)
    label(ax,255,248,'仅检验给定规则下的运行过程。企业收益、人员配置与实车安全仍需独立验证。',7.4,SUB,False,'center')
    emit(fig,'01-framework')


def floorplan():
    fig,ax=new(383)
    ox,oy,s=25,32,4.20
    def xy(x,y):return (ox+s*x,oy+s*y)
    def path(points,c=TEAL,w=1.4,dash=False,z=4):
        line(ax,[xy(*p)for p in points],c,w,(0,(3,2))if dash else '-',z)
    def arr(points,c=TEAL,w=1.4,dash=False):
        arrow(ax,[xy(*p)for p in points],c,w,dash,l=4.4,z=5)
    def rect(x,y,width,height,fc,edge='none',lw=.45,z=2):
        block(ax,*xy(x,y),s*width,s*height,fc,edge,lw,z)
    def tag(num,point,loc,c=INK):
        x,y=xy(*loc)
        tip=np.array(xy(*point))
        direction=(tip-[x,y])/np.linalg.norm(tip-[x,y])
        line(ax,[tip,[x,y]+6.15*direction],c,.55,z=6)
        ax.add_patch(Circle((x,y),6.1,fc=c,ec='white',lw=.6,zorder=7))
        label(ax,x,y,str(num),7.2,'white',True,'center')
    rect(0,0,72,72,'#FBFCFD',INK,.8)
    for i in range(0,73,12):
        if 0<i<72:
            path([(i,0),(i,72)],LIGHT,.4,True,1)
            path([(0,i),(72,i)],LIGHT,.4,True,1)
        x,y=xy(i,i)
        label(ax,ox-6,y,str(i),7.1,SUB,ha='right')
        label(ax,x,oy+s*72+9,str(i),7.1,SUB,ha='center')
    label(ax,9,12,'y (m)',7.6,INK,True)
    label(ax,ox+s*72,oy+s*72+22,'x (m)',7.6,INK,True,'right')
    arrow(ax,[xy(4,-1.7),xy(4,-6)],INK,1.0)
    label(ax,ox+25,14,'北',7.3,INK,True)
    label(ax,ox+36*s,16,'车场与干线方向',7.6,SUB,False,'center')
    # Entry lanes and two-step conveyor
    for i in range(g['feederLanes']):
        x=(g['feeder'][0]+i*g['feederPitch'][0])/1000
        for j in range(g['feederDepth']):
            y=(g['feeder'][1]-j*g['feederPitch'][1])/1000
            rect(x-.58,y-.63,1.16,1.26,PAL[NAVY],NAVY)
        arr([(x,67.55),(x,68.55)],NAVY,.72)
    for i in range(g['queueLimit']):
        rect(14.625+i*1.75,67.83,1.25,1.34,PAL[NAVY],NAVY)
    arr([(46.4,68.5),(34.5,68.5)],NAVY,.82)
    arr([(14.7,68.5),(2.2,68.5),(2.2,44)],NAVY,1.45)
    arr([(2.2,44.2),(2.2,12),(16.65,12)],NAVY,1.45)
    rect(12.45,67.3,2.1,2.4,NAVY,'white')
    for i in range(2):rect(24.5+1.8*i,62.8,1.4,1.6,PAL[RUST],RUST)
    for j in range(g['sortLimit']):
        x=5.4+2.25*j
        path([(x,12),(x,16.5)],NAVY,.7)
        rect(x-.67,13.55,1.34,1.5,PAL[NAVY],NAVY)
    path([(5.4,16.5),(20,16.5),(20,20.8)],TEAL,1.15)
    path([(9.9,16.5),(9.9,20.8)],TEAL,1.15)
    arr([(4,20.8),(-.8,20.8)],SUB,1.05,True)
    path([(4,20.8),(9.9,20.8)],SUB,1,True)
    path([(9.9,20.8),(20,20.8),(20,22.25)],TEAL,1.2)
    for i in range(5):rect(11.95+1.5*i,17.93,1.1,1.14,PAL[TEAL],TEAL)
    for x,y in [(9.9,20.8),(12.5,20.8),(16.2,20.8),(20,22.25)]:
        rect(x-.82,y-.85,1.64,1.7,TEAL,'white',.32,5)
    rect(30.6,9.6,1.4,1.4,PAL[PLUM],PLUM)
    for x,y in g['cartHome']:rect(x/1000-.7,y/1000-.65,1.4,1.3,PAL[TEAL],TEAL)
    # The axes of travel are to scale. Symbols are deliberately larger than machinery.
    for k in (0,1):
        x=g['dock'][k]/1000
        rail=g['slot'][k]/1000
        sx=g['shuttle'][k]/1000
        rect(sx-.45,6.7,x-sx+1.40,58.4,'#EFF3F5','#BACAD4',.45,1)
        rect(x-1.65,-.38,3.3,1.0,INK)
        label(ax,*xy(x,-5.48),'N'+str(6+k),7.8,INK,True,'center')
        arr([(x,5.3),(x,-3.5)],RUST,1.3)
        path([(x,65.4),(x,5.3)],RUST,1.15,True)
        path([(sx,9),(sx,64.2)],TEAL,1)
        arr([(sx,19),(sx,9)],TEAL,1)
        arr([(sx,48),(sx,61)],TEAL,1)
        for i,q in enumerate(g['slotY']):
            y0=q/1000
            for j in range(g['slotLimit']):
                y=y0+1.7*j
                rect(rail-.75,y-.63,1.5,1.26,'white',SUB,.45,5)
            label(ax,*xy(49.85 if k==0 else 70.2,y0+5.1),f'T0{2*i+k+1}',7.0,SUB,True,'center')
        arr([(sx,9),(rail-.84,9)],TEAL,.76)
        arr([(rail+.8,9),(x,9)],RUST,.76)
    arr([(20,23.1),(20,25.88),(40,25.88)],TEAL,1.45)
    arr([(40,25.88),(61,25.88)],TEAL,1.45)
    for num,loc,offset,c in [(1,(41,61),(41,55),NAVY),(2,(13.5,68.5),(13.5,62),NAVY),
            (3,(10,14.2),(10,7),NAVY),(4,(12.5,20.8),(10.5,26),TEAL),
            (5,(20,22.25),(25.4,18.5),TEAL),(6,(35,25.88),(35,31),TEAL),
            (7,(55,30),(44,30),SUB),(8,(58.5,2),(50,2),RUST),
            (9,(25.2,63.6),(25.2,57),RUST),(10,(31.3,10.3),(37.7,10.3),PLUM)]:
        tag(num,loc,offset,c)
    label(ax,346,12,'作业节点',8.5,INK,True)
    line(ax,[(346,21),(502,21)],MUTE,.6)
    entries=[('支线收货','7 条支线，每线 5 位',NAVY),('入列与量检','主队列 12 位，量检 1 站',NAVY),
            ('分选暂存','6 个预留位置',NAVY),('组托与包装','供托、码托、回空、缠膜',TEAL),
            ('双链接驳','整托与新组托在此汇合',TEAL),('潜伏车通道','C1 与 C2 共用主道',TEAL),
            ('龙门与暂存托架','每侧 4 组，每组 7 位',SUB),('装车通道','无人叉车 F1、F2 分侧作业',RUST),
            ('隔离区','2 个托位，仅异常情景启用',RUST),('远程值守','P1 处理复核与装后确认',PLUM)]
    for i,(heading,detail,c) in enumerate(entries):
        y=32+i*31.4
        ax.add_patch(Circle((353,y),6.1,fc=c,ec='none'))
        label(ax,353,y,str(i+1),7.2,'white',True,'center')
        label(ax,365,y,heading,7.85,c,True)
        label(ax,365,y+11,detail,7.3,SUB)
    for j,(c,phrase) in enumerate([(NAVY,'收货与分选'),(TEAL,'组托和潜伏车'),(RUST,'叉装与出闸'),(SUB,'高架回空')]):
        x=(26,111,209,296)[j]
        arrow(ax,[(x,373),(x+17,373)],c,1.15,j==3)
        label(ax,x+21,373,phrase,7.2,SUB)
    line(ax,[(380,372),(380+10*s,372)],INK,1.3)
    for x in [380,380+10*s]:line(ax,[(x,369),(x,375)],INK,1)
    label(ax,428,372,'10 m',7.2,SUB)
    emit(fig,'02-layout')


def process():
    fig,ax=new(404)
    # Top row branches for QA and quarantine.
    panel(ax,'a',6,9,'收货与检查')
    for x,title,subtitle in [(6,'扫描与入列','支线 7 × 5，主线 12'),(135,'量方、称重、扫码','22 + 2n 秒 / 托'),
                             (264,'输送至分选位','预留 6 位中的 1 位'),(393,'按来货形态分流','共用单元，逐托进入')]:
        node(ax,x,22,110,31,title,subtitle,NAVY)
    for x in (116,245,374):arrow(ax,[(x,37.5),(x+19,37.5)],NAVY)
    node(ax,6,64,110,19,'整票隔离时停留',c=RUST)
    arrow(ax,[(61,53),(61,64)],RUST,dash=True)
    node(ax,135,64,110,19,'需复核时加 212 秒',c=PLUM)
    arrow(ax,[(190,53),(190,64)],PLUM,dash=True)
    arrow(ax,[(245,73.5),(319,73.5),(319,53)],PLUM,dash=True)
    label(ax,282,66,'复核通过',7.1,PLUM,False,'center')
    # Material branches. The right rail is the pre-palletized bypass.
    line(ax,[(448,53),(448,96),(61,96)],SUB)
    dot(ax,448,96,SUB)
    arrow(ax,[(61,96),(61,111)],TEAL)
    arrow(ax,[(448,96),(448,111)],NAVY)
    label(ax,79,103,'散箱 34 托',7.2,TEAL,True)
    label(ax,435,103,'整托 12 托',7.2,NAVY,True,'right')
    for i,(x,title,subtitle) in enumerate([(6,'补托与分托','21 秒，补托加 14 秒'),(102,'逐箱码托','15n + 4 秒'),
                  (198,'空盘回流','34 秒'),(294,'缠膜与贴标','含进站 67 秒')]):
        node(ax,x,111,82,31,title,subtitle,TEAL)
        if i<3:arrow(ax,[(x+82,126.5),(x+96,126.5)],TEAL)
    node(ax,393,111,110,31,'整托旁路','沿输送链直接接驳',NAVY)
    line(ax,[(335,142),(335,150),(448,150),(448,142)],SUB)
    dot(ax,410,150,SUB)
    arrow(ax,[(410,150),(410,164)],TEAL)
    panel(ax,'b',6,154,'共同搬运路径')
    for i,(x,title,subtitle) in enumerate([(6,'按车次齐货','最后一托完成移交'),(135,'龙门入位','接重、抬升、落架'),
             (264,'潜伏车取送','顶板接重后带托行驶'),(393,'双链台接驳','停稳并降至 300 mm')]):
        node(ax,x,164,110,31,title,subtitle,TEAL)
        if i>0:arrow(ax,[(x,179.5),(x-19,179.5)],TEAL)
    # Gate arrival and batch readiness are independent clocks.
    panel(ax,'c',6,218,'车辆到场与靠台条件')
    node(ax,6,232,110,31,'叫车与确认','合同车或外调车',NAVY)
    node(ax,135,232,110,31,'抵达与入场','等候位空闲后核验',NAVY)
    node(ax,264,232,110,31,'齐货且月台可用','入场核验已通过',INK)
    node(ax,393,232,110,31,'靠台与联锁','倒车 45 秒，准备 90 秒',INK)
    for x in (116,245,374):arrow(ax,[(x,247.5),(x+19,247.5)],SUB)
    arrow(ax,[(61,195),(61,202),(319,202),(319,232)],TEAL)
    label(ax,309,217,'齐货信号',7.1,TEAL,False,'right')
    arrow(ax,[(448,263),(448,279)],SUB)
    for i,(x,title,desc) in enumerate([(6,'装后复核','240 秒 / 车'),(135,'无人叉装','进叉、落托、退回'),
                           (264,'龙门出托','移入交接位'),(393,'空叉先行','预占叉车与交接位')]):
        node(ax,x,279,110,31,title,desc,PLUM if i==0 else TEAL)
        if i>0:arrow(ax,[(x,294.5),(x-19,294.5)],SUB)
    arrow(ax,[(190,310),(190,324),(448,324),(448,310)],TEAL)
    label(ax,319,317,'还有下一托',7.3,TEAL,False,'center')
    node(ax,6,342,110,31,'出闸与干线','驶离 40 秒，行程按线',NAVY)
    node(ax,135,342,110,31,'到站与等待','预约前等待及排队',NAVY)
    node(ax,264,342,110,31,'卸货与交接','300 + 90m，再加 180 秒',NAVY)
    arrow(ax,[(61,310),(61,342)],NAVY)
    label(ax,69,335,'通过',7.1,NAVY)
    arrow(ax,[(116,357.5),(135,357.5)],NAVY)
    arrow(ax,[(245,357.5),(264,357.5)],NAVY)
    node(ax,393,342,110,31,'未通过则锁止','保留占台，禁止出闸',RUST)
    arrow(ax,[(104,310),(104,333),(448,333),(448,342)],RUST,dash=True)
    line(ax,[(6,382),(503,382)],LIGHT)
    label(ax,6,393,'n 为单托箱数，m 为每车托数。实线表示常规流程或前置条件，虚线表示例外分支。',7.3,SUB)
    emit(fig,'03-process')

def stills():
    samples=read('source/stills/index.json')
    captions=['拆垛臂托住余垛，底托送出','吸具带箱移向目标托盘','旋臂带动膜头上行','贴标头压向箱体',
              '潜伏车顶板托起货物','侧叉龙门带托横移','龙门出托，空叉已就位','无人叉车经桥板进厢']
    # Only the previously added video title bar and caption strip are outside the plotted image.
    width=244
    height=width*744/1440
    step=height+20
    H=step*4+3
    fig=plt.figure(figsize=(CW/72,H/72))
    panels=[]
    for i,(row,cap) in enumerate(zip(samples,captions)):
        x=5+(i%2)*256
        y=step*(i//2)+17
        src=P/'source/stills'/row['still']
        if digest(src)!=row['still_sha256']:raise ValueError(src)
        img=plt.imread(src)
        if img.shape[:2]!=(900,1440):raise ValueError(img.shape)
        ax=fig.add_axes([(x+M)/CW,1-(y+height)/H,width/CW,height/H])
        ax.imshow(img,aspect='auto',interpolation='antialiased')
        ax.set_ylim(797.5,53.5)
        ax.set_xlim(-.5,1439.5)
        panels.append(ax)
        ax.set_xticks([]);ax.set_yticks([])
        for sp in ax.spines.values():sp.set_visible(False)
        ax.text(0,1+8/height,chr(97+i),fontproperties=font(9,True),color=INK,va='center',transform=ax.transAxes)
        ax.text(13/width,1+8/height,cap,fontproperties=font(7.7,True),color=INK,va='center',transform=ax.transAxes)
        timestr=f"{row['unit']}    {int(row['simulation_s']):,} s"
        ax.text(1,1+8/height,timestr,fontproperties=font(7.2),color=SUB,ha='right',va='center',transform=ax.transAxes)
    emit(fig,'04-stations',panels)

def chart_fig(count,height,gap=8):
    H=count*height+(count-1)*gap
    fig=plt.figure(figsize=(CW/72,H/72))
    panels=[]
    for j in range(count):
        ax=fig.add_axes([M/CW,1-(j*(height+gap)+height)/H,W/CW,height/H])
        ax.axis('off')
        ax.set_xlim(0,W);ax.set_ylim(height,0)
        panels.append(ax)
    return fig,panels

def elevation():
    fig,axes=chart_fig(2,170)
    unit='S006.1'
    traj=[z for z in r['legs'] if z[0]==unit]
    hooks={row[-1]:(row[2],row[3]) for row in r['couplings'] if row[0]==unit}
    steps={row[1]:(row[2],row[3]) for row in r['ops'] if row[0]==unit or row[-1]==unit}
    def height(t):
        last=0
        for _,b,e,_,_,z,_,_,zz,*_ in traj:
            if t<b:return last
            if t<e:
                u=(t-b)/(e-b)
                k=u*u/.255 if u<.15 else 1-(1-u)**2/.255 if u>.85 else (u-.075)/.85
                return z+k*(zz-z)
            last=zz
        return last
    for j,(ax,t0,head) in enumerate(zip(axes,[steps['RELEASE'][0],steps['POSITION'][0]],[
        '整托从接驳线转入固定托架','暂存托盘经交接位进入 T02 车厢'])):
        L,R=51,495
        X=lambda t: L+(R-L)*(t-t0)/140
        Y=lambda z: 104-(z/1200)*76
        panel(ax,'ab'[j],6,8,head)
        label(ax,497,8,'S006.1   ·   托底标高 (mm)',7.4,SUB,ha='right')
        for z in (0,300,600,900,1200):
            y=Y(z)
            line(ax,[(L,y),(R,y)],LIGHT,.5)
            label(ax,L-6,y,f'{z:,}',7.1,SUB,ha='right')
        line(ax,[(L,Y(1200)),(L,Y(0)),(R,Y(0))],SUB,.6)
        for d in range(0,141,20):
            x=X(t0+d)
            line(ax,[(x,Y(0)),(x,Y(0)+3)],SUB,.55)
            label(ax,x,114,f'{t0+d:,}',7.15,SUB,ha='center')
        label(ax,L-6,132,'承托方',7.2,INK,True,'right')
        c0,c1=hooks['CART']
        i0,i1=hooks['INBOUND']
        o0,o1=hooks['OUTBOUND']
        f0,f1=hooks['LOAD']
        intervals=[(t0,c0,'链线与接驳台',NAVY),(c0,c1,'C2  潜伏车',TEAL),(i0,i1,'G2',RUST),
                   (i1,t0+140,'固定托架',SUB)] if not j else [
                  (t0,o0,'固定托架',SUB),(o0,o1,'G2',RUST),(o1,f0,'交接位',NAVY),
                  (f0,f1,'F2  无人叉车',PLUM),(f1,t0+140,'车厢地板',SUB)]
        for b,e,name,c in intervals:
            xx,xx2=X(b),X(e)
            block(ax,xx,124,xx2-xx,15,PAL[c],'white',.5)
            label(ax,(xx+xx2)/2,131.5,name,7.3,c,True,'center')
            if b!=t0:
                line(ax,[(xx,27),(xx,103)],MUTE,.6,(0,(2,2)),2)
                dot(ax,xx,Y(height(b)),c,1.9)
            path=[(X(t),Y(height(t)))for t in np.linspace(b,e,1+(e-b)*20)]
            line(ax,path,c,1.65,z=4)
        if j==0:
            label(ax,X(2194),Y(730),'台面下降至 300',7.1,NAVY,ha='center')
            line(ax,[(X(2194),Y(635)),(X(2194),Y(330))],NAVY,.55)
            label(ax,X(2241),Y(505),'顶起后，托底保持在 410',7.5,TEAL,True,'center')
            label(ax,X(2278),Y(1060),'横移高度 1,050',7.25,RUST,True,'right')
            label(ax,X(2304),Y(416),'落架 220',7.2,SUB,ha='center')
            notes='2,203 秒潜伏车接重，2,281 秒交给龙门，2,293 秒托架接重。'
        else:
            label(ax,X(3638),Y(1050),'横移至叉装通道',7.25,RUST,True)
            label(ax,X(3610),Y(416),'托架 220',7.2,SUB,ha='center')
            label(ax,X(3648),Y(420),'落地 26 秒',7.1,NAVY,ha='center')
            line(ax,[(X(3648),Y(330)),(X(3648),Y(45))],NAVY,.55)
            label(ax,X(3682),Y(400),'叉车举升至 210',7.4,PLUM,True,'center')
            label(ax,X(3722),Y(180),'厢底 0',7.2,SUB,ha='center')
            notes='3,623 秒龙门取托，3,635 秒交接位落托，3,661 秒叉车接重，3,705 秒厢底接重。'
        label(ax,L,152,notes,7.35,INK)
        label(ax,R,152,'开班后时间 (s)',7.3,SUB,ha='right')
        if not j:line(ax,[(6,166),(504,166)],LIGHT,.6)
    emit(fig,'05-support',axes)

def hourly():
    fig,axes=chart_fig(2,188,8)
    L,R=85,460
    X=lambda t:L+(R-L)*t/21600
    def clock(t,sec=False):
        n=8*3600+int(t)
        return f'{n//3600:02d}:{n//60%60:02d}'+(f':{n%60:02d}' if sec else '')
    def grid(ax):
        for d in range(7):
            xx=X(d*3600)
            if ax==axes[0] and 0<d<6:
                line(ax,[(xx,48),(xx,159)],LIGHT,.48,z=1)
            elif ax==axes[1]:
                for i in range(8):line(ax,[(xx,51+i*15),(xx,54+i*15)],MUTE,.45,z=1)
            label(ax,xx,168,clock(d*3600),7.1,SUB,ha='center')
        line(ax,[(L,159),(R,159)],SUB,.58)
    ax=axes[0]
    panel(ax,'a',6,9,'从扫描到叉装的累计进度')
    grid(ax)
    Y=lambda n: 159-2.40*n
    for n in (0,10,20,30,40,46):
        if n:line(ax,[(L,Y(n)),(R-(35 if n==40 else 0),Y(n))],LIGHT,.48,z=1)
        label(ax,L-6,Y(n),str(n),7.1,SUB,ha='right')
    line(ax,[(L,38),(L,159)],SUB,.62)
    label(ax,26,97,'累计托数',7.4,SUB,True,'center',90)
    ts=sorted(p['at'] for p in cfg['lots'])
    groups=[(ts,NAVY,'扫描登记','-'),(sorted(a for a,b,c,d in r['events']if c=='STAGED'),TEAL,'入位完成','-'),
               (sorted(a for a,b,c,d in r['events']if c=='ON_TRUCK'),RUST,'叉装完成',(0,(3.2,1.5)))]
    for idx,(times,c,lab,ls) in enumerate(groups):
        xx=L+idx*92
        line(ax,[(xx,26),(xx+18,26)],c,1.6,ls)
        label(ax,xx+22,26,lab,7.4,c,True)
        points=[(L,159)]
        for n,t in enumerate(times):points.extend([(X(t),Y(n)),(X(t),Y(n+1))])
        # Stop at the last event to avoid overprinting coincident plateaus.
        line(ax,points,c,1.4,ls)
        dot(ax,*points[-1],c,2.35)
    t=ts[-1]
    label(ax,X(t)+7,Y(46)-8,clock(t,True)+'   46 托已登记',7.25,NAVY,True)
    for idx,(dx,dy) in enumerate([(-4,-10),(13,17)]):
        ev,c,*_=groups[idx+1]
        x=X(ev[-1])
        label(ax,x+dx,Y(46)+dy,clock(ev[-1],True),7.3,c,True,'right' if not idx else 'left')
        line(ax,[(x,Y(46)+(-3 if not idx else 3)),(x+dx,Y(46)+dy+(-.5 if idx else 5))],c,.55)
    line(ax,[(6,185),(504,185)],LIGHT,.65)
    ax=axes[1]
    panel(ax,'b',6,9,'从到闸到离场的车辆时间线')
    grid(ax)
    for i,(c,lab) in enumerate([(NAVY,'车先到，待齐货'),(TEAL,'倒车、联锁与装车'),(PLUM,'装后复核及离场')]):
        x=L+i*118
        block(ax,x,22,15,7,PAL[c] if i==0 else c,c,.6)
        label(ax,x+19,25.5,lab,7.25,INK)
    for i,row in enumerate(filter(lambda x:x['case']=='NORMAL',trips)):
        y=45+i*15
        a,b,d=(int(row[v+'_s'])for v in ('gate','dock','depart'))
        secure=next(u[2] for u in r['ops'] if u[0]==row['trip'] and u[1]=='SECURE')
        label(ax,6,y,row['trip']+'  '+row['city'],7.25,INK,True)
        label(ax,L-6,y,row['door'],7.15,SUB,ha='right')
        for z,t,c in [(a,b,NAVY),(b,secure,TEAL),(secure,d,PLUM)]:
            block(ax,X(z),y-3.7,X(t)-X(z),7.4,PAL[NAVY] if c==NAVY else c,c,.5)
        label(ax,X(d)+4,y,clock(d,True),7.05,SUB)
    label(ax,R,181,'临沂当地时间',7.25,SUB,ha='right')
    emit(fig,'06-shift',axes)

def exception_fig():
    fig,axes=chart_fig(3,125,9)
    L,R=76,493
    db={(u['case'],u['trip']):u for u in trips}
    def band(ax,lab,min_h,max_h,step=1):
        panel(ax,lab[0],6,9,lab[1])
        xx=lambda t:L+(t-3600*min_h)/(3600*(max_h-min_h))*(R-L)
        for j in range(min_h,max_h+1,step):
            x=xx(j*3600)
            for lo,hi in [(24,32),(49,53),(80,87)]:line(ax,[(x,lo),(x,hi)],MUTE,.42,z=1)
            label(ax,x,95,f'{8+j:02d}:00',7.1,SUB,ha='center')
        line(ax,[(L,87),(R,87)],SUB,.55)
        return xx
    def xbar(ax,x,y,start,end,c,title):
        block(ax,x(start),y-6,x(end)-x(start),12,PAL[c],c,.55)
        label(ax,x((start+end)/2),y,title,7.2,c,True,'center')
    # Repair delays by trip, paired to the identical manifest.
    a=axes[0]
    panel(a,'a',6,9,'码托检修后，各车次出闸与签收比正常班次推迟的秒数')
    for j,what in enumerate(['出闸','交接']):
        y=42+j*26
        label(a,L-9,y,what,7.5,SUB,True,'right')
        for i in range(8):
            k=f'T0{i+1}'
            col=['depart_s','handoff_s'][j]
            diff=int(db['MAINT',k][col])-int(db['NORMAL',k][col])
            x=L+i*(R-L)/8
            width=(R-L)/8
            if j==0:label(a,x+width/2,24,k,7.3,SUB,True,'center')
            c=RUST if j==1 and int(db['MAINT',k]['slack_s'])<0 else (NAVY if diff else TEAL)
            block(a,x+1,y-11,width-2,22,PAL[c])
            label(a,x+width/2,y,f'+{diff}'if diff else '0',7.9,c,True,'center')
    label(a,L,94,'T01、T02 的预约前等待缩短，抵消了出闸延误。',7.4,SUB)
    label(a,L,108,'T08 的交接余量仅 278 秒，延误 677 秒后，5 票均晚交 399 秒。',7.5,RUST,True)
    line(a,[(6,122),(504,122)],LIGHT,.6)
    b=axes[1]
    xx=band(b,('b','T01 晚到后，N6 侧等候位的占用顺序发生变化'),0,5)
    for j,k in enumerate(['NORMAL','ARRIVE']):
        q=r if j==0 else read('source/ARRIVE.json')
        y=40+31*j
        label(b,L-9,y,['正常','晚到'][j],7.5,INK,True,'right')
        for key,who,start,end in q['holds']:
            if key=='Y1':
                xbar(b,xx,y,start,end,RUST if who=='T01' else NAVY,who)
        gate=int(db[k,'T01']['gate_s'])
        arrow(b,[(xx(gate),y-17),(xx(gate),y-6.5)],RUST,1.05)
    label(b,L,111,'箭头标记 T01 到闸。晚到 3,000 秒后，T01 到闸时其余三车都已到场。',7.35,SUB)
    line(b,[(6,122),(504,122)],LIGHT,.6)
    c=axes[2]
    xx=band(c,('c','装后复核未通过，T04 持续占用 N7 至班次截点'),0,8)
    for j,k in enumerate(['NORMAL','SAFETY']):
        q=r if j==0 else read('source/SAFETY.json')
        y=40+31*j
        label(c,L-9,y,['正常','锁止'][j],7.5,INK,True,'right')
        for key,who,start,end in q['holds']:
            if key!='N7':continue
            blocked=who=='T04' and j==1
            xbar(c,xx,y,start,end,RUST if blocked else NAVY,who)
            if blocked:
                check=next(e for u,s,b,e,*_ in q['ops'] if u==who and s=='SECURE')
                arrow(c,[(xx(check),y-17),(xx(check),y-6.5)],RUST,1)
                label(c,xx(check)+6,y-13,'复核结束，保留锁止',7.15,RUST)
    label(c,L,111,'T04 的 5 票锁止，T06 与 T08 的 11 票待处理，合计 16 票未完成交接。',7.35,SUB)
    emit(fig,'07-disruptions',axes)

def geometry():
    fig,ax=new(319)
    panel(ax,'a',6,9,'S001.1 的分层方式与托盘结构')
    # Bottom view, lower levels, top level and end elevation. All values in mm.
    u=cfg['lots'][0]
    w,d,h=u['article'][1],u['article'][0],u['article'][2]
    for j,kind in enumerate(['底面与垫块','第 1、2 层各 4 箱','第 3 层 1 箱','沿托盘长轴看']):
        x=26+j*124
        s=.074
        yy=124
        label(ax,x+37,26,kind,7.45,SUB,True,'center')
        if j==0:
            block(ax,x,yy-s*1200,1000*s,1200*s,BACK,SUB)
            for y in (100,600,1100):
                block(ax,x,yy-(y+70)*s,s*1000,s*140,PAL[RUST],RUST)
                for dx in (84,500,916):
                    block(ax,x+(dx-60)*s,yy-(y+70)*s,s*120,s*140,RUST)
        elif j in (1,2):
            block(ax,x,yy-s*1200,1000*s,1200*s,BACK,SUB)
            for index in range(4 if j==1 else 1):
                left=x+(100+(index%2)*w)*s
                top=yy-(1200-100-index//2*d)*s
                block(ax,left,top,w*s,d*s,PAL[TEAL],TEAL)
                label(ax,left+w*s/2,top+d*s/2,f'{index+1} / {index+5}' if j==1 else '9',7.5,TEAL,True,'center')
        else:
            block(ax,x,yy-s*150,1000*s,s*35,RUST)
            block(ax,x,yy-s*20,1000*s,s*20,RUST)
            for dx in (84,500,916):block(ax,x+(dx-60)*s,yy-115*s,120*s,95*s,PAL[RUST],RUST)
            for layer in range(3):
                for k in range(2 if layer<2 else 1):
                    block(ax,x+s*(100+k*w),yy-(150+(1+layer)*h)*s,w*s,h*s,PAL[TEAL],TEAL)
            label(ax,x+37,yy-990*s-7,'总高 990',7.2,SUB,ha='center')
            line(ax,[(x+80,yy-990*s),(x+80,yy)],SUB,.5)
            for y in [yy-990*s,yy]:line(ax,[(x+77,y),(x+83,y)],SUB)
        label(ax,x+37,135,['1,000 × 1,200','单箱占地 400 × 500','按固定网格顺序摆放','托高 150，箱高 280'][j],7.2,SUB,ha='center')
    line(ax,[(6,149),(504,149)],LIGHT,.65)
    panel(ax,'b',6,162,'T01 厢底俯视与进厢顺序')
    tr=cfg['trips'][0]
    length,width,_=tr['box']
    x0,y0,s=30,194,.043
    block(ax,x0,y0,length*s,width*s,BACK,INK,.88)
    for ui in tr['units']:
        it=cfg['lots'][ui]
        dx,dy,_=it['place']
        x=x0+(length+dy-600)*s
        y=y0+(width/2+(dx-g['dock'][0])-500)*s
        col=TEAL if ui!=0 else NAVY
        block(ax,x,y,1200*s,1000*s,PAL[col],col,.68)
        label(ax,x+600*s,y+355*s,'#'+str(it['rank']),7.8,col,True,'center')
        label(ax,x+600*s,y+665*s,it['id'],7.1,col,ha='center')
    line(ax,[(x0,186),(x0+length*s,186)],SUB,.5)
    for x in [x0,x0+length*s]:line(ax,[(x,183),(x,189)],SUB,.6)
    label(ax,x0+length*s/2,178,'6,800',7.1,SUB,ha='center')
    label(ax,13,y0+width*s/2,'厢宽 2,450',7.3,SUB,True,'center',90)
    label(ax,x0+4,309,'前壁',7.2,SUB)
    label(ax,x0+length*s,309,'尾门',7.2,SUB,ha='right')
    arrow(ax,[(x0+length*s-13,y0+width*s/2),(x0+4410*s,y0+width*s/2)],RUST,1)
    label(ax,x0+5440*s,y0+width*s/2-9,'进厢方向',7.2,RUST,True,'center')
    label(ax,343,189,'名义间距 (mm)',8.0,INK,True)
    for j,txt in enumerate(['前壁至首排 100','相邻排净距 50','两列之间 100','每侧距厢壁 175','最末排至尾门 3,000']):
        label(ax,343,205+j*13,txt,7.5,SUB)
    line(ax,[(343,268),(497,268)],LIGHT)
    label(ax,343,279,'同票两托 S003.1 和 S003.2',7.4,TEAL,True)
    label(ax,343,292,'按第 3、4 位装入同一辆车。',7.25,SUB)
    emit(fig,'S1-loading')

if __name__=='__main__':
    for k,draw in enumerate([framework,floorplan,process,stills,elevation,hourly,exception_fig,geometry],start=1):
        if str(k) in args.only:draw()
