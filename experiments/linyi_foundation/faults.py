"""Adversarial acceptance cases. Run on copies in RAM only."""
from copy import deepcopy
from .geometry import tracks_of,support,verify_contacts,swept
from .validate import timeline,resources


def sample_faults(cfg,normal,contact):
    out={}
    def row(x,tab,index,val):
        return next(p for p in x[tab] if p[index]==val)
    def inject(name,mutate,method):
        sample=deepcopy(normal)
        mutate(sample)
        try:method(sample)
        except ValueError as e:
            out[name]=str(e)
            return
        raise ValueError("漏检 "+name)
    def setrow(tab,i,value,col,wrong):
        return lambda r:row(r,tab,i,value).__setitem__(col,wrong)
    def flow(r):timeline(cfg,r,cfg["cases"][0])
    def occupancy(r):resources(cfg,r,cfg["cases"][0])
    def motion(r):support(cfg,r,tracks_of(r["legs"]))
    inject("错装原票",setrow("ops",1,"LOAD",7,"S040.1"),flow)
    inject("货未齐就靠台",setrow("trips",0,"T01",3,80),flow)
    inject("漏记交接",setrow("trips",0,"T01",6,-1),flow)
    inject("误报超时",setrow("tickets",0,"S001",6,True),flow)
    inject("删除等待",lambda r:r["waits"].pop(0),flow)
    inject("漏记到场",lambda r:r["events"].remove(row(r,"events",2,"AT_GATE")),flow)
    inject("毛利填零",setrow("trips",0,"T03",10,0),flow)
    inject("真实放行",setrow("trips",0,"T03",11,True),flow)
    inject("叉车重复占用",lambda r:r["holds"].append(row(r,"holds",0,"F1")),occupancy)
    inject("交叉口资源缺失",lambda r:r["holds"].remove(row(r,"holds",0,"EAST_X")),occupancy)
    inject("补托凭空增加",setrow("stock",2,"SUPPLY",1,100),occupancy)
    inject("遗漏缠膜人员",setrow("ops",1,"FILM",4,"FILM"),occupancy)
    def other_case(r):
        next(p for p in r["legs"] if p[0]=="GRIP" and p[9]=="LIFT_CASE")[10]="S030.1#3"
    inject("抓手错箱",other_case,motion)
    inject("重叠时间段",lambda r:r["legs"].append(r["legs"][0]),motion)
    inject("叉车动作缺失",lambda r:r["legs"].remove(row(r,"legs",9,"INSERT")),motion)
    def displacement(r,ident):
        for leg in r["legs"]:
            if leg[0]==ident:
                leg[5]+=16;leg[8]+=16
    inject("整段货叉偏高",lambda r:displacement(r,"F1"),motion)
    inject("整段夹具悬空",lambda r:displacement(r,"GRIP"),motion)
    def moved_cabinet(r):
        # Move the real desk back onto the original uninterrupted walking path for this one test only.
        swept(cfg,r,tracks_of(r["legs"]),extra_obstacles=[[12800,66600,0,570,690,960,1527146,"scan"]])
    inject("人员穿过操作柜",lambda r:None,moved_cabinet)
    bad=deepcopy(contact)
    bad[0][4][2]+=12
    try:verify_contacts(cfg,normal,bad,[],True)
    except ValueError as ex:out["画面位姿偏移"]=str(ex)
    else:raise ValueError("漏检画面位姿偏移")
    return out
