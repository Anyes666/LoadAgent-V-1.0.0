"""Read only public cargo. The controlled records contribute registration times only."""
import csv
import hashlib
import json
from datetime import datetime
from decimal import Decimal
from math import prod
from pathlib import Path
from typing import NamedTuple
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DAY = 86400


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def fixed(v, scale):
    x = Decimal(v) * scale
    require(x == int(x) and x >= 0, "lossy numeric conversion")
    return int(x)


class Kind(NamedTuple):
    length: int
    width: int
    height: int
    mass100: int
    fragile: int
    bearing7: int


class Vehicle(NamedTuple):
    length: int
    width: int
    height: int
    payload100: int


class Order(NamedTuple):
    number: int
    scan: int
    demand: dict


class Case(NamedTuple):
    vehicle: Vehicle
    count: int
    kinds: dict
    customers: dict
    ledger: dict


def parse(raw, name, cfg):
    def body(s):
        return [v.split() for v in s.strip().splitlines()[1:] if v.strip()]

    head, rest = raw.decode("utf-8-sig").replace("\r", "").split("CUSTOMERS")
    at = {t.split()[0]: t.split()[-1] for t in head.splitlines() if len(t.split()) == 2}
    clients, rest = rest.split("ITEMS")
    boxes, orders = rest.split("DEMANDS PER CUSTOMER")
    require(at["Name"] + ".txt" == name, "wrong instance")
    dims = [int(at["CargoSpace_" + k]) for k in ("Length", "Width", "Height")]
    require(dims == cfg["vehicle"] and int(at["Mass_Capacity"]) == cfg["payload"], "vehicle")
    car = Vehicle(*dims, cfg["payload"] * 100)
    count = int(at["Number_of_Vehicles"])
    kinds = {}
    for key, l, w, h, m, fragile, bearing in body(boxes):
        k = int(key.removeprefix("Bt"))
        t = Kind(int(l), int(w), int(h), fixed(m, 100), int(fragile), fixed(bearing, 10**7))
        require(min(t[:4]) > 0 and t.fragile in (0, 1) and k not in kinds, "box definition")
        kinds[k] = t
    ledger = {}
    for i, _, _, n, _, _, _, mass, volume in body(clients):
        if int(i):
            require(int(i) not in ledger, "duplicate customer")
            ledger[int(i)] = (int(n), fixed(mass, 100), int(volume))
    customers = {}
    for key, *values in body(orders):
        i = int(key)
        q = {int(k.removeprefix("Bt")): int(n) for k, n in zip(values[::2], values[1::2], strict=True)}
        require(i not in customers and 2 * len(q) == len(values) and min(q.values()) > 0, "demand table")
        require(ledger[i] == (sum(q.values()), sum(kinds[k].mass100 * n for k, n in q.items()),
                              sum(prod(kinds[k][:3]) * n for k, n in q.items())), "per-order totals")
        customers[i] = q
    require(set(customers) == set(ledger) == set(range(1, cfg["customers"] + 1)), "customer IDs")
    require(len(kinds) == int(at["Number_of_ItemTypes"]) == cfg["types"], "type count")
    require(len(ledger) == int(at["Number_of_Customers"]) and count > 0, "header counts")
    require(sum(v[0] for v in ledger.values()) == int(at["Number_of_Items"]) == cfg["boxes"], "box totals")
    return Case(car, count, kinds, customers, ledger)


def load(cfg, proofs):
    """Pin prior manifests. Never write individual registrations to the public batch."""
    def pin(p, expected, source):
        actual = digest(p)
        require(actual == expected, "changed " + source)
        proofs[source] = dict(reference=p.relative_to(ROOT.parent).as_posix(), sha256=actual)
        return p

    pin(ROOT / cfg["source_plan"], cfg["plan_sha256"], "protocol_parent")
    prior = ROOT / cfg["previous"]
    check = read(pin(prior / "验收清单.json", cfg["previous_sha256"], "static_review"))
    require(check["status"] == "STATIC_AUDIT_PASSED_PROTOCOL_PROPOSED", "prior checks")
    archive = pin(prior / "公开来源/Overview.zip", cfg["zip_sha256"], "public_archive")
    cases = {}
    with ZipFile(archive) as z:
        for scope in ("dispatch", "audit_only"):
            name = cfg["public"][scope]
            raw = z.read(name)
            proofs[scope] = dict(entry=name, archive="public_archive", sha256=hashlib.sha256(raw).hexdigest())
            cases[scope] = parse(raw, name, cfg["public"])
    link = read(pin(ROOT / cfg["parent"] / "manifest.json", cfg["parent_sha256"], "clock_parent"))
    require(link["status"] == "SUCCESS", "old clock extraction")
    controlled = ROOT.parent / link["private_output"] / "D2.json"
    require(controlled.resolve().is_relative_to((ROOT.parent / "企业数据").resolve()), "controlled path")
    src = read(pin(controlled, link["private_hashes"]["D2.json"], "clock_ledger"))["goods"]
    selected = {r["ref"]: r["scan"] for r in src}
    require(len(selected) == len(src) == len(set(selected.values())) == 662, "clock coverage")
    anchor = datetime.fromisoformat(cfg["clock"]["anchor"])
    original = pin(ROOT / cfg["orders"], cfg["orders_sha256"], "controlled_R32")
    matched = {}
    with original.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            key = row["ref"]
            if key in selected:
                d = datetime.fromisoformat(row["warehouse_in"])
                require(key not in matched and not d.microsecond and d.tzinfo is None, "inbound key and unit")
                matched[key] = int((d - anchor).total_seconds())
    require(matched == selected, "inbound times")
    clocks = {}
    for label, (a, b) in cfg["clock"]["windows"].items():
        clocks[label] = sorted(t - (a - 1) * DAY for t in matched.values() if a <= t // DAY + 1 <= b)
        require(len(clocks[label]) == cfg["public"]["customers"], "whole-day clock size")
    return cases, clocks
