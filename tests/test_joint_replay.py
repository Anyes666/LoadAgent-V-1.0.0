import csv
import gzip
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from workbench.joint_research.replay import BASE, query

ROOT = Path(__file__).resolve().parents[1]


def make_case(root):
    # A small projection fixture. The full event/cash model is separately exercised on the frozen development trace.
    inputs = root / "inputs"
    case = root / "raw" / "micro"
    case.mkdir(parents=True)
    inputs.mkdir()
    world = {"lines": [{"id": "甲线", "dock": "D1", "nodes": ["N1"]}],
             "orders": [{"id": "O1", "line": "甲线", "node": "N1", "total_hus": 2, "due": 12, "split": "allowed"},
                        {"id": "O2", "line": "甲线", "node": "N1", "total_hus": 1, "due": 40, "split": "never"}],
             "hus": [{"id": hid, "order_id": oid} for hid, oid in (("H1", "O1"), ("H2", "O1"), ("H3", "O2"))]}
    data = json.dumps(world, ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    (inputs / (digest + ".json")).write_bytes(data)
    meta = {"run_id": "micro", "data_hash": digest, "mode": "SIMULATION", "status": "SUCCESS", "scenario": {"period": "dev"},
            "algorithm_version": "J"}
    (case / "manifest.json").write_text(json.dumps(meta), encoding="utf-8")
    events = [
        {"at": 4, "kind": "ARRIVAL", "hu_id": "H1", "order_id": "O1"},
        {"at": 5, "kind": "KNOWN", "hu_id": "H1", "order_id": "O1"},
        {"at": 6, "kind": "BOOK", "trip_id": "T1", "line": "甲线", "resource": "purchase:1", "hu_ids": ["H1"]},
        {"at": 8, "kind": "RESOURCE_RESERVED", "object_id": "T1", "purpose": "origin_load_or_failed_attempt",
         "resource": "dock:D1", "start": 10, "end": 12},
        {"at": 10, "kind": "LOAD_START", "trip_id": "T1", "hu_ids": ["H1"]},
        {"at": 10, "kind": "LOAD_REJECT", "trip_id": "T1", "reason": "door"},
        {"at": 12, "kind": "CANCEL", "trip_id": "T1", "reason": "door"},
        {"at": 12, "kind": "PROCUREMENT_RELEASE", "trip_id": "T1", "resource": "purchase:1"},
        {"at": 14, "kind": "ARRIVAL", "hu_id": "H2", "order_id": "O1"},
        {"at": 15, "kind": "KNOWN", "hu_id": "H2", "order_id": "O1"},
        {"at": 20, "kind": "HANDOFF", "hu_id": "H1", "order_id": "O1", "line": "甲线"},
        {"at": 20, "kind": "HANDOFF", "hu_id": "H2", "order_id": "O1", "line": "甲线"},
        {"at": 20, "kind": "ORDER_COMPLETE", "order_id": "O1", "on_time": False, "line": "甲线"},
        {"at": 29, "kind": "ARRIVAL", "hu_id": "H3", "order_id": "O2"},
        {"at": 30, "kind": "HU_EXCEPTION", "hu_id": "H3", "order_id": "O2", "line": "甲线"},
        {"at": 30, "kind": "ORDER_CLOSE", "order_id": "O1", "line": "甲线"},
    ]
    allocations = [{"at": at, "trip_id": "T1", "order_id": "O1", "hu_id": "H1", "state": state}
                   for at, state in ((6, "LOCK"), (12, "CANCEL"))]
    checked = {"stops": [{"node": "N1", "unloaded": ["H1"]}], "load_sequence": ["H1"]}
    plans = [{"trip_id": "T1", "line": "甲线", "dock": "D1", "vehicle_id": "V1", "book": 6, "eta": 8,
              "stops": ["N1"], "order_hus": {"O1": ["H1"]}, "hu_ids": ["H1"], "status": "cancelled",
              "actual_placements": [{"private": "现场后验"}], "planning_checks": checked, "stops_actual": [],
              "placements": [{"id": "H1", "x": 0, "y": 0, "z": 0, "l": 2, "w": 1, "h": 1, "rotated": False}]}]
    for name, rows in (("events", events), ("allocations", allocations), ("plans", plans)):
        with gzip.open(case / (name + ".jsonl.gz"), "wt", encoding="utf-8") as file:
            for row in rows:
                file.write(json.dumps(row) + "\n")
    fees = [{"line": "甲线", "category": "booking", "event": "BOOK", "object_id": "T1", "start": 6, "end": 6,
             "quantity": 1, "unit_rate_cents": 100, "amount_cents": 100},
            {"line": "甲线", "category": "late", "event": "ORDER_CLOSE", "object_id": "O1", "start": 12, "end": 20,
             "quantity": 8, "unit_rate_cents": 10, "amount_cents": 80}]
    with (case / "costs.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fees[0].keys())
        writer.writeheader()
        writer.writerows(fees)
    return root


def test_as_of_projection_cancellation_declared_remainder_and_ledger(tmp_path):
    batch = make_case(tmp_path / "batch")
    def at(t):
        return query({"case": "micro", "at": str(t)}, batch)
    assert not at(0)["orders"]
    assert at(4)["orders"][0]["total_hus"] is None
    booked = at(6)
    assert booked["orders"][0]["remaining_hus"] == 2 and booked["orders"][0]["unseen_hus"] == 1
    assert booked["resource_intervals"][0]["end"] is None
    assert "H2" not in json.dumps(booked, ensure_ascii=False)
    assert "actual_placements" not in booked["plans"][0] and "cancelled" not in str(booked)
    assert at(8)["resource_intervals"][-1]["end"] == 12
    assert at(8)["plans"][0]["observed"]["times"] == {"BOOK": 6}
    assert at(10)["lines"][0]["hu_state_codes"]["H1"] == "LOAD_REJECT"
    cancelled = at(12)
    assert cancelled["lines"][0]["available"] == ["H1"]
    assert cancelled["orders"][0]["trip_allocations"]["T1"]["H1"] == "CANCEL"
    assert cancelled["resource_intervals"][0]["end"] == 12
    assert at(25)["cash_cents"] == 100
    assert at(30)["cash_cents"] == 180 and at(30)["costs"][-1]["posted_at"] == 30


def test_input_integrity_and_selectors(tmp_path):
    batch = make_case(tmp_path / "batch")
    for params in ({"case": "bad id"}, {"case": "sub/micro"}, {"case": "micro", "line": "其他"}, {"case": "micro", "at": -1}):
        with pytest.raises(ValueError):
            query(params, batch)
    next((batch / "inputs").glob("*.json")).write_bytes(b"{}")
    with pytest.raises(ValueError, match="哈希"):
        query({"case": "micro"}, batch)


@contextmanager
def temporary_backend(storage, batch):
    storage.mkdir(parents=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if batch is None:
        env.pop("LOADAGENT_JOINT_REPLAY", None)
    else:
        env["LOADAGENT_JOINT_REPLAY"] = str(batch)
    address = f"http://127.0.0.1:{port}"
    with (storage / "server.log").open("wb") as log:
        proc = subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(ROOT / "backend.py"), "--port", str(port),
                                 "--db", str(storage / "showcase.sqlite3"), "--competition-only"],
                                cwd=ROOT, env=env, stdout=log, stderr=log,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    pytest.fail((storage / "server.log").read_text(encoding="utf-8", errors="replace")[-2000:])
                try:
                    with urlopen(address + "/api/strategies", timeout=.8) as r:
                        assert json.load(r)[0]["strategy_id"] == "S1_BATCH_V2"
                    break
                except (URLError, TimeoutError):
                    time.sleep(.05)
            else:
                pytest.fail("临时回放服务未在15秒内启动")
            yield address
            assert (storage / "showcase.sqlite3").is_file() and (storage / "warehouse.sqlite3").is_file()
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=7)


class Page(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.controls = set()
        self.headings = []
        self.inside_heading = False
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        if tag in ("input", "select"):
            self.controls.add(dict(attrs).get("name"))
        if tag in ("h1", "h2"):
            self.inside_heading = True

    def handle_endtag(self, tag):
        if tag in ("h1", "h2"):
            self.inside_heading = False

    def handle_data(self, text):
        if self.inside_heading:
            self.headings.append(text)


def fetch(url):
    with urlopen(url, timeout=10) as response:
        return response.headers.get_content_type(), response.read().decode("utf-8")


def test_real_backend_json_and_chinese_html_enabled_and_disabled(tmp_path):
    batch = make_case(tmp_path / "batch")
    with temporary_backend(tmp_path / "on", batch) as server:
        api = server + BASE
        assert json.loads(fetch(api + "/catalog")[1])["cases"][0]["case"] == "micro"
        params = urlencode({"case": "micro", "line": "甲线", "at": "6"})
        data = json.loads(fetch(api + "?" + params)[1])
        assert data["cash_cents"] == 100
        mime, html = fetch(api + "/view?" + params)
        page = Page(html)
        assert mime == "text/html" and {"case", "line", "at"} <= page.controls
        assert {"联合优化仿真回放", "应付费用", "车次与装卸计划", "订单余量与拆批", "资源预约", "待核验条件"} <= set(page.headings)
        assert "H2" not in html and "现场后验" not in html and "1.00" in html
        with pytest.raises(HTTPError, match="400"):
            fetch(api + "?case=invalid%20id")
        request = Request(api, data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        with pytest.raises(HTTPError, match="404"):
            urlopen(request, timeout=4)
        assert json.loads(fetch(server + "/api/strategies")[1])[0]["dispatch_rule"] == "ECONOMIC_20H_V1"
    with temporary_backend(tmp_path / "off", None) as server:
        assert json.loads(fetch(server + BASE)[1]) == {"enabled": False, "cases": []}
        assert "本实例未启用研究回放" in fetch(server + BASE + "/view")[1]


@pytest.mark.skipif(not os.getenv("JOINT_REPLAY_DEV_CASE"), reason="仅在显式提供开发轨迹时运行实物复验")
def test_recorded_development_trace_through_backend(tmp_path):
    source = Path(os.environ["JOINT_REPLAY_DEV_CASE"]).resolve()
    assert source.name.startswith(("r3-", "r4-"))
    meta = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    assert meta["scenario"]["period"] in ("dev", "validation")
    root = tmp_path / "selected-develop"
    target = root / "raw" / source.name
    target.mkdir(parents=True)
    (root / "inputs").mkdir()
    for f in ("manifest.json", "events.jsonl.gz", "plans.jsonl.gz", "allocations.jsonl.gz", "costs.csv"):
        shutil.copyfile(source / f, target / f)
    fname = meta["data_hash"] + ".json"
    shutil.copyfile(source.parents[1] / "inputs" / fname, root / "inputs" / fname)
    with temporary_backend(tmp_path / "server", root) as server:
        api = server + BASE
        assert [c["case"] for c in json.loads(fetch(api + "/catalog")[1])["cases"]] == [source.name]
        frontier = json.loads(fetch(api + "?" + urlencode({"case": source.name, "at": 0}))[1])
        assert not frontier["orders"] and not frontier["plans"] and frontier["cash_cents"] == 0
        first = json.loads(fetch(api + "?" + urlencode({"case": source.name}))[1])["plans"][0]
        args = {"case": source.name, "line": first["line"], "at": first["book"]}
        at_book = json.loads(fetch(api + "?" + urlencode(args))[1])
        assert first["trip_id"] in [p["trip_id"] for p in at_book["plans"]]
        assert "actual_placements" not in at_book["plans"][0] and isinstance(at_book["orders"], list)
        assert all(e["at"] <= args["at"] for e in at_book["execution_events"])
        assert all(c["posted_at"] <= args["at"] for c in at_book["costs"])
        mime, page = fetch(api + "/view?" + urlencode(args))
        assert mime == "text/html" and first["line"] in page and first["trip_id"] in page
        final = json.loads(fetch(api + "?" + urlencode({"case": source.name, "line": first["line"]}))[1])
        with (source / "costs.csv").open(encoding="utf-8-sig", newline="") as f:
            oracle = sum(int(r["amount_cents"]) for r in csv.DictReader(f) if r["line"] == first["line"])
        assert final["cash_cents"] == oracle
        assert any(s.get("after_unload") for p in final["plans"] for s in p["observed_stops"])
        stop = first["stops_actual"][0]
        before = json.loads(fetch(api + "?" + urlencode({**args, "at": stop["end"] - 1}))[1])
        after = json.loads(fetch(api + "?" + urlencode({**args, "at": stop["end"]}))[1])
        def station(snapshot):
            plan = next(p for p in snapshot["plans"] if p["trip_id"] == first["trip_id"])
            return next((s for s in plan["observed_stops"] if s["node"] == stop["node"]), {})
        assert "after_unload" not in station(before)
        assert station(after)["after_unload"]["remaining"] == stop["after_unload"]["remaining"]
        print(f"开发轨迹 {source.name}，{first['line']}，首预约 {first['book']} min，"
              f"该时点 {at_book['cash_cents']} 分，线路最终 {oracle} 分，真实 GET/时点投影/应付账本通过")
