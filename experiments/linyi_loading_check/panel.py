"""Freeze the evidence independently of the checker. Never provide certificates as hints."""
from collections import Counter
from pathlib import Path

from experiments.linyi_floor_check import inputs as archive
from experiments.linyi_public_fifo.fifo import columns
from experiments.linyi_public_fifo.inputs import ROOT, Order, digest, read, require
from experiments.linyi_public_fifo.run import files
from experiments.linyi_public_fifo.verify import check_layout, reproduce

HERE = Path(__file__).resolve().parent
DESIGN = "899fb26a51ef1cedad582de33b2d0c3200dbef8f29400dc56d3c91c7371f80be"
PROTOCOL = "440070427137a407c8e7d4122d708648900f48f61aaec4486d936aece612c873"


def load(cfg, hashes):
    require(digest(HERE/"design.json") == DESIGN and digest(HERE/"protocol.md") == PROTOCOL
            and cfg == read(HERE/"design.json"), "frozen protocol")
    base = ROOT/cfg["base"]
    require(digest(base) == cfg["base_sha256"], "changed prior batch")
    m = read(base)
    require(m["status"] == "SUCCESS" and m["exit_code"] == 0, "prior execution")
    require(all(digest(base.parent/p) == sha for p, sha in m["outputs"].items()), "prior traces")
    require(files(base.parent/"source") == m["source_hashes"] and
            all(digest(ROOT/p) == sha for p, sha in m["source_hashes"].items()), "prior code")
    sources = []
    for i, entry in enumerate(cfg["evidence"]):
        path = ROOT/entry["path"]
        require(digest(path) == entry["sha256"], "prior index")
        ix = read(path)
        require(all(digest(path.parent/p) == sha for p, sha in ix["files"].items()), "prior reports")
        sources.append(path.parent)
        hashes["evidence"+str(i+1)] = dict(reference=entry["path"], sha256=entry["sha256"],
                                            source="archived diagnostic, label only")
    require(ix["run_sha256"] == cfg["base_sha256"], "prior index link")
    inputs = {}
    old = read(archive.HERE/"design.json")
    cases, clocks, _, _ = archive.load_study(old, inputs)
    require(inputs == m["data_hash"] and old == m["parameters"], "changed public cargo or clocks")
    hashes.update(inputs)
    hashes["prior_six"] = dict(reference=cfg["base"], sha256=cfg["base_sha256"],
                               source="frozen public loading and synthetic dispatch traces")
    for index, item in enumerate(cfg["development"]):
        file = ROOT/item["path"]
        require(digest(file) == item["sha256"], "development history")
        history = read(file)
        require(files(file.parent/"source") == history["source_hashes"] and
                all(digest(file.parent/p) == h for p, h in history["outputs"].items()), "development evidence")
        hashes["development"+str(index+1)] = dict(reference=item["path"], sha256=item["sha256"],
                                                  source="lineage only, never supplied to placement")
    return cases, clocks, old, sources


def _expand(case, job, rows):
    left = case.customers[job].copy()
    boxes = []
    for k, x, y, turn in rows:
        a, b, h = case.kinds[k][:3]
        if turn:
            a, b = b, a
        for z in range(min(2, left[k])):
            boxes.append([job, k, case.customers[job][k]-left[k]+1, x, y, z*h, a, b, h])
            left[k] -= 1
    require(not any(left.values()), "missing archived box")
    return boxes


def _crop(layout, ids):
    kept = [p.copy() for p in layout if p[0] in ids]
    support = {tuple(p[3:5]) for p in kept if p[5] == 0}
    for p in kept:
        if p[5] and tuple(p[3:5]) not in support:
            p[5] = 0
    return kept


def panel(cfg, cases, sources):
    first, middle, last = sources
    certs = {}

    def record(key, ids, boxes):
        case = cases[int(key[:3])]
        check_layout(case, ids, boxes)
        require(reproduce(case, ids)[0] == "UNRESOLVED", "archived false negative")
        ident = key, tuple(ids)
        require(ident not in certs, "duplicate label")
        certs[ident] = boxes

    for j, rows in read(first/"手摆8票.json").items():
        record("366", [int(j)], _expand(cases[366], int(j), rows))
    record("396", [15], read(middle/"事后诊断.json")["事后人工摆法396组15票"]["坐标"])
    for row in read(last/"事后装法与末班上限.json")["layouts"]:
        record(row["key"], row["tickets"], row["layout"])
    for row in read(last/"下一班未带目标的14次记录.json"):
        if row["extra_layout"]:
            record(row["key"], row["forecast"], row["extra_layout"])
    for row in read(last/"472B完整坐标与三车下界.json")["checked_calls"]:
        if row["orders"] == list(range(31, 37)):
            record("472B", row["orders"], row["layout"])
    panels = [("DIRECT", k, list(seq)) for k, seq in certs]
    for k, parent, part in cfg["crop"]:
        require(set(part) < set(parent), "invalid subset")
        record(k, part, _crop(certs[k, tuple(parent)], part))
        panels.append(("CROP", k, part))
    raw = {(label[:3], tuple(sorted(ids))) for label, ids in certs}
    shapes = {tuple(sorted(tuple(sorted(p[6:8])) for p in boxes if p[5] == 0)) for boxes in certs.values()}
    search_inputs = set()
    for k, seq in certs:
        instance = cases[int(k[:3])]
        group = [Order(i, 0, instance.customers[i]) for i in seq]
        stack = columns(group, instance.kinds, instance.vehicle)
        search_inputs.add(tuple(sorted(tuple(sorted(instance.kinds[i][:2])) for i, _ in stack)))
    require(len(search_inputs) == len(panels), "repeated floor search inputs")
    count = cfg["positive"]
    require(len(raw) == len(shapes) == len(panels) == count["direct"]+count["cropped"]
            and len(cfg["crop"]) == count["cropped"] and len({k for k, _ in raw}) == count["files"]
            and sum(map(len, certs.values())) == count["boxes"], "panel size")
    for seq in cfg["negative"]:
        legacy = reproduce(cases[366], seq, single=True)[0]
        expected = {(2,): "UNRESOLVED", (31,): "UNRESOLVED", (7, 29): "MIDLINE"}.get(tuple(seq), "FLOOR")
        require(legacy == expected, "negative control")
        panels.append(("NEGATIVE", "366", seq))
    for key, seq in cfg["challenges"]:
        require(reproduce(cases[int(key[:3])], seq)[0] == "UNRESOLVED", "unchanged challenge")
        panels.append(("OPEN", key, seq))
    for j in sorted(cases[366].customers):
        if reproduce(cases[366], [j])[0] == "PLACED":
            panels.append(("ORIGINAL", "366", [j]))
    require(Counter(row[0] for row in panels)["ORIGINAL"] == cfg["regression"]["singles_366"], "old passes")
    require(len({(key[:3], tuple(sorted(seq))) for _, key, seq in panels}) == len(panels), "duplicates")
    require({seq[0] for _, key, seq in panels if key == "366" and len(seq) == 1} == set(cases[366].customers),
            "not all 60 singles retained")
    return panels, [{"key": k, "tickets": list(seq), "layout": coords} for (k, seq), coords in certs.items()]
