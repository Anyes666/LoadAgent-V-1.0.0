"""Read-only independent acceptance of the actual exports. No dispatch or input generation.

Read raw UTF-8 CSV text before spreadsheet applications can change types or timestamps.
All returned values are aggregate. Do not include identifiers in errors.
"""
import argparse
import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from .batch import check, read, digest, parent
from .records import REFERENCE, attest

DAY = datetime(2026, 4, 1)
H = 72 * 3600
LIMIT = 48 * 3600
PERIOD = 7200
PARTS = ("扫描排队秒 复核排队秒 收货服务秒 仅缺载具秒 仅缺暂存位秒 载具与暂存位同时不足秒 "
         "处理秒 等同车其他票秒 等门检完成秒 等月台秒 靠台至离场秒").split()
PEOPLE = {"REVIEW", "TECH", "INSPECTOR"}


def rows(path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        head = reader.fieldnames
        check(head and len(set(head)) == len(head), "duplicate columns")
        result = list(reader)
        check(result and all(None not in row and None not in row.values() for row in result), "CSV shape")
        return result


def key(rows_, field):
    out = {e[field]: e for e in rows_}
    check("" not in out and len(out) == len(rows_), "missing or duplicate key in " + field)
    return out


def absent(row, fields):
    check(all(row[k] == "" for k in fields.split()), "unobserved entry filled")


def sec(t):
    stamp = datetime.fromisoformat(t if t.startswith("2026-") else "2026-" + t)
    return int((stamp - DAY).total_seconds())


def add(items, name):
    return sum(int(r[name]) for r in items)


def audit_work(tables, sid, cfg):
    """Reconstruct instance intervals, cross-check tasks and active staff time."""
    occupations = defaultdict(list)
    active, busy, clipped, busy_cut, count = (Counter() for _ in range(5))
    jobs = tables["逐项作业"]
    for r in tables["资源持有"]:
        device = r["实例"]
        a, b = int(r["持有起点秒"]), int(r["释放秒"])
        check(0 <= a < b and b-a == int(r["占用秒"]), "lock length")
        occupations[device].append((a, b, r["主体"]))
        role = device.partition(".")[0]
        busy[role] += b-a
        busy_cut[role] += max(0, min(b, H)-a)
    for intervals in occupations.values():
        intervals.sort()
        check(all(a[1] <= b[0] for a, b in zip(intervals, intervals[1:])), "overlapping asset claims")
    roles = key(tables["资源用量"], "资源类型")
    capacities = dict(cfg["params"]["pools"], REVIEW=next(s["review"] for s in cfg["scenarios"] if s["id"] == sid))
    check(roles.keys() == capacities.keys(), "equipment types")
    check(set(occupations) <= {f"{k}.{i+1}" for k, n in capacities.items() for i in range(n)}, "unknown unit")
    ordered = defaultdict(list)
    for r in jobs:
        start, end = int(r["开始秒"]), int(r["完成秒"])
        q = int(r["入队秒"])
        check(0 <= q <= start < end and start-q == int(r["等待秒"]) and end-start == int(r["服务秒"]), "task interval")
        resources = r["同时占用的资源"].split(" | ") if r["同时占用的资源"] else []
        check(len(set(resources)) == len(resources), "self conflict")
        person = 0
        for device in resources:
            role = device.partition(".")[0]
            active[role] += end-start
            count[role] += 1
            clipped[role] += max(0, min(end, H)-start)
            person += (end-start) * (role in PEOPLE)
            ordered[device].append((start, end, r["主体"]))
        check(int(r["直接人工秒"]) == person, "active labor")
    for device, intervals in ordered.items():
        claims = occupations[device]
        j = 0
        previous = -1
        for a, b, owner in sorted(intervals):
            while j < len(claims) and claims[j][1] <= a:
                j += 1
            check(j < len(claims) and previous <= a and claims[j][0] <= a and b <= claims[j][1]
                  and claims[j][2] == owner, "task without unique owner")
            previous = b
    for k, r in roles.items():
        check([int(r[f]) for f in "容量 作业次数 活动秒 持有秒 前72小时活动秒 前72小时持有秒 前72小时供给秒".split()] ==
              [capacities[k], count[k], active[k], busy[k], clipped[k], busy_cut[k], H*capacities[k]], "asset totals")
    human = add(jobs, "直接人工秒")
    check(human == sum(active[k] for k in PEOPLE), "job labor versus assets")
    return human


def audit_trucks(tables, bills, times, ship):
    fees = key(tables["车次费用与交接"], "车次")
    trucks = key(tables["车次"], "车次")
    units = key(tables["逐位装卸"], "单元")
    by_truck, by_bill = defaultdict(list), defaultdict(list)
    for tag, u in units.items():
        ticket = tag.partition(".")[0]
        check(ticket in ship and u["车次"] == bills[ticket]["车次"], "split or orphaned unit")
        check(int(u["净克"])+int(u["载具包装克"]) == int(u["合计克"]), "unit gross")
        by_truck[u["车次"]].append(u)
        by_bill[ticket].append(u)
    check(by_truck.keys() == fees.keys() == trucks.keys() and by_bill.keys() == ship, "manifest coverage")
    for k, items in by_bill.items():
        check([add(items, f) for f in ("件数", "净克", "登记体积立方毫米")] ==
              [int(bills[k][f]) for f in ("件", "票重克", "申报立方毫米")], "quantity conservation")
        next_piece = 1
        for u in sorted(items, key=lambda x: int(x["第一件"])):
            check(next_piece == int(u["第一件"]), "piece sequence")
            next_piece += int(u["件数"])
            check(next_piece == int(u["末件"])+1, "piece count")
    visited = set()
    needed = Counter()
    for k, t in trucks.items():
        m, load = fees[k], sorted(by_truck[k], key=lambda x: int(x["装序"]))
        ids = t["模拟票号"].split("|")
        check(len(load) == int(t["单元数"]) <= 7 and ids == m["全部票"].split(" | ") and
              not set(ids) & visited and len(ids) == len(set(ids)) and
              set(ids) == {i["单元"].partition(".")[0] for i in load}, "whole order assignment")
        visited.update(ids)
        check({bills[u]["研究点"] for u in ids} == {t["研究点"]} and len({i["载具"] for i in load}) == 1, "mixed load")
        last_start, last_end, mm3 = 9500, 0, 0
        for rank, u in enumerate(load, 1):
            length, width, height = json.loads(u["外廓长宽高毫米"])
            near, far = int(u["沿车长近门端毫米"]), int(u["沿车长深端毫米"])
            check(near >= 150 and near+length == far == last_start-50 and width <= 2400 and height <= 2900 and
                  int(u["装序"]) == rank and int(u["逆序卸序"]) == len(load)+1-rank and
                  last_end <= int(u["入厢起秒"]) < int(u["入厢止秒"]), "position order")
            mm3 += length*width*height
            last_start, last_end = near, int(u["入厢止秒"])
        check(add(load, "合计克") == int(t["毛重克"]) <= 18000000 and mm3 == int(t["外廓立方毫米"]), "truck limits")
        ready, gate, checked, dock, end = map(sec, (t[f] for f in "齐备 到门 完成门检 开始靠台 离场".split()))
        check(ready == max(int(times[u]["整票就绪秒"]) for u in ids) and
              {int(times[u]["离场秒"]) for u in ids} == {end}, "time joins")
        check([int(t[f]) for f in ("车等货秒", "货等车秒", "齐备排队秒", "门外排队秒")] ==
              [max(0, ready-checked), max(0, checked-ready), dock-max(ready, checked), checked-gate-45] and
              int(m["车到门至离场秒"]) == end-gate and int(m["月台占用秒"]) == end-dock, "truck time partition")
        booked = sum(int(bills[u]["票侧登记收入分"]) for u in ids)
        check(booked == int(t["登记运费分"]) == int(m["票侧登记运费分"]) and
              booked-300000 == int(t["门槛容许车费分"]) == int(m["最高容许车费分"]) and
              str(booked >= 300000) == m["非负车费仍可能达标"], "conditional vehicle price")
        absent(t, "真实车费分 实际差额分 上报单车毛利分")
        absent(m, "实际车费分 实际差额分 上报单车毛利分 实际利润分 承诺到达秒 真实到达秒 真实签收秒 真实送达准时")
        arrival = end + int(m["登记时差中位秒"])
        check(sec(t["登记路时回看到达"]) == arrival and int(t["假设卸车秒"]) == 300+90*len(load) and
              sec(t["无排队交接估计"]) == int(m["无排队交接估计秒"]) == arrival+480+90*len(load), "post-hoc road ledger")
    check(visited == ship, "missing bill on truck")
    windows = key(tables["迟发分解"], "模拟票号")
    check(windows.keys() == ship, "missing deadline")
    per_truck = {}
    for k, r in windows.items():
        close, call, service, end, limit = (int(r[f]) for f in
            "关单秒 实际取得供给秒 取得供给后的必经服务秒 离场秒 本票48小时界线秒".split())
        name = ("关单已赶不上" if close+service > limit else "推迟取得车源后赶不上" if call+service > limit
                else "取得车源后发生额外等待" if end > limit else "按时")
        check(r["车次"] == bills[k]["车次"] and end == int(times[k]["离场秒"]) and
              int(times[k]["48小时界线秒"]) == limit and name == r["票级判断"], "deadline classification")
        j = r["车次"]
        per_truck[j] = min(per_truck.get(j, math.inf), max(0, (limit-service)//PERIOD))
    needed.update(per_truck.values())
    lower = max([0] + [sum(n for k, n in needed.items() if k <= j)-6*j for j in needed])
    return dict(trips=len(trucks), units=len(units), truckLowerBound=lower, freightFen=add(trucks.values(), "登记运费分"),
                lengthLowerBound=math.ceil(sum(json.loads(u["外廓长宽高毫米"])[0]+50 for u in units.values())/9350),
                maxTruckFen=max(int(t["登记运费分"]) for t in trucks.values()), latePhases=Counter(
                    r["票级判断"] for r in windows.values()))


def audit_scenario(folder, counts, origin, cfg, model, public, csv_summary):
    sid = model["id"]
    tables = {f.stem: rows(f) for f in (folder/sid).glob("*.csv")}
    check({k: len(v) for k, v in tables.items()} == counts and len(counts) == 10, "CSV cardinalities")
    human = audit_work(tables, sid, cfg)
    bills = key(tables["运单"], "模拟票号")
    times = key(tables["分流与时间节点"], "模拟票号")
    check(bills.keys() == times.keys() == origin.keys(), "missing order")
    shipped, due, cut, risk, only_stage = {}, set(), 0, 0, 0
    balances = Counter()
    seen = set()
    for r in tables["载具库存"]:
        family = r["载具"]
        balances[family] += int(r["变动数"])
        check(0 <= balances[family] == int(r["余额"]) <= cfg["params"]["stock"][family], "stock continuity")
        if int(r["变动数"]) < 0:
            check(r["主体"] not in seen and -int(r["变动数"]) == int(origin[r["主体"]]["已建执行单元数"]),
                  "stock transaction")
            seen.add(r["主体"])
    for i, v in bills.items():
        a, b = origin[i], times[i]
        t = sec(a["估计" + str(cfg["seeds"][model["clock"]])])
        check(v["情景"] == sid and b["车次"] == v["车次"] and
              sec(v["入仓估计"]) == int(b["入仓估计秒"]) == t and int(b["48小时界线秒"]) == t+LIMIT, "time origin")
        check([v[f] for f in "研究点 件 票重克 申报立方毫米 票侧登记收入分 历史单票毛利分 历史结算干线分".split()] ==
              [a[f] for f in "研究点 件数 票重克假设 申报立方毫米假设 合计运费分 单票毛利分 结算干线分".split()], "enterprise values")
        absent(v, "罚金（未知）")
        if b["离场秒"]:
            end = int(b["离场秒"])
            elapsed = end-t
            shipped[i] = elapsed
            check(bool(v["车次"]) and not json.loads(a["风险标记"]) and end == sec(v["模拟离场"]) and
                  int(v["超时秒（已离场）"]) == max(0, elapsed-LIMIT) and v["业务状态"] ==
                  ("按时离场" if elapsed <= LIMIT else "超时离场"), "departure status")
            if elapsed <= LIMIT:
                due.add(i)
            cut += end <= H
            check(all(v[f] != "" for f in PARTS if f != "复核排队秒") and
                  sum(int(v[f] or 0) for f in PARTS) == elapsed == int(v["至离场秒"]), "dwell accounting")
            only_stage += int(v["仅缺暂存位秒"])
        else:
            end = H
            check(v["业务状态"] == "留置" and b["分流"] == "HOLD" and v["留置原因"] and b["留置秒"] and
                  v["留置区"] == b["留置位置"], "held order")
            absent(v, "车次 模拟离场 至离场秒 超时秒（已离场）")
        observed = min(H, end)-t
        check(int(v["前72小时已观察秒"]) == observed and int(v["前72小时超时暴露秒"]) ==
              max(0, observed-LIMIT), "right censoring")
        risk += observed > LIMIT
    check(seen == shipped.keys(), "stock to bill")
    extra = audit_trucks(tables, bills, times, set(shipped))
    counts_vector = [len(bills), len(shipped), len(bills)-len(shipped), len(due), len(shipped)-len(due),
                     extra["trips"], cut, human]
    check([int(public[f]) for f in "票数 离场 留置 按时离场 迟发离场 车次 第72小时离场 岗位活动秒".split()] ==
          counts_vector == [int(csv_summary[f]) for f in
          "全部票 模拟离场 留置 48小时内离场 超时离场 车次 72小时截面离场票 人工投入秒".split()] and
          int(public["第72小时超时暴露"]) == risk and csv_summary["实测单车毛利"] == "", "scenario publication")
    check(statistics.median(shipped.values()) == float(public["在仓中位秒"]) == float(csv_summary["离场票在仓中位秒"]) and
          sorted(shipped.values())[math.ceil(.95*len(shipped))-1] == int(public["在仓P95秒"]), "quantiles")
    for field, name, denom in (("平均外廓容积率", "外廓立方毫米", 70560000000), ("平均载重率", "毛重克", 18000000)):
        rate = add(tables["车次"], name)/(len(tables["车次"])*denom)
        check(all(math.isclose(rate, float(z[field]), abs_tol=1e-14) for z in [public, csv_summary]), "utilization")
    return dict(tickets=len(bills), shipped=len(shipped), timely=len(due), cut72=cut, risk72=risk, activePersonS=human,
                jobs=len(tables["逐项作业"]), locks=len(tables["资源持有"]),
                onlyStageS=only_stage, dwellS=sum(shipped.values()), **extra), due, set(shipped)


def verify(batch):
    source, private, m = parent(batch)
    check(m["mode"] == "handover", "expected handover")
    seal = attest(source/"manifest.json")
    root = private/"交付"
    reader = read(REFERENCE/"logs/reader.json")
    receipt = read(source/"receipt.json")
    record = read(root/"校验清单.json")
    check(record["parents"] == read(REFERENCE/"inputs/release_inputs.json") and
          receipt["manifest"] == digest(root/"校验清单.json"), "delivery anchor")
    disk = {p.relative_to(root).as_posix(): digest(p) for p in root.rglob("*") if p.is_file()}
    check(len(disk) == receipt["count"] == 70 and disk.pop("校验清单.json") == receipt["manifest"] and
          record["filesBeforeManifest"] == disk and reader["sha256"][1] == disk["研究报告.html"], "delivered bytes")
    folder = root/"核算明细"
    public = key(rows(REFERENCE/"tables/scenarios.csv"), "情景")
    fleet = key(rows(REFERENCE/"tables/fleet.csv"), "情景")
    cfg = read(REFERENCE/"inputs/scenario.json")
    enterprise = key(rows(folder/"企业记录与派生字段.csv"), "模拟票号")
    check(len(enterprise) == len({z["原表行"] for z in enterprise.values()}) == 1399 and
          len({z["研究线"] for z in enterprise.values()}) == 12 and len({z["研究点"] for z in enterprise.values()}) == 24,
          "network population")
    for r in enterprise.values():
        absent(r, "真实入仓扫描 实测逐件外形 实测重心 现场允许夹持 实测离场 实测签收 真实安全放行")
    test_rows = rows(folder/"专具形态核验.csv")
    sample = Counter(r["形态"] for r in test_rows if r["研究车通过"] == "True")
    check(len(test_rows) == len({(r["模拟票号"], r["形态"]) for r in test_rows}) == 783 and
          all(not r["真实适用性"] and r["模拟票号"] in enterprise for r in test_rows) and
          sample == {"base": 167, "squat": 157, "slender": 150}, "carrier screening data")
    cases = key(rows(folder/"六情景.csv"), "情景")
    result, timely, shipped = {}, {}, {}
    for s in cfg["scenarios"]:
        sid = s["id"]
        result[sid], timely[sid], shipped[sid] = audit_scenario(
            folder, receipt["checked"][sid], enterprise, cfg, s, public[sid], cases[s["name"]])
        check(int(fleet[sid]["前缀缺车下界"]) == result[sid]["truckLowerBound"], "wave prefix bound")
    check(len(cases) == len(result) == 6 and shipped["LEGACY"] <= shipped["BOX"] <= shipped["BASE"] and
          shipped["BASE"] == shipped["C202"] == shipped["C303"] == shipped["ONE"], "paired populations")
    losses = len(timely["BOX"]-timely["BASE"])
    gain = len(timely["BASE"]-timely["BOX"])
    check([losses, gain, len(timely["BASE"]-timely["ONE"]), len(timely["ONE"]-timely["BASE"])] ==
          [10, 108, 33, 26], "paired result")
    return dict(status="PASS", source=batch, publicManifest=seal[-1], deliverySha256=receipt["manifest"],
                files=receipt["count"], csv=len(list(folder.rglob("*.csv"))), scope="cross-foot the delivered exports",
                sharedLoss=losses, addedTimely=gain, profiles=sample, results=result,
                fieldValidation=False, optimization=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch")
    print(json.dumps(verify(parser.parse_args().batch), ensure_ascii=False, indent=2))
