"""首日静态量级。只读已核对的单票标志与封存汇总，不排车、不调用装载器。"""
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil, prod
from pathlib import Path

from experiments.linyi_service.strip import END, GAP
from .economics import DISPATCH_PATHS, GROSS_TARGET_FEN


REFERENCE_RUN = "RUN_20261215_133355_reference"
REFERENCE_SHA256 = "8d4b164d06ccba9ed02cc5fe64b17ab0d5e2350acfaec25480a0464ee055324d"
REFERENCE = Path(__file__).resolve().parents[2] / "artifacts/linyi_service" / REFERENCE_RUN / "reference.json"
RESOURCES = ("mass", "cube", "area", "padded")


def _reference():
    raw = REFERENCE.read_bytes()
    if sha256(raw).hexdigest() != REFERENCE_SHA256:
        raise ValueError("历史参照 SHA-256 不符")
    doc = json.loads(raw)
    prior = doc["windows"]["prior"]
    same = prior["uniqueMatched"]
    return dict(
        run=REFERENCE_RUN, sha256=REFERENCE_SHA256, cutoff=doc["cutoff"],
        all_batches=doc["windows"]["all"]["n"], prior=prior["n"], priced=prior["priced"]["n"],
        unique=prior["unique"]["n"], unique_matched=same["n"], triple=same["triple"],
        size=same["size"], intersection=same["scalePass"]["n"], recorded_17500=same["documentedSameLength"],
        target_fen=doc["targetFen"], dimensions=doc["dimensions"], medians=same["scalePass"]["typical"],
        scope=doc["scope"] + " 截点前有价、单批任务且同点组内分别计三项均达标及重方未超限批数。"
              "交集逐列中位，金额为分，不可相减还原某批。未关联首日票，非真实利润或达标门槛。")


def _groups(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["stop"]].append(row)
    return list(groups.values())


def _sum(rows, field):
    return sum(r[field] for r in rows)


def _cohort(rows, medians):
    groups = _groups(rows)
    thresholds = dict(tickets=medians["tickets"], pieces=medians["pieces"],
                      weightG=Fraction(str(medians["kg"])) * 1000,
                      declaredMm3=Fraction(str(medians["m3"])) * 10**9,
                      netFreightFen=medians["运费"], freightFen=medians["总运费"])
    counts = dict.fromkeys((*thresholds, "tickets_weight_cube", "tickets_weight_cube_net"), 0)
    for group in groups:
        hit = {k: (len(group) if k == "tickets" else _sum(group, k)) >= v for k, v in thresholds.items()}
        for k in hit:
            counts[k] += hit[k]
        scale = hit["tickets"] and hit["weightG"] and hit["declaredMm3"]
        counts["tickets_weight_cube"] += scale
        counts["tickets_weight_cube_net"] += scale and hit["netFreightFen"]
    return dict(tickets=len(rows), stops=len(groups), pieces=_sum(rows, "pieces"),
                weight_g=_sum(rows, "weightG"), declared_mm3=_sum(rows, "declaredMm3"),
                net_fen=_sum(rows, "netFreightFen"), total_fen=_sum(rows, "freightFen"),
                paths=dict(Counter(r["path"] for r in rows)), stops_at_reference=counts,
                original_paths=dict(Counter(r.get("originalPath", r["path"]) for r in rows)),
                equipped_tickets=sum(bool(r["units"]) for r in rows),
                units=sum(len(r["units"]) for r in rows), mass_g=_sum(rows, "mass"),
                outer_mm3=_sum(rows, "cube"), floor_mm2=_sum(rows, "area"))


def _vehicle(truck):
    x, _, z = truck["mm"]
    y, height = truck["door_mm"]
    x, y = x - 2 * END, y - 2 * GAP
    fee = truck["slot_cost_fen"] if truck["source"] == "SLOT" else truck["cost_fen"]
    if min(x, y, z, height, truck["payload_g"], truck["limit_mm3"], fee, truck["quantity"]) <= 0:
        raise ValueError("车源容量、费用和数量须为正")
    return dict(source=truck["source"], fee_fen=fee, quantity=truck["quantity"],
                span=[x, y, min(z, height)], mass=truck["payload_g"], cube=truck["limit_mm3"],
                area=x*y, padded=(x+GAP)*(y+GAP))


def _ticket(row, vehicles):
    units = row["units"]
    fit = row["fit"]
    if (not row["stop"] or len(fit) != len(vehicles) or any(v not in (0, 1) for v in fit)
            or bool(row["send"]) != any(fit)
            or bool(units) != (row.get("originalPath", row["path"]) in DISPATCH_PATHS)
            or (row["send"] and row["path"] not in DISPATCH_PATHS)
            or min(row["netFreightFen"], row["freightFen"]) < 0):
        raise ValueError("单票筛选口径或收入错误")
    if (row["mass"] != _sum(units, "grossG") or row["cube"] != sum(prod(u["mm"]) for u in units)
            or row["area"] != sum(prod(u["mm"][:2]) for u in units)):
        raise ValueError("装具汇总不符")
    # 沿 x、y 正方向各扩 GAP 后，任两件仍至少在一个方向不相交。
    # 地板也按相同方式扩张。该面积界比直接相加更能反映单层间距占用。
    padded = sum((u["mm"][0]+GAP)*(u["mm"][1]+GAP) for u in units)
    spans = [(x, y, z+u["liftMm"]) for u in units for x, y, z in [u["mm"]]]
    result = dict(row, padded=padded)
    possible = [bool(units) and all(result[k] <= v[k] for k in RESOURCES)
                and all(all(a <= b for a, b in zip(s, v["span"])) for s in spans) for v in vehicles]
    if any(ok and not necessary for ok, necessary in zip(fit, possible)):
        raise ValueError("单票通过却违反必要条件")
    result["possible"] = possible
    return result


def _model(rows, i, v):
    """任意一车的净运费上界，按全站供给及按地板面积分摊的超额两种界取小。"""
    eligible = [r for r in rows if r["send"] and r["possible"][i]]
    upper = []
    fee, cap = v["fee_fen"], v["padded"]
    for group in _groups(eligible):
        # 对任一子集，面积分摊之和不超过整车费，正超额之和不超过全站正超额。
        excess = sum(max(0, r["netFreightFen"]*cap - fee*r["padded"]) for r in group)
        upper.append(min(_sum(group, "netFreightFen"), fee + excess // cap))
    slot = v["source"] == "SLOT"
    return dict(**v, single_pass=sum(r["fit"][i] for r in rows),
                necessary_only_or_pass=sum(r["possible"][i] for r in rows),
                admitted_candidate_stops=len(upper), single_trip_net_upper_fen=max(upper, default=None),
                stops_not_ruled_out=sum(x > fee if slot else x >= fee + GROSS_TARGET_FEN for x in upper),
                gross_target_fen=None if slot else GROSS_TARGET_FEN)


def _closure(rows, vehicles, indices, full):
    """分站计下界再相加。放宽车源数、装载顺序与时序，费用按整分向上取整。"""
    pool = [vehicles[i] for i in indices]
    rates = {k: min(Fraction(v["fee_fen"], v[k]) for v in pool) for k in RESOURCES}
    capacities = {k: max(v[k] for v in pool) for k in RESOURCES}
    min_fee = min(v["fee_fen"] for v in pool)
    by_resource = dict.fromkeys(RESOURCES, 0)
    trips = cost = below = impossible = 0
    groups = _groups(rows)
    for group in groups:
        amounts = {k: _sum(group, k) for k in RESOURCES}
        bounds = {k: ceil(rates[k]*amounts[k]) for k in RESOURCES}
        for k in RESOURCES:
            by_resource[k] += bounds[k]
        count = max(1, *(ceil(Fraction(amounts[k], capacities[k])) for k in RESOURCES))
        fee = max(count*min_fee, *bounds.values())
        trips += count
        cost += fee
        below += _sum(group, "netFreightFen") < fee
        impossible += any(not any(r["possible"][i] for i in indices) for r in group)
    net = _sum(rows, "netFreightFen")
    return dict(stops=len(groups), stops_with_excluded_ticket=impossible, stops_net_below_fee_lower=below,
                trips_lower=trips, tokens=_sum(pool, "quantity"), fee_lower_fen=cost,
                separate_resource_fee_lower_fen=by_resource, net_balance_upper_fen=net-cost,
                total_balance_upper_fen=_sum(rows, "freightFen")-cost,
                net_after_all_targets_upper_fen=net-cost-trips*GROSS_TARGET_FEN if full else None)


def diagnose(templates, fleet):
    """以首日原始 CHECK、原有具票、本次单票准入的嵌套集合对照，输出无站名汇总。"""
    reference = _reference()
    vehicles = [_vehicle(t) for t in fleet]
    if len({r["id"] for r in templates}) != len(templates):
        raise ValueError("首日票重复")
    rows = [_ticket(r, vehicles) for r in templates]
    equipped = [r for r in rows if r["units"]]
    admitted = [r for r in equipped if r["send"]]
    subsets = dict(all=rows, equipped=equipped, admitted=admitted,
                   unfit=[r for r in equipped if not r["send"]], held=[r for r in rows if not r["units"]])
    cohorts = {k: _cohort(group, reference["medians"]) for k, group in subsets.items()}
    by_model = defaultdict(dict)
    for i, t in enumerate(fleet):
        by_model[t["model"]][t["source"]] = _model(equipped, i, vehicles[i])
    full = [i for i, t in enumerate(fleet) if t["source"] in ("CONTRACT", "HIRED")]
    slot = [i for i, t in enumerate(fleet) if t["source"] == "SLOT"]
    pools = dict(full=full, slot=slot, mixed=full+slot)
    closure = {k: _closure(admitted, vehicles, ids, k == "full") for k, ids in pools.items()}
    return dict(
        reference=reference, cohorts=cohorts, by_model=dict(by_model), closure=closure,
        unfit_failing_all_necessary_screens=sum(not any(r["possible"]) for r in subsets["unfit"]),
        scope="各组按首日目的点独立汇总。全量含无具票，具重方和占地仅计有具票。"
              "票侧净运费与合计运费只对比批次运费与总运费量级，非字段等价。单票未过不能推出组合不可。",
        model_rule="单票通过和必要筛查以有具票为分母。单车上界限准入票，按站放宽顺序、时钟和质心。"
                   "未排除的站指整车上界减车费至少达毛利目标或买方半厢上界严格超过购位费。",
        closure_rule="只限首日准入票全部承运、各站独立闭合。克、外廓立方毫米、单层平方毫米及两轴各扩"
                     f"{GAP}毫米面积分别乘池内最低单位费率，每站与最低次数乘最低费取最大。"
                     "次数按各资源最大容量向上取整取最大且每站至少一次。放宽车源数、时序与排放，"
                     "即使某票违反必要条件仍列松弛界。余额忽略其他非负支出，购位只计买方，未排除不证明可行。")
