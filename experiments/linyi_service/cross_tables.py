"""Rebuild totals, contract checks and cross-file joins directly from the delivered spreadsheets.

This pass does not import the generating functions, the React payload or the pricing module.
All sensitive keys stay in memory. The routine also rejects the superseded income heading.
"""
import csv
from collections import Counter, defaultdict
from fractions import Fraction


from .archive import check, digest

BILLING = {"净运费代理": "净运费分", "合计运费代理": "合计运费分"}
PRICES = {"zero": 0, "low": 120000, "mid": 730000, "high": 1350000}
TARGET = 300000
Y, N = "是", "否"


def flag(condition):
    return Y if condition else N


def exact(row, **expect):
    for name, value in expect.items():
        printed = "" if value is None else str(value)
        check(row.get(name) == printed, "unreconciled column " + name)


def records(directory, descriptor):
    file = directory/descriptor["name"]
    check(file.resolve().parent == directory.resolve() and digest(file) == descriptor["sha256"], "table identity")
    with file.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        check(len(rows.fieldnames) == len(set(rows.fieldnames)) == descriptor["columns"], "nonunique header")
        count = 0
        for row in rows:
            check(None not in row and None not in row.values(), "row width mismatch")
            check(row.get("真实放行", N) == N, "improper release")
            count += 1
            yield row
        check(count == descriptor["n"] > 0, "wrong delivery count")


def revenue(lines, bill_key):
    return sum(int(q[bill_key]) for q in lines)


def financial(row, truck, bills):
    key = BILLING[row["代理口径"]]
    records_by_side = {s: [b for b in bills if b["货源"] == s] for s in ("A", "B")}
    charge = PRICES[row["车费档"]]
    income = revenue(bills, key)
    total_labor = int(truck["总人秒"])
    mixed = all(records_by_side.values())
    owner = row["混合车指定经营方"] if mixed else bills[0]["货源"]
    check(owner in ("A", "B"), "operator")
    buyer = "B" if owner == "A" else "A"
    received = revenue(records_by_side[owner], key)
    need = max(TARGET, int(truck[owner+"人时费分"])+1)
    high = income-received-int(truck[buyer+"人时费分"])-1 if mixed else 0
    low = max(0, charge+need-received)
    ceiling = received+high-need
    good = high >= low
    eligible = truck["全车扫描准时"] == truck["通过投影筛查"] == Y
    exact(row, 本车经营方=owner, 目标分=TARGET, 车费分=charge, 是否混装=flag(mixed),
          合计代理收入分=income, 合并收入减车费分=income-charge, 两方合并贡献分=income-charge-total_labor,
          支付下限分=low if good else None, 支付上限分=high if good else None,
          最高车费分=ceiling if high >= 0 and ceiling >= 0 else None,
          经营条件可成立=flag(good), 联合条件通过=flag(good and eligible), 实测直接利润达标=None, 登记毛利达标=None,
          全车扫描准时=truck["全车扫描准时"], 通过投影筛查=truck["通过投影筛查"])
    return good and eligible


def purchase(row, truck, bills):
    income = revenue(bills, BILLING[row["代理口径"]])
    price = PRICES[row["车费档"]]
    labor = int(truck["总人秒"])
    room = income-labor-1
    need = price+TARGET
    shares = dict(declared=Fraction(int(truck["登记立方毫米"]),128625000000),
                  envelope=Fraction(int(truck["外廓立方毫米"]),128625000000),
                  floor=Fraction(int(truck["占地平方毫米"]),39560000),
                  mass=Fraction(int(truck["含具克"]),40000000), block=Fraction(int(truck["纵深毫米"]),17200))
    shares["binding"] = max(shares[s] for s in ("mass", "floor", "envelope"))
    share = shares[row["计价依据"]]
    pay = -(-(need*share.numerator)//share.denominator)
    exact(row, 占比分子=share.numerator, 占比分母=share.denominator, 车费分=price, 代理收入分=income,
          最大支付分=room if room >= 0 else None, 经营人所需整车收入分=need,
          按买方上限支付仍需收入分=max(0, need-room) if room >= 0 else None,
          示例支付分=pay, 买方贡献分=income-labor-pay, 买方贡献为正=flag(pay <= room),
          按示例支付仍需收入分=need-pay, 卖方真实利润分=None, 可用余舱=None, 双方均已验证=None,
          全车扫描准时=truck["全车扫描准时"], 通过投影筛查=truck["通过投影筛查"])


def trip(row, group):
    ids = row["票清单"].split("|")
    check(len(set(ids)) == len(group) == len(ids) and set(ids) == {q["研究票"] for q in group},
          "whole-bill membership")
    check(all(q["点"] == row["点"] and q["离场秒"] == row["离场秒"] for q in group), "wrong trip or destination")
    common = int(row["共同人秒"])
    volume = revenue(group,"登记立方毫米")
    pieces = sum(len(q["货位清单"].split("|")) for q in group)
    ready = max(int(q["齐货秒"]) for q in group)
    check(ready < int(row["关单秒"]) <= int(row["叫车秒"]), "close ahead of arrival")
    exact(row, 总人秒=revenue(group,"直接人秒")+common, 货位数=pieces, 全车齐货秒=ready,
          含具克=revenue(group,"登记克")+revenue(group,"新增皮重克"), 新增皮重克=revenue(group,"新增皮重克"),
          登记立方毫米=volume, 全车扫描准时=flag(all(q["按扫描准时"] == Y for q in group)),
          全车到场准时=flag(all(q["按到场准时"] == Y for q in group)),
          扫描迟票数=sum(q["按扫描准时"] == N for q in group), 实际到站秒=None, 承诺到站秒=None,
          实际单车利润分=None, 报表单车毛利分=None, 实际安全=None)
    balance = common
    for s in ("A", "B"):
        portion = [q for q in group if q["货源"] == s]
        share = common*revenue(portion, "登记立方毫米")//volume if s == "A" else balance
        balance -= share
        own = revenue(portion, "直接人秒")
        fields = dict(票数=len(portion), 合计分=revenue(portion,"合计运费分"), 净分=revenue(portion,"净运费分"),
                      直接人秒=own, 分摊人秒=share, 人时费分=own+share)
        exact(row, **{s+k: value if portion else None for k,value in fields.items()})
    check(balance == 0, "shared time")


def audit(tables, descriptors, summaries, checks):
    check(len(descriptors) == 10, "ledger count")
    def sheet(number):
        return records(tables, descriptors[number-1])

    bills, trips, units = {}, {}, {}
    shipped, placement = defaultdict(list), defaultdict(list)
    count, timely, iso = Counter(), Counter(), Counter()
    for b in sheet(2):
        k, ticket = b["情景"], b["研究票"]
        check(k in summaries and (k,ticket) not in bills and b["货源"] in ("A","B"), "ticket identity")
        bills[k,ticket] = b
        count[k] += 1
        exact(b, 实际交付秒=None, 已知罚款分=None)
        if b["车次"]:
            shipped[k,b["车次"]].append(b)
            ds = int(b["离场秒"]) - int(b["模拟扫描开始秒"])
            da = int(b["离场秒"]) - int(b["估计到场秒"])
            check(da >= ds > 0 and b["货位清单"], "clock order")
            exact(b, 按扫描准时=flag(ds<=172800), 按到场准时=flag(da<=172800),
                  扫描至离场秒=ds, 到场至离场秒=da, 风险阻断=N, 移交完成秒=None)
            timely[k] += ds <= 172800
        else:
            exact(b, 货位清单=None, 离场秒=None, 参考交接秒=None, 按扫描准时=None, 按到场准时=None, 处理类型="HOLD")
            check(b["复核区域"] in ("WAIT","ISO") and int(b["移交完成秒"]) > int(b["模拟扫描开始秒"]), "handoff")
            iso[k] += b["复核区域"] == "ISO"
    check(count == {k:1399 for k in summaries}, "case coverage")
    subset, decisions = set(), Counter()
    for b in sheet(1):
        ticket = b["研究票"]
        check(ticket not in subset, "repeated unresolved ticket")
        subset.add(ticket)
        o = bills["CHECK",ticket]
        for name in ("线","点","货源","件","登记克","登记立方毫米","新增皮重克"):
            check(b[name] == o[name], "different unresolved cohort")
        for k in ("BRIDGE","TRACE","CHECK","GENERIC","STRETCH"):
            check(b[k] == bills[k,ticket]["处置"], "counterfactual bill mismatch")
        exact(b, 主情景车次=o["车次"], 主情景复核区域=o["复核区域"], 主情景移交秒=o["移交完成秒"],
              扫描准时=o["按扫描准时"], 到场准时=o["按到场准时"], 主情景未发原因=o["原因码"])
        decisions[b["CHECK"] if o["车次"] else o["复核区域"]] += 1
    check(len(subset)==817 and decisions == {"复核组托":249,"原封散件":89,"周转箱":10,"WAIT":387,"ISO":82},
          "five-way disposition")
    for v in sheet(3):
        key = v["情景"],v["车次"]
        check(key in shipped and key not in trips, "trip identity")
        trips[key] = v
        trip(v,shipped[key])
    check(trips.keys() == shipped.keys(), "unassigned tickets")
    prepared, timetable = defaultdict(list), defaultdict(list)
    for u in sheet(4):
        k,t,b,unit = (u[col] for col in ("情景","车次","研究票","单元"))
        check((k,unit) not in units and bills[k,b]["车次"] == t and t, "unit identity")
        units[k,unit] = u
        prepared[k,b].append(u)
        placement[k,t].append(u)
        n = int(u["末件"])-int(u["始件"])+1
        exact(u, 进厢次数=n if u["类型码"] == "LOOSE" else 1, 件数=n, 含具克=int(u["净克"])+int(u["皮克"]))
    check(len(prepared)==sum(map(len,shipped.values())) and placement.keys()==trips.keys(), "unit coverage")
    for key, cargo in placement.items():
        areas = [int(r["长毫米"])*int(r["宽毫米"]) for r in cargo]
        volume = sum(a*int(u["高毫米"]) for a,u in zip(areas,cargo,strict=True))
        exact(trips[key], 占地平方毫米=sum(areas), 外廓立方毫米=volume, 货位数=len(cargo))
    for key,cargo in prepared.items():
        original = bills[key]
        exact(original, 货位清单="|".join(r["单元"] for r in cargo), 件=revenue(cargo,"件数"),
              登记克=revenue(cargo,"净克"), 新增皮重克=revenue(cargo,"皮克"), 登记立方毫米=revenue(cargo,"登记立方毫米"))
    # Each physical visit in table 05 must identify exactly three native work rows in table 08.
    desired = {}
    for r in sheet(5):
        k = r["情景"]
        key = k,r["单元"]
        u = units[key]
        check(all(u[n] == r[n] for n in ("位次","车次","研究票","类型码","举升毫米")), "wrong cycle placement")
        exact(r, 循环序号=len(timetable[key])+1, 本位总循环数=u["进厢次数"], 货位X毫米=u["X毫米"], 货位Y毫米=u["Y毫米"],
              整票释放秒=bills[k,u["研究票"]]["备货场释放秒"], 离场秒=trips[k,u["车次"]]["离场秒"])
        timetable[key].append(r)
        for name, command in zip(("对位","交接","进厢"),("POSITION","PRESENT","LOAD"),strict=True):
            ref = k,r[name+"工序号"]
            check(ref not in desired, "service reused")
            desired[ref] = (r["车次"], command, *(r[name+x] for x in ("申请秒","开始秒","完成秒","设备")))
    check(units.keys() == timetable.keys(), "unserved unit")
    for key, roll in timetable.items():
        u = units[key]
        exact(u, 进厢次数=len(roll), 净克=revenue(roll,"本次货物净克"), 始件=roll[0]["始件"], 末件=roll[-1]["末件"])
        if u["类型码"] == "LOOSE":
            check(all(r["始件"]==r["末件"] for r in roll), "column service used as one box")
            check(all(a["顶Z毫米"]==b["承托Z毫米"] and int(a["进厢完成秒"])<=int(b["对位开始秒"])
                      for a,b in zip(roll,roll[1:])), "predecessor missing for upper box")
    ref_count = len(desired)
    for r in sheet(8):
        ref = r["情景"],r["工序号"]
        check(int(r["申请时点秒"]) <= int(r["开始时点秒"]) < int(r["结束时点秒"]), "negative queue")
        if ref in desired:
            check(tuple(r[col] for col in ("作业主体","工序","申请时点秒","开始时点秒","结束时点秒","设备与岗位"))
                  == desired.pop(ref), "cycle linkage")
        else:
            check(r["工序"] not in ("POSITION","PRESENT","LOAD"), "orphan loading step")
    check(not desired, "missing operation")

    # No overlaps on a piece of equipment. Locked seconds include deliberate pauses.
    intervals = defaultdict(list)
    total = Counter()
    for r in sheet(9):
        k,asset = r["情景"],r["设备或岗位"]
        start,end = int(r["获取秒"]),int(r["释放秒"])
        check(0 <= start < end, "invalid resource interval")
        intervals[k,asset].append((start,end))
        total[k,asset.split(".")[0]] += end-start
    for spans in intervals.values():
        spans.sort()
        check(all(a[1] <= b[0] for a,b in zip(spans,spans[1:])), "overlapping holds")
    # Nine asset groups are configured but never acquired. A zero duration has no row.
    check(total == {(k,role): x["lockedS"] for k,stats in checks.items()
                    for role,x in stats["leases"]["roles"].items() if x["lockedS"] != 0}, "resource duration")
    levels, used = Counter(), set()
    for r in sheet(10):
        k,kind,owner = r["情景"], r["装具"],r["研究票或补给"]
        delta = int(r["变动量"])
        levels[k,kind] += delta
        check(0 <= levels[k,kind] == int(r["余额"]), "unbalanced carrier stock")
        if owner != "SUPPLY":
            check((k,owner) in prepared and (k,owner) not in used, "multiple reservations")
            cargo = prepared[k,owner]
            expected = revenue(cargo,"件数") if kind == "TOTE" else len(cargo)
            check(-delta == expected and all(u["类型码"] == kind for u in cargo), "wrong material or count")
            check(r["时点秒"] == bills[k,owner]["整票预留秒"], "reservation mismatch")
            used.add((k,owner))
        else:
            check(delta >= 0, "negative delivery")
    check(used == prepared.keys(), "missing consumables")
    joint, good = Counter(), Counter()
    distinct = set()
    for r in sheet(6):
        key = r["情景"],r["车次"]
        row = *key, r["代理口径"],r["混合车指定经营方"],r["车费档"]
        check(row not in distinct and row[-2] in ("A","B"), "duplicate settlement")
        distinct.add(row)
        passed = financial(r,trips[key],shipped[key])
        if row[2:] == ("净运费代理","A","mid"):
            joint[key[0]] += passed*len(shipped[key])
            good[key[0]] += (r["全车扫描准时"] == r["通过投影筛查"] == Y)*len(shipped[key])
    contracts = len(distinct)
    check(contracts == 16*len(trips), "missing operator cases")
    distinct.clear()
    for r in sheet(7):
        key = r["情景"],r["车次"]
        row = *key, r["代理口径"],r["计价依据"],r["车费档"]
        check(row not in distinct, "duplicate purchase")
        distinct.add(row)
        purchase(r,trips[key],shipped[key])
    check(len(distinct) == 48*len(trips), "missing purchase cases")
    seen = {}
    for k,summary in summaries.items():
        q = summary["finance"]["netFreightFen"]["A"]["mid"]
        check((count[k],iso[k],timely[k],good[k],joint[k]) ==
              (summary["base"]["n"],summary["alerts"]["isolated"],summary["base"]["onTimeS"],q["eligibleBills"],q["jointBills"]),
              "headline mismatch")
        seen[k] = dict(ordered=count[k], isolated=iso[k], onTime=timely[k], screened=good[k], joint=joint[k])
    return dict(status="PASS", tables=len(descriptors), rows=sum(f["n"] for f in descriptors), cases=seen,
                oldUnresolved=dict(decisions), reservations=len(used), positions=len(units), linkedOps=ref_count,
                cycles=ref_count//3, contracts=contracts, purchases=len(distinct), assetCasePairs=len(intervals),
                realDispatch=False)
