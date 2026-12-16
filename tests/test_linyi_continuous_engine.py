"""Small non-enterprise cross-language test, without launching the AnyLogic GUI."""
from pathlib import Path
import json
import os
import subprocess
from experiments.linyi_continuous import capacity,decisions,native


def sample():
    u=dict(id="u",mm=[500,800,600],grossG=100,liftMm=100,carrier="PALLET",first=1,last=1,
           pieces=1,times=dict(POSITION=8,PRESENT=23,LOAD=41))
    b=dict(pieces=1,kind="AUTO",stop="a",send=True,hard=False,units=[u],stock={"PALLET":1},
           fit=[1],netFreightFen=60000,area=400000,mass=100,cube=240000000,
           floor=[400000,100,1],raw=[1,1,1],zone="IN",scanOffset=15,
           blocks=[[15,["RECV"]],[0,[]],[5,["MOVER"]],[20,["AGV","MAG"]]])
    h=dict(b,kind="HOLD",send=False,hard=True,stock={},fit=[0],zone="ISO",units=[],
           blocks=[[20,["RECV"]],[3,["ISOTECH"]],[30,["RETURNBAY"]],[0,[]]])
    f=dict(source="CONTRACT",mm=[3000,2000,1600],door_mm=[1800,1500],payload_g=10000,
           limit_mm3=8000000000,quantity=1,turn_s=172800,response_s=1800,cost_fen=20000)
    return dict(templates=[b,h],fleet=[f],stream=[[0,int(i in (3,7,11))] for i in range(15)],
                stock={"PALLET":9},limits=dict(IN=[80,100,6],ISO=[8,8,1],WAIT=[8,8,1],
                FLOOR=[6000000,10000,10],HAND=[2,2,2]),scenarios=native.DESIGN["scenarios"],
                pools=dict.fromkeys(("STAGE RECV MOVER ISOTECH RETURNBAY AGV MAG PARK GATE DOCK "
                                     "YARD INSPECTOR FORK").split(),1))


def test_native_synthetic(tmp_path):
    harness="""
    public static void main(String[] args) throws Exception {
        var m=new com.fasterxml.jackson.databind.ObjectMapper();
        var data=m.readTree(System.in);
        var out=m.createObjectNode();
        for(var scen:data.get("scenarios")){
            var x=new Hub(data,scen);
            int last=-1;
            while(x.next()!=-1){
                if(x.next()<=last) throw new IllegalStateException("not advancing");
                last=x.next();x.step(last);
            }
            out.set(scen.get("id").asText(),m.valueToTree(x.result()));
        }
        m.writeValue(System.out,out);
    }
    """
    source=tmp_path/"Hub.java"
    source.write_text(native.source().rsplit("}",1)[0]+harness+"}",encoding="utf8")
    repo=Path.home()/".m2/repository/com/fasterxml/jackson/core"
    cp=os.pathsep.join([str(tmp_path),*(str(repo/f"jackson-{k}/2.15.4/jackson-{k}-2.15.4.jar")
                                      for k in ["core","annotations","databind"])])
    subprocess.run(["javac","-encoding","utf-8","-cp",cp,str(source)],check=True,timeout=30)
    data=sample()
    got=json.loads(subprocess.check_output(["java","-cp",cp,"Hub"],input=json.dumps(data).encode(),timeout=20))
    for arm,r in got.items():
        assert r["sent"]==12 and r["handed"]==3 and r["pallets"]==12
        assert sum(it[5] for it in r["tickets"])==14
        assert {v["why"] for v in r["trips"]}=={
            "B0":{"FIFO"},"B1":{"TIMED"},"B2":{"URGENT"},"B3":{"TARGET","URGENT"}}[arm]
        assert decisions.verify(data,arm,r)["calls"]==len(r["trips"])
        assert capacity.audit(data,r)["peaks"]["stock"]["PALLET"]==9
