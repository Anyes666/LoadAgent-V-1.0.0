"""Build an editable single-file research model from the synthetic input only."""
from pathlib import Path
from hashlib import sha256
import json
from lxml import etree as xml

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
PARENT=ROOT/"artifacts/linyi_mech/RUN_20261213_223927_cell"
PLE=Path("D:/Program Files/AnyLogic 8.9 Personal Learning Edition")
ENGINE=PLE/"plugins/com.anylogic.engine_8.9.10.202609231424/com.anylogic.engine.jar"
STAMP="8.9.10.202609231424"


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def make_input():
    if sha(PARENT/"world.json")!="8da310f52e12edea2e1c7becdbe28f5d4e4ba24c9c4ce2e5c3364b87af18daf9":
        raise ValueError("not the frozen synthetic input")
    w=read(PARENT/"world.json")
    if w["info"]["cohort"]!="synthetic":
        raise ValueError("synthetic only")
    src=["void createInputs() {"]
    for tr in w["trucks"]:
        ids=",".join(p[0] for p in tr["layout"])
        src.append('    manifests.add(new Manifest("%s",%d,%d,%d,%d,%d,"%s"));' %
                   (tr["id"],tr["call"],tr["arrival"],tr["travel"],tr["handling"],tr["due"],ids))
    for u in w["units"]:
        src.append('    boxes.add(new InputLot("%s",%d,%d,%d,%s,%s));' %
                   (u["id"],int(u["trip"][1:])-1,u["at"],u["pieces"],
                    str(u["ready"]).lower(),str(u["issue"]).lower()))
    return "\n".join(src+["}"])


def render(folder, source=None):
    tree=xml.parse(str(HERE/"shell.xml"))
    for v in tree.xpath("//FinalTime"):
        v.text="120000"
    for v in tree.xpath("//FinalDate"):
        v.text="1796376000000"
    main=tree.find("Model/ActiveObjectClasses/ActiveObjectClass")
    canvas=main.find("Presentation/Level/Presentation")
    def text(n,x,y,body,size,color,weight=0):
        elem=xml.SubElement(canvas,"Text")
        for name,val in [("Id",1797170710000+len(canvas)),("Name",n),("X",x),("Y",y)]:
            xml.SubElement(elem,name).text=str(val)
        lab=xml.SubElement(elem,"Label")
        xml.SubElement(lab,"X").text="0"
        xml.SubElement(lab,"Y").text="-10"
        for name,val in [("PublicFlag","true"),("PresentationFlag","true"),("ShowLabel","false"),
                         ("DrawMode","SHAPE_DRAW_2D"),("EmbeddedIcon","false"),("Z",0),
                         ("Rotation",0),("Color",color),("Text",body)]:
            xml.SubElement(elem,name).text=str(val)
        font=xml.SubElement(elem,"Font")
        for name,val in [("Name","Microsoft YaHei"),("Size",size),("Style",weight)]:
            xml.SubElement(font,name).text=str(val)
        xml.SubElement(elem,"Alignment").text="LEFT"
    text("banner",35,20,"LoadAgent    /    临沂仓配机械化作业",26,-15253693,1)
    text("subtitle",36,72,"独立离散事件校核     ·     40 票构造货物     /     46 托     /     8 个车次     /     2 个装车口",16,-14060431)
    text("clockLabel",36,123,"等待启动",20,-16750243,1)
    for col,(x,label) in enumerate(zip([36,329,472,618,805],["班组与工序","已装托数","实作人时","车等装合计 / 分","已交接 / 迟交票"])):
        text("column"+str(col),x,189,label,16,-13675183,1)
    for i,k in enumerate(["常规作业  ·  4 岗","只减人员  ·  2 岗","全段机械化  ·  2 岗","全段机械化  ·  1 岗",
                          "码托停机  ·  2 岗","停机转辅台  ·  2 岗","量检、码托、转运  ·  3 岗","码托、转运  ·  4 岗"]):
        text("row"+str(i),36,235+i*43,k,16,-15253693)
        for j,x in enumerate([329,472,618,805]):
            text(f"v{i}c{j}",x,235+i*43,"—",17,-16750243,1)
    text("statusLabel",36,599,"模型按事件推进，原生结果在本地单独保存。",16,-15253693,1)
    text("boundary",36,644,"构造交接期限。只校核时间与资源逻辑。未核实货物固定、真实通行条件或经营放行。",14,-13675183)
    if source is None:
        src=(HERE/"Cell.java.txt").read_text(encoding="utf-8")
        widgets=",".join(f"v{i}c{j}" for i in range(8) for j in range(4))
        source=src.replace("/*INPUTS*/",make_input()).replace("/*WIDGETS*/",widgets)
    main.find("AdditionalClassCode").text=xml.CDATA(source)
    path=folder/"LoadAgentCell.alp"
    xml.indent(tree,space="  ")
    with path.open("xb") as f:
        f.write(xml.tostring(tree,encoding="UTF-8",xml_declaration=True,pretty_print=True))
    return path
