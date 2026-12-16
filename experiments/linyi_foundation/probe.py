"""Independent single-pallet MHL check, under 3 simulated minutes.
Only object/port metadata are read from this installation. No example flow,
agent animation, Java actions, image or third-party resource is embedded.
"""
from copy import deepcopy
from itertools import count
from lxml import etree as xml
import json
from .make import PLE, SHELL, BUILD, HERE, read, require, digest, tag

TITLE="LinyiTransportCheck"
PACKAGE="linyi_transport_check"
LIBRARY=PLE/"plugins"/("com.anylogic.examples_"+BUILD)/"basicmodels"/"MoveByTransporter"/"MoveByTransporter.alp"


def parameters():
    c=read(HERE/"scene.json")
    g=c["geom"]
    p=g["handoff"];east=g["shuttle"][0];hy=g["main"][1]
    return dict(id="S001.1",scene_sha256=digest(HERE/"scene.json"),
        path_mm=[p,[p[0],hy],[g["main"][0],hy],[east,hy],[east,c["lots"][0]["slot"][1]]],
        loaded_mps=c["speed"]["agvLoaded"]/1000,acceleration_mps2=.65,deceleration_mps2=.65,
        load_s=3,unload_s=3,tick_s=.05,clock="seconds",origin_mm=[16000,5000],scale=20,
        scope="SIMULATION_ONLY_MHL_ONE_SEGMENT")


def setval(parent,key,value):
    match=parent.find(key)
    if match is None:match=xml.SubElement(parent,key)
    match.text=str(value)


def param(obj,k,v,unit_class=None,unit=None):
    n=next(a for a in obj.findall("Parameters/Parameter") if a.findtext("Name")==k)
    value=xml.SubElement(n,"Value",Class="CodeUnitValue" if unit else "CodeValue")
    tag(value,"Code",v)
    if unit:xml.SubElement(value,"Unit",Class=unit_class).text=unit


def make_probe(folder):
    facts=parameters()
    template=xml.parse(str(LIBRARY)).find("Model")
    source=template.find("ActiveObjectClasses/ActiveObjectClass")
    model=xml.parse(str(SHELL))
    root=model.find("Model");main=root.find("ActiveObjectClasses/ActiveObjectClass")
    canvas=main.find("Presentation/Level/Presentation")
    seq=count(1797183000000)
    def clone(x,n):
        item=deepcopy(x)
        setval(item,"Id",next(seq));setval(item,"Name",n)
        return item
    for ref in template.findall("RequiredLibraryReference"):root.append(deepcopy(ref))
    setval(root,"Name",TITLE);setval(root,"JavaPackageName",PACKAGE)
    setval(root,"Description","单托取放与导航。仓配主模型只使用此短路径作独立复核。")
    setval(root.find("Frame"),"Width",1050);setval(root.find("Frame"),"Height",670)
    setval(main.find("ScaleRuler"),"Scale",facts["scale"])
    setval(main.find("ScaleRuler"),"ModelLength",100/facts["scale"])
    active=main.find("EmbeddedObjects")
    def block(src,n,x,y):
        obj=clone(next(e for e in source.findall("EmbeddedObjects/EmbeddedObject") if e.findtext("Name")==src),n)
        setval(obj,"X",x); setval(obj,"Y",y)
        setval(obj,"ShowLabel","true"); setval(obj,"PresentationFlag","true")
        for p in obj.findall("Parameters/Parameter"):
            for value in p.findall("Value"):p.remove(value)
        for p in obj.findall("GenericParameterSubstitute/GenericParameterSubstituteValue"):p.getparent().remove(p)
        active.append(obj)
        return obj
    net=clone(source.find("Presentation/Level/Presentation/Network"),"aisle")
    setval(net,"X",0);setval(net,"Y",0)
    graph=net.find("Presentation")
    pt=graph.find("PointNode");edge=graph.find("Path")
    for u in list(graph):graph.remove(u)
    def coords(p):
        return [round((v-origin)*facts["scale"]/1000,5) for v,origin in zip(p,facts["origin_mm"])]
    centers=[coords(p) for p in facts["path_mm"]]
    nodes=[]
    for n,(x,y) in zip(["pickupPad","southTurn","junction","eastTurn","handoverBay"],centers):
        z=clone(pt,n)
        for k,v in dict(X=x,Y=y,Radius=0,FakeNode="false",ShowLabel="false",DrawMode="SHAPE_DRAW_2D").items():setval(z,k,v)
        nodes.append(z)
        graph.append(z)
    for i,(first,last) in enumerate(zip(nodes,nodes[1:])):
        e=clone(edge,"routePart"+str(i+1))
        e.set("SourceId",first.findtext("Id"));e.set("TargetId",last.findtext("Id"))
        x,y=centers[i];dx,dy=centers[i+1]
        setval(e,"X",x);setval(e,"Y",y);setval(e,"DrawMode","SHAPE_DRAW_2D")
        setval(e,"LineColor",0x148d86-16777216);setval(e,"LineWidth",4)
        points=e.find("Points");points.clear()
        for f in (0,1/3,1/3,1,2/3,2/3):
            p=xml.SubElement(points,"Point")
            tag(p,"X",round(f*(dx-x),8));tag(p,"Y",round(f*(dy-y),8));tag(p,"Z",0)
        graph.append(e)
    canvas.append(net)
    feed=block("source","onePallet",370,520)
    move=block("moveByTransporter","travel",530,520)
    finish=block("sink","received",700,520)
    fleet=block("transporterFleet","carrierFleet",150,520)
    for name,value in dict(arrivalType="self.MANUAL",locationType="self.LOCATION_NODE",
                           locationNode="pickupPad",onExit='pieceLA=agent;noteLA("SOURCE");').items():param(feed,name,value)
    for name,value in dict(capacity=1,homeNodes="{pickupPad}",setDimensions="true",
                           onNewTransporter="carrierLA=unit;",onTransporterStateChanged='noteLA("STATE_CHANGE");').items():param(fleet,name,value)
    for k,val in [("length",1.27),("height",.22),("width",.764)]:param(fleet,k,val,"LengthUnits","METER")
    param(fleet,"maximumSpeed",facts["loaded_mps"],"SpeedUnits","MPS")
    for k in ["acceleration","deceleration"]:param(fleet,k,facts[k+"_mps2"],"AccelerationUnits","MPS_SQ")
    for k,v in dict(destinationType="self.DEST_NODE",destinationNode="handoverBay",fleet="carrierFleet",
                    seizeDestinationType="com.anylogic.libraries.material_handling.SeizeTransporter.DEST_NODE",
                    seizeDestinationNode="pickupPad",releaseMovingPolicy="self.MP_STAYS_WHERE_IT_IS").items():param(move,k,v)
    for k,tagname in [("onSeizeTransporter","SEIZED"),("onLoadingStarted","LOADING"),
          ("onLoadingFinished","PICKED"),("onUnloadingStarted","DROPPING"),("onUnloadingFinished","UNLOADED"),
          ("onReleaseTransporter","RELEASED"),("onExit","EXIT")]:
        param(move,k,'noteLA("'+tagname+'");')
    param(move,"loadingTime",facts["load_s"],"TimeUnits","SECOND")
    param(move,"unloadingTime",facts["unload_s"],"TimeUnits","SECOND")
    param(finish,"onEnter",'noteLA("RECEIVED");receivedLA=true;')
    for i,(before,after) in enumerate([(feed,move),(move,finish)]):
        conn=clone(source.find("Connectors/Connector"),"pathway"+str(i))
        setval(conn,"X",before.findtext("X"));setval(conn,"Y",before.findtext("Y"))
        for which,obj,port in [("Source",before,"out"),("Target",after,"in")]:
            ref=conn.find(which+"EmbeddedObjectReference")
            setval(ref,"PackageName",PACKAGE);setval(ref,"ItemName",obj.findtext("Name"))
            item=conn.find(which+"ConnectableItemReference")
            for key in ("PackageName","ClassName"):setval(item,key,obj.findtext("ActiveObjectClass/"+key))
            setval(item,"ItemName",port)
        setval(conn.findall("Points/Point")[-1],"X",int(after.findtext("X"))-int(before.findtext("X")))
        main.find("Connectors").append(conn)
    def label(name,x,y,content,size,color=0x16344b):
        node=xml.SubElement(canvas,"Text")
        tag(node,"Id",next(seq));tag(node,"Name",name);tag(node,"X",x);tag(node,"Y",y)
        lab=xml.SubElement(node,"Label");tag(lab,"X",0);tag(lab,"Y",-8)
        for key,val in [("PublicFlag","true"),("PresentationFlag","true"),("ShowLabel","false"),
                        ("DrawMode","SHAPE_DRAW_2D"),("EmbeddedIcon","false"),("Z",0),("Rotation",0),
                        ("Color",color-16777216),("Text",content)]:tag(node,key,val)
        font=xml.SubElement(node,"Font")
        tag(font,"Name","Microsoft YaHei");tag(font,"Size",size);tag(font,"Style",1 if size>18 else 0)
        tag(node,"Alignment","LEFT")
    label("probeTitle",30,10,"临沂仓配    /    C1 单托运输检验",23)
    label("routeInfo",35,74,"原生物料搬运库   ·   载货限速 1.35 m/s   ·   加减速 0.65 m/s²",15)
    label("namePad",38,296,"交接台",16,0x167169);label("nameStop",755,69,"东侧暂存接驳位",16,0x167169)
    label("nameCross",520,430,"主通道交叉口",14)
    label("readout",145,200,"模型启动中",19,0x147269)
    label("readout2",145,250,"正在等待实体到达",15)
    label("readout3",145,293,"首托   S001.1    /    搬运车   C1",15)
    label("explain",34,605,"单独检查交接台至暂存接驳位。空车接货、缓冲位横移和返程在主模型中另计。",15)
    exp=root.find("Experiments/SimulationExperiment")
    setval(exp,"Name","RouteCheck")
    exp.find("PresentationProperties/Title").text="临沂仓配实训 · RouteCheck"
    for x in root.findall(".//FinalTime"):x.text="180"
    for x in root.findall(".//RealTimeScale"):x.text="5"
    event=main.find("Events/Event");setval(event,"Action","observeLA();")
    main.find("StartupCode").text="initLA();"
    code=(HERE/"Probe.java.txt").read_text(encoding="utf-8")
    main.find("AdditionalClassCode").text=xml.CDATA(code.replace("/*PATH_INPUT*/",json.dumps(json.dumps(facts))))
    path=folder/(TITLE+".alp")
    xml.indent(model,space="  ")
    with path.open("xb") as f:
        f.write(xml.tostring(model,encoding="utf-8",xml_declaration=True,pretty_print=True))
    return path

def compare_probe(check, audit):
    """Compare a mechanical sub-operation only. Report sampled lag rather than hiding it."""
    from math import dist, isclose
    proof=read(check/"manifest.json");base=read(audit/"manifest.json")
    require(proof["status"]==base["status"]=="SUCCESS" and proof["scenario"]=="RouteCheck" and base["scenario"]=="Audit","批次类型")
    for directory,info in ((check,proof),(audit,base)):
        for p,val in info["outputs"].items():require(digest(directory/p)==val,"批次指纹")
    n=check/proof["native"];f=audit/base["native"]
    facts=read(n/"parameters.json")
    require(facts==parameters() and base["config_hash"]==facts["scene_sha256"],"首托输入不一致")
    classes=(n/"engine.txt").read_text().splitlines()
    require(classes[2].endswith(".TransporterFleet") and classes[3].endswith(".MoveByTransporter"),"物料库类型未确认")
    trace=read(n/"trace.json");marks=read(n/"moves.json")
    filtered=[x for x in marks if x[1]!="STATE_CHANGE"]
    require([x[1] for x in filtered]==["SOURCE","SEIZED","LOADING","PICKED","DROPPING","UNLOADED","RELEASED","EXIT","RECEIVED"],"物料库动作")
    times={x[1]:x[0] for x in filtered}
    require(isclose(times["PICKED"]-times["LOADING"],facts["load_s"]) and
            isclose(times["UNLOADED"]-times["DROPPING"],facts["unload_s"]),"物料库取放时间")
    scale=facts["scale"]
    def mm(p):
        return [(x/scale*1000+v) for x,v in zip(p,facts["origin_mm"])]
    path=facts["path_mm"]
    require(dist(mm(trace[0][1:3]),path[0])<.001 and dist(mm(trace[-1][1:3]),path[-1])<.001,"物料库起终点")
    distance=sum(dist(a,b) for a,b in zip(path,path[1:]))
    manhattan=sum((abs(b[1]-a[1])+abs(b[2]-a[2]))*1000/scale for a,b in zip(trace,trace[1:]))
    require(isclose(manhattan,distance,abs_tol=.05),"实跑段长")
    maximum=max(dist(a[1:3],b[1:3])/(b[0]-a[0])/scale for a,b in zip(trace,trace[1:]))
    require(maximum<=facts["loaded_mps"]+1e-6,"速度超限")
    lag=[];unknown=0
    for i,row in enumerate(trace):
        if row[3] is None:
            require(row[0]<times["PICKED"],"搬运中断")
            unknown+=1;continue
        gap=dist(row[1:3],row[3:5])*1000/scale
        if gap>.001:
            lag.append((gap,dist(trace[i-1][1:3],row[3:5])*1000/scale))
    moves=[p for p in read(f/"NORMAL.json")["legs"] if p[0]==facts["id"] and p[-1]=="C1"]
    reference=sum(dist(p[3:5],p[6:8]) for p in moves)
    require(reference==distance and moves[0][3:5]==path[0] and moves[-1][6:8]==path[-1],"两模型未用相同路线")
    travel=times["DROPPING"]-times["PICKED"]
    cycle=times["RECEIVED"]-times["LOADING"]
    core=moves[-1][2]-moves[0][1]
    return dict(event_check="PASS",scope="LOADED_TRAVEL_AND_PICK_DROP_ONLY",audit=base["run_id"],native=proof["run_id"],
                class_names=classes,reference_distance_mm=reference,native_l1_mm=round(manhattan,6),
                max_speed_mps=round(maximum,8),main_s=core,library_s=cycle,library_travel_s=travel,
                main_travel_s=moves[-1][1]-moves[0][2],difference_s=core-cycle,
                trace_samples=len(trace),not_yet_created=unknown,in_motion_gap_samples=len(lag),
                max_sampled_gap_mm=round(max((x[0] for x in lag),default=0),5),
                gap_equal_previous_sample=sum(other<.001 for _,other in lag),
                sampled_alignment="NOT_EXACT" if lag else "SAMPLED_ONLY",physical_support_verified=False)
