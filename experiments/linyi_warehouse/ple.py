"""Build a self-contained AnyLogic 8.9.10 PLE model and capture its native Audit.

手动运行时在 AnyLogic 中打开 LinyiWarehouseDES.alp，在项目树中选择
Simulation 并点击运行，使用下方速度和暂停按钮查看六项指标。选择 Audit
可全速复核相同场景。可在 Main 的高级 Java 代码中编辑 Hub，在事件
warehouseAdvance 中查看调度入口。运行目录须可写，输入全部内嵌。
"""
import base64
from copy import deepcopy
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time

from lxml import etree as xml

HERE = Path(__file__).resolve().parent
SHELL = HERE.parent / "linyi_anylogic/shell.xml"
PLE = Path("D:/Program Files/AnyLogic 8.9 Personal Learning Edition")
BUILD = "8.9.10.202609231424"
ENGINE = PLE / f"plugins/com.anylogic.engine_{BUILD}/com.anylogic.engine.jar"
MODEL = "LinyiWarehouseDES"
PACKAGE = "linyi_warehouse_des"
ORIGIN_MS = 1774972800000  # 2026-04-01 00:00 Asia/Shanghai
BASE_ID = 1797294300100


def _digest(file):
    digest = hashlib.sha256()
    with file.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(part)
    return digest.hexdigest()


def _scenario_ids(payload):
    scenarios = payload.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError("至少需要一个情景")
    ids = [s.get("id") if isinstance(s, dict) else None for s in scenarios]
    if not all(isinstance(k, str) and k.strip() for k in ids) or len(set(ids)) != len(ids):
        raise ValueError("情景 id 须为唯一的非空字符串")
    return ids


def _presentation(model, main, scenarios):
    canvas = main.find("Presentation/Level/Presentation")
    main.find("SceneBackgroundColor").text = str(0xF6F8F9 - 2**24)
    columns = min(2, len(scenarios))
    height = 125 + 215 * ((len(scenarios) + columns - 1) // columns)
    model.find("Frame/Height").text = str(height)
    model.find("Frame/Width").text = str(620 * columns)

    def label(name, x, y, text, size=15, color=0x223C50, bold=0):
        node = xml.SubElement(canvas, "Text")
        for k, v in dict(Id=BASE_ID+100+len(canvas), Name=name, X=x, Y=y).items():
            xml.SubElement(node, k).text = str(v)
        offset = xml.SubElement(node, "Label")
        xml.SubElement(offset, "X").text = "0"
        xml.SubElement(offset, "Y").text = "-10"
        for k, v in dict(PublicFlag="true", PresentationFlag="true", ShowLabel="false",
                         DrawMode="SHAPE_DRAW_2D", EmbeddedIcon="false", Z=0, Rotation=0,
                         Color=color-2**24, Text=text).items():
            xml.SubElement(node, k).text = str(v)
        font = xml.SubElement(node, "Font")
        for k, v in dict(Name="Microsoft YaHei", Size=size, Style=bold).items():
            xml.SubElement(font, k).text = str(v)
        xml.SubElement(node, "Alignment").text = "LEFT"

    label("pleHeading", 24, 12, "临沂整仓作业仿真    /    LoadAgent", 23, 0x153550, 1)
    label("pleStatus", 24, 50, "正在初始化各情景", 15, 0x006963, 1)
    setters = []
    for i, scenario in enumerate(scenarios):
        x, y = 24 + 620 * (i % columns), 90 + 215 * (i // columns)
        title = "    ".join(filter(None, (scenario["id"], scenario.get("name"))))
        label(f"pleScenario{i}", x, y, title, 17, 0x086F76 if i % 2 == 0 else 0x315387, 1)
        for j in range(6):
            k = i * 6 + j
            label(f"pleLine{k}", x, y+34+26*j, "—")
            setters.append(f"case {k}: pleLine{k}.setText(line); break;")
    label("pleGuide", 24, height-35, "教学仿真    /    2026-04-01 零点起算    ·    观察 72 小时后继续清场", 14, 0x486172)
    return "\n                ".join(setters)


def make(folder: Path, source: str, payload: dict) -> Path:
    """Inject Main's nested Hub and the exact scenario input. Never replace an existing model."""
    _scenario_ids(payload)
    tree = xml.parse(str(SHELL))
    ids = {node.text: str(BASE_ID+i) for i, node in enumerate(tree.findall(".//Id"))}
    for node in tree.iter():
        if node.text in ids:
            node.text = ids[node.text]
        if node.get("ActiveObjectClassId") in ids:
            node.set("ActiveObjectClassId", ids[node.get("ActiveObjectClassId")])
    model = tree.find("Model")
    model.find("Name").text = MODEL
    model.find("JavaPackageName").text = PACKAGE
    model.find("Description").text = (
        "临沂整仓离散事件教学模型。选择 Simulation 并运行可动态查看，选择 Audit 全速复核。"
        "场景输入内嵌在 Main，结果写入新建的 Warehouse_实验名_随机编号 目录。"
    )
    main = model.find("ActiveObjectClasses/ActiveObjectClass")
    main.find("StartupCode").text = "pleStart();"
    main.find("Events/Event/Name").text = "warehouseAdvance"
    main.find("Events/Event/Action").text = "pleAdvance();"
    setters = _presentation(model, main, payload["scenarios"])
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    encoded = base64.b64encode(gzip.compress(raw, mtime=0)).decode("ascii")
    # String.join prevents the compiler from folding chunks into an oversized UTF-8 constant.
    parts = (f'"{encoded[i:i+12000]}"' for i in range(0, len(encoded), 12000))
    literal = 'String.join("",\n' + ",\n".join(parts) + ")"
    driver = (HERE / "Ple.java.txt").read_text(encoding="utf-8")
    driver = driver.replace("/*PLE_INPUT*/", literal).replace("/*PLE_TEXT*/", setters)
    main.find("AdditionalClassCode").text = xml.CDATA(source + "\n" + driver)
    for times in tree.findall(".//ModelTimeProperties"):
        times.find("InitialDate").text = str(ORIGIN_MS)
        times.find("FinalDate").text = str(ORIGIN_MS + 259200000)
        times.find("FinalTime").text = "259200"
    sim = model.find("Experiments/SimulationExperiment")
    model.find("RunConfiguration/AnimationProperties/RealTimeScale").text = "900"
    sim.find("PresentationProperties/Title").text = "临沂整仓作业仿真 · 动态观察"
    sim.find("PresentationProperties/RealTimeScale").text = "900"
    audit = deepcopy(sim)
    audit.find("Id").text = str(BASE_ID + 80)
    audit.find("Name").text = "Audit"
    audit.find("PresentationProperties/Title").text = "临沂整仓作业仿真 · 全速复核"
    model.find("Experiments").append(audit)
    values = tree.xpath("//Id/text()")
    if len(set(values)) != len(values):
        raise ValueError("模型元素编号冲突")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (MODEL + ".alp")
    xml.indent(tree, space="  ")
    with path.open("xb") as stream:
        tree.write(stream, encoding="UTF-8", xml_declaration=True, pretty_print=True)
    return path


def _embedded(model):
    code = xml.parse(str(model)).findtext(".//AdditionalClassCode")
    match = re.search(r'String encoded = String\.join\("",\s*([A-Za-z0-9+/=",\s]+)\);', code)
    if not match:
        raise ValueError("缺少模型内嵌输入")
    encoded = "".join(re.findall(r'"([A-Za-z0-9+/=]+)"', match[1]))
    raw = gzip.decompress(base64.b64decode(encoded, validate=True))
    return hashlib.sha256(raw).hexdigest(), _scenario_ids(json.loads(raw))


def _verify(native, expected_hash, ids):
    engine = native / "engine.json"
    if (native / "complete.txt").read_text(encoding="utf-8") != _digest(engine):
        raise RuntimeError("完成标记与引擎记录不符")
    meta = json.loads(engine.read_bytes())
    expected = dict(engine="com.anylogic.engine.Engine", experiment="Audit", model_class=PACKAGE+".Main",
                    scenarios=ids, origin="2026-04-01T00:00:00+08:00", unit="second",
                    input_sha256=expected_hash, result_sha256=_digest(native / "result.json"),
                    clock_sha256=_digest(native / "clock.json"))
    for k, v in expected.items():
        if meta.get(k) != v:
            raise RuntimeError(f"运行证据不一致 {k}")
    clock = json.loads((native / "clock.json").read_bytes())
    if list(clock) != ids:
        raise RuntimeError("时钟情景缺失")
    times = set()
    for key, seq in clock.items():
        if (not isinstance(seq, list) or any(type(t) is not int or t < 0 for t in seq)
                or any(a >= b for a, b in zip(seq, seq[1:]))):
            raise RuntimeError(f"事件时钟异常 {key}")
        times.update(seq)
    if meta["ticks"] != len(times) or meta["last_s"] != max(times, default=0) or meta["time"] != meta["last_s"]:
        raise RuntimeError("原生事件次数或终止时钟不符")


def launch(model: Path, profile: Path, timeout: int = 240) -> Path:
    """Run Audit in a fresh PLE workspace. Keep diagnostic logs in profile on all exits."""
    model, profile = model.resolve(strict=True), profile.resolve()
    launcher = PLE / "AnyLogic.exe"
    if not ENGINE.is_file() or not launcher.is_file():
        raise FileNotFoundError("需要本机 AnyLogic 8.9.10 PLE")
    if timeout <= 0:
        raise ValueError("超时必须大于零")
    profile.mkdir(parents=True, exist_ok=True)
    if any(profile.iterdir()):
        raise ValueError("请使用空白的独立 PLE 工作区")
    expected = _embedded(model)
    before = set(model.parent.glob("Warehouse_Audit_*"))
    model_hash = _digest(model)
    args = [str(launcher), "-data", str(profile), "-r", str(model), "Audit"]
    with (profile / "launcher.log").open("xb") as log:
        proc = subprocess.Popen(args, cwd=model.parent, stdout=log, stderr=log,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        print(f"AnyLogic PLE Audit PID {proc.pid}  workspace {profile.name}", flush=True)
        deadline = time.monotonic() + timeout
        while True:
            current = set(model.parent.glob("Warehouse_Audit_*")) - before
            if len(current) > 1:
                raise RuntimeError("发现多份新 Audit 结果，无法确认本次输出")
            if current:
                native, = current
                if (native / "failure.txt").exists():
                    raise RuntimeError(f"模型异常，详见 {native.name}/failure.txt")
                if (native / "complete.txt").exists():
                    if _digest(model) != model_hash:
                        raise RuntimeError("运行期间模型文件发生改变")
                    _verify(native, *expected)
                    return native
            if proc.poll() is not None:
                raise RuntimeError(f"PLE 提前退出 {proc.returncode}，请查工作区 launcher.log 和 .metadata/.log")
            if time.monotonic() >= deadline:
                # Only the launcher tree created for this isolated workspace.
                if proc.poll() is None:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=log,
                                   stderr=log, timeout=10, check=False, creationflags=subprocess.CREATE_NO_WINDOW)
                raise TimeoutError(f"PLE 超过 {timeout} 秒，详见工作区 launcher.log 和 .metadata/.log")
            time.sleep(0.25)
