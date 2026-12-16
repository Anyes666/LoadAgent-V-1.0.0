"""Generate a standalone editable AnyLogic PLE teaching model with two native 3D windows."""
from copy import deepcopy
import json
from pathlib import Path
from lxml import etree as xml
from .fixture import HERE, ROOT, digest, read, require, validate
from .building import building

SHELL=HERE.parent/"linyi_anylogic/shell.xml"
PLE=Path("D:/Program Files/AnyLogic 8.9 Personal Learning Edition")
BUILD="8.9.10.202609231424"
ENGINE=PLE / f"plugins/com.anylogic.engine_{BUILD}/com.anylogic.engine.jar"
BASE_LA=1797172500100
MODEL="LinyiWarehouse"


def tag(element,child,value):
    xml.SubElement(element,child).text=str(value)


def make(folder):
    config=read(HERE/"scene.json")
    validate(config)
    data=json.dumps(config,ensure_ascii=False,separators=(",",":"))
    tree=xml.parse(str(SHELL))
    m=tree.find("Model")
    m.find("Name").text=MODEL
    m.find("Description").text="临沂教学仓。按固定车单运行，独立检查机械化仓配与网点交接。"
    m.find("JavaPackageName").text="linyi_warehouse_foundation"
    for i,item in enumerate(tree.findall(".//Id")):
        old=item.text
        for val in tree.iter():
            if val.text==old:val.text=str(BASE_LA+i)
            if val.get("ActiveObjectClassId")==old:val.set("ActiveObjectClassId",str(BASE_LA+i))
    main=m.find('ActiveObjectClasses/ActiveObjectClass')
    canvas=main.find("Presentation/Level/Presentation")
    main.find("ScaleRuler/Scale").text="10"
    main.find("ScaleRuler/ModelLength").text="10"
    main.find("SceneBackgroundColor").text=str(0xdce7ea-16777216)
    main.find("SceneGridColor").text=str(0xdce7ea-16777216)
    for name,x in (("Width",1150),("Height",746)):
        m.find("Frame/"+name).text=str(x)
    clock=deepcopy(main.find("Events/Event"))
    clock.find("Name").text="pictureClock"
    clock.find("X").text="-128"
    clock.find("Y").text="100"
    clock.find("Action").text="refreshLA();"
    clock.find("Id").text=str(BASE_LA+303)
    main.find("Events").append(clock)

    def field(what,name,x,y,props=None,**kwargs):
        element=xml.SubElement(canvas,what,**kwargs)
        for k,u in [("Id",BASE_LA+500+len(canvas)),("Name",name),("X",x),("Y",y)]:tag(element,k,u)
        if props:
            for k,u in props.items():tag(element,k,u)
        lab=xml.SubElement(element,"Label")
        tag(lab,"X",0);tag(lab,"Y",-10)
        return element

    def text(n,x,y,body,size=15,color=0x19354c,bold=0):
        element=field("Text",n,x,y)
        for k,u in [("PublicFlag","true"),("PresentationFlag","true"),("ShowLabel","false"),
                    ("DrawMode","SHAPE_DRAW_2D"),("EmbeddedIcon","false"),("Z",0),("Rotation",0),
                    ("Color",color-16777216),("Text",body)]:
            tag(element,k,u)
        font=xml.SubElement(element,"Font")
        for k,u in [("Name","Microsoft YaHei"),("Size",size),("Style",bold)]:tag(font,k,u)
        tag(element,"Alignment","LEFT")

    def view(n,camera,x,y,width,height,follow):
        element=field("Control",n,x,y,dict(Width=width,Height=height,MakeDefaultViewArea="false"),Type="Window3D")
        for k,u in [("ShowLabel","false"),("FollowCamera",follow),("NavigationType","limitedToZAboveZero"),
                    ("FarClippingDistance",9500),("Camera",camera)]:tag(element,k,u)

    def camera(n,x,y,z,pitch,yaw):
        element=field("Camera3D",n,x,y,dict(Z=z))
        for k,u in [("ShowLabel","false"),("RotationX",pitch),("RotationZ",yaw)]:
            tag(element,k,u)

    text("titleLA",22,12,"LoadAgent     /     临沂仓配作业",24,0x16344b,1)
    text("statusLA",445,21,"模型准备中",16,0x006c62,1)
    text("noteLA",23,54,"单仓固定车单    ·    构造教学班次    /    40 票    46 托    8 趟    /    两个装车口    /    模拟时刻以开班 08:00 为原点",14,0x4a6370)
    camera("overallLA",360,951,1000,57,-90)
    camera("closeLA",658,114,94,34,-121)
    view("hallLA","overallLA",22,93,754,542,"false")
    view("localLA","closeLA",791,93,338,218,"true")
    text("detailLA",793,320,"查看作业点",16,0x006c62,1)
    for i in range(9):
        text("lineLA"+str(i),793,358+31*i,"—",14)
    text("summaryLA",23,651,"—",16,0x16344b,1)
    text("guideLA",23,696,"拖动左侧三维视角查看作业。作业时钟独立于显示刷新。实车安全、设备能力与结算仍待现场确认。",14,0x475e69)
    source="\n".join((HERE/k).read_text(encoding="utf-8") for k in ("Facility.java.txt","Experiment.java.txt","View.java.txt"))
    src=source.replace("/*SCENE_INPUT*/",json.dumps(data,ensure_ascii=False))
    blocks=json.dumps(building(config),separators=(",",":"))
    (folder/"building.json").write_text(blocks,encoding="utf-8")
    literal='String.join("",'+','.join(json.dumps(blocks[k:k+12000]) for k in range(0,len(blocks),12000))+')'
    src=src.replace("/*BUILDING_INPUT*/",literal)
    main.find("AdditionalClassCode").text=xml.CDATA(src)
    for v in tree.xpath("//FinalTime"):v.text="345600"
    for v in tree.xpath("//FinalDate"):v.text="1797484800000"
    for v in tree.xpath("//InitialDate"):v.text="1797120000000"
    sim=m.find("Experiments/SimulationExperiment")
    m.find("RunConfiguration/AnimationProperties/RealTimeScale").text="120"
    sim.find("PresentationProperties/Title").text="临沂仓配实训 · LoadAgent"
    sim.find("PresentationProperties/RealTimeScale").text="120"
    for i,name in enumerate(("Audit","BlockedBay","DockDetail","PackingDetail","TransferDetail")):
        exp=deepcopy(sim)
        exp.find("Id").text=str(BASE_LA+340+i)
        exp.find("Name").text=name
        exp.find("PresentationProperties/Title").text="临沂仓配实训 · "+name
        exp.find("PresentationProperties/RealTimeScale").text={"Audit":"250","BlockedBay":"24","DockDetail":"5"}.get(name,"3")
        m.find("Experiments").append(exp)
    ids=[x.text for x in tree.findall(".//Id")]
    require(len(ids)==len(set(ids)),"模型元素编号冲突")
    path=folder/(MODEL+".alp")
    xml.indent(tree,space="  ")
    with path.open("xb") as f:
        f.write(xml.tostring(tree,encoding='UTF-8',xml_declaration=True,pretty_print=True))
    return path
