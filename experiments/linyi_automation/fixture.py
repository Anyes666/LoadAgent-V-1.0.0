"""Reuse the frozen manifests only. This cell has its own travel, handling, equipment and time."""
import json
from pathlib import Path
from ..linyi_foundation.fixture import ROOT, digest, read, require, validate as check_manifest

HERE=Path(__file__).resolve().parent
PRIOR=HERE.parent/"linyi_foundation/scene.json"
UPSTREAM="4bbb33a31a9ae643edaab0b97ab8fe31fe467009b6d9caaba322d87db34810c4"
# The handover copy changes one unused stop label. Keep provenance tied to the historic input.
HANDOVER="84f0babb3d13a2cac3f926811547a3fdaefff941cd8b210c23876ef8af157d98"
VERSION="LY-AUTO-2.0"


def create():
    require(digest(PRIOR)==HANDOVER,"教学分支基础场景不符")
    s=read(PRIOR)
    s.update(version=VERSION)
    s["provenance"]["base_synthetic_input"]=UPSTREAM
    s["geom"].update(feed=[9900,20800],deck=300,transferHeight=300,cartLift=410,cartLow=174,cartWidth=656,cartDeck=670,
                      forkLift=210,chain=502,underDeck=115,seat=220,cranePark=2410,craneCarry=1050,
                      jawOut=840,jawIn=555,pocket=14,tip=254,truckGap=480,
                      strand=415,magFirst=12500,magPitch=1500,magY=18500,
                      returns=[5500,20800],overpass=3100,bypass=20000,stagingRails=[[50600,59580],[59920,68900]],
                      longBeam=4930,headBeam=5290,portalY=6700,
                      operatorDesk=[31300,10300],dockSurface=0,beltTurns=True)
    for key in ("desk","filmPost","supplyPost","walkX"):
        s["geom"].pop(key)
    s["sec"].update(supply=14,buildBase=21,buildPiece=15,armHome=4,film=60,
                     padCycle=5,dockScan=38,gateProof=8,chainLift=2,grasp=2,stabilize=2,
                     lowerClear=2,openClaws=2,align=2,armClear=2,brake=2)
    s["speed"].update(roller=400,craneEmpty=1750,craneLift=570,craneLoad=880,
                      bridge=1650,mag=225,feed=680,belt=940)
    s["speed"].pop("walk")
    s["machinery"]={"automation":"closed teaching cell","people":["P1"],
        "roles":{"P1":["REVIEW","SECURE"],"C1":["CART","RETURN"],"C2":["CART","RETURN"],
                 "G1":["TRANSFER","PRESENT"],"G2":["TRANSFER","PRESENT"],
                 "F1":["LOAD"],"F2":["LOAD"]},
        "pallet":"nine blocks, three transverse bottom boards, full top deck, two approach aisles",
        "simulation_only":True}
    validate(s)
    return s


def validate(cfg):
    check_manifest(cfg)
    require(cfg["version"]==VERSION and cfg["provenance"].get("base_synthetic_input")==UPSTREAM,"版本")
    g=cfg["geom"]
    require(g["cartLow"]<g["deck"]<g["cartLift"]<g["craneCarry"]<g["cranePark"],"顶升接驳层级")
    require(g["cartWidth"]+2*22<2*(g["strand"]-52) and g["cartDeck"]<2*(g["strand"]-52),"接驳台净宽")
    require(g["jawOut"]-g["tip"]>500 and g["jawIn"]-g["tip"]<410 and g["jawIn"]-35>500,"侧叉啮合")
    require(g["cartLift"]+cfg["rules"]["maxPalletMm"]<g["cranePark"] and g["slotPitch"]>1450,"上跨余量")
    require(g["underDeck"]-g["pocket"]-48>20 and g["underDeck"]-g["insertClearance"]-48>20,"叉孔净高")
    require(g["chain"]>g["conveyor"]>g["deck"] and g["magPitch"]>=1400,"输送参数")
    require(g["headBeam"]>g["cranePark"]+2090 and g["craneCarry"]>g["seat"],"龙门行程")
    require(cfg["machinery"]["people"]==["P1"] and cfg["machinery"]["simulation_only"],"值守")
    require(len(cfg["cases"])==9 and all(c["id"] in {"NORMAL","HOLD","MAINT","SAFETY","AGE","ROAD","BILL","TRUCK","ARRIVE"} for c in cfg["cases"]),"情景")
    old=read(PRIOR)
    require(all(cfg[k]==old[k] for k in ("orders","lots","trips","network","cases","rules","source","epoch","seed")),"冻结车单或规则变化")
    require(g["truckGap"]>=300 and g["deck"]-g["cartLow"]>80,"桥板与顶升余量")
    require(min(t["door"][1] for t in cfg["trips"])>2380,"门高不足")


if __name__=="__main__":
    path=HERE/"scene.json"
    cfg=create()
    if path.exists():
        require(read(path)==cfg,"输入已存在但内容不一致")
    else:
        path.write_text(json.dumps(cfg,ensure_ascii=False,indent=2)+"\n","utf-8",newline="\n")
    print(VERSION,digest(path))
