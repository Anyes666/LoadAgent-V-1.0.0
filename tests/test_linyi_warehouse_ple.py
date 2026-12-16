"""Synthetic-only model generation and event-driver tests. Never launch AnyLogic."""
import base64
import json
import os
import random
import shutil
import subprocess
from types import SimpleNamespace

from lxml import etree as xml
import pytest

from experiments.linyi_warehouse import ple


def _input():
    return {"scenarios": [{"id": "A", "name": "多事件", "times": [0, 1, 6, 259201]},
                          {"id": "B", "name": "同时刻", "times": [1, 2]},
                          {"id": "C", "name": "空场景", "times": []}]}


def test_generate_editable_standalone_model(tmp_path):
    data = _input()
    data["padding"] = base64.b64encode(random.Random(5).randbytes(90000)).decode()
    model = ple.make(tmp_path, "class Hub {}", data)
    tree = xml.parse(str(model))
    assert tree.xpath("//SimulationExperiment/Name/text()") == ["Simulation", "Audit"]
    assert tree.xpath("//Event/Name/text()") == ["warehouseAdvance"]
    assert tree.findtext(".//Event/Action") == "pleAdvance();"
    assert tree.findtext(".//StartupCode") == "pleStart();"
    assert tree.xpath("//InitialDate/text()") == ["1774972800000"] * 3
    assert tree.xpath("//FinalTime/text()") == ["259200"] * 3
    assert tree.findtext(".//ModelTimeUnit") == "Second"
    assert len(tree.xpath("//Text[starts-with(Name,'pleLine')]")) == 18
    ids = tree.xpath("//Id/text()")
    assert len(ids) == len(set(ids))
    assert set(tree.xpath("//@ActiveObjectClassId")) == {tree.findtext(".//ActiveObjectClass/Id")}
    code = tree.findtext(".//AdditionalClassCode")
    assert "class Hub {}" in code and "/*PLE_" not in code
    assert max(map(len, code.splitlines())) < 12100
    assert ple._embedded(model)[1] == ["A", "B", "C"]
    with pytest.raises(FileExistsError):
        ple.make(tmp_path, "", data)


@pytest.mark.parametrize("scenarios", [[], [{}], [{"id": " "}], [{"id": 5}], [{"id": "A"}]*2])
def test_invalid_scenarios_rejected_before_output(tmp_path, scenarios):
    with pytest.raises(ValueError):
        ple.make(tmp_path, "", {"scenarios": scenarios})
    assert not list(tmp_path.iterdir())


# A lightweight clock double drives the exact generated Java callbacks. Only the JSON
# library is on the classpath. This tests integration logic, not native PLE execution.
_HUB = """
class Hub {
    java.util.ArrayList<Integer> times = new java.util.ArrayList<>();
    int cursor = 0;
    Hub(com.fasterxml.jackson.databind.JsonNode payload, com.fasterxml.jackson.databind.JsonNode scenario) {
        for (var t:scenario.get("times")) times.add(t.asInt());
    }
    int next() { return cursor < times.size() ? times.get(cursor) : -1; }
    void step(int t) {
        if (next() != t) throw new IllegalStateException("spurious step");
        cursor++;
    }
    Object result() { return cursor; }
    String[] statusLines() { return new String[]{"托", "箱", "辆", "库", "占用", "等待"}; }
}
"""

_HARNESS = """
package linyi_warehouse_des;
public class Main {
    int now = 0, next = -1;
    double stop = 259200;
    double time(){ return now; }
    class Audit {}
    Audit getExperiment(){ return new Audit(); }
    Main getEngine(){ return this; }
    void setStopTime(double x){ stop = x; }
    void setRealTimeMode(boolean on){ if (on) throw new AssertionError(); }
    class Event {
        void restart(int delay){
            if (delay < 0 || next >= 0 || now+delay >= stop) throw new AssertionError();
            next = now+delay;
        }
    }
    Event warehouseAdvance = new Event();
    class Label { String value; void setText(String s){value=s;} }
    /*TEXT_FIELDS*/
    /*MAIN_CODE*/
    public static void main(String[] args) {
        Main model = new Main();
        model.pleStart();
        while (model.next >= 0) {
            model.now = model.next;
            model.next = -1;
            model.pleAdvance();
        }
        if (!model.pleStatus.value.contains("仿真结束") || !model.pleLine0.value.equals("托"))
            throw new AssertionError();
    }
}
"""


def _java(tmp_path, payload):
    jars = ple.PLE / f"plugins/com.anylogic.engine.sa_{ple.BUILD}/lib"
    if not shutil.which("javac") or not shutil.which("java") or not list(jars.glob("jackson-databind*.jar")):
        pytest.skip("Java 17 and a local Jackson distribution required")
    model = ple.make(tmp_path, _HUB, payload)
    tree = xml.parse(str(model))
    fields = "\n".join(f"Label {n} = new Label();" for n in tree.xpath("//Text/Name/text()"))
    code = _HARNESS.replace("/*TEXT_FIELDS*/", fields).replace("/*MAIN_CODE*/", tree.findtext(".//AdditionalClassCode"))
    (tmp_path / "Main.java").write_text(code, encoding="utf-8")
    classpath = os.pathsep.join([".", *map(str, jars.glob("jackson-*.jar"))])
    subprocess.run(["javac", "-encoding", "UTF-8", "-cp", classpath, "-d", ".", "Main.java"],
                   cwd=tmp_path, timeout=30, check=True)
    proc = subprocess.run(["java", "-cp", classpath, ple.PACKAGE+".Main"], cwd=tmp_path,
                          capture_output=True, timeout=30)
    native, = tmp_path.glob("Warehouse_Audit_*")
    return model, native, proc


def test_java_clock_overlap_clearance_and_integrity(tmp_path):
    model, native, proc = _java(tmp_path, _input())
    assert proc.returncode == 0, proc.stderr
    assert json.loads((native/"result.json").read_bytes()) == {"A": 4, "B": 2, "C": 0}
    assert json.loads((native/"clock.json").read_bytes()) == {s["id"]: s["times"] for s in _input()["scenarios"]}
    expected = ple._embedded(model)
    with pytest.raises(RuntimeError, match="engine"):
        ple._verify(native, *expected)  # Mock clock must never qualify as native evidence.
    engine = native/"engine.json"
    meta = json.loads(engine.read_bytes())
    assert meta["ticks"] == 5 and meta["last_s"] == 259201
    meta["engine"] = "com.anylogic.engine.Engine"
    engine.write_text(json.dumps(meta), encoding="utf-8")
    (native/"complete.txt").write_text(ple._digest(engine), encoding="utf-8")
    ple._verify(native, *expected)
    (native/"result.json").write_bytes(b"{}")
    with pytest.raises(RuntimeError, match="result_sha256"):
        ple._verify(native, *expected)


def test_nonadvancing_event_retains_failure(tmp_path):
    _, native, proc = _java(tmp_path, {"scenarios": [{"id": "ZERO", "times": [0, 0]}]})
    assert proc.returncode != 0
    assert "invalid next" in (native/"failure.txt").read_text(encoding="utf-8")
    assert not (native/"complete.txt").exists()


def test_isolated_launcher_ignores_old_results_and_times_out(tmp_path, monkeypatch):
    model = ple.make(tmp_path, _HUB, _input())
    profile = tmp_path / "profile"
    old = tmp_path / "Warehouse_Audit_old"
    old.mkdir()
    (old/"complete.txt").touch()
    (tmp_path/"AnyLogic.exe").touch()
    monkeypatch.setattr(ple, "PLE", tmp_path)
    monkeypatch.setattr(ple, "ENGINE", model)
    calls = []

    def fake_popen(args, **kwargs):
        assert args[1:] == ["-data", str(profile), "-r", str(model), "Audit"]
        assert kwargs["cwd"] == tmp_path
        return SimpleNamespace(pid=1234, poll=lambda: None)

    monkeypatch.setattr(ple.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(ple.subprocess, "run", lambda args, **kwargs: calls.append(args))
    monkeypatch.setattr(ple.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr(ple, "time", SimpleNamespace(monotonic=iter([0, 2]).__next__))
    with pytest.raises(TimeoutError):
        ple.launch(model, profile, timeout=1)
    assert calls == [["taskkill", "/PID", "1234", "/T", "/F"]]
    assert (profile/"launcher.log").exists()
    with pytest.raises(ValueError, match="空白"):
        ple.launch(model, profile)
